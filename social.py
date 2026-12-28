"""
social.py - posts approved Shorts to Instagram Reels and Facebook Reels.

How it works:
1. When you tap Approve, approver.py adds the video to data/approved.json
   (video id, publish time, caption).
2. At the publish time (or straight away if that time has already passed)
   this file downloads the video from the "videos" artifact of the make-videos run
   and posts it to Instagram and Facebook, at the same time YouTube publishes it.
3. A Telegram message tells you what worked.

Secrets used (never printed): META_JSON, GITHUB_TOKEN. Both come from GitHub Secrets.
"""

import io
import json
import os
import time
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from common import DATA, IST, WORK, env, now_utc, read_json, tg_safe, write_json

GRAPH = "https://graph.facebook.com/v27.0"
QUEUE = DATA / "approved.json"
MAX_TRIES = 6


# ---------------------------------------------------------------------------
# Meta settings
# ---------------------------------------------------------------------------
def meta():
    raw = env("META_JSON")
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data["page_id"], data["page_token"], data["ig_user_id"]
    except (ValueError, KeyError):
        return None


def _check(r, what):
    try:
        data = r.json()
    except ValueError:
        data = {}
    if r.status_code >= 300 or "error" in data:
        msg = data.get("error", {}).get("message") or r.text[:200]
        raise RuntimeError(f"{what}: {msg}")
    return data


# ---------------------------------------------------------------------------
# Getting the video file (from the GitHub artifact of the make-videos run)
# ---------------------------------------------------------------------------
def get_video_file(video_id):
    target = WORK / f"{video_id}.mp4"
    if target.exists():
        return target
    repo = env("GITHUB_REPOSITORY", required=True)
    headers = {"Authorization": f"Bearer {env('GITHUB_TOKEN', required=True)}",
               "Accept": "application/vnd.github+json"}
    r = requests.get(f"https://api.github.com/repos/{repo}/actions/artifacts",
                     headers=headers, params={"per_page": 100}, timeout=60)
    r.raise_for_status()
    artifacts = [a for a in r.json().get("artifacts", [])
                 if a["name"].startswith("videos-") and not a.get("expired")]
    for art in artifacts:  # newest first
        z = requests.get(art["archive_download_url"], headers=headers, timeout=300)
        if z.status_code != 200:
            continue
        with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
            for name in zf.namelist():
                if name.endswith(f"{video_id}.mp4"):
                    WORK.mkdir(exist_ok=True)
                    target.write_bytes(zf.read(name))
                    return target
    raise RuntimeError("video file not found in the saved artifacts (maybe too old)")


# ---------------------------------------------------------------------------
# Instagram Reels
# ---------------------------------------------------------------------------
def _instagram_upload(video_path, caption, ig_id, token):
    """Makes a container and uploads the video. Instagram sometimes says
    'Request processing failed' for a good file, so we try again with a fresh container."""
    data = Path(video_path).read_bytes()
    last = None
    for attempt in range(1, 4):
        try:
            r = requests.post(f"{GRAPH}/{ig_id}/media", data={
                "media_type": "REELS", "upload_type": "resumable", "caption": caption[:2200],
                "share_to_feed": "true", "access_token": token}, timeout=120)
            container = _check(r, "Instagram create")
            cid = container["id"]
            uri = container.get("uri") or f"https://rupload.facebook.com/ig-api-upload/v27.0/{cid}"
            up = requests.post(uri, headers={"Authorization": f"OAuth {token}", "offset": "0",
                                             "file_size": str(len(data)),
                                             "Content-Type": "application/octet-stream"},
                               data=data, timeout=900)
            _check(up, "Instagram upload")
            return cid
        except (RuntimeError, requests.RequestException) as e:
            last = e
            print(f"  instagram upload try {attempt} failed: {str(e)[:150]}")
            time.sleep(20 * attempt)
    raise RuntimeError(str(last))


def post_instagram(video_path, caption, ig_id, token):
    cid = _instagram_upload(video_path, caption, ig_id, token)

    for _ in range(40):  # wait up to ~7 minutes for Instagram to process the video
        time.sleep(10)
        st = _check(requests.get(f"{GRAPH}/{cid}", params={
            "fields": "status_code,status", "access_token": token}, timeout=60), "Instagram status")
        code = st.get("status_code")
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram could not process the video ({st.get('status', code)})")
    else:
        raise RuntimeError("Instagram is still processing - try again later")

    pub = _check(requests.post(f"{GRAPH}/{ig_id}/media_publish", data={
        "creation_id": cid, "access_token": token}, timeout=120), "Instagram publish")
    return pub.get("id")


# ---------------------------------------------------------------------------
# Facebook Reels (Page)
# ---------------------------------------------------------------------------
def post_facebook(video_path, caption, page_id, token):
    size = os.path.getsize(video_path)
    start = _check(requests.post(f"{GRAPH}/{page_id}/video_reels", data={
        "upload_phase": "start", "access_token": token}, timeout=120), "Facebook start")
    video_id, upload_url = start["video_id"], start["upload_url"]
    with open(video_path, "rb") as f:
        up = requests.post(upload_url, headers={"Authorization": f"OAuth {token}", "offset": "0",
                                                "file_size": str(size)}, data=f, timeout=900)
    _check(up, "Facebook upload")
    fin = _check(requests.post(f"{GRAPH}/{page_id}/video_reels", data={
        "upload_phase": "finish", "video_id": video_id, "video_state": "PUBLISHED",
        "description": caption[:2000], "access_token": token}, timeout=120), "Facebook finish")
    return video_id if fin.get("success", True) else None


# ---------------------------------------------------------------------------
# Queue
# ---------------------------------------------------------------------------
def build_caption(title, description):
    """title + the short text + hashtags, taken from the YouTube description."""
    parts = [p.strip() for p in (description or "").split("\n\n") if p.strip()]
    text = parts[0] if parts else ""
    tags = parts[1] if len(parts) > 1 and parts[1].startswith("#") else ""
    return "\n\n".join(x for x in (title, text, tags) if x)


def queue_video(video_id, slot_utc, title, description):
    """Called by approver.py after you tap Approve. Returns a short text for Telegram."""
    if not meta():
        return None
    queue = read_json(QUEUE, [])
    queue = [q for q in queue if q["video_id"] != video_id]
    queue.append({
        "video_id": video_id,
        "slot_utc": slot_utc.strftime("%Y-%m-%dT%H:%M"),
        "caption": build_caption(title, description),
        "ig": "todo", "fb": "todo", "tries": 0,
    })
    write_json(QUEUE, queue)
    ist = slot_utc.astimezone(IST).strftime("%a %d %b, %I:%M %p")
    return f"📲 Instagram + Facebook: will post at {ist} (India)"


def process_due():
    """Posts every approved video whose time has come. Safe to run many times."""
    settings = meta()
    if not settings:
        print("social: META_JSON is missing - nothing to do.")
        return
    page_id, token, ig_id = settings
    queue = read_json(QUEUE, [])
    now = now_utc()
    changed = False

    for item in queue:
        if item["ig"] == "done" and item["fb"] == "done":
            continue
        slot = datetime.strptime(item["slot_utc"], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
        if slot - now > timedelta(minutes=3):
            continue  # not yet
        if item["tries"] >= MAX_TRIES:
            continue
        item["tries"] += 1
        changed = True
        results = []
        try:
            video = get_video_file(item["video_id"])
        except Exception as e:  # noqa: BLE001
            results.append(f"⚠️ Could not get the video file: {str(e)[:200]}")
            video = None
        if video:
            for key, label, func, target in (("ig", "Instagram", post_instagram, ig_id),
                                             ("fb", "Facebook", post_facebook, page_id)):
                if item[key] == "done":
                    continue
                try:
                    func(video, item["caption"], target, token)
                    item[key] = "done"
                    results.append(f"✅ {label}: posted")
                except Exception as e:  # noqa: BLE001
                    print(f"social: {label} failed: {e}")
                    results.append(f"⚠️ {label}: {str(e)[:250]}")
        note = ""
        if item["ig"] != "done" or item["fb"] != "done":
            note = ("\nI will try again at the next check." if item["tries"] < MAX_TRIES
                    else "\nStopped after 6 tries - post this one by hand if you want.")
        tg_safe(f"📲 Social posting for https://youtu.be/{item['video_id']}\n"
                + "\n".join(results) + note)

    cutoff = now - timedelta(days=3)
    queue = [q for q in queue
             if datetime.strptime(q["slot_utc"], "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc) > cutoff]
    write_json(QUEUE, queue)


if __name__ == "__main__":
    process_due()
