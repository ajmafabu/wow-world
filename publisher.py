"""
publisher.py - uploads the Short to YouTube as PRIVATE and sends it to Telegram
with Approve / Reject buttons.

The button data carries the planned publish time, so no database is needed:
  a|VIDEO_ID|20261213T0100   (approve, publish at 01:00 UTC)
  r|VIDEO_ID                 (reject)
"""

import os
from datetime import timezone

from common import CATEGORY_LABEL, CHANNEL_NAME, IST, WEBSITE, YOUTUBE_CATEGORY_ID, tg, env, youtube


def build_description(script):
    hashtags = " ".join(h if h.startswith("#") else f"#{h}" for h in script.get("hashtags", [])[:3])
    lines = [
        script.get("description", "").strip(),
        "",
        f"{hashtags} #shorts".strip(),
        "",
        f"Follow {CHANNEL_NAME} for amazing facts, viral stories and what-ifs every day.\nதினமும் அதிசய தகவல்களுக்கு Wow World Daily-ஐ Follow செய்யுங்கள்.",
        "",
        "Made with the help of AI tools (script and voice), checked by a person before publishing.",
        "Stock videos: Pixabay.",
    ]
    if script.get("source_name"):
        lines.append(f"News source: {script['source_name']}")
    lines.append(f"Website: {WEBSITE}")
    return "\n".join(lines)[:4900]


def upload_private(video_path, script):
    from googleapiclient.http import MediaFileUpload

    tags = [t.strip()[:30] for t in script.get("tags", []) if t.strip()][:15]
    body = {
        "snippet": {
            "title": script["title"][:100],
            "description": build_description(script),
            "tags": tags,
            "categoryId": YOUTUBE_CATEGORY_ID,
            "defaultLanguage": "ta",
            "defaultAudioLanguage": "ta",
        },
        "status": {
            "privacyStatus": "private",
            "selfDeclaredMadeForKids": False,
        },
    }
    media = MediaFileUpload(str(video_path), mimetype="video/mp4", chunksize=8 * 1024 * 1024,
                            resumable=True)
    request = youtube().videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        status, response = request.next_chunk()
        if status:
            print(f"  upload: {int(status.progress() * 100)}%")
    video_id = response["id"]
    print(f"upload: done - https://youtu.be/{video_id} (private)")
    return video_id


def send_for_approval(video_path, video_id, script, publish_at):
    """publish_at: timezone-aware datetime."""
    utc = publish_at.astimezone(timezone.utc)
    ist = publish_at.astimezone(IST)
    approve_data = f"a|{video_id}|{utc.strftime('%Y%m%dT%H%M')}"
    keyboard = {"inline_keyboard": [[
        {"text": "✅ Approve", "callback_data": approve_data},
        {"text": "❌ Reject", "callback_data": f"r|{video_id}"},
    ]]}

    warnings = script.get("warnings", []) + [f"fact-check: {n}" for n in script.get("factcheck_notes", [])[:4]]
    caption = (
        f"🎬 {CATEGORY_LABEL.get(script.get('category'), '')}\n"
        f"📌 {script['title']}\n"
        f"⏱ {script.get('duration', '?')} s\n"
        f"🕒 Will publish: {ist.strftime('%a %d %b, %I:%M %p')} (India)\n"
        f"🔗 https://youtu.be/{video_id}\n"
    )
    if warnings:
        caption += "\n⚠️ " + "\n⚠️ ".join(w[:150] for w in warnings)
    caption = caption[:1000]

    import json as _json
    chat_id = env("TELEGRAM_CHAT_ID", required=True)
    size_mb = os.path.getsize(video_path) / 1_000_000
    if size_mb < 49:
        with open(video_path, "rb") as f:
            result = tg("sendVideo", data={
                "chat_id": chat_id,
                "caption": caption,
                "supports_streaming": "true",
                "reply_markup": _json.dumps(keyboard),
            }, files={"video": ("short.mp4", f, "video/mp4")}, timeout=300)
        if result.get("ok"):
            return
    # Too big or sendVideo failed -> send text with the link
    tg("sendMessage", data={
        "chat_id": chat_id,
        "text": caption + "\n(Video too big for Telegram - open the link to watch.)",
        "reply_markup": _json.dumps(keyboard),
    })
