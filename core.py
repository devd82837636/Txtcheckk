import os
import re
import time
import datetime
import asyncio
import logging
import subprocess
import signal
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
    """Download file via aiohttp. Returns path."""
    return await download(url, name)


async def download(url, name):
    """Download file via aiohttp, returns path."""
    ka = f"{name}.pdf"
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as resp:
            if resp.status == 200:
                async with aiofiles.open(ka, mode="wb") as f:
                    await f.write(await resp.read())
    return ka


def download_html_file(url, filename):
    """Synchronous download for .ws HTML files. Returns path or None."""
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


async def _run_capture(command):
    """Run a shell command WITHOUT blocking the event loop. Returns (returncode, stderr_tail)."""
    process = await asyncio.create_subprocess_shell(
        command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    try:
        stdout, stderr = await process.communicate()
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
    tail = (stderr or b"").decode("utf-8", "replace")[-800:]
    return process.returncode, tail


async def download_video(url, cmd, name):
    """Download via yt-dlp (aria2c first, plain yt-dlp as fallback). Raises with the real error."""
    base_cmd = f'{cmd} -R 25 --fragment-retries 25 --socket-timeout 50'
    attempts = [
        base_cmd + ' --external-downloader aria2c --downloader-args "aria2c: -x 8 -j 8"',
        base_cmd,
    ]
    last_err = ""
    for command in attempts:
        logging.info("Starting media download: %s", command)
        code, tail = await _run_capture(command)
        if code == 0:
            break
        last_err = tail
        logging.error("Downloader exited with code %s: %s", code, tail)
    else:
        raise RuntimeError(last_err.strip().splitlines()[-1] if last_err.strip() else "downloader failed")

    base = name.split(".")[0]
    for candidate in (name, f"{name}.mp4", f"{name}.mkv", f"{name}.webm", f"{name}.mp4.webm",
                      f"{base}.mkv", f"{base}.mp4", f"{base}.webm"):
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
            return candidate
    raise FileNotFoundError(f"Download finished but output file not found for: {name}")


async def send_doc(bot: Client, m: Message, cc, ka, cc1, prog, count, name):
    reply = await m.reply_text(f"Uploading » `{name}`")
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
    """Generate thumbnail, upload video, cleanup."""
    thumb_path = f"{filename}.jpg"
    await _run_capture(f'ffmpeg -y -i "{filename}" -ss 00:00:12 -vframes 1 "{thumb_path}"')
    try:
        await prog.delete(True)
    except Exception:
        pass

    reply = await m.reply_text(f"Uploading » `{name}`")

    if thumb and thumb != "no" and os.path.exists(thumb):
        thumbnail = thumb
    elif os.path.exists(thumb_path):
        thumbnail = thumb_path
    else:
        thumbnail = None

    dur = int(duration(filename))
    start_time = time.time()

    try:
        await m.reply_video(
            filename,
            caption=cc,
            supports_streaming=True,
            height=720,
            width=1280,
            thumb=thumbnail,
            duration=dur,
            progress=progress_bar,
            progress_args=(reply, start_time),
        )
    except Exception:
        logging.exception("Video upload failed, trying as document")
        try:
            await m.reply_document(
                filename,
                caption=cc,
                progress=progress_bar,
                progress_args=(reply, start_time),
            )
        except Exception:
            logging.exception("Document fallback also failed")

    if os.path.exists(filename):
        try:
            os.remove(filename)
        except OSError:
            pass
    if os.path.exists(thumb_path):
        try:
            os.remove(thumb_path)
        except OSError:
            pass
    try:
        await reply.delete(True)
    except Exception:
        pass


async def download_and_send_video(url, name, chat_id, bot, log_channel_id, accept_logs, caption, m):
    """Legacy helper — downloads via aiohttp and sends to chat. Kept for compatibility."""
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
