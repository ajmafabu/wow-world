"""
approver.py - runs when you tap Approve or Reject in Telegram.

The Cloudflare "doorbell" Worker starts the GitHub workflow "check approvals"
and passes the button data in TAP_DATA:
  a|VIDEO_ID|20261213T0100  -> schedule the video to go public at that UTC time
                               (if that time is already near or past, publish now)
  r|VIDEO_ID                -> keep it private
"""

import re
import sys
from datetime import datetime, timedelta, timezone

from common import IST, env, now_utc, tg_text, youtube

TAP_PATTERN = re.compile(r"^(a\|[\w-]{11}\|\d{8}T\d{4}|r\|[\w-]{11})$")


def approve(video_id, when_text):
    when = datetime.strptime(when_text, "%Y%m%dT%H%M").replace(tzinfo=timezone.utc)
    yt = youtube()
    if when - now_utc() < timedelta(minutes=10):
        status = {"privacyStatus": "public", "selfDeclaredMadeForKids": False}
        message = "✅ Approved - published NOW (the planned time had passed)."
    else:
        status = {
            "privacyStatus": "private",
            "publishAt": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "selfDeclaredMadeForKids": False,
        }
        ist = when.astimezone(IST).strftime("%a %d %b, %I:%M %p")
        message = f"✅ Approved - will go public {ist} (India)."
    yt.videos().update(part="status", body={"id": video_id, "status": status}).execute()
    tg_text(f"{message}\nhttps://youtu.be/{video_id}")


def reject(video_id):
    tg_text(f"❌ Rejected - the video stays PRIVATE.\nhttps://youtu.be/{video_id}\n"
            "You can delete it in YouTube Studio if you want.")


def main():
    tap = (env("TAP_DATA") or (sys.argv[1] if len(sys.argv) > 1 else "")).strip()
    if not TAP_PATTERN.match(tap):
        print("No valid button data. Nothing to do.")
        return
    parts = tap.split("|")
    try:
        if parts[0] == "a":
            approve(parts[1], parts[2])
        else:
            reject(parts[1])
    except Exception as e:  # noqa: BLE001
        tg_text(f"⚠️ Approval step failed for https://youtu.be/{parts[1]}\n{str(e)[:500]}")
        raise


if __name__ == "__main__":
    main()
