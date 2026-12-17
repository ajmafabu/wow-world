"""
video_maker.py - builds the vertical Short (1080x1920) with FFmpeg.

For every script line:
  - makes an AI picture with Cloudflare Workers AI (FLUX, free daily allowance),
  - shows it as a big square card with a slow zoom/pan, over a blurred copy
    of the same picture filling the screen.
  - If the AI picture fails, it tries a Pixabay stock clip, then a plain colour.
Then joins everything and adds:
  - word-by-word captions (current word in yellow),
  - the hook text at the top for the first line,
  - the Wow World logo in the top-left corner,
  - optional background music (from brand/music, if the folder exists).
"""

import base64
import json
import random
import re
import subprocess
import textwrap
import time
from pathlib import Path

import requests

from common import CAPTION_FONT, MUSIC, ROOT, env

LOGO = ROOT / "logo.png"  # the logo sits next to run.py
LOGO_SIZE = 150

W, H, FPS = 1080, 1920, 30
CARD = 1080            # the square picture is 1080x1080
CARD_Y = 300           # top of the picture card
CAPTION_Y = 1500       # centre of the captions
LINE_GAP = 0.15        # small pause after each line (seconds)

FLUX_MODEL = "@cf/black-forest-labs/flux-1-schnell"
IMAGE_STYLE = (", vivid cinematic lighting, rich colours, ultra detailed, sharp focus, "
               "professional photo, no text, no watermark, no logo")

FALLBACK_COLOUR = {
    "cost": "0x1c1408", "richnormal": "0x142218", "dollar": "0x0b2a3a",
    "strange": "0x2a1150", "whatif": "0x0a1030", "viral": "0x3a0b20",
}


# ---------------------------------------------------------------------------
# FFmpeg helpers
# ---------------------------------------------------------------------------
def run(cmd, cwd=None):
    result = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"FFmpeg failed: {' '.join(cmd[:6])}...\n{result.stderr[-1500:]}")
    return result


def duration_of(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
               "-of", "default=nw=1:nk=1", str(path)]).stdout.strip()
    return float(out)


# ---------------------------------------------------------------------------
# AI pictures - a chain of free picture makers. If one fails or its free limit
# is used up, the next one is tried:  1) Cloudflare FLUX  2) Gemini  3) Pollinations
# If all fail, a stock clip is used (see make_segment).
# ---------------------------------------------------------------------------
AI_STATE = {"stop": False, "error": "", "dead": set(), "used": {}, "errors": {}}
STOP_CODES = (400, 401, 402, 403, 404, 429)  # bad key/ID or daily limit used up -> skip this maker for the video


def _full_prompt(prompt):
    return (prompt.strip().rstrip(".") + IMAGE_STYLE)[:1500]


def _fail(name, reason, permanent):
    AI_STATE["error"] = f"{name}: {reason}"
    AI_STATE["errors"][name] = reason
    print(f"  image: {name} failed ({reason})")
    if permanent:
        AI_STATE["dead"].add(name)


def _cloudflare_image(prompt, out_path):
    account, token = env("CF_ACCOUNT_ID"), env("CF_AI_TOKEN")
    if not account or not token:
        _fail("cloudflare", "secret missing", True)
        return None
    url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/run/{FLUX_MODEL}"
    r = requests.post(url, headers={"Authorization": f"Bearer {token}"},
                      json={"prompt": _full_prompt(prompt), "steps": 4}, timeout=90)
    data = r.json()
    if r.status_code == 200 and data.get("success") and data["result"].get("image"):
        Path(out_path).write_bytes(base64.b64decode(data["result"]["image"]))
        return out_path
    errors = data.get("errors") or [{"message": ""}]
    _fail("cloudflare", f"HTTP {r.status_code}: {str(errors[0].get('message', ''))[:120]}",
          r.status_code in STOP_CODES)
    return None


_GEMINI_IMAGE_MODELS = []


def _gemini_image(prompt, out_path):
    key = env("GEMINI_API_KEY")
    if not key:
        _fail("gemini", "GEMINI_API_KEY missing", True)
        return None
    if not _GEMINI_IMAGE_MODELS:
        try:
            from common import gemini_models_by_word
            _GEMINI_IMAGE_MODELS.extend(gemini_models_by_word("image")[:3])
        except Exception as e:  # noqa: BLE001
            _fail("gemini", f"could not list models ({type(e).__name__})", True)
            return None
        if not _GEMINI_IMAGE_MODELS:
            _fail("gemini", "no image model found", True)
            return None
    last = ""
    for model in _GEMINI_IMAGE_MODELS:
        r = requests.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
            headers={"x-goog-api-key": key},
            json={"contents": [{"parts": [{"text": "Create a square picture: " + _full_prompt(prompt)}]}],
                  "generationConfig": {"responseModalities": ["IMAGE"]}}, timeout=120)
        if r.status_code == 200:
            try:
                for part in r.json()["candidates"][0]["content"]["parts"]:
                    inline = part.get("inlineData") or part.get("inline_data")
                    if inline and inline.get("data"):
                        Path(out_path).write_bytes(base64.b64decode(inline["data"]))
                        return out_path
            except (KeyError, IndexError, ValueError):
                pass
            last = f"{model}: no picture in the answer"
            continue
        last = f"{model}: HTTP {r.status_code}"
        if r.status_code == 429:
            break
    _fail("gemini", last, True)
    return None


def _pollinations_image(prompt, out_path):
    from urllib.parse import quote
    url = (f"https://image.pollinations.ai/prompt/{quote(_full_prompt(prompt)[:900])}"
           f"?width=1024&height=1024&nologo=true&model=flux&seed={random.randint(1, 99999)}")
    r = requests.get(url, timeout=120)
    if r.status_code == 200 and r.headers.get("content-type", "").startswith("image") and len(r.content) > 5000:
        Path(out_path).write_bytes(r.content)
        return out_path
    _fail("pollinations", f"HTTP {r.status_code}", r.status_code in STOP_CODES)
    return None


IMAGE_MAKERS = [("cloudflare", _cloudflare_image), ("gemini", _gemini_image),
                ("pollinations", _pollinations_image)]


def make_ai_image(prompt, out_path):
    for name, maker in IMAGE_MAKERS:
        if name in AI_STATE["dead"]:
            continue
        for attempt in range(2):
            try:
                result = maker(prompt, out_path)
            except Exception as e:  # noqa: BLE001
                _fail(name, type(e).__name__, False)
                result = None
            if result:
                AI_STATE["used"][name] = AI_STATE["used"].get(name, 0) + 1
                return result
            if name in AI_STATE["dead"]:
                break
            time.sleep(3)
    AI_STATE["stop"] = len(AI_STATE["dead"]) >= len(IMAGE_MAKERS)
    return None


# ---------------------------------------------------------------------------
# Pixabay stock clip (backup only)
# ---------------------------------------------------------------------------
def pixabay_clip(query, folder, used_ids):
    key = env("PIXABAY_API_KEY")
    if not key:
        return None
    try:
        r = requests.get("https://pixabay.com/api/videos/", params={
            "key": key, "q": query[:100], "safesearch": "true", "per_page": 15}, timeout=30)
        hits = [h for h in r.json().get("hits", []) if h.get("id") not in used_ids]
        if not hits:
            return None
        hit = random.choice(hits[:5])
        url = hit["videos"].get("medium", {}).get("url")
        if not url:
            return None
        path = folder / f"pixabay_{hit['id']}.mp4"
        with requests.get(url, stream=True, timeout=120) as resp:
            resp.raise_for_status()
            with open(path, "wb") as f:
                for chunk in resp.iter_content(1 << 20):
                    f.write(chunk)
        used_ids.add(hit["id"])
        return path
    except Exception as e:  # noqa: BLE001
        print(f"  pixabay: failed ({type(e).__name__})")
        return None


def simple_search_words(text):
    words = re.findall(r"[a-zA-Z]{4,}", text.lower())
    skip = {"with", "from", "that", "this", "very", "photo", "image", "picture", "cinematic",
            "light", "lighting", "showing", "angle", "shot", "close", "view", "colourful"}
    return " ".join([w for w in words if w not in skip][:2]) or "city night"


# ---------------------------------------------------------------------------
# Segments
# ---------------------------------------------------------------------------
X264 = ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p"]


def image_segment(image, dur, out, index, folder):
    """Blurred full-screen background + square card with slow zoom and pan."""
    bg = folder / f"bg_{index:02d}.png"
    run(["ffmpeg", "-y", "-i", str(image), "-vf",
         f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
         f"gblur=sigma=45,eq=brightness=-0.18:saturation=1.2", "-frames:v", "1", str(bg)])
    zoom_in = index % 2 == 0
    zoom = f"(1+0.12*t/{dur:.3f})" if zoom_in else f"(1.12-0.12*t/{dur:.3f})"
    pan_x = f"(iw-ow)*t/{dur:.3f}" if index % 4 in (0, 3) else f"(iw-ow)*(1-t/{dur:.3f})"
    fg = (f"[1:v]scale=w='trunc({CARD}*{zoom}/2)*2':h=-2:eval=frame,"
          f"crop={CARD}:{CARD}:x='{pan_x}':y='(ih-oh)/2',"
          f"eq=contrast=1.04:saturation=1.12[fg]")
    run(["ffmpeg", "-y", "-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.3f}", "-i", str(bg),
         "-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.3f}", "-i", str(image),
         "-filter_complex",
         f"{fg};[0:v][fg]overlay=0:{CARD_Y}:shortest=1,fps={FPS},setsar=1,format=yuv420p[v]",
         "-map", "[v]", "-t", f"{dur:.3f}", *X264, str(out)])


def clip_segment(clip, dur, out, index):
    direction = f"(ih-oh)*t/{dur:.3f}" if index % 2 == 0 else f"(ih-oh)*(1-t/{dur:.3f})"
    vf = (f"scale={int(W * 1.12)}:{int(H * 1.12)}:force_original_aspect_ratio=increase,"
          f"crop={W}:{H}:(iw-ow)/2:{direction},setsar=1,fps={FPS},format=yuv420p")
    run(["ffmpeg", "-y", "-stream_loop", "-1", "-i", str(clip), "-t", f"{dur:.3f}",
         "-vf", vf, "-an", *X264, str(out)])


def colour_segment(colour, dur, out):
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c={colour}:s={W}x{H}:r={FPS}:d={dur:.3f}",
         *X264, str(out)])


def make_segment(line, dur, out, index, folder, category, used_ids, stats):
    image = make_ai_image(line["image"], folder / f"img_{index:02d}.jpg")
    if image:
        try:
            image_segment(image, dur, out, index, folder)
            stats["ai"] += 1
            return
        except RuntimeError as e:
            print(f"  segment {index}: image layout failed ({str(e)[:100]})")
    query = line.get("search") or simple_search_words(line["text"])
    clip = pixabay_clip(query, folder, used_ids)
    if clip:
        try:
            clip_segment(clip, dur, out, index)
            stats["stock"] += 1
            return
        except RuntimeError:
            pass
    colour_segment(FALLBACK_COLOUR.get(category, "0x1a1536"), dur, out)
    stats["colour"] += 1


# ---------------------------------------------------------------------------
# Captions (ASS subtitles)
# ---------------------------------------------------------------------------
def ass_time(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def ass_clean(text):
    return re.sub(r"[{}\\]", "", text).strip()


ASS_HEADER = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,{CAPTION_FONT},80,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1
Style: Hook,{CAPTION_FONT},60,&H00FFFFFF,&H00FFFFFF,&H00A23CFF,&H00A23CFF,-1,0,0,0,100,100,0,0,3,18,0,8,80,80,270,1
Style: Series,DejaVu Sans,40,&H0033D7FF,&H0033D7FF,&H00000000,&H00000000,-1,0,0,0,100,100,3,0,1,3,0,2,60,60,0,1
Style: Mark,DejaVu Sans,46,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,3,0,1,4,2,4,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

YELLOW = "&H0033D7FF&"  # ASS colours are BGR -> this is #FFD733
WHITE = "&H00FFFFFF&"


def build_captions(lines, offsets, total, hook, series_label, path):
    # Channel name next to the logo, whole video
    events = [f"Dialogue: 0,{ass_time(0)},{ass_time(total)},Mark,,0,0,0,,"
              f"{{\\an4\\pos({40 + LOGO_SIZE + 22},{60 + LOGO_SIZE // 2})}}WOW WORLD "
              f"{{\\c{YELLOW}}}DAILY"]

    # Hook box at the top during the first line
    hook_text = "\\N".join(textwrap.wrap(ass_clean(hook).upper(), 22))
    hook_end = offsets[1] if len(offsets) > 1 else min(total, 3.0)
    events.append(f"Dialogue: 1,{ass_time(0)},{ass_time(hook_end)},Hook,,0,0,0,,"
                  f"{{\\fad(150,150)}}{hook_text}")

    # Word-by-word captions, up to 2 words on screen at a time (Tamil words are long)
    for line, offset in zip(lines, offsets):
        words = [dict(w, start=w["start"] + offset, end=w["end"] + offset) for w in line["words"]]
        words = [w for w in words if ass_clean(w["text"])]
        chunks = [words[i:i + 2] for i in range(0, len(words), 2)]
        for c_index, chunk in enumerate(chunks):
            next_start = (chunks[c_index + 1][0]["start"] if c_index + 1 < len(chunks)
                          else chunk[-1]["end"] + 0.25)
            for w_index, word in enumerate(chunk):
                start = word["start"]
                end = chunk[w_index + 1]["start"] if w_index + 1 < len(chunk) else next_start
                if end <= start:
                    end = start + 0.1
                parts = [f"{{\\c{YELLOW if k == w_index else WHITE}}}{ass_clean(o['text']).upper()}"
                         for k, o in enumerate(chunk)]
                pop = "{\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}" if w_index == 0 else ""
                events.append(f"Dialogue: 2,{ass_time(start)},{ass_time(end)},Cap,,0,0,0,,"
                              f"{{\\pos({W // 2},{CAPTION_Y})}}{pop}{' '.join(parts)}")

    Path(path).write_text(ASS_HEADER + "\n".join(events) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# Main function
# ---------------------------------------------------------------------------
def make_video(script, folder, out_path, series_label=""):
    folder = Path(folder)
    category = script.get("category", "viral")
    lines = script["lines"]

    # 1. Line lengths from the voice files
    durations = [duration_of(line["audio"]) + LINE_GAP for line in lines]
    offsets, t = [], 0.0
    for d in durations:
        offsets.append(t)
        t += d
    total = t

    # 2. Voice track: each line padded to its length, then joined
    concat_audio = []
    for i, (line, dur) in enumerate(zip(lines, durations)):
        wav = folder / f"aud_{i:02d}.wav"
        run(["ffmpeg", "-y", "-i", line["audio"], "-af", "apad", "-t", f"{dur:.3f}",
             "-ar", "44100", "-ac", "2", str(wav)])
        concat_audio.append(f"file '{wav.name}'")
    (folder / "audio_list.txt").write_text("\n".join(concat_audio), encoding="utf-8")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "audio_list.txt",
         "-c", "copy", "voice.wav"], cwd=folder)

    # 3. Picture segments
    AI_STATE.update(stop=False, error="", dead=set(), used={}, errors={})
    used_ids, concat_video = set(), []
    stats = {"ai": 0, "stock": 0, "colour": 0}
    for i, (line, dur) in enumerate(zip(lines, durations)):
        seg = folder / f"seg_{i:02d}.mp4"
        make_segment(line, dur, seg, i, folder, category, used_ids, stats)
        concat_video.append(f"file '{seg.name}'")
        print(f"  video: segment {i + 1}/{len(lines)} OK")
    (folder / "video_list.txt").write_text("\n".join(concat_video), encoding="utf-8")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "video_list.txt",
         "-c", "copy", "visual.mp4"], cwd=folder)

    # 4. Captions
    build_captions(lines, offsets, total, lines[0]["text"], series_label, folder / "captions.ass")

    # 5. Final mix (with music if available)
    music_files = sorted(MUSIC.glob("*.mp3")) if MUSIC.exists() else []
    cmd = ["ffmpeg", "-y", "-i", "visual.mp4", "-i", "voice.wav"]
    next_input = 2
    if LOGO.exists():
        cmd += ["-loop", "1", "-i", str(LOGO.resolve())]
        video_filter = (f"[0:v]ass=captions.ass[sub];[{next_input}:v]scale={LOGO_SIZE}:{LOGO_SIZE}[lg];"
                        f"[sub][lg]overlay=40:60:shortest=1[v]")
        next_input += 1
    else:
        video_filter = "[0:v]ass=captions.ass[v]"
        script.setdefault("warnings", []).append(
            "logo.png not found next to run.py - video made without the logo.")
    if music_files:
        cmd += ["-stream_loop", "-1", "-i", str(random.choice(music_files).resolve())]
        audio_filter = (f"[{next_input}:a]volume=0.10,"
                        f"afade=t=out:st={max(0, total - 1.5):.2f}:d=1.5[m];"
                        f"[1:a][m]amix=inputs=2:duration=first:normalize=0[a]")
    else:
        audio_filter = "[1:a]anull[a]"
    cmd += ["-filter_complex", f"{video_filter};{audio_filter}",
            "-map", "[v]", "-map", "[a]", "-t", f"{total:.3f}",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
            str(Path(out_path).resolve())]
    run(cmd, cwd=folder)

    script["duration"] = round(total, 1)
    script["visuals"] = stats
    if set(AI_STATE["used"]) - {"cloudflare"}:
        script.setdefault("warnings", []).append(
            "Pictures made by: " + ", ".join(f"{k} {v}" for k, v in AI_STATE["used"].items()))
    if stats["stock"] or stats["colour"]:
        script.setdefault("warnings", []).append(
            f"AI pictures failed for {stats['stock'] + stats['colour']} of {len(lines)} scenes "
            f"(reasons: {'; '.join(f'{k}: {v}' for k, v in AI_STATE['errors'].items()) or 'unknown'}). "
            f"Stock clips/colour used instead.")
    (folder / "script.json").write_text(json.dumps(script, indent=2, ensure_ascii=False),
                                        encoding="utf-8")
    print(f"video: done - {out_path} ({total:.1f} s, pictures: {stats})")
    return out_path
