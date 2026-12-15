import os
import re
import time
import datetime
import asyncio
import logging
import subprocess
import requests
import aiohttp
import aiofiles
import concurrent.futures
from pyrogram import Client
from pyrogram.types import Message
from yt_dlp import YoutubeDL
from pytube import Playlist
from utils import progress_bar

failed_counter = 0
MAX_RETRIES = 10


def duration(filename):
    """Return video duration in seconds as float. 0.0 on failure."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries",
             "format=duration", "-of",
             "default=noprint_wrappers=1:nokey=1", filename],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        return float(result.stdout.strip())
    except (ValueError, TypeError, subprocess.SubprocessError):
        return 0.0


def exec_cmd(cmd):
    process = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    output = process.stdout.decode(errors="ignore")
    print(output)
    return output


def pull_run(work, cmds):
    with concurrent.futures.ThreadPoolExecutor(max_workers=work) as executor:
        print("Waiting for tasks to complete")
        return list(executor.map(exec_cmd, cmds))


async def aio(url, name):
    return await download(url, name)


async def download(url, name):
    ka = f"{name}.pdf"
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status == 200:
                async with aiofiles.open(ka, mode="wb") as f:
                    await f.write(await resp.read())
    return ka


def download_html_file(url, filename):
    try:
        r = requests.get(url, allow_redirects=True, timeout=60)
        if r.status_code == 200:
            with open(filename, "wb") as f:
                f.write(r.content)
            return filename
    except Exception:
        logging.exception("HTML download failed")
    return None


def parse_vid_info(info):
    info = info.strip().split("\n")
    new_info, temp = [], []
    for i in info:
        i = str(i)
        if "[" not in i and "---" not in i:
            while "  " in i:
                i = i.replace("  ", " ")
            i = i.strip().split("|")[0].split(" ", 2)
            try:
                if "RESOLUTION" not in i[2] and i[2] not in temp and "audio" not in i[2]:
                    temp.append(i[2])
                    new_info.append((i[0], i[2]))
            except IndexError:
                pass
    return new_info


def vid_info(info):
    info = info.strip().split("\n")
    new_info, temp = {}, []
    for i in info:
        i = str(i)
        if "[" not in i and "---" not in i:
            while "  " in i:
                i = i.replace("  ", " ")
            i = i.strip().split("|")[0].split(" ", 3)
            try:
                if "RESOLUTION" not in i[2] and i[2] not in temp and "audio" not in i[2]:
                    temp.append(i[2])
                    new_info[i[2]] = i[0]
            except IndexError:
                pass
    return new_info


async def run(cmd):
    proc = await asyncio.create_subprocess_shell(
        cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    print(f"[{cmd!r} exited with {proc.returncode}]")
    if proc.returncode == 1:
        return False
    if stdout:
        return f"[stdout]\n{stdout.decode()}"
    if stderr:
        return f"[stderr]\n{stderr.decode()}"


def old_download(url, file_name, chunk_size=1024 * 10):
    if os.path.exists(file_name):
        os.remove(file_name)
    r = requests.get(url, allow_redirects=True, stream=True)
    with open(file_name, "wb") as fd:
        for chunk in r.iter_content(chunk_size=chunk_size):
            if chunk:
                fd.write(chunk)
    return file_name


def human_readable_size(size, decimal_places=2):
    for unit in ["B", "KB", "MB", "GB", "TB", "PB"]:
        if size < 1024.0 or unit == "PB":
            break
        size /= 1024.0
    return f"{size:.{decimal_places}f} {unit}"


def time_name():
    date = datetime.date.today()
    now = datetime.datetime.now()
    current_time = now.strftime("%H%M%S")
    return f"{date} {current_time}.mp4"


def get_playlist_videos(playlist_url):
    try:
        playlist = Playlist(playlist_url)
        playlist_title = playlist.title
        videos = {}
        for video in playlist.videos:
            try:
                videos[video.title] = video.watch_url
            except Exception as e:
                logging.error(f"Could not retrieve video details: {e}")
        return playlist_title, videos
    except Exception as e:
        logging.error(f"An error occurred: {e}")
        return None, None


def get_all_videos(channel_url):
    ydl_opts = {
        "quiet": True,
        "extract_flat": True,
        "skip_download": True,
    }
    all_videos = []
    with YoutubeDL(ydl_opts) as ydl:
        result = ydl.extract_info(channel_url, download=False)
        if "entries" in result:
            channel_name = result["title"]
            all_videos.extend(result["entries"])
            while "entries" in result and "_next" in result:
                result = ydl.extract_info(result["_next"], download=False)
                all_videos.extend(result["entries"])
            video_links = {
                index + 1: (video["title"], video["url"])
                for index, video in enumerate(all_videos)
            }
            return video_links, channel_name
        return None, None


def save_to_file(video_links, channel_name):
    sanitized = re.sub(r"[^\w\s-]", "", channel_name).strip().replace(" ", "_")
    filename = f"{sanitized}.txt"
    with open(filename, "w", encoding="utf-8") as file:
        for number, (title, url) in video_links.items():
            if url.startswith("https://"):
                formatted_url = url
            elif "shorts" in url:
                formatted_url = f"https://www.youtube.com{url}"
            else:
                formatted_url = f"https://www.youtube.com/watch?v={url}"
            file.write(f"{number}. {title}: {formatted_url}\n")
    return filename


async def download_video(url, cmd, name):
    """Download via yt-dlp + aria2c. Retries on failure. Returns path or None."""
    global failed_counter
    download_cmd = (
        f'{cmd} -R 25 --fragment-retries 25 '
        f'--external-downloader aria2c '
        f'--downloader-args "aria2c: -x 16 -j 32" '
        f'--socket-timeout 50'
    )
    logging.info(f"download_video cmd: {download_cmd}")
    result = subprocess.run(download_cmd, shell=True)
    logging.info(f"download_video returncode: {result.returncode}")

    if result.returncode != 0 and failed_counter < MAX_RETRIES:
        failed_counter += 1
        await asyncio.sleep(5)
        return await download_video(url, cmd, name)

    failed_counter = 0

    candidates = [name, f"{name}.webm", f"{name}.mkv", f"{name}.mp4", f"{name}.mp4.webm"]
    base = name.split(".")[0]
    candidates += [f"{base}.mkv", f"{base}.mp4", f"{base}.webm"]

    for candidate in candidates:
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
            logging.info(f"download_video: found {candidate}")
            return candidate

    logging.error(f"download_video: no file found for name={name}")
    return None


async def send_doc(bot: Client, m: Message, cc, ka, cc1, prog, count, name):
    reply = await m.reply_text(f"📤 Uploading » {name}")
    await asyncio.sleep(1)
    try:
        await m.reply_document(ka, caption=cc1)
        count += 1
    except Exception:
        logging.exception("Document upload failed")
    try:
        await reply.delete(True)
    except Exception:
        pass
    await asyncio.sleep(1)
    if os.path.exists(ka):
        os.remove(ka)
    await asyncio.sleep(3)


async def send_vid(bot: Client, m: Message, cc, filename, thumb, name, prog):
    """Generate thumbnail, upload video, cleanup. Reuses prog message for status."""
    if not filename or not os.path.exists(filename):
        logging.error(f"send_vid: file not found: {filename!r}")
        try:
            await prog.edit_text(f"⚠️ Download complete nahi hua, file nahi mili: {name}")
        except Exception:
            pass
        return

    file_size = os.path.getsize(filename)
    logging.info(f"send_vid: uploading {filename} ({file_size / 1048576:.2f} MB)")
    if file_size == 0:
        logging.error("send_vid: zero-byte file, aborting upload")
        os.remove(filename)
        try:
            await prog.edit_text(f"⚠️ File empty hai: {name}")
        except Exception:
            pass
        return

    thumb_path = f"{filename}.jpg"
    try:
        subprocess.run(
            f'ffmpeg -i "{filename}" -ss 00:00:12 -vframes 1 "{thumb_path}"',
            shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except Exception:
        logging.exception("ffmpeg thumbnail failed")

    reply = prog
    try:
        await reply.edit_text(
            f"📤 Uploading » {name}\n"
            f"📦 Size: {file_size / 1048576:.2f} MB"
        )
    except Exception:
        reply = await m.reply_text(f"📤 Uploading » {name}")

    if thumb and thumb != "no" and os.path.exists(thumb):
        thumbnail = thumb
    elif os.path.exists(thumb_path):
        thumbnail = thumb_path
    else:
        thumbnail = None

    try:
        dur = int(duration(filename))
    except Exception:
        dur = 0

    start_time = time.time()

    try:
        await m.reply_video(
            filename, caption=cc, supports_streaming=True,
            height=720, width=1280,
            thumb=thumbnail, duration=dur,
            progress=progress_bar, progress_args=(reply, start_time),
        )
        logging.info(f"send_vid: video upload success: {filename}")
    except Exception as e:
        logging.exception(f"send_vid: reply_video failed: {e}")
        try:
            await m.reply_document(
                filename, caption=cc,
                progress=progress_bar, progress_args=(reply, start_time),
            )
            logging.info(f"send_vid: document fallback success: {filename}")
        except Exception as e2:
            logging.exception(f"send_vid: document fallback also failed: {e2}")
            try:
                await reply.edit_text(f"⚠️ Upload fail ho gaya: {name}\nError: {type(e2).__name__}")
            except Exception:
                pass

    for path in (filename, thumb_path):
        try:
            if os.path.exists(path):
                os.remove(path)
        except OSError:
            logging.exception(f"send_vid: cleanup failed: {path}")
    try:
        await reply.delete(True)
    except Exception:
        pass


async def download_and_send_video(url, name, chat_id, bot, log_channel_id, accept_logs, caption, m):
    """Legacy helper — kept for compatibility."""
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url) as response:
                if response.status == 200:
                    video_data = await response.read()
                    video_path = f"{name}.mp4"
                    with open(video_path, "wb") as f:
                        f.write(video_data)
                    message = await bot.send_video(chat_id=chat_id, video=video_path, caption=caption)
                    if accept_logs == 1:
                        file_id = message.video.file_id
                        await bot.send_video(chat_id=log_channel_id, video=file_id, caption=caption)
                    os.remove(video_path)
                else:
                    await m.reply_text(f"Failed to download video. Status code: {response.status}")
    except Exception as e:
        await m.reply_text(f"An error occurred: {str(e)}")
