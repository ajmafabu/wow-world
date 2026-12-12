"""
voice_maker.py - makes the voice-over with edge-tts (free Microsoft voices).

One MP3 per script line, plus the timing of every word,
so the video can show word-by-word captions.

The free voice service can refuse when it gets many requests quickly,
so we pause between lines and retry patiently (5 tries, waiting longer each time).
"""

import asyncio
import re
import time

import edge_tts

from common import VOICE, VOICE_RATE

PAUSE_BETWEEN_LINES = 1.5          # seconds
RETRY_WAITS = [5, 15, 30, 60]      # seconds to wait before try 2, 3, 4, 5


def _clean_for_speech(text):
    text = re.sub(r"[^\w\s.,!?'\"$%&:;()\-–—€£₹/]", "", text)  # drop emojis etc.
    return re.sub(r"\s+", " ", text).strip()


async def _speak(text, mp3_path):
    communicate = edge_tts.Communicate(text, VOICE, rate=VOICE_RATE, boundary="WordBoundary")
    words = []
    with open(mp3_path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 10_000_000
                words.append({
                    "text": chunk["text"],
                    "start": start,
                    "end": start + chunk["duration"] / 10_000_000,
                })
    return words


def make_line_voice(text, mp3_path):
    """Returns the list of word timings (seconds from the start of this line)."""
    text = _clean_for_speech(text)
    last_error = None
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            words = asyncio.run(_speak(text, str(mp3_path)))
            if words:
                return words
            last_error = "no word timings returned"
        except Exception as e:  # noqa: BLE001
            last_error = e
        if attempt < len(RETRY_WAITS):
            wait = RETRY_WAITS[attempt]
            print(f"  voice: try {attempt + 1} failed, waiting {wait} s ({str(last_error)[:80]})")
            time.sleep(wait)
    raise RuntimeError(f"Voice failed for line: {text[:50]}... ({last_error})")


def make_voices(script, folder):
    """Adds 'audio' and 'words' to every line of the script."""
    for i, line in enumerate(script["lines"]):
        if i > 0:
            time.sleep(PAUSE_BETWEEN_LINES)
        mp3 = folder / f"voice_{i:02d}.mp3"
        line["audio"] = str(mp3)
        line["words"] = make_line_voice(line["text"], mp3)
        print(f"  voice: line {i + 1}/{len(script['lines'])} OK")
    return script
