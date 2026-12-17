"""
voice_maker.py - makes the voice-over with edge-tts (free Microsoft voices).

One MP3 per script line, plus the timing of every word,
so the video can show word-by-word captions.

The free voice service can refuse when it gets many requests quickly,
so we pause between lines and retry patiently (5 tries, waiting longer each time).
"""

import asyncio
import base64
import os
import re
import subprocess
import time

import edge_tts
import requests

from common import VOICE, VOICE_RATE, env, gemini_models_by_word

PAUSE_BETWEEN_LINES = 1.5          # seconds
RETRY_WAITS = [5, 15, 30, 60]      # seconds to wait before try 2, 3, 4, 5


def _clean_for_speech(text):
    text = re.sub(r"[^\w\s\u0B80-\u0BFF.,!?'\"$%&:;()\-–—€£₹/]", "", text)  # drop emojis etc. (keep Tamil letters + signs)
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


def _guess_words(text, mp3_path):
    """If the voice service sends no word timings, spread the words evenly over the audio."""
    import subprocess
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(mp3_path)],
        capture_output=True, text=True, check=True).stdout.strip()
    total = float(out)
    tokens = text.split()
    weights = [max(len(t), 2) for t in tokens]
    scale = total / sum(weights)
    words, t = [], 0.0
    for tok, w in zip(tokens, weights):
        words.append({"text": tok, "start": t, "end": t + w * scale})
        t += w * scale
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
            if os.path.exists(mp3_path) and os.path.getsize(mp3_path) > 1000:
                print("  voice: no word timings from the service - using evenly spread timings")
                return _guess_words(text, mp3_path)
            last_error = "no audio returned"
        except Exception as e:  # noqa: BLE001
            last_error = e
        if attempt < len(RETRY_WAITS):
            wait = RETRY_WAITS[attempt]
            print(f"  voice: try {attempt + 1} failed, waiting {wait} s ({str(last_error)[:80]})")
            time.sleep(wait)
    raise RuntimeError(f"Voice failed for line: {text[:50]}... ({last_error})")


# ---------------------------------------------------------------------------
# Gemini voice (much more human than edge-tts for Tamil)
# One request for the WHOLE script, then we cut it into lines at the pauses.
# If anything goes wrong (free limit reached, error...) we use the edge-tts voice instead.
# ---------------------------------------------------------------------------
GEMINI_VOICE = env("GEMINI_VOICE", "Kore")
GEMINI_VOICE_STYLE = ("a warm, friendly, energetic Tamil storyteller speaking naturally "
                      "like a real person, clear and not too fast")
TTS_FIRST_MODELS = ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts", "gemini-3.1-flash-tts-preview"]


def _find_audio(obj):
    """Finds the first base64 audio string inside the answer (works for both API styles)."""
    if isinstance(obj, dict):
        data = obj.get("data") or obj.get("inlineData", {}).get("data") if (
            obj.get("type") == "audio" or "inlineData" in obj) else None
        if isinstance(data, str) and len(data) > 1000:
            return data
        for v in obj.values():
            found = _find_audio(v)
            if found:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_audio(v)
            if found:
                return found
    return None


def _gemini_tts_bytes(text):
    key = env("GEMINI_API_KEY", required=True)
    models = list(TTS_FIRST_MODELS)
    try:
        for m in gemini_models_by_word("tts"):
            if m not in models:
                models.append(m)
    except Exception:  # noqa: BLE001
        pass
    last = None
    for model in models[:5]:
        attempts = [
            ("https://generativelanguage.googleapis.com/v1beta/interactions", {
                "model": model,
                "input": [{"type": "user_input", "content": [{
                    "type": "text", "text": text,
                    "annotations": [{"type": "speech_metadata", "style": GEMINI_VOICE_STYLE}]}]}],
                "response_format": {"type": "audio"},
                "generation_config": {"speech_config": [{"voice": GEMINI_VOICE}]},
            }),
            (f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent", {
                "contents": [{"parts": [{"text": f"Say this in {GEMINI_VOICE_STYLE}:\n\n{text}"}]}],
                "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_VOICE}}}},
            }),
        ]
        for url, body in attempts:
            try:
                r = requests.post(url, headers={"x-goog-api-key": key}, json=body, timeout=180)
            except requests.RequestException as e:
                last = f"{model}: {type(e).__name__}"
                continue
            if r.status_code != 200:
                last = f"{model}: HTTP {r.status_code} {r.text[:120]}"
                if r.status_code == 429:
                    raise RuntimeError(f"Gemini voice limit reached ({last})")
                continue
            try:
                b64 = _find_audio(r.json())
                if b64:
                    return base64.b64decode(b64)
            except ValueError:
                pass
            last = f"{model}: no audio in the answer"
    raise RuntimeError(f"Gemini voice failed: {last}")


def _ffmpeg(*args):
    return subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *args],
                          capture_output=True, text=True, check=True)


def _duration(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                          "-of", "default=nw=1:nk=1", str(path)],
                         capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def _speech_parts(wav):
    """Returns (list of (start, end) where someone is speaking, total length)."""
    total = _duration(wav)
    r = subprocess.run(["ffmpeg", "-i", str(wav), "-af", "silencedetect=noise=-35dB:d=0.12",
                        "-f", "null", "-"], capture_output=True, text=True)
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", r.stderr)]
    sil = []
    for i, s0 in enumerate(starts):
        e0 = ends[i] if i < len(ends) else total
        sil.append((max(s0, 0.0), min(e0, total)))
    parts, pos = [], 0.0
    for s0, e0 in sil:
        if s0 - pos > 0.05:
            parts.append((pos, s0))
        pos = max(pos, e0)
    if total - pos > 0.05:
        parts.append((pos, total))
    if not parts:
        parts = [(0.0, total)]
    return parts, sil, total


def _clip(parts, a, b):
    return [(max(s, a), min(e, b)) for s, e in parts if min(e, b) - max(s, a) > 0.02]


def _speech_to_real(parts, x):
    """x = seconds of speech (pauses removed) -> real time in the audio."""
    acc = 0.0
    for s, e in parts:
        if x <= acc + (e - s):
            return s + (x - acc)
        acc += e - s
    return parts[-1][1]


def _weight(tok):
    return max(len(tok), 2)


def gemini_voices(script, folder):
    lines = script["lines"]
    texts = [_clean_for_speech(l["text"]) for l in lines]
    data = _gemini_tts_bytes("\n\n".join(texts))
    raw = folder / "gemini_voice.raw"
    raw.write_bytes(data)
    full = folder / "gemini_voice.wav"
    if data[:4] == b"RIFF":
        full.write_bytes(data)
    else:
        _ffmpeg("-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(raw), str(full))
    parts, sil, total = _speech_parts(full)
    speech_total = sum(e - s for s, e in parts)
    toks = [t.split() for t in texts]
    wts = [sum(_weight(t) for t in tk) for tk in toks]
    allw = sum(wts) or 1
    # 1) guess where each line ends (by how many letters came so far), 2) snap to the nearest real pause
    big = [(s + e) / 2 for s, e in sil if e - s >= 0.25 and s > 0.3 and e < total - 0.3]
    cuts, cum, last = [], 0, 0.0
    for i in range(len(lines) - 1):
        cum += wts[i]
        guess = _speech_to_real(parts, speech_total * cum / allw)
        near = [c for c in big if abs(c - guess) <= 1.0 and c > last + 0.4]
        cut = min(near, key=lambda c: abs(c - guess)) if near else max(guess, last + 0.4)
        cuts.append(cut)
        last = cut
    begins = [0.0] + cuts
    ends = cuts + [total]
    for i, line in enumerate(lines):
        mp3 = folder / f"voice_{i:02d}.mp3"
        a, b = begins[i], ends[i]
        _ffmpeg("-i", str(full), "-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-ar", "44100", str(mp3))
        line["audio"] = str(mp3)
        # spread the words over the speaking time of THIS line only (pauses are skipped)
        lp = _clip(parts, a, b) or [(a, b)]
        ls = sum(e - s for s, e in lp)
        tw = sum(_weight(t) for t in toks[i]) or 1
        words, x = [], 0.0
        for tok in toks[i]:
            d = ls * _weight(tok) / tw
            st = _speech_to_real(lp, x) - a
            en = _speech_to_real(lp, x + d) - a
            words.append({"text": tok, "start": max(st, 0.0), "end": max(en, st + 0.05)})
            x += d
        line["words"] = words
        print(f"  voice: line {i + 1}/{len(lines)} OK (Gemini voice)")
    return script


def make_voices(script, folder):
    """Adds 'audio' and 'words' to every line of the script."""
    if env("USE_GEMINI_VOICE", "1") == "1":
        try:
            return gemini_voices(script, folder)
        except Exception as e:  # noqa: BLE001
            print(f"  voice: Gemini voice not used ({str(e)[:150]}) - using the Microsoft voice instead")
    for i, line in enumerate(script["lines"]):
        if i > 0:
            time.sleep(PAUSE_BETWEEN_LINES)
        mp3 = folder / f"voice_{i:02d}.mp3"
        line["audio"] = str(mp3)
        line["words"] = make_line_voice(line["text"], mp3)
        print(f"  voice: line {i + 1}/{len(script['lines'])} OK")
    return script
