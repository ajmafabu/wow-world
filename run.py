"""
run.py - runs the whole pipeline.

  python run.py                -> make tomorrow's 3 Shorts (upload private + Telegram)
  python run.py tomorrow       -> same as above
  python run.py today          -> make Shorts for today's slots (past slots publish on approval)
  python run.py test           -> make videos only (NO upload, NO Telegram) - for checking
  python run.py test whatif    -> make only one series: facts / whatif / mystery
  python run.py topics         -> only pick topics and print them (no video, no upload,
                                  no Telegram) - a quick check that topics do not repeat

Any Short that fails gets ONE more try at the end of the run (after a short rest),
because most failures are temporary (voice service busy, connection drops).
"""

import shutil
import sys
import time
import traceback
from datetime import datetime, timedelta

from common import CATEGORY_LABEL, IST, OUT, SLOTS, WORK, now_ist, tg_safe
from news_collector import collect
from script_writer import add_history, preview_topic, write_script
from video_maker import make_video
from voice_maker import make_voices

REST_BEFORE_RETRY = 180  # seconds (gives busy services time to recover)


def slot_time(day, hhmm):
    hour, minute = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=IST)


def make_one(category, publish_at, news, mode):
    stamp = publish_at.strftime("%Y%m%d")
    folder = WORK / f"{stamp}_{category}"
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)

    script = write_script(category, news)
    make_voices(script, folder)
    out_path = OUT / f"{stamp}_{category}.mp4"
    make_video(script, folder, out_path, series_label=CATEGORY_LABEL[category])

    if mode == "test":
        print(f"TEST: saved {out_path} (not uploaded)")
        return

    from publisher import send_for_approval, upload_private
    video_id = upload_private(out_path, script)
    add_history(category, script)  # save first, so the topic is remembered even if Telegram fails
    send_for_approval(out_path, video_id, script, publish_at)
    out_path.rename(OUT / f"{video_id}.mp4")  # saved as an artifact for Instagram/Facebook posting
    shutil.rmtree(folder, ignore_errors=True)  # keep the runner small


def try_one(category, hhmm, day, news, mode, final_try):
    print(f"\n--- {CATEGORY_LABEL[category]} ({hhmm} India){' - RETRY' if final_try else ''} ---")
    try:
        make_one(category, slot_time(day, hhmm), news, mode)
        return True
    except Exception as e:  # noqa: BLE001
        traceback.print_exc()
        if final_try and mode != "test":
            tg_safe(f"❌ Wow World: the {CATEGORY_LABEL[category]} Short failed (tried twice).\n"
                    f"{str(e)[:1500]}\n\nYou can run it again later: Actions → make videos → "
                    f"mode 'tomorrow', only '{category}'.")
        return False


def main():
    mode = (sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else "tomorrow").lower()
    only = (sys.argv[2] if len(sys.argv) > 2 else "").lower().strip()
    if mode not in ("tomorrow", "today", "test", "topics"):
        print(__doc__)
        sys.exit(1)

    day = now_ist().date() + (timedelta(days=0) if mode == "today" else timedelta(days=1))
    print(f"=== Wow World: mode={mode}, day={day}, only={only or 'all'} ===")

    news = collect()
    slots = [(c, t) for c, t in SLOTS if not only or c == only]

    if mode == "topics":
        for c, _ in slots:
            print(f"\n--- {CATEGORY_LABEL[c]} ---")
            preview_topic(c, news)
        return

    failed = [(c, t) for c, t in slots if not try_one(c, t, day, news, mode, final_try=False)]

    if failed:
        print(f"\n{len(failed)} Short(s) failed. Resting {REST_BEFORE_RETRY} s, then trying again...")
        time.sleep(REST_BEFORE_RETRY)
        failed = [(c, t) for c, t in failed if not try_one(c, t, day, news, mode, final_try=True)]

    done = len(slots) - len(failed)
    print(f"\n=== Finished: {done} made, {len(failed)} failed ===")
    if done == 0 and failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
