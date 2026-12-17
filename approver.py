"""
approver.py - runs when you tap Approve or Reject in Telegram.

The Cloudflare "doorbell" Worker starts the GitHub workflow "check approvals"
and passes the button data in TAP_DATA:
  a|VIDEO_ID|20261213T0100  -> schedule the video to go public at that UTC time
                               (if that time is already near or past, publish now)
  r|VIDEO_ID                -> keep it private

If YouTube's connection drops, it tries 3 times. If it still fails, the bot
sends the Approve / Reject buttons again, so you can simply tap once more.
"""

import re
import sys
import time
from datetime import datetime, timedelta, timezone

from common import IST, env, now_utc, tg_text, youtube

TAP_PATTERN = re.compile(r"^(a\|[\w-]{11}\|\d{8}T\d{4}|r\|[\w-]{11})$")
TRIES = 3


def approve(video_id, when_text):
    when = datetime.strptime(when_text, "%Y%m%dT%H%M").replace(tzinfo=timezone.utc)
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

    last_error = None
    for attempt in range(1, TRIES + 1):
        try:
            yt = youtube()  # fresh connection each try
            yt.videos().update(part="status", body={"id": video_id, "status": status}).execute()
            tg_text(f"{message}\nhttps://youtu.be/{video_id}")
            _queue_social(yt, video_id, when)
            return
        except Exception as e:  # noqa: BLE001
            last_error = e
            print(f"approve: try {attempt} failed ({type(e).__name__}: {str(e)[:150]})")
            if attempt < TRIES:
                time.sleep(10 * attempt)
    raise last_error


def _queue_social(yt, video_id, when):
    """Add the video to the Instagram + Facebook queue. A problem here never stops the YouTube approval."""
    try:
        from social import meta, process_due, queue_video
        if not meta():
            return
        title, description = "Wow World Daily - அதிசய தகவல்", ""
        for attempt in range(1, TRIES + 1):  # short internet problems happen, so try 3 times
            try:
                snippet = youtube().videos().list(part="snippet", id=video_id).execute()["items"][0]["snippet"]
                title, description = snippet["title"], snippet.get("description", "")
                break
            except Exception as e:  # noqa: BLE001
                print(f"social: could not read the title, try {attempt} ({type(e).__name__})")
                time.sleep(5 * attempt)
        note = queue_video(video_id, when, title, description)
        if note:
            tg_text(note)
        process_due()  # posts straight away if the time has already come
    except Exception as e:  # noqa: BLE001
        print(f"social: could not queue ({type(e).__name__}: {str(e)[:200]})")
        tg_text(f"⚠️ YouTube is approved, but Instagram/Facebook queueing failed: {str(e)[:200]}\n"
                f"Re-run it: Actions > check approvals > Run workflow, tap = "
                f"a|{video_id}|{when.strftime('%Y%m%dT%H%M')}")


def reject(video_id):
    tg_text(f"❌ Rejected - the video stays PRIVATE.\nhttps://youtu.be/{video_id}\n"
            "You can delete it in YouTube Studio if you want.")


def send_buttons_again(tap, video_id, error):
    """The doorbell removed the buttons, so send them again for another try."""
    parts = tap.split("|")
    approve_data = tap if parts[0] == "a" else None
    buttons = []
    if approve_data:
        buttons.append({"text": "✅ Approve again", "callback_data": approve_data})
    buttons.append({"text": "❌ Reject", "callback_data": f"r|{video_id}"})
    tg_text(
        f"⚠️ Approval step failed for https://youtu.be/{video_id}\n"
        f"({type(error).__name__}: {str(error)[:300]})\n\n"
        "This is usually a short internet problem. Tap a button below to try again.",
        reply_markup={"inline_keyboard": [buttons]},
    )


def main():
    tap = (env("TAP_DATA") or (sys.argv[1] if len(sys.argv) > 1 else "")).strip()
    if not TAP_PATTERN.match(tap):
        print("No valid button data. Nothing to do.")
        return
    parts = tap.split("|")
    video_id = parts[1]
    try:
        if parts[0] == "a":
            approve(video_id, parts[2])
        else:
            reject(video_id)
    except Exception as e:  # noqa: BLE001
        send_buttons_again(tap, video_id, e)
        raise


if __name__ == "__main__":
    main()
