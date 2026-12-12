"""
get_token.py - ONE-TIME YouTube login on your PC.

1. Put client_secret.json in this folder.
2. Run:  python get_token.py
3. A browser opens. Log in with shortswowworld@gmail.com and choose the
   "Wow World Daily" channel. Allow everything.
4. token.json is created here. Copy ALL of its text into the GitHub secret
   YT_TOKEN_JSON. Never share or upload token.json anywhere else.
"""

from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

from common import ROOT, SCOPES

secret = ROOT / "client_secret.json"
if not secret.exists():
    raise SystemExit("client_secret.json not found in this folder.")

flow = InstalledAppFlow.from_client_secrets_file(str(secret), SCOPES)
creds = flow.run_local_server(port=0, prompt="consent", access_type="offline")
Path(ROOT / "token.json").write_text(creds.to_json(), encoding="utf-8")

# Quick check: which channel did we log in to?
from googleapiclient.discovery import build  # noqa: E402

yt = build("youtube", "v3", credentials=creds, cache_discovery=False)
items = yt.channels().list(part="snippet", mine=True).execute().get("items", [])
if items:
    print(f"\nLogged in to channel: {items[0]['snippet']['title']}  (ID {items[0]['id']})")
print("\ntoken.json saved. Now copy ALL its text into the GitHub secret YT_TOKEN_JSON.")
