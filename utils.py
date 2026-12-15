import asyncio
import time
from pyrogram.errors import FloodWait


def hrb(size, precision=2):
    """Human readable bytes."""
    if size <= 0:
        return "0 B"
    for unit in ["B", "KiB", "MiB", "GiB", "TiB"]:
        if size < 1024:
            return f"{size:.{precision}f} {unit}"
        size /= 1024
    return f"{size:.{precision}f} PiB"


def hrt(seconds, precision=1):
    """Human readable time."""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {seconds}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes}m"


async def progress_bar(current, total, reply, start_time):
    now = time.time()
    diff = now - start_time
    if diff < 1:
        return
    try:
        perc = f"{current * 100 / total:.1f}%"
        elapsed = round(diff) or 1
        speed = current / elapsed
        remaining = total - current
        eta = hrt(remaining / speed, precision=1) if speed > 0 else "-"
        sp = f"{hrb(speed)}/s"
        tot = hrb(total)
        cur = hrb(current)
        bar_len = 11
        done = int(current * bar_len / total)
        bar = "▰" * done + "▱" * (bar_len - done)
        text = (
            "📤 Uploading...\n"
            f"{bar} {perc}\n"
            f"⚡ Speed » {sp}\n"
            f"📦 Processed » {cur}\n"
            f"💾 Total » {tot} | ETA » {eta}"
        )
        await reply.edit_text(text)
    except FloodWait as e:
        await asyncio.sleep(e.x)
    except Exception:
        pass
