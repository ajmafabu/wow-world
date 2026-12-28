"""
script_writer.py - writes one Short script with Gemini, then fact-checks it.

Steps:
  1. Pick one fresh topic. Gemini gives several ideas, then every idea is compared BY MEANING
     with all old topics (data/history.json + the titles on the YouTube channel).
     A repeated idea is thrown away BEFORE any script is written.
  2. Gemini writes the script about that topic: hook, 6-8 lines, opinion line, question,
     plus an AI image prompt for every line.
  3. Gemini fact-checks it and fixes problems.
  4. Our own checks (length, title, banned words, links). If a hard rule
     fails, we try again once with the problems listed.
"""

import json
import random
import re
from datetime import timedelta

from common import (CHANNEL_ID, DATA, ROOT, SERIES_FEEDS, env, gemini, now_ist, read_json,
                    write_json, youtube)

HISTORY_FILE = DATA / "history.json"
HISTORY_DAYS = 180   # never repeat a topic within about 6 months
TOPIC_ROUNDS = 5     # how many times we ask for new ideas before giving up
IDEAS_PER_ROUND = 5

SERIES_INFO = {
    "facts": (
        'SERIES "AMAZING FACTS" (அதிசய தகவல்கள்): one surprising but TRUE fact, place, record, '
        "animal, invention, building or tradition from around the world. Explain what it is, "
        "where it is and why it is so amazing. Respectful - no mocking of cultures or religions. "
        "A story from the list may be used."
    ),
    "cost": (
        'SERIES "HOW MUCH DOES IT COST?": the price of one famous expensive thing - the most '
        "expensive car, phone, watch, yacht, hotel room, house, meal, etc. Build up the reveal, "
        "explain WHY it costs so much (materials, hand-made, records). Use only prices that are "
        'well reported, and say "about" or "around". A story from the list may inspire you.'
    ),
    "richnormal": (
        'SERIES "RICH vs NORMAL": compare how a billionaire and a normal person do one everyday '
        "thing (breakfast, phone, travel, shoes, holiday, birthday, car, house). Funny and "
        "friendly - never mock poor people. Alternate: Normal... Rich... Prices as \"about\"."
    ),
    "dollar": (
        'SERIES "WHAT $1 BUYS AROUND THE WORLD": what one US dollar (or another small amount) '
        "buys in 4-5 different countries, e.g. street food, a bus ride, coffee. Use rough, "
        'commonly known prices and say "around" or "about". Be respectful to every country.'
    ),
    "strange": (
        'SERIES "STRANGEST IN THE WORLD": one strange but TRUE law, town, building, island or '
        "tradition (or a top-3 list of them). Explain where it is and why it exists. "
        "Respectful, no mocking of cultures or religions. A story from the list may be used."
    ),
    "whatif": (
        'SERIES "WHAT IF...?" (என்ன நடக்கும்?): a fun science "what if" (the Earth stopped spinning, the Moon '
        "disappeared, humans could fly, cities in the year 2100, oceans dried up). Base it on "
        "real science and say clearly what scientists think. No fear-mongering."
    ),
    "mystery": (
        'SERIES "MYSTERY & UNSOLVED" (மர்மம்): one REAL, well-documented mystery that people '
        "still cannot fully explain - a strange place, ancient object, unexplained sound or "
        "light, lost city, odd natural wonder, old manuscript or puzzling discovery. Build "
        "curiosity line by line: what was found, where, what is strange about it, then "
        "what scientists think (the leading explanations) and what is still unknown. Only "
        "use mysteries that are well reported. NEVER present rumours, myths, ghosts, aliens "
        "or conspiracy ideas as fact - say clearly what is proven and what is only a theory. "
        "No deaths, murders, crimes, disasters or horror, nothing scary for children. "
        "Exciting but honest."
    ),
    "viral": (
        'SERIES "VIRAL STORY OF THE DAY": the most fun, surprising, odd or heart-warming story '
        "from the list, told fast. Skip politics, war, crime, death, disasters, health scares, "
        "court cases and anything sad or scary."
    ),
}

# Size / distance / depth comparison Shorts do very well, so Facts uses this style about half the time.
FACTS_COMPARE = (
    'SERIES "AMAZING FACTS" - SCALE COMPARISON STYLE (அதிசய தகவல்கள்): one video that compares '
    "sizes, depths, heights, distances, speeds, ages or numbers in a ladder, from small to BIG "
    "(e.g. how deep animals can dive, how far animals can smell, how tall famous buildings are, "
    "how fast animals run, how old trees or temples are). 4 to 6 steps, each line gives one "
    "item and its number, and the numbers must get more surprising. Use only well-known, "
    'true numbers and say "about". Line 1 asks the question the ladder answers. A story from '
    "the list may be used. Respectful, family friendly."
)

# Random idea areas, so "What if" and "Facts" Shorts do not repeat the same famous topics.
IDEA_AREAS = {
    "whatif": ["the Sun", "the Moon", "the ocean", "bees and insects", "the human body", "sleep",
               "gravity", "the internet stopping", "no electricity", "trees and forests",
               "volcanoes", "sharks and whales", "space travel", "Mars", "the Earth's core",
               "ice and glaciers", "sound and silence", "time and speed", "money and shopping",
               "school and exams", "cars and roads", "cities of the future", "robots and AI",
               "dinosaurs", "deserts", "rain and clouds", "birds and flying", "salt and sugar",
               "the Amazon jungle", "the Sahara", "a day with no night", "mobile phones"],
    "mystery": ["ancient machines and tools", "strange sounds from the ocean", "lost cities",
                "unexplained lights in the sky", "mysterious stone structures", "old puzzle books and manuscripts",
                "strange lakes and caves", "moving rocks and odd landscapes", "deep ocean creatures",
                "signals from space", "mysterious ancient maps", "odd animal behaviour",
                "hidden underground cities", "strange natural patterns", "unexplained old buildings",
                "mysterious islands", "mysterious temples and carvings", "unexplained sounds and booms"],
    "facts": ["animals", "oceans", "deserts", "ancient buildings", "records", "inventions",
              "festivals and traditions", "islands", "trains and bridges", "food", "mountains",
              "rivers and waterfalls", "caves", "space", "birds", "insects", "forests", "languages",
              "sports records", "tiny and giant things", "museums", "markets of the world"],
}

# Words that must never appear (keeps the channel safe and advertiser-friendly).
BANNED = [
    "sexy", "cleavage", "nude", "naked", "bikini", "lingerie", "boobs", "erotic",
    "porn", "onlyfans", "hot girl", "seductive", "busty", "revealing",
]

HYPE = ["you won't believe", "you will not believe", "shocking truth", "nobody is talking about"]


# ---------------------------------------------------------------------------
# History (so we never repeat a topic)
# ---------------------------------------------------------------------------
def load_history():
    history = read_json(HISTORY_FILE, [])
    cutoff = (now_ist() - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
    return [h for h in history if h.get("date", "") >= cutoff]


def add_history(category, script):
    history = load_history()
    history.append({
        "date": now_ist().strftime("%Y-%m-%d"),
        "category": category,
        "topic": script.get("topic", ""),
        "title": script.get("title", ""),
        "link": script.get("source_link", ""),
    })
    write_json(HISTORY_FILE, history)


_YT_TITLES = None  # filled once per run


def youtube_titles():
    """Titles already on the channel (also private / rejected ones).
    This is a safety net: it works even if saving history.json failed one day."""
    global _YT_TITLES
    if _YT_TITLES is not None:
        return _YT_TITLES
    _YT_TITLES = []
    if not env("YT_TOKEN_JSON") and not (ROOT / "token.json").exists():
        print("topics: no YouTube login here, using history.json only")
        return _YT_TITLES
    try:
        yt = youtube()
        uploads = "UU" + CHANNEL_ID[2:]  # the channel's own list of all uploads
        cutoff = (now_ist() - timedelta(days=HISTORY_DAYS)).strftime("%Y-%m-%d")
        titles, token = [], None
        for _ in range(12):  # 50 titles per page
            answer = yt.playlistItems().list(part="snippet", playlistId=uploads,
                                             maxResults=50, pageToken=token).execute()
            for item in answer.get("items", []):
                snippet = item["snippet"]
                if snippet.get("publishedAt", "9999")[:10] >= cutoff:
                    titles.append(snippet["title"])
            token = answer.get("nextPageToken")
            if not token:
                break
        _YT_TITLES = titles
        print(f"topics: {len(titles)} old titles read from YouTube")
    except Exception as e:  # noqa: BLE001
        print(f"topics: could not read YouTube titles ({type(e).__name__}), using history.json only")
    return _YT_TITLES


def used_topics(history):
    """Every old topic of ALL series, as short text lines."""
    used, known_titles = [], set()
    for h in history:
        known_titles.add(h.get("title", ""))
        used.append(" | ".join(x for x in (h.get("topic"), h.get("title")) if x))
    used += [t for t in youtube_titles() if t not in known_titles]
    return used


# ---------------------------------------------------------------------------
# Topic picker (stops repeated topics)
# ---------------------------------------------------------------------------
# Words that say nothing about the subject of a topic.
COMMON_WORDS = {
    "a", "an", "the", "of", "in", "on", "at", "to", "for", "and", "or", "by", "with", "from",
    "what", "if", "how", "why", "is", "are", "was", "were", "do", "does", "did", "didn", "don",
    "not", "no", "t", "s", "it", "its", "all", "one", "world", "earth", "human", "people",
    "suddenly", "happen", "would", "could", "can", "had", "have", "has", "need", "about",
    "mystery", "record", "fact", "comparison", "most", "around", "disappeared", "vanished",
    "stopped", "became",
}


def _key_words(text):
    words = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        if w not in COMMON_WORDS:
            words.add(w)
    return words


def quick_repeat(topic, history):
    """Fast check without AI: same important English words = same topic."""
    new = _key_words(topic)
    if not new:
        return None
    for h in history:
        old = _key_words(h.get("topic"))
        if not old:
            continue
        if new == old or (len(new & old) >= 2 and len(new & old) / len(new | old) >= 0.6):
            return h.get("topic")
    return None


def _topic_prompt(category, series_text, candidates, history, blocked):
    if candidates:
        stories = "STORIES FROM TODAY'S NEWS (use a story by its number in \"pick\""
        stories += ("):\n" if category == "viral" else ", or pick -1 for your own idea):\n")
        stories += "\n".join(f"{i}. {c['title']} - {c['summary'][:200]}"
                             for i, c in enumerate(candidates))
    else:
        stories = "Use your own ideas (pick = -1)."
    areas = IDEA_AREAS.get(category)
    idea = ""
    if areas:
        idea = ("\nIDEA AREAS FOR TODAY (use them for your own ideas; do not pick the most famous "
                "idea): " + ", ".join(random.sample(areas, 6)) + "\n")
    recent = "\n".join(f"- {h.get('topic') or h.get('title')}" for h in history
                       if h.get("category") == category) or "(none)"
    no = ""
    if blocked:
        no = ("\nTHESE IDEAS WERE JUST REJECTED AS REPEATS - choose completely different subjects:\n"
              + "\n".join(f"- {b}" for b in blocked) + "\n")
    return f"""You plan family-friendly videos for "Wow World Daily", a Tamil YouTube Shorts channel.

{series_text}

{stories}
{idea}
ALREADY USED (never repeat these, and nothing very similar):
{recent}
{no}
Give {IDEAS_PER_ROUND} different new video ideas for this series. Every idea must have a different subject.
Tamil viewers in India should find it interesting. Best idea first.

Answer ONLY with JSON:
{{"ideas": [{{"pick": -1, "topic": "short clear English topic, 3 to 8 words"}}]}}"""


def _repeat_prompt(ideas, used):
    new = "\n".join(f"{i}. {t}" for i, t in enumerate(ideas))
    old = "\n".join(f"- {t}" for t in used)
    return f"""You stop repeated videos on a YouTube channel. Compare by MEANING, not by words.
Old topics can be in English or Tamil.

NEW IDEAS:
{new}

OLD VIDEOS:
{old}

An idea is a REPEAT if a viewer who saw an old video would feel "I have already seen this":
the same main subject AND the same question, story or comparison, even with other words.
Examples of repeats: "Life without sleep" = "What if humans didn't need sleep?";
"Gravity cut in half" = "What if Earth had half gravity?".
NOT a repeat: another subject with a similar question ("bees vanish" and "sharks vanish"),
or the same subject with a clearly different question.

Answer ONLY with JSON, one result for EVERY new idea:
{{"results": [{{"n": 0, "repeat": true, "same_as": "the old video, or empty"}}]}}"""


def pick_topic(category, series_text, candidates, history):
    """Returns (topic, news story or None). Raises an error if nothing new is found."""
    used = used_topics(history)
    blocked = []
    for round_no in range(1, TOPIC_ROUNDS + 1):
        answer = gemini(_topic_prompt(category, series_text, candidates, history, blocked[-25:]))
        raw = answer.get("ideas") if isinstance(answer, dict) else answer
        ideas = []
        for idea in raw if isinstance(raw, list) else []:
            if not isinstance(idea, dict) or not str(idea.get("topic") or "").strip():
                continue
            topic = str(idea["topic"]).strip()
            pick = idea.get("pick", -1)
            source = (candidates[pick] if type(pick) is int and 0 <= pick < len(candidates)
                      else None)
            if category == "viral" and source is None:
                continue  # a viral story must be a real news story
            same = quick_repeat(topic, history)
            if same:
                print(f"topics: BLOCKED '{topic}' (same as '{same}')")
                blocked.append(topic)
                continue
            ideas.append((topic, source))
        if not ideas:
            print(f"topics: round {round_no}: no new idea, asking again")
            continue
        if not used:
            return ideas[0]

        verdict = gemini(_repeat_prompt([t for t, _ in ideas], used), temperature=0.0)
        rows = verdict.get("results") if isinstance(verdict, dict) else verdict
        results = {}
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and type(row.get("n")) is int:
                results[row["n"]] = row
        for n, (topic, source) in enumerate(ideas):
            row = results.get(n)
            if row and row.get("repeat") is False:
                print(f"topics: NEW topic for {category}: '{topic}' (round {round_no})")
                return topic, source
            if row:
                print(f"topics: BLOCKED '{topic}' (same as '{row.get('same_as', '')}')")
                blocked.append(topic)
        print(f"topics: round {round_no}: no new idea, asking again")
    raise RuntimeError(f"No new {category} topic after {TOPIC_ROUNDS} rounds. All ideas were repeats: "
                       + ", ".join(blocked[-8:]))


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
def spoken_text(script):
    return " ".join(line["text"].strip() for line in script["lines"])


def check_script(script):
    """Returns (hard_problems, warnings)."""
    hard, warn = [], []
    lines = script.get("lines") or []
    if not (5 <= len(lines) <= 9):
        hard.append(f"Need 6-8 lines, got {len(lines)}.")
    for line in lines:
        if not isinstance(line, dict) or not line.get("text") or not line.get("image"):
            hard.append("Every line needs 'text' and 'image'.")
            break
    if hard:
        return hard, warn

    text = spoken_text(script)
    words = len(text.split())
    if words < 55 or words > 135:
        hard.append(f"Script must be 70-110 words, it has {words}.")

    title = script.get("title", "").strip()
    if not title:
        hard.append("Missing title.")
    elif len(title) > 60:
        hard.append(f"Title must be max 60 characters, it has {len(title)}.")

    images = " ".join(line["image"] for line in lines)
    everything = (title + " " + text + " " + images + " " + script.get("description", "")).lower()
    for bad in BANNED:
        if bad in everything:
            hard.append(f"Remove the word '{bad}'. Keep it family friendly.")
    if re.search(r"https?://|www\.", text):
        hard.append("No links inside the spoken lines.")
    for h in HYPE:
        if h in everything:
            hard.append(f"Remove the fake-hype phrase '{h}'.")

    if "என் கருத்து" not in text:
        warn.append("No 'என் கருத்து:' opinion line.")
    if not lines[-1]["text"].strip().endswith("?"):
        warn.append("Last line is not a question.")
    if len(lines[0]["text"].split()) > 14:
        warn.append("Hook is longer than 14 words.")
    return hard, warn


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------
def _candidates(category, news, history):
    group = SERIES_FEEDS.get(category)
    if not group:
        return []
    used_links = {h.get("link") for h in history}
    used_titles = {h.get("title", "").lower() for h in history}
    items = [n for n in news.get(group, [])
             if n.get("link") not in used_links and n["title"].lower() not in used_titles]
    recent_words = set()
    for h in history:
        if h.get("category") == category:
            recent_words |= {w for w in (h.get("topic", "") + " " + h.get("title", "")).lower().split() if len(w) > 4}
    def _same(n):
        words = {w for w in n["title"].lower().split() if len(w) > 4}
        return len(words & recent_words) >= 3
    items = [n for n in items if not _same(n)] or items
    random.shuffle(items)
    return items[:25]


def _series_text(category):
    if category == "facts" and random.random() < 0.5:
        return FACTS_COMPARE
    return SERIES_INFO[category]


def _write_prompt(series_text, topic, source, feedback=None):
    story = "(no news story - use only well-known, true facts)"
    if source:
        story = f"{source['title']} - {source['summary'][:600]} (source: {source['source']})"
    extra = ""
    if feedback:
        extra = "\nYOUR LAST TRY HAD THESE PROBLEMS - FIX THEM:\n" + "\n".join(f"- {p}" for p in feedback)

    return f"""You write scripts for "Wow World Daily", a fun TAMIL YouTube Shorts channel for Tamil viewers.

{series_text}

TODAY'S TOPIC (write ONLY about this topic, do not change it): {topic}
STORY: {story}

SCRIPT RULES
- Family friendly. No sexual or suggestive content. Never comment on anyone's body or looks.
- Facts must come from the story above, or be well-known and true. Never invent numbers,
  quotes, names or dates. If you are not sure, leave it out.
- Write every spoken line ("text"), the "title" and the "description" in simple, friendly,
  SPOKEN Tamil (Tamil script, everyday colloquial Tamil that a school student understands,
  not bookish or formal Tamil). Common English words (phone, car, science) may stay in Tamil
  letters. Short sentences (max 12 words each). Excited but honest. No fake hype.
- Line 1 is the HOOK, max 10 words. It must make a viewer stop scrolling in 2 seconds: a shocking
  number, a "how/why is this possible?" question, or a surprising claim. NO greeting, NO channel
  name, NO "இன்று நாம் பார்க்கப் போவது" style opening. Start with the surprise itself.
- 6 to 8 lines in total, 70 to 110 words in total (about 45 seconds when spoken).
- One line gives an honest opinion and starts with the words "என் கருத்து:".
- The LAST line asks viewers a simple question to answer in the comments.
- No links, no emojis, no hashtags inside the lines.

IMAGE RULES (an AI picture is made for every line)
- "image" and "search" stay in ENGLISH (they are for picture tools, not for viewers).
- "image": one English sentence describing a striking, colourful picture for that line
  (subject, place, lighting, camera angle). Square picture, main subject in the centre.
- Never famous or real people, no brand logos, no words or text in the picture.
- People, if any, are ordinary, fully clothed and shown in a normal, respectful way.
- "search": 1 to 3 simple English words for a BACKUP stock video that matches the line
  (things a camera can film, e.g. "planet rings space", "luxury yacht", "street food").

TITLE: in Tamil, max 60 characters, catchy but honest, no hashtags.
{extra}
Answer ONLY with JSON in this format:
{{"title": "...",
  "lines": [{{"text": "...", "image": "...", "search": "..."}}],
  "description": "2-3 simple Tamil sentences about the video",
  "tags": ["8 to 12 tags - mix of Tamil and English words"],
  "hashtags": ["#three", "#hashtags", "#here"]}}"""


def _check_prompt(script, source):
    src = "(no news story - facts must be well-known and easy to check)"
    if source:
        src = f"{source['title']}\n{source['summary']}\n(source: {source['source']})"
    return f"""You are a strict fact-checker for a YouTube Short on the channel "Wow World Daily".

SOURCE STORY:
{src}

SCRIPT JSON:
{json.dumps(script, ensure_ascii=False, indent=1)}

Check every claim in the title, lines and description.
- Remove or fix anything NOT supported by the source and NOT clearly well-known and true.
- Prices must be well reported and use "about" or "around".
- Remove anything sexual, rude, disrespectful, or about someone's body or looks.
- Image descriptions: no real or famous people, no logos, no text, people fully clothed.
- Keep the same JSON format and rules: 6-8 lines, 70-110 words, hook first,
  one "என் கருத்து:" line, a question as the last line, text/title/description stay in
  simple spoken Tamil (fix wrong Tamil or wrong facts), "image" and "search" stay English, an "image" and a "search"
  for every line,
  title max 60 characters.

Answer ONLY with JSON:
{{"ok": true, "problems": ["list what you changed, empty if nothing"], "script": {{the full fixed script JSON}}}}"""


# ---------------------------------------------------------------------------
# Main function
# ---------------------------------------------------------------------------
def write_script(category, news):
    history = load_history()
    candidates = _candidates(category, news, history)
    series_text = _series_text(category)
    topic, source = pick_topic(category, series_text, candidates, history)
    feedback = None

    for attempt in (1, 2):
        print(f"script: {category} attempt {attempt}")
        draft = gemini(_write_prompt(series_text, topic, source, feedback))

        checked = gemini(_check_prompt(draft, source), temperature=0.2)
        script = checked.get("script") or draft
        fixes = checked.get("problems") or []

        hard, warn = check_script(script)
        if not hard:
            script["topic"] = topic
            script["category"] = category
            script["source_link"] = source["link"] if source else ""
            script["source_name"] = source["source"] if source else ""
            script["factcheck_notes"] = fixes
            script["warnings"] = warn
            print(f"script: OK - {script['title']} ({len(spoken_text(script).split())} words)")
            return script
        print("script: problems:", hard)
        feedback = hard

    raise RuntimeError(f"Script failed the checks twice: {feedback}")


def preview_topic(category, news):
    """Only picks a topic (no script, no video). Used by: python run.py topics"""
    history = load_history()
    topic, _ = pick_topic(category, _series_text(category),
                          _candidates(category, news, history), history)
    return topic


if __name__ == "__main__":
    import sys
    cat = sys.argv[1] if len(sys.argv) > 1 else "whatif"
    news_data = read_json(DATA / "news.json", {})
    print(json.dumps(write_script(cat, news_data), indent=2, ensure_ascii=False))
