# Don't Remove Credit Telegram - @spidy_universe
import time
import math
import os
import asyncio
from pyrogram.errors import FloodWait
from pyrogram.enums import ParseMode

class Timer:
    def __init__(self, time_between=5):
        self.start_time = time.time()
        self.time_between = time_between

    def can_send(self):
        if time.time() > (self.start_time + self.time_between):
            self.start_time = time.time()
            return True
        return False


from datetime import datetime,timedelta

def hrb(value, digits= 2, delim= "", postfix=""):
    """Return a human-readable file size.
    """
    if value is None:
        return None
    chosen_unit = "B"
    for unit in ("KiB", "MiB", "GiB", "TiB"):
        if value > 1000:
            value /= 1024
            chosen_unit = unit
        else:
            break
    return f"{value:.{digits}f}" + delim + chosen_unit + postfix

def hrt(seconds, precision = 0):
    """Return a human-readable time delta as a string.
    """
    pieces = []
    value = timedelta(seconds=seconds)
    

    if value.days:
        pieces.append(f"{value.days}d")

    seconds = value.seconds

    if seconds >= 3600:
        hours = int(seconds / 3600)
        pieces.append(f"{hours}h")
        seconds -= hours * 3600

    if seconds >= 60:
        minutes = int(seconds / 60)
        pieces.append(f"{minutes}m")
        seconds -= minutes * 60

    if seconds > 0 or not pieces:
        pieces.append(f"{seconds}s")

    if not precision:
        return "".join(pieces)

    return "".join(pieces[:precision])



timer = Timer()


def make_bar(pct, length=12):
    pct = max(0.0, min(100.0, pct or 0.0))
    done = int(length * pct / 100)
    return "▰" * done + "▱" * (length - done)


async def safe_edit(msg, text):
    """Edit a status message; never raise (FloodWait / not-modified / deleted message)."""
    try:
        await msg.edit_text(text, parse_mode=ParseMode.DISABLED)
    except FloodWait as e:
        await asyncio.sleep(getattr(e, "value", None) or getattr(e, "x", 3))
    except Exception:
        pass


_last_edit = {}


async def progress_bar(current, total, reply, start, name=""):
    """Pyrogram upload progress callback: bar, size, speed, ETA (edits at most every 3s)."""
    try:
        if not total:
            return
        key = (getattr(getattr(reply, "chat", None), "id", 0), getattr(reply, "id", 0))
        now = time.time()
        if current < total and now - _last_edit.get(key, 0) < 3:
            return
        _last_edit[key] = now
        if current >= total:
            _last_edit.pop(key, None)
        elapsed = max(now - start, 0.001)
        speed = current / elapsed
        eta = hrt((total - current) / speed, precision=2) if speed > 0 else "-"
        pct = current * 100 / total
        text = (
            "⬆️ Uploading\n"
            + (f"📝 {name}\n" if name else "")
            + f"{make_bar(pct)}  {pct:.1f}%\n"
            + f"💾 {hrb(current)} / {hrb(total)}\n"
            + f"⚡ {hrb(speed)}/s\n"
            + f"⏱ ETA {eta}  •  Elapsed {hrt(elapsed, precision=2)}"
        )
        await safe_edit(reply, text)
    except Exception:
        return
