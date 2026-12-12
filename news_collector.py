"""
news_collector.py - reads RSS news feeds and saves fresh stories to data/news.json.

Three groups of feeds (see SERIES_FEEDS in common.py for which series uses which):
  viral  - trending, odd and fun news        -> "Viral story of the day"
  luxury - cars, yachts, homes, hotels       -> "How much does it cost?"
  facts  - science, history, strange places  -> "Strangest in the world"
If a feed fails, it is skipped (the others still work).
"""

import html
import re
import time
from datetime import timedelta

import feedparser
import requests

from common import DATA, now_utc, write_json

FEEDS = {
    "viral": [
        "https://news.google.com/rss/headlines/section/topic/ENTERTAINMENT?hl=en-US&gl=US&ceid=US:en",
        "https://news.google.com/rss/headlines/section/topic/WORLD?hl=en-US&gl=US&ceid=US:en",
        "https://rss.upi.com/news/odd_news.rss",
        "https://www.odditycentral.com/feed",
        "https://www.boredpanda.com/feed/",
    ],
    "luxury": [
        "https://robbreport.com/feed/",
        "https://luxurylaunches.com/feed",
        "https://www.carscoops.com/feed/",
        "https://www.dezeen.com/feed/",
    ],
    "facts": [
        "https://www.sciencealert.com/feed",
        "https://www.smithsonianmag.com/rss/latest_articles/",
        "https://www.atlasobscura.com/feeds/latest",
    ],
}

MAX_PER_FEED = 20
MAX_AGE_DAYS = 4
HEADERS = {"User-Agent": "Mozilla/5.0 (WowWorldBot; +https://ajmafabu.github.io/wow-world/)"}


def _clean(text, limit=600):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _read_feed(url):
    r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    feed = feedparser.parse(r.content)
    source = _clean(feed.feed.get("title", url), 80)
    cutoff = now_utc() - timedelta(days=MAX_AGE_DAYS)
    items = []
    for e in feed.entries[:MAX_PER_FEED]:
        published = e.get("published_parsed") or e.get("updated_parsed")
        if published:
            ts = time.mktime(published)
            if ts < cutoff.timestamp():
                continue
        title = _clean(e.get("title"), 200)
        if not title:
            continue
        items.append({
            "title": title,
            "summary": _clean(e.get("summary") or e.get("description")),
            "link": e.get("link", ""),
            "source": source,
        })
    return items


def collect():
    news = {}
    for category, urls in FEEDS.items():
        items, seen = [], set()
        for url in urls:
            try:
                for item in _read_feed(url):
                    key = item["title"].lower()
                    if key not in seen:
                        seen.add(key)
                        items.append(item)
                print(f"  news: {category} OK  {url[:60]}")
            except Exception as e:  # noqa: BLE001
                print(f"  news: {category} SKIP {url[:60]} ({type(e).__name__})")
        news[category] = items
        print(f"news: {category} -> {len(items)} stories")
    write_json(DATA / "news.json", news)
    return news


if __name__ == "__main__":
    collect()
