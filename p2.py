# final_movie_bot.py
# Pydroid 3 / Termux / Linux friendly
# Requirements (install BEFORE running):
# pip install python-telegram-bot==13.15 requests tzlocal APScheduler
#
# What this script does:
# - Auto-indexes new posts in your CHANNEL (each quality is a separate post: Option B)
# - Groups qualities by movie title (expects titles like "Movie Title (720p)" or "Movie Title 720p")
# - Persists database to movies.json
# - Shows multi-quality buttons and forwards the exact channel post when a user selects a quality
# - Uses short safe callback_data (no Button_data_invalid)
# - Robust checks to avoid NoneType / KeyError crashes

import os
import json
import re
import logging
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Updater,
    CommandHandler,
    MessageHandler,
    Filters,
    CallbackContext,
    CallbackQueryHandler
)

# ---------------- CONFIG ----------------
BOT_TOKEN = "7920173609:AAEZ-5KOLb521fGUrDEQ7YaKrr85RhtoWKw"   # <-- your bot token
CHANNEL_ID = -1003348079414                                    # <-- your movie channel id
DB_FILE = "movies.json"

# ---------------- Logging ----------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ---------------- Database structure ----------------
# DB = {
#   "next_entry_id": 1,
#   "entries": {
#       "1": {"movie_key":"pushpa 1 the rise", "quality":"720p", "message_id":1234, "type":"video"},
#       ...
#   },
#   "movies": {
#       "pushpa 1 the rise": ["1","2","3"],
#       ...
#   }
# }
if os.path.exists(DB_FILE):
    try:
        with open(DB_FILE, "r") as f:
            DB = json.load(f)
    except Exception:
        DB = {"next_entry_id": 1, "entries": {}, "movies": {}}
else:
    DB = {"next_entry_id": 1, "entries": {}, "movies": {}}


def save_db():
    try:
        with open(DB_FILE, "w") as f:
            json.dump(DB, f, indent=2)
    except Exception as e:
        logger.exception("Failed to save DB: %s", e)


# ---------------- Utilities for parsing titles/qualities ----------------
QUALITY_RE_PARENTHESES = re.compile(r'^(?P<title>.+?)\s*\(\s*(?P<quality>\d{3,4}p)\s*\)\s*$', re.IGNORECASE)
QUALITY_GENERIC_RE = re.compile(r'(?P<quality>2160p|4k|1080p|720p|480p)', re.IGNORECASE)


def normalize_title(text: str) -> str:
    if not text:
        return "unknown"
    t = text.lower().strip()
    t = t.replace('_', ' ').replace('.', ' ').replace('-', ' ')
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def extract_title_quality_from_text(text: str):
    """
    Expecting Option B naming like: "LEO (480p)" or "LEO 480p".
    Returns (movie_key, quality) where quality is e.g. "480p" or "Unknown".
    """
    if not text:
        return "unknown", "Unknown"

    txt = text.strip()
    m = QUALITY_RE_PARENTHESES.match(txt)
    if m:
        title = normalize_title(m.group("title"))
        quality = m.group("quality").lower()
        return title, quality

    m2 = QUALITY_GENERIC_RE.search(txt)
    if m2:
        quality = m2.group("quality").lower()
        title = QUALITY_GENERIC_RE.sub('', txt).strip()
        title = normalize_title(title)
        return title, quality

    # fallback
    return normalize_title(txt), "Unknown"


# ---------------- DB helpers ----------------
def add_entry(movie_key: str, quality: str, message_id: int, file_type: str):
    # avoid duplicate message_id entries
    for eid, ent in DB["entries"].items():
        if ent.get("message_id") == message_id:
            return eid

    eid = str(DB["next_entry_id"])
    DB["entries"][eid] = {
        "movie_key": movie_key,
        "quality": quality,
        "message_id": message_id,
        "type": file_type
    }
    DB["movies"].setdefault(movie_key, []).append(eid)
    DB["next_entry_id"] += 1
    save_db()
    logger.info("Indexed entry %s -> %s [%s]", eid, movie_key, quality)
    return eid


# ---------------- Channel post handler (auto-index new posts) ----------------
def handle_channel_post(update: Update, context: CallbackContext):
    # This is triggered for new messages in the channel (bot must be admin in that channel)
    msg = update.channel_post
    if msg is None:
        return

    # prefer video or document; if none, skip
    file_obj = getattr(msg, "video", None) or getattr(msg, "document", None)
    if file_obj is None:
        logger.debug("Channel post has no media, skipping message_id=%s", getattr(msg, "message_id", None))
        return

    # determine a human title: prefer file_name then caption then text
    filename = getattr(file_obj, "file_name", None) or (msg.caption or "")
    title_text = filename or (msg.caption or msg.text or "")
    movie_key, quality = extract_title_quality_from_text(title_text)

    message_id = msg.message_id
    file_type = "video" if getattr(msg, "video", None) else "document"

    add_entry(movie_key, quality, message_id, file_type)


# ---------------- Search helpers ----------------
def find_movies_by_query(q: str):
    q_low = q.lower().strip()
    results = []
    for movie_key, entry_list in DB["movies"].items():
        if q_low in movie_key:
            results.append((movie_key, entry_list))
    return results


# ---------------- Commands & Handlers ----------------
def start_cmd(update: Update, context: CallbackContext):
    update.message.reply_text("🎬 Welcome! Send a movie name (e.g. pushpa) to search.")


def search_handler(update: Update, context: CallbackContext):
    query = (update.message.text or "").strip()
    if not query:
        update.message.reply_text("Send a movie name to search.")
        return

    matches = find_movies_by_query(query)
    if not matches:
        update.message.reply_text("❌ Movie not found.")
        return

    for movie_key, entry_ids in matches[:15]:
        # gather entry objects
        entry_objs = [DB["entries"].get(eid) for eid in entry_ids if eid in DB["entries"]]
        # sort by preferred quality
        def qscore(ent):
            q = (ent.get("quality") or "Unknown").lower()
            return {"2160p": -1, "4k": -1, "1080p": 0, "720p": 1, "480p": 2}.get(q, 10)
        entry_objs.sort(key=qscore)

        buttons = []
        for ent in entry_objs:
            # reverse lookup id
            eid = None
            for k, v in DB["entries"].items():
                if v["message_id"] == ent["message_id"]:
                    eid = k
                    break
            if not eid:
                continue
            label = ent.get("quality", "Download")
            buttons.append([InlineKeyboardButton(label, callback_data=f"s|{eid}")])

        title_display = movie_key.title()
        update.message.reply_text(
            f"🎬 {title_display}\nSelect quality:",
            reply_markup=InlineKeyboardMarkup(buttons)
        )


def callback_handler(update: Update, context: CallbackContext):
    query = update.callback_query
    if not query or not query.data:
        return
    query.answer()

    parts = query.data.split("|")
    if len(parts) != 2 or parts[0] != "s":
        query.message.reply_text("❌ Invalid action.")
        return

    eid = parts[1]
    entry = DB["entries"].get(eid)
    if not entry:
        query.message.reply_text("❌ File not found (maybe deleted).")
        return

    msg_id = entry.get("message_id")
    try:
        context.bot.forward_message(
            chat_id=query.message.chat.id,
            from_chat_id=CHANNEL_ID,
            message_id=msg_id
        )
    except Exception as e:
        logger.exception("Failed to forward message_id=%s: %s", msg_id, e)
        query.message.reply_text("❌ Failed to send file.")


# Optional: manual scan (brute-force) - SLOW on mobile, may fail for large channels.
# Use only if you understand it's slow; commented out by default.
def scan_command(update: Update, context: CallbackContext):
    user_id = update.message.from_user.id
    # you can restrict this to owner only by checking user_id
    update.message.reply_text("🔎 Manual scan started (this is slow on mobile).")
    bot = context.bot
    indexed = 0
    # try message ids 1..3000 (adjust if needed)
    for mid in range(1, 3001):
        try:
            forwarded = bot.forward_message(chat_id=update.message.chat.id, from_chat_id=CHANNEL_ID, message_id=mid)
            if forwarded:
                # index forwarded message (same logic)
                file_obj = getattr(forwarded, "video", None) or getattr(forwarded, "document", None)
                if file_obj:
                    filename = getattr(file_obj, "file_name", None) or (forwarded.caption or "")
                    movie_key, quality = extract_title_quality_from_text(filename or forwarded.caption or forwarded.text or "")
                    add_entry(movie_key, quality, forwarded.message_id, "video" if getattr(forwarded, "video", None) else "document")
                    indexed += 1
        except Exception:
            # ignore missing messages or permission issues
            pass
    update.message.reply_text(f"✅ Manual scan finished. Indexed new items: {indexed}")


# ---------------- Main ----------------
def main():
    updater = Updater(BOT_TOKEN, use_context=True)
    dp = updater.dispatcher

    # Commands
    dp.add_handler(CommandHandler("start", start_cmd))
    dp.add_handler(CommandHandler("scan", scan_command))  # optional

    # User search
    dp.add_handler(MessageHandler(Filters.text & ~Filters.command, search_handler))

    # Button presses
    dp.add_handler(CallbackQueryHandler(callback_handler))

    # IMPORTANT: listen to channel posts (bot must be admin in channel)
    # Use Filters.chat(CHANNEL_ID) to capture channel posts reliably
    dp.add_handler(MessageHandler(Filters.chat(CHANNEL_ID), handle_channel_post))

    logger.info("🤖 Bot running — multi-quality channel watch mode enabled!")
    updater.start_polling()
    updater.idle()


if __name__ == "__main__":
    main()