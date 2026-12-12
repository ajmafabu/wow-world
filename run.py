"""
run.py - runs the whole pipeline.

  python run.py                -> make tomorrow's 6 Shorts (upload private + Telegram)
  python run.py tomorrow       -> same as above
  python run.py today          -> make Shorts for today's slots (past slots publish on approval)
  python run.py test           -> make videos only (NO upload, NO Telegram) - for checking
  python run.py test whatif    -> make only one series:
                                  cost / richnormal / dollar / strange / whatif / viral
"""

import shutil
import sys
import traceback
from datetime import datetime, timedelta

from common import CATEGORY_LABEL, IST, OUT, SLOTS, WORK, now_ist, tg_safe
from news_collector import collect
from script_writer import add_history, write_script
from video_maker import make_video
from voice_maker import make_voices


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
    send_for_approval(out_path, video_id, script, publish_at)
    add_history(category, script)
    shutil.rmtree(folder, ignore_errors=True)  # keep the runner small


def main():
    mode = (sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else "tomorrow").lower()
    only = (sys.argv[2] if len(sys.argv) > 2 else "").lower().strip()
    if mode not in ("tomorrow", "today", "test"):
        print(__doc__)
        sys.exit(1)

    day = now_ist().date() + (timedelta(days=0) if mode == "today" else timedelta(days=1))
    print(f"=== Wow World: mode={mode}, day={day}, only={only or 'all'} ===")

    news = collect()
    done, failed = 0, 0
    for category, hhmm in SLOTS:
        if only and category != only:
            continue
        print(f"\n--- {CATEGORY_LABEL[category]} ({hhmm} India) ---")
        try:
            make_one(category, slot_time(day, hhmm), news, mode)
            done += 1
        except Exception as e:  # noqa: BLE001
            failed += 1
            traceback.print_exc()
            if mode != "test":
                tg_safe(f"❌ Wow World: the {CATEGORY_LABEL[category]} Short failed.\n{str(e)[:1500]}")

    print(f"\n=== Finished: {done} made, {failed} failed ===")
    if done == 0 and failed > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
