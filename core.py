import os
import glob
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
from utils import progress_bar, hrb, hrt, make_bar, safe_edit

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


_UNITS = {"B": 1, "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3, "TIB": 1024**4,
          "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4,
          "K": 1024, "M": 1024**2, "G": 1024**3}
_RE_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)%")
_RE_TOTAL = re.compile(r"of\s+~?\s*([\d.]+\s*[KMGT]?i?B)", re.I)
_RE_SPEED = re.compile(r"at\s+([\d.]+\s*[KMGT]?i?B)/s", re.I)
_RE_ETA = re.compile(r"ETA[:\s]+(\d[\d:hms]*)", re.I)
_RE_ARIA = re.compile(r"([\d.]+[KMGT]?i?B)/([\d.]+[KMGT]?i?B)\((\d+)%\)")
_RE_ARIA_DL = re.compile(r"DL:([\d.]+[KMGT]?i?B)")


def _to_bytes(txt):
    m = re.match(r"\s*~?\s*([\d.]+)\s*([A-Za-z]*)", txt or "")
    if not m:
        return None
    try:
        return float(m.group(1)) * _UNITS.get(m.group(2).upper(), 1)
    except ValueError:
        return None


def _parse_progress(line, state):
    """Pick percent/size/speed/ETA out of yt-dlp ('[download] ...') or aria2c ('[#id 1MiB/9MiB(11%) ...]') lines."""
    m = _RE_ARIA.search(line)
    if m:
        state["done"] = _to_bytes(m.group(1))
        state["total"] = _to_bytes(m.group(2))
        state["pct"] = float(m.group(3))
        d = _RE_ARIA_DL.search(line)
        if d:
            state["speed"] = _to_bytes(d.group(1))
        e = _RE_ETA.search(line)
        if e:
            state["eta"] = e.group(1)
        return
    if "[download]" in line:
        p = _RE_PCT.search(line)
        if p:
            state["pct"] = min(float(p.group(1)), 100.0)
        t = _RE_TOTAL.search(line)
        if t:
            state["total"] = _to_bytes(t.group(1))
        sp = _RE_SPEED.search(line)
        if sp:
            state["speed"] = _to_bytes(sp.group(1))
        e = _RE_ETA.search(line)
        if e:
            state["eta"] = e.group(1)


def _disk_bytes(name):
    total = 0
    for path in glob.glob(glob.escape(name) + "*"):
        if path.endswith(".jpg") or not os.path.isfile(path):
            continue
        try:
            total += os.path.getsize(path)
        except OSError:
            pass
    return total


async def _run_capture(command, state=None):
    """Run a shell command WITHOUT blocking the event loop.
    Streams output (stderr merged), feeds progress into `state`, returns (returncode, output_tail)."""
    process = await asyncio.create_subprocess_shell(
        command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    tail = ""

    async def reader():
        nonlocal tail
        buf = ""
        while True:
            chunk = await process.stdout.read(2048)
            if not chunk:
                break
            text = chunk.decode("utf-8", "replace")
            tail = (tail + text)[-1500:]
            buf += text
            parts = re.split(r"[\r\n]", buf)
            buf = parts.pop()
            if state is not None:
                for ln in parts:
                    _parse_progress(ln, state)

    try:
        await asyncio.gather(reader(), process.wait())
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
    return process.returncode, tail[-800:]


def _error_line(tail):
    lines = [l.strip() for l in re.split(r"[\r\n]", tail or "") if l.strip()]
    for l in reversed(lines):
        if "ERROR" in l:
            return l[:300]
    return lines[-1][:300] if lines else "downloader failed"


async def download_video(url, cmd, name, prog=None):
    """Download via yt-dlp (aria2c first, plain yt-dlp fallback) with a live status message."""
    base_cmd = f'{cmd} -R 25 --fragment-retries 25 --socket-timeout 50 --newline'
    attempts = [
        base_cmd + ' --external-downloader aria2c --downloader-args "aria2c: -x 8 -j 8 --file-allocation=none --summary-interval=2 --console-log-level=notice"',
        base_cmd,
    ]
    state = {"pct": None, "total": None, "done": None, "speed": None, "eta": None}
    started = time.time()

    async def monitor():
        last_bytes, last_t = 0, started
        first = True
        while True:
            await asyncio.sleep(1.5 if first else 3)
            first = False
            now = time.time()
            size = _disk_bytes(name)
            disk_speed = (size - last_bytes) / (now - last_t) if now > last_t else 0
            last_bytes, last_t = size, now
            total, pct = state["total"], state["pct"]
            if state["done"] is not None:
                done = state["done"]
            elif total and pct is not None:
                done = total * pct / 100
            else:
                done = size
            speed = state["speed"] or disk_speed
            if pct is None and total:
                pct = min(done * 100 / total, 100.0)
            if state["eta"]:
                eta = state["eta"]
            elif total and speed and total > done:
                eta = hrt((total - done) / speed, precision=2)
            else:
                eta = "-"
            if done <= 0 and not speed and pct is None:
                await safe_edit(prog, f"📥 Downloading\n📝 {name}\n⏳ Link check ho raha hai / download shuru ho raha hai...\n⏱ Elapsed {hrt(now - started, precision=2)}")
                continue
            lines = ["📥 Downloading", f"📝 {name}"]
            if pct is not None:
                lines.append(f"{make_bar(pct)}  {pct:.1f}%")
            lines.append(f"💾 {hrb(done)}" + (f" / {hrb(total)}" if total else ""))
            lines.append(f"⚡ {hrb(speed)}/s")
            lines.append(f"⏱ ETA {eta}  •  Elapsed {hrt(now - started, precision=2)}")
            await safe_edit(prog, "\n".join(lines))

    mon = asyncio.create_task(monitor()) if prog is not None else None
    last_tail = ""
    try:
        for command in attempts:
            for k in state:
                state[k] = None
            logging.info("Starting media download: %s", command)
            code, tail = await _run_capture(command, state)
            if code == 0:
                break
            last_tail = tail
            logging.error("Downloader exited with code %s: %s", code, tail)
        else:
            raise RuntimeError(_error_line(last_tail))
    finally:
        if mon:
            mon.cancel()

    base = name.split(".")[0]
    for candidate in (name, f"{name}.mp4", f"{name}.mkv", f"{name}.webm", f"{name}.mp4.webm",
                      f"{base}.mkv", f"{base}.mp4", f"{base}.webm"):
        if os.path.isfile(candidate) and os.path.getsize(candidate) > 0:
            if prog is not None:
                size = os.path.getsize(candidate)
                took = max(time.time() - started, 0.001)
                await safe_edit(prog, f"✅ Downloaded\n📝 {name}\n💾 {hrb(size)}  •  ⚡ avg {hrb(size / took)}/s  •  ⏱ {hrt(took, precision=2)}\n⬆️ Uploading shuru ho raha hai...")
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
            progress_args=(reply, start_time, name),
        )
    except Exception:
        logging.exception("Video upload failed, trying as document")
        try:
            await m.reply_document(
                filename,
                caption=cc,
                progress=progress_bar,
                progress_args=(reply, start_time, name),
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
