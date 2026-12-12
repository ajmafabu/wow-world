# Wow World Autobot

A self-running YouTube Shorts channel: **Wow World Daily** (@WowWorld-short).
6 Shorts a day (one per series), animated AI pictures, and a human
Approve / Reject step in Telegram.

## How it works

```
8:30 PM India  -> Cloudflare cron starts GitHub "make videos"
               -> RSS news -> Gemini script (+ picture ideas) -> Gemini fact-check
               -> edge-tts voice -> Cloudflare FLUX AI pictures
               -> FFmpeg video (zoom/pan pictures + word-by-word captions)
               -> upload PRIVATE to YouTube -> Telegram video with Approve / Reject
You tap a button -> Cloudflare Worker -> GitHub "check approvals"
               -> video is scheduled public at its slot time
```

| Publish (India time) | Series |
|---|---|
| 6:30 AM | How Much Does It Cost? |
| 9:30 AM | Rich vs Normal |
| 12:30 PM | What $1 Buys |
| 3:30 PM | Strangest in the World |
| 6:30 PM | What If...? |
| 9:30 PM | Viral Story of the Day |

## Files

| File | What it does |
|---|---|
| common.py | settings, Gemini, Telegram, YouTube login, series + publish times |
| news_collector.py | reads RSS feeds into data/news.json |
| script_writer.py | writes + fact-checks the script, 30-day no-repeat history |
| voice_maker.py | edge-tts voice, one MP3 per line + word timings |
| video_maker.py | 1080x1920 video from AI pictures (Pixabay clip / colour as backup) |
| publisher.py | uploads private, sends Telegram approval |
| approver.py | handles Approve / Reject taps |
| run.py | `python run.py [tomorrow / today / test] [series]` |
| get_token.py | one-time YouTube login (creates token.json) |
| cloudflare/worker.js | the "doorbell" (cron + Telegram webhook) |

## GitHub Secrets (Settings -> Secrets and variables -> Actions)

`GEMINI_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `YT_TOKEN_JSON`,
`CF_ACCOUNT_ID`, `CF_AI_TOKEN`, and optional `PIXABAY_API_KEY`

## Safety (this repo is PUBLIC)

- Never upload `.env`, `token.json`, `client_secret.json` or music files. `.gitignore` blocks them.
- Workflow logs are public: the code never prints secrets.
