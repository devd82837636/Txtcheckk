import os
import re
import sys
import json
import time
import asyncio
import logging
import functools
import signal
from datetime import datetime, timezone

import requests
import subprocess
import urllib.parse
import yt_dlp
import cloudscraper
import m3u8
import core as helper
from utils import progress_bar, hrb, hrt, safe_edit
from vars import API_ID, API_HASH, BOT_TOKEN
from aiohttp import ClientSession
from subprocess import getstatusoutput
from pytube import YouTube
from aiohttp import web
from pyrogram import Client, filters
from pyrogram.types import Message, BotCommand
from pyrogram.errors import FloodWait
from pyrogram.errors.exceptions.bad_request_400 import StickerEmojiInvalid
from pyrogram.types.messages_and_media import message
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

# Pyrogram + handlers + pyromod ek hi event loop use karein
loop = asyncio.new_event_loop()
asyncio.set_event_loop(loop)

from pyromod import listen  # noqa: F401

bot = Client("bot", api_id=API_ID, api_hash=API_HASH, bot_token=BOT_TOKEN)

photo = "https://i.postimg.cc/dVY9nL63/IMG-20250426-130510-655.jpg"
cpphoto = "https://i.postimg.cc/dVY9nL63/IMG-20250426-130510-655.jpg"
appxzip = "https://i.postimg.cc/dVY9nL63/IMG-20250426-130510-655.jpg"
my_name = ""
cookies_file_path = os.getenv("COOKIES_FILE_PATH", "youtube_cookies.txt")

ADMIN_IDS = set()
for _admin_id in os.getenv("ADMIN_IDS", "").replace(";", ",").split(","):
    _admin_id = _admin_id.strip()
    if _admin_id:
        try:
            ADMIN_IDS.add(int(_admin_id))
        except ValueError:
            logging.warning("Ignoring invalid ADMIN_IDS entry: %r", _admin_id)

UPDATE_CHAT_ID = os.getenv("UPDATE_CHAT_ID", "").strip()
DEPLOY_VERSION = (os.getenv("DEPLOY_VERSION") or os.getenv("RENDER_GIT_COMMIT") or "").strip()
BOT_STARTED_AT = time.monotonic()
ACTIVE_TASKS = {}

# Token defaults — apne existing main.py se values copy karke Render env me daalo.
PW_TOKEN_DEFAULT = os.getenv("PW_TOKEN", "")
CLASSPLUS_TOKEN_DEFAULT = os.getenv("CLASSPLUS_TOKEN", "")
BCOV_AUTH_DEFAULT = os.getenv("BCOV_AUTH", "")


def _short_error(exc):
    text = f"{type(exc).__name__}: {exc}"
    return text.replace("`", "'").replace("*", "").replace("_", " ")[:300]


_PDF_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
    "Accept": "application/pdf,*/*",
}


def _aria_pdf_sync(u):
    """Fallback: aria2c (already in the Docker image) with browser headers + referer."""
    path = f"/tmp/_pdf_{abs(hash(u))}.pdf"
    parts = urllib.parse.urlparse(u)
    referer = f"{parts.scheme}://{parts.netloc}/"
    try:
        r = subprocess.run(
            ["aria2c", "-x", "4", "-s", "4", "--allow-overwrite=true", "--timeout=60", "--max-tries=3",
             "-d", "/tmp", "-o", os.path.basename(path),
             "--user-agent", _PDF_HEADERS["User-Agent"], "--referer", referer, u],
            capture_output=True, timeout=180)
        if r.returncode == 0 and os.path.isfile(path):
            with open(path, "rb") as f:
                data = f.read()
            if b"%PDF" in data[:1024]:
                return data, ""
            return None, "aria2c ko PDF ki jagah koi aur file mili"
        return None, f"aria2c exit {r.returncode}"
    except Exception as e:
        return None, _short_error(e)
    finally:
        if os.path.exists(path):
            os.remove(path)


def _fetch_pdf_sync(u):
    """Blocking PDF fetch (run in a thread). Returns (bytes|None, reason)."""
    reason = "no response"
    scraper = cloudscraper.create_scraper()
    for getter in (lambda: scraper.get(u, headers=_PDF_HEADERS, timeout=60),
                   lambda: requests.get(u, headers=_PDF_HEADERS, timeout=60)):
        try:
            for _ in range(3):
                r = getter()
                if r.status_code == 202:      # "accepted/processing" or a bot-check page: wait and retry
                    reason = "HTTP 202 (site bot-check/processing)"
                    time.sleep(3)
                    continue
                break
            if r.status_code == 200 and b"%PDF" in r.content[:1024]:
                return r.content, ""
            if r.status_code == 200:
                reason = "server ne PDF ki jagah HTML/other file di (link expire ya blocked)"
            elif r.status_code != 202:
                reason = f"HTTP {r.status_code}"
        except Exception as e:
            reason = _short_error(e)
    data, why = _aria_pdf_sync(u)
    if data:
        return data, ""
    return None, f"{reason}; aria2c: {why}"


async def run_shell(command):
    process = await asyncio.create_subprocess_shell(command, start_new_session=True)
    try:
        return await process.wait()
    except asyncio.CancelledError:
        try:
            os.killpg(process.pid, signal.SIGTERM)
            await asyncio.wait_for(process.wait(), timeout=5)
        except (ProcessLookupError, asyncio.TimeoutError):
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        raise


def _task_key(message):
    if not message or not message.chat or not message.from_user:
        return None
    return (message.chat.id, message.from_user.id)


def managed_task(handler):
    @functools.wraps(handler)
    async def wrapper(client, message, *args, **kwargs):
        key = _task_key(message)
        if key is None:
            return await handler(client, message, *args, **kwargs)
        current = ACTIVE_TASKS.get(key)
        if current and not current.done():
            await message.reply_text(
                "Aapka ek task already chal raha hai. Pehle /stop bhejkar use cancel karein."
            )
            return
        task = asyncio.current_task()
        ACTIVE_TASKS[key] = task
        try:
            return await handler(client, message, *args, **kwargs)
        except asyncio.CancelledError:
            try:
                await message.reply_text("Aapka current task stop kar diya gaya.")
            except Exception:
                logging.exception("Could not send task-cancel confirmation")
            raise
        except Exception:
            logging.exception("Unhandled error in command %s", handler.__name__)
            try:
                await message.reply_text(
                    "⚠️ Task mein error aa gaya. Thodi der baad dobara try karein."
                )
            except Exception:
                logging.exception("Could not send task-error message")
        finally:
            if ACTIVE_TASKS.get(key) is task:
                ACTIVE_TASKS.pop(key, None)
    return wrapper


def _is_admin(message):
    return bool(message.from_user and message.from_user.id in ADMIN_IDS)


def _deployment_message():
    version = DEPLOY_VERSION[:12] if DEPLOY_VERSION else "manual"
    deployed_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return (
        "**TXT-to-Video Bot Updated!**\n\n"
        "✅ New version is live.\n"
        f"Version: `{version}`\n"
        f"Deployed: `{deployed_at}`\n\n"
        "Use /help to see available commands."
    )


def cleanup_stale_temp_files(max_age_hours=24):
    import glob
    cutoff = time.time() - (max_age_hours * 3600)
    extensions = (".mp4", ".mkv", ".webm", ".mp3", ".m4a", ".pdf",
                  ".jpg", ".jpeg", ".png", ".part", ".ytdl")
    base_dir = os.path.dirname(os.path.abspath(__file__))
    removed = 0
    for path in glob.glob(os.path.join(base_dir, "*")):
        if not os.path.isfile(path) or not path.lower().endswith(extensions):
            continue
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
                removed += 1
        except OSError:
            logging.exception("Could not clean stale temporary file %s", path)
    if removed:
        print(f"Cleaned {removed} stale temporary media file(s).", flush=True)


async def notify_deployment(client):
    if not DEPLOY_VERSION:
        print("Auto-update notice skipped: set DEPLOY_VERSION or use Render Git deploy.", flush=True)
        return
    targets = set(ADMIN_IDS)
    if UPDATE_CHAT_ID:
        try:
            targets.add(int(UPDATE_CHAT_ID))
        except ValueError:
            logging.warning("UPDATE_CHAT_ID must be a numeric Telegram chat ID")
    if not targets:
        print("Auto-update notice skipped: configure ADMIN_IDS or UPDATE_CHAT_ID.", flush=True)
        return
    marker_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".last_deploy_notice")
    try:
        with open(marker_path, "r", encoding="utf-8") as marker:
            previous = marker.read().strip()
    except OSError:
        previous = ""
    if previous == DEPLOY_VERSION:
        print("Deployment notice already sent for this version.", flush=True)
        return
    sent_any = False
    all_sent = True
    for target in targets:
        try:
            await client.send_message(target, _deployment_message())
            sent_any = True
        except Exception:
            all_sent = False
            logging.exception("Could not send deployment notice to chat %s", target)
    if sent_any and all_sent:
        try:
            with open(marker_path, "w", encoding="utf-8") as marker:
                marker.write(DEPLOY_VERSION)
        except OSError:
            logging.exception("Could not save deployment notice marker")


# ---------------- HTTP health server (Render) ----------------

PORT = int(os.environ.get("PORT", "8080"))
routes = web.RouteTableDef()


@routes.get("/", allow_head=True)
@routes.get("/health", allow_head=True)
async def root_route_handler(request):
    return web.json_response({"status": "ok", "service": "txt-to-video-bot"})


async def web_server():
    web_app = web.Application(client_max_size=30000000)
    web_app.add_routes(routes)
    return web_app


async def start_bot():
    await bot.start()
    print("Bot is up and running")


async def stop_bot():
    if getattr(bot, "is_connected", False):
        await bot.stop()


async def sync_bot_commands():
    commands = [
        BotCommand("start", "Start the bot"),
        BotCommand("help", "Show all commands and usage"),
        BotCommand("status", "Show uptime and active tasks"),
        BotCommand("upload", "Upload a TXT file and convert"),
        BotCommand("king", "TXT upload workflow"),
        BotCommand("bravo", "Run Bravo conversion mode"),
        BotCommand("spidy", "Run Spidy conversion mode"),
        BotCommand("advance", "Run Advanced conversion mode"),
        BotCommand("alpha", "Run Alpha conversion mode"),
        BotCommand("stop", "Stop your current task"),
        BotCommand("cancel", "Cancel your current task"),
        BotCommand("update", "Admin: announce the latest deployment"),
    ]
    try:
        await bot.set_bot_commands(commands)
        print("Telegram command menu synchronized.", flush=True)
    except Exception:
        logging.exception("Could not synchronize Telegram command menu")


@bot.on_message(filters.incoming, group=1)
async def log_incoming_message(client: Client, message: Message):
    print(
        "Telegram update received: "
        f"type={message.chat.type if message.chat else 'unknown'}, "
        f"chat_id={message.chat.id if message.chat else 'unknown'}, "
        f"message_id={message.id}",
        flush=True,
    )


class Data:
    START = "Welcome {0}!\n\n"


@bot.on_message(filters.command("start"))
async def start(client: Client, msg: Message):
    await msg.reply_text(
        Data.START.format(msg.from_user.mention)
        + "TXT-to-Video bot ready hai.\n\n"
        "TXT file bhejne ke liye `/upload` (ya `/king`) use karo.\n"
        "Baaki modes ke liye `/help` dekho."
    )


@bot.on_message(filters.command(["stop", "cancel"]))
async def stop_handler(_, m: Message):
    key = _task_key(m)
    task = ACTIVE_TASKS.get(key) if key else None
    if task and task is not asyncio.current_task() and not task.done():
        task.cancel()
        await m.reply_text("Stop request received. Current task is being cancelled...")
    else:
        await m.reply_text("Abhi aapka koi active conversion task nahi chal raha hai.")


@bot.on_message(filters.command(["help", "commands"]))
async def help_handler(_, m: Message):
    await m.reply_text(
        "**TXT-to-Video Bot Commands**\n\n"
        "`/start` - Bot start / welcome\n"
        "`/help` - Commands ki list\n"
        "`/status` - Bot uptime aur active tasks\n"
        "`/upload` or `/king` - TXT upload workflow (PW token prompt + batch pin)\n"
        "`/bravo` - Bravo conversion mode\n"
        "`/spidy` - Spidy conversion mode\n"
        "`/advance` - Advanced conversion mode (PW token prompt)\n"
        "`/alpha` - Alpha conversion mode\n"
        "`/stop` or `/cancel` - Apna current task stop karein\n"
        "`/update` - Admin-only deployment announcement\n\n"
        "TXT file bhejne ke baad bot ke instructions follow karein."
    )


@bot.on_message(filters.command("status"))
async def status_handler(_, m: Message):
    uptime = int(time.monotonic() - BOT_STARTED_AT)
    hours, remainder = divmod(uptime, 3600)
    minutes, seconds = divmod(remainder, 60)
    active = sum(1 for task in ACTIVE_TASKS.values() if task and not task.done())
    await m.reply_text(
        "**Bot Status: Online**\n\n"
        f"⏱ Uptime: `{hours}h {minutes}m {seconds}s`\n"
        f"⚙️ Active conversion tasks: `{active}`\n"
        f"Health endpoint: `/health` (port {PORT})"
    )


@bot.on_message(filters.command("update"))
async def update_handler(client: Client, m: Message):
    if not _is_admin(m):
        await m.reply_text("⛔ Ye command sirf bot admin use kar sakta hai.")
        return
    target = UPDATE_CHAT_ID or str(m.chat.id)
    try:
        await client.send_message(int(target), _deployment_message())
        await m.reply_text("✅ Update announcement bhej diya gaya.")
    except Exception as exc:
        logging.exception("Manual update announcement failed")
        await m.reply_text(f"⚠️ Update message nahi bheja ja saka: `{type(exc).__name__}`")


# ---------------- TXT -> Video workflow ----------------

MODE_CONFIG = {
    "upload":  dict(ask_pw=True,  pw_word="not",     pin=True,  caption="simple",
                    mpd_service=None,           m3u8_service=None),
    "king":    dict(ask_pw=True,  pw_word="not",     pin=True,  caption="simple",
                    mpd_service=None,           m3u8_service=None),
    "bravo":   dict(ask_pw=False, pw_word=None,      pin=False, caption="simple",
                    mpd_service="pw-links-api", m3u8_service=None),
    "spidy":   dict(ask_pw=False, pw_word=None,      pin=False, caption="pre",
                    mpd_service="pw-links-api", m3u8_service=None),
    "advance": dict(ask_pw=True,  pw_word="unknown", pin=False, caption="simple",
                    mpd_service="pw-links-api", m3u8_service="madxapi"),
    "alpha":   dict(ask_pw=False, pw_word=None,      pin=False, caption="simple",
                    mpd_service="pw-links-api", m3u8_service=None),
}


def sanitize_name(raw):
    name = (raw.replace("\t", "").replace(":", "").replace("/", "")
            .replace("+", "").replace("#", "").replace("|", "")
            .replace("@", "").replace("*", "").replace(".", "")
            .replace("https", "").replace("http", "").strip())
    return (name or "file")[:60]


def parse_txt_lines(path):
    with open(path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
    links = []
    for line in content.splitlines():
        line = line.strip()
        if not line or "://" not in line:
            continue
        title, link = line.split("://", 1)
        if title.strip() and link.strip():
            links.append([title.strip(), link.strip()])
    return links


async def transform_url(url, quality, res_label, pw_token, cfg):
    """URL transformations. Token-based branches require env tokens."""
    # VisionIAS — public page se m3u8 playlist URL
    if "visionias" in url:
        headers = {
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "http://www.visionias.in/",
            "User-Agent": "Mozilla/5.0 (Linux; Android 12; RMX2121) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/107.0.0.0 Mobile Safari/537.36",
        }
        try:
            async with ClientSession() as session:
                async with session.get(url, headers=headers) as resp:
                    text = await resp.text()
                    m = re.search(r"(https://.*?playlist\.m3u8.*?)\"", text)
                    if m:
                        url = m.group(1)
        except Exception:
            logging.exception("VisionIAS scrape failed")

    if "d1d34p8vz63oiq" in url:
        vid_id = url.split("/")[-2]
        url = f"https://dl.alphacbse.site/download/{vid_id}/master.m3u8"

    elif "media-cdn.classplusapp.com/drm/" in url:
        url = f"https://dragoapi.vercel.app/video/{url}"

    elif any(h in url for h in [
        "videos.classplusapp", "tencdn.classplusapp",
        "webvideos.classplusapp.com", "media-cdn-alisg.classplusapp.com",
        "media-cdn-a.classplusapp", "media-cdn.classplusapp",
        "alisg-cdn-a.classplusapp",
    ]):
        if CLASSPLUS_TOKEN_DEFAULT:
            try:
                r = requests.get(
                    f"https://api.classplusapp.com/cams/uploader/video/jw-signed-url?url={url}",
                    headers={"x-access-token": CLASSPLUS_TOKEN_DEFAULT}, timeout=15)
                url = r.json().get("url", url)
            except Exception:
                logging.exception("Classplus signed URL failed")

    elif "apps-s3-jw-prod.utkarshapp.com" in url:
        if "enc_plain_mp4" in url:
            url = url.replace(url.split("/")[-1], res_label + ".mp4")
        elif "Key-Pair-Id" in url:
            return None
        elif ".m3u8" in url:
            try:
                content = requests.get(url, timeout=15).text
                playlists = m3u8.loads(content).data.get("playlists", [])
                parts = url.split("/")
                if len(playlists) > 1 and len(parts) > 5:
                    q = playlists[1]["uri"].split("/")[0]
                    base = url.replace(parts[5], "")
                    url = playlists[1]["uri"].replace(q + "/", base)
            except Exception:
                logging.exception("Utkarsh m3u8 parse failed")

    if "amazonaws.com" in url and pw_token:
        url = (f"https://master-api-v3.vercel.app/adda-mp4-m3u8"
               f"?url={url}&quality={quality}&token={pw_token}")

    if "appx" in url and "pdf" in url:
        url = f"https://dragoapi.vercel.app/pdf/{url}"
    elif ".zip" in url:
        url = f"https://video.pablocoder.eu.org/appx-zip?url={url}"
    elif "appx-transcoded-videos.livelearn.in/videos/rozgar-data/" in url:
        url = url.replace("https://appx-transcoded-videos.livelearn.in/videos/rozgar-data/", "")
    elif "appx-transcoded-videos-mcdn.akamai.net.in/videos/bhainskipathshala-data/" in url:
        url = url.replace("https://appx-transcoded-videos-mcdn.akamai.net.in/videos/bhainskipathshala-data/", "")

    # KGS (Khan Global Studies) — URL remapping, no token needed
    if "/do" in url:
        pdf_id = url.split("/")[-1].split(".pdf")[0]
        url = f"https://kgs-v2.akamaized.net/kgs/do/pdfs/{pdf_id}.pdf"

    if "bitgravity.com" in url:
        parts = url.split("/")
        if len(parts) >= 7:
            url = f"https://kgs-v2.akamaized.net/{parts[3]}/{parts[4]}/{parts[5]}/{parts[6]}"

    # PW / token-based (requires PW_TOKEN)
    if "sec-prod-mediacdn.pw.live" in url and pw_token:
        vid_id = url.split("sec-prod-mediacdn.pw.live/")[1].split("/")[0]
        url = (f"https://pwplayer-0e2dbbdc0989.herokuapp.com/player"
               f"?url=https://d1d34p8vz63oiq.cloudfront.net/{vid_id}/master.mpd"
               f"?token={pw_token}")

    if "?list" in url:
        try:
            video_id = url.split("/embed/")[1].split("?")[0]
            url = f"https://www.youtube.com/embed/{video_id}"
        except Exception:
            pass

    if "workers.dev" in url and "cloudfront.net/" in url and pw_token:
        try:
            vid_id = url.split("cloudfront.net/")[1].split("/")[0]
            url = f"https://madxapi-d0cbf6ac738c.herokuapp.com/{vid_id}/master.m3u8?token={pw_token}"
        except Exception:
            pass

    if "psitoffers.store" in url and pw_token:
        try:
            vid_id = url.split("vid=")[1].split("&")[0]
            url = f"https://madxapi-d0cbf6ac738c.herokuapp.com/{vid_id}/master.m3u8?token={pw_token}"
        except Exception:
            pass

    if "/master.mpd" in url and cfg["mpd_service"]:
        try:
            vid_id = url.split("/")[-2]
            url = (f"https://pw-links-api.onrender.com/process"
                   f"?v=https://sec1.pw.live/{vid_id}/master.mpd&quality={quality}")
        except Exception:
            pass

    if "/master.m3u8" in url and cfg["m3u8_service"] == "madxapi" and pw_token:
        if "dl.alphacbse.site" not in url:
            try:
                vid_id = url.split("/")[-2]
                url = f"https://madxapi-d0cbf6ac738c.herokuapp.com/{vid_id}/master.m3u8?token={pw_token}"
            except Exception:
                pass

    if "edge.api.brightcove.com" in url and BCOV_AUTH_DEFAULT:
        url = url.split("bcov_auth")[0] + f"bcov_auth={BCOV_AUTH_DEFAULT}"

    return url


def build_cmd(url, name, quality):
    if "youtu" in url:
        ytf = (f"b[height<={quality}][ext=mp4]/bv[height<={quality}][ext=mp4]"
               f"+ba[ext=m4a]/b[ext=mp4]")
    else:
        ytf = f"b[height<={quality}]/bv[height<={quality}]+ba/b/bv+ba"

    if "acecwply" in url:
        return (f'yt-dlp -o "{name}.%(ext)s" -f "bestvideo[height<={quality}]+bestaudio" '
                f'--hls-prefer-ffmpeg --no-keep-video --remux-video mkv --no-warning "{url}"')
    if "jw-prod" in url:
        return f'yt-dlp -o "{name}.mp4" "{url}"'
    if "webvideos.classplusapp." in url:
        return (f'yt-dlp --add-header "referer:https://web.classplusapp.com/" '
                f'--add-header "x-cdn-tag:empty" -f "{ytf}" "{url}" -o "{name}.mp4"')
    if "youtube.com" in url or "youtu.be" in url:
        return f'yt-dlp --cookies "{cookies_file_path}" -f "{ytf}" "{url}" -o "{name}.mp4"'
    return f'yt-dlp -f "{ytf}" "{url}" -o "{name}.mp4"'


def build_caption(prefix, count, title, batch, style):
    if style == "pre":
        return (
            f"**<pre><code>🎞️ {prefix}_ID: {str(count).zfill(3)}.</code></pre>\n\n"
            f"<pre><code>📝 TITLE: {title}</code></pre>\n\n"
            f"<pre><code>📚 BATCH: {batch}</code></pre>**"
        )
    return (
        f"**{prefix}_ID: {str(count).zfill(3)}.**\n\n"
        f"📝 Title: {title}\n"
        f"📚 Batch Name: {batch}"
    )


async def run_txt_workflow(bot: Client, m: Message, mode: str):
    cfg = MODE_CONFIG[mode]
    editable = await m.reply_text("**Send me the TXT file and wait.**")
    try:
        inp = await bot.listen(editable.chat.id)
        if not inp or not inp.document or not (inp.document.file_name or "").lower().endswith(".txt"):
            await editable.edit("⚠️ Please .txt file document ke roop mein bhejein.")
            return
        x = await inp.download()
        await inp.delete(True)
    except Exception as e:
        await editable.edit(f"Error: {e}")
        return
    if not x or not os.path.isfile(x):
        await editable.edit("⚠️ TXT file download nahi ho payi.")
        return

    file_name = os.path.splitext(os.path.basename(x))[0]
    try:
        links = parse_txt_lines(x)
        os.remove(x)
    except Exception:
        await m.reply_text("Invalid file input.")
        if os.path.exists(x):
            os.remove(x)
        return
    if not links:
        await editable.edit("TXT file mein koi valid URL nahi mila.")
        return

    await editable.edit(
        f"Total links found are **{len(links)}**\n\n"
        "Send from where you want to download (initial is **1**)."
    )
    inp = await bot.listen(editable.chat.id)
    raw = (inp.text or "").strip() if inp else "1"
    try:
        await inp.delete(True)
    except Exception:
        pass
    try:
        start_idx = max(1, int(raw))
    except ValueError:
        start_idx = 1

    if cfg["pin"] and start_idx == 1:
        pin_msg = await bot.send_message(
            m.chat.id,
            f"📌 **Batch Name Pinned!**\n🎨 Batch: `{file_name}`\n"
            "✨ Stay organized with your pinned batches!",
        )
        try:
            await bot.pin_chat_message(m.chat.id, pin_msg.id)
        except Exception:
            logging.exception("Pin failed")
        await asyncio.sleep(2)

    await editable.edit("**Enter Your Batch Name or send d for grabbing from text filename.**")
    inp = await bot.listen(editable.chat.id)
    raw = (inp.text or "d").strip() if inp else "d"
    try:
        await inp.delete(True)
    except Exception:
        pass
    b_name = file_name if raw.lower() == "d" else raw

    await editable.edit("**Enter resolution.\nEg : 480 or 720**")
    inp = await bot.listen(editable.chat.id)
    quality = (inp.text or "480").strip() if inp else "480"
    try:
        await inp.delete(True)
    except Exception:
        pass
    res_label = {
        "144": "144x256", "240": "240x426", "360": "360x640",
        "480": "480x854", "720": "720x1280", "1080": "1080x1920",
    }.get(quality, "UN")

    pw_token = PW_TOKEN_DEFAULT
    if cfg["ask_pw"]:
        await editable.edit("**Enter Your PW Token or send 'not' for default**")
        inp = await bot.listen(editable.chat.id)
        raw = (inp.text or "").strip() if inp else ""
        try:
            await inp.delete(True)
        except Exception:
            pass
        if raw and raw.lower() != (cfg["pw_word"] or "").lower():
            pw_token = raw

    await editable.edit("**Now send the Thumb url or send `no`**")
    inp = await bot.listen(editable.chat.id)
    thumb = (inp.text or "no").strip() if inp else "no"
    try:
        await inp.delete(True)
    except Exception:
        pass
    if thumb.startswith(("http://", "https://")):
        getstatusoutput(f"wget '{thumb}' -O 'thumb.jpg'")
        thumb = "thumb.jpg" if os.path.exists("thumb.jpg") else "no"
    else:
        thumb = "no"

    try:
        await editable.delete()
    except Exception:
        pass

    count = start_idx
    for i in range(start_idx - 1, len(links)):
        title_raw, url_raw = links[i][0], links[i][1]
        url = "https://" + (url_raw
                            .replace("file/d/", "uc?export=download&id=")
                            .replace("www.youtube-nocookie.com/embed", "youtu.be")
                            .replace("?modestbranding=1", "")
                            .replace("/view?usp=sharing", ""))
        name1 = sanitize_name(title_raw)
        name = f"{str(count).zfill(3)}) {name1}"
        orig_url = url

        try:
            url = await transform_url(url, quality, res_label, pw_token, cfg)
            if url is None:
                await m.reply_text("Skipping unsupported URL.")
                count += 1
                continue
        except Exception as e:
            logging.exception("URL transform failed")
            await m.reply_text(f"URL transform failed: {e}")
            count += 1
            continue

        cc = build_caption("VID", count, name1, b_name, cfg["caption"])
        cc1 = build_caption("PDF", count, name1, b_name, cfg["caption"])

        try:
            if "drive.google.com" in url:
                ka = await helper.download(url, name)
                await bot.send_document(chat_id=m.chat.id, document=ka, caption=cc1)
                if os.path.exists(ka):
                    os.remove(ka)
                count += 1
                await asyncio.sleep(1)

            elif ".pdf" in url:
                tries = [url.replace(" ", "%20")]
                if orig_url != url and ".pdf" in orig_url:
                    tries.append(orig_url.replace(" ", "%20"))
                pst = await m.reply_text(f"📥 Downloading PDF\n📝 {name}")
                t0 = time.time()
                content, reason = None, "unknown"
                for u in tries:
                    content, reason = await asyncio.to_thread(_fetch_pdf_sync, u)
                    if content:
                        break
                if content:
                    took = max(time.time() - t0, 0.001)
                    pdf_path = f"{name}.pdf"
                    with open(pdf_path, "wb") as f:
                        f.write(content)
                    await safe_edit(pst, f"✅ Downloaded PDF\n📝 {name}\n💾 {hrb(len(content))}  •  ⚡ {hrb(len(content) / took)}/s  •  ⏱ {hrt(took, precision=2)}\n⬆️ Uploading...")
                    await bot.send_document(chat_id=m.chat.id, document=pdf_path, caption=cc1,
                                            progress=progress_bar, progress_args=(pst, time.time(), name))
                    if os.path.exists(pdf_path):
                        os.remove(pdf_path)
                    try:
                        await pst.delete()
                    except Exception:
                        pass
                    count += 1
                else:
                    try:
                        await pst.delete()
                    except Exception:
                        pass
                    await m.reply_text(f"PDF failed » {name}\nReason: {reason}\nURL: `{tries[0][:200]}`")
                    count += 1

            elif ".zip" in url:
                await bot.send_photo(chat_id=m.chat.id, photo=appxzip, caption=f"**ZIP:**\n`{url}`")
                count += 1

            elif "youtu" in url:
                await bot.send_photo(chat_id=m.chat.id, photo=photo, caption=f"**YouTube:**\n`{url}`")
                count += 1

            elif "media-cdn.classplusapp.com/drm/" in url:
                await bot.send_photo(chat_id=m.chat.id, photo=cpphoto, caption=f"**Video:**\n`{url}`")
                count += 1

            elif any(ext in url.lower() for ext in [".jpg", ".jpeg", ".png"]):
                ext = url.split(".")[-1].split("?")[0]
                cmd = f'yt-dlp -o "{name1}.{ext}" "{url}"'
                await run_shell(f"{cmd} -R 25 --fragment-retries 25")
                if os.path.exists(f"{name1}.{ext}"):
                    await bot.send_document(chat_id=m.chat.id, document=f"{name1}.{ext}", caption=cc1)
                    os.remove(f"{name1}.{ext}")
                count += 1

            elif any(ext in url.lower() for ext in [".mp3", ".wav", ".m4a"]):
                ext = url.split(".")[-1].split("?")[0]
                cmd = f'yt-dlp -x --audio-format {ext} -o "{name}.{ext}" "{url}"'
                await run_shell(f"{cmd} -R 25 --fragment-retries 25")
                if os.path.exists(f"{name}.{ext}"):
                    await bot.send_document(chat_id=m.chat.id, document=f"{name}.{ext}", caption=cc1)
                    os.remove(f"{name}.{ext}")
                count += 1

            elif ".ws" in url:
                html_file = f"{name}.html"
                result = helper.download_html_file(url, html_file)
                if result:
                    await bot.send_document(chat_id=m.chat.id, document=html_file, caption=cc1)
                    os.remove(html_file)
                count += 1

            else:
                cmd = build_cmd(url, name, quality)
                prog = await m.reply_text(f"📥 Downloading » `{name}`")
                res_file = await helper.download_video(url, cmd, name, prog)
                await helper.send_vid(bot, m, cc, res_file, thumb, name, prog)
                count += 1
                await asyncio.sleep(1)

        except FloodWait as e:
            await m.reply_text(f"FloodWait: {e.value}s")
            await asyncio.sleep(e.value)
            continue
        except Exception as e:
            logging.exception("Download failed for %s", url)
            await m.reply_text(f"⌘ Downloading interrupted\n⌘ Name » {name}\n⌘ Error » `{_short_error(e)}`")
            count += 1
            continue

    await m.reply_text("🔰 Done 🔰")


@bot.on_message(filters.command(["king", "upload"]))
@managed_task
async def upload_handler(bot: Client, m: Message):
    await run_txt_workflow(bot, m, "upload")


@bot.on_message(filters.command("bravo"))
@managed_task
async def bravo_handler(bot: Client, m: Message):
    await run_txt_workflow(bot, m, "bravo")


@bot.on_message(filters.command("spidy"))
@managed_task
async def spidy_handler(bot: Client, m: Message):
    await run_txt_workflow(bot, m, "spidy")


@bot.on_message(filters.command("advance"))
@managed_task
async def advance_handler(bot: Client, m: Message):
    await run_txt_workflow(bot, m, "advance")


@bot.on_message(filters.command("alpha"))
@managed_task
async def alpha_handler(bot: Client, m: Message):
    await run_txt_workflow(bot, m, "alpha")


async def main():
    cleanup_stale_temp_files()

    app_runner = web.AppRunner(await web_server())
    await app_runner.setup()
    site = web.TCPSite(app_runner, "0.0.0.0", PORT)
    await site.start()
    print(f"Web server started on 0.0.0.0:{PORT}", flush=True)

    await bot.start()
    print("Bot started", flush=True)
    await sync_bot_commands()

    try:
        await notify_deployment(bot)
    except Exception:
        logging.exception("Deployment notification failed")

    try:
        while True:
            await asyncio.sleep(3600)
    except (KeyboardInterrupt, SystemExit):
        await stop_bot()
        await app_runner.cleanup()


if __name__ == "__main__":
    loop.run_until_complete(main())
