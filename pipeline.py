"""Updates docs/stories.json for The Brief.

Runs hourly. Each topic in feeds.json has its own refresh_hours, so a topic is
only checked when it is due. New stories are added to the list, old ones drop
off after keep_days, and nothing is ever shown twice.

Summaries are optional. Without LLM_API_KEY the stories are saved as headline
plus link only. Summaries are written by an AI and are labelled as unchecked.
"""
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import feedparser
import requests

CONFIG = "feeds.json"
STATE = "state.json"
STORIES = "docs/stories.json"
API_KEY = os.environ.get("LLM_API_KEY", "")
API_URL = os.environ.get("LLM_API_URL") or "https://api.deepinfra.com/v1/openai/chat/completions"
MODEL = os.environ.get("LLM_MODEL") or "meta-llama/Meta-Llama-3.1-70B-Instruct"
STATUS = []
UA = "Mozilla/5.0 (compatible; TheBriefBot/1.0; personal news reader)"
MONTHS = ["Jan.", "Feb.", "March", "April", "May", "June", "July", "Aug.", "Sept.", "Oct.", "Nov.", "Dec."]


def load_json(path, default):
    if os.path.exists(path):
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)


def clean(raw):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(raw or ""))).strip()


def words(title):
    return set(re.findall(r"[a-z0-9]{3,}", title.lower()))


def same_story(a, b):
    wa, wb = words(a), words(b)
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.6


def pass_gate(topic, feed, text):
    low = text.lower()
    kws = feed.get("keywords")
    if kws and not any(k in low for k in kws):
        return False
    groups = topic.get("all_of")
    if groups and not all(any(k in low for k in g) for g in groups):
        return False
    return True


def collect(topic, seen, cutoff_ts, limit):
    """Return new items for one topic, with duplicate coverage merged."""
    items = []
    for feed in topic["feeds"]:
        stat = {"topic": topic["name"], "feed": feed["name"], "url": feed["url"], "entries": 0, "kept": 0, "error": ""}
        STATUS.append(stat)
        try:
            if feed["url"].startswith("http"):
                r = requests.get(feed["url"], headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"}, timeout=25)
                stat["http"] = r.status_code
                r.raise_for_status()
                parsed = feedparser.parse(r.content)
            else:
                parsed = feedparser.parse(feed["url"])
        except Exception as e:  # a broken feed must never stop the run
            stat["error"] = str(e)[:120]
            print(f"  skip {feed['name']}: {e}")
            continue
        stat["entries"] = len(parsed.entries)
        if not parsed.entries:
            print(f"  empty: {feed['name']}")
            continue
        for e in parsed.entries[:25]:
            link = (e.get("link") or "").strip()
            title = clean(e.get("title"))
            src_name = feed["name"]
            if "news.google.com" in feed["url"]:
                gs = clean((e.get("source") or {}).get("title", ""))
                if gs:
                    src_name = gs + " (via Google News)"
                    if title.endswith(" - " + gs):
                        title = title[: -len(" - " + gs)]
            if not link or not title or link in seen:
                continue
            pub = e.get("published_parsed") or e.get("updated_parsed")
            ts = time.mktime(pub) if pub else time.time()
            if ts < cutoff_ts:
                continue
            text = clean(e.get("summary"))[:600]
            if not pass_gate(topic, feed, f"{title} {text}"):
                continue
            seen.add(link)
            stat["kept"] += 1
            item = {"title": title, "text": text, "ts": ts,
                    "chips": [["off" if feed.get("official") else "out", src_name, link]]}
            for old in items:
                if same_story(old["title"], title):
                    old["chips"] += item["chips"]
                    break
            else:
                items.append(item)
    items.sort(key=lambda x: -x["ts"])
    return items[:limit]


def summarize(items):
    """One short brief per item. Returns {index: text}. Never raises."""
    if not API_KEY or not items:
        return {}
    payload = [{"i": i, "title": it["title"], "text": it["text"]} for i, it in enumerate(items)]
    prompt = (
        "You write one- or two-sentence news briefs for a personal news app.\n"
        "Rules: use ONLY the title and text given. Never add facts, names, numbers or dates that are not given. "
        "Attribute claims to the outlet when it is a single source. For crime stories say 'charged' or 'alleged', "
        "never state guilt unless the text says there was a conviction. No opinion. "
        "If the text adds nothing beyond the title, return an empty string for that item.\n"
        'Return ONLY JSON: {"items":[{"i":0,"brief":"..."}]}\n\nItems:\n' + json.dumps(payload, ensure_ascii=False)
    )
    try:
        r = requests.post(
            API_URL,
            headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
            json={"model": MODEL, "messages": [{"role": "user", "content": prompt}],
                  "response_format": {"type": "json_object"}, "temperature": 0.1},
            timeout=90,
        )
        r.raise_for_status()
        data = json.loads(r.json()["choices"][0]["message"]["content"])
        return {int(x["i"]): clean(x.get("brief", "")) for x in data.get("items", [])}
    except Exception as e:
        print(f"  summaries failed, saving headlines only: {e}")
        return {}


def day_label(ts, tz):
    d = datetime.fromtimestamp(ts, tz)
    return f"{MONTHS[d.month - 1]} {d.day}"


def main(force=False):
    cfg = load_json(CONFIG, {})
    tz = ZoneInfo(cfg.get("timezone", "UTC"))
    state = load_json(STATE, {"last_run": {}, "seen": []})
    seen = set(state["seen"])
    store = load_json(STORIES, {"updated": "", "stories": []})
    now = time.time()
    keep_cut = now - cfg.get("keep_days", 7) * 86400
    changed = False

    for key, topic in cfg["topics"].items():
        last = state["last_run"].get(key, 0)
        if not force and now - last < topic["refresh_hours"] * 3600 - 600:
            continue
        print(f"{topic['name']}: checking")
        items = collect(topic, seen, now - 36 * 3600, cfg.get("max_new_per_run", 12))
        briefs = summarize(items)
        for i, it in enumerate(items):
            brief = briefs.get(i, "")
            store["stories"].append({
                "sec": key, "tag": topic["name"], "time": day_label(it["ts"], tz), "ts": it["ts"], "auto": True,
                "head": it["title"],
                "body": [brief] if brief else ["Headline only. Open the link for the full story."],
                "chips": it["chips"][:4],
                "note": "Automatic summary, not checked by a person." if brief else "Automatic headline, not checked by a person.",
            })
        state["last_run"][key] = now
        changed = True
        print(f"  added {len(items)}")

    if STATUS:
        nowiso = datetime.now(timezone.utc).isoformat(timespec="minutes")
        prev = load_json("docs/status.json", {}).get("feeds", [])
        names = {(t["topic"], t["feed"]) for t in STATUS}
        live = {(t["name"], f["name"]) for t in cfg["topics"].values() for f in t["feeds"]}
        for t in STATUS:
            t["checked"] = nowiso
        keep = [t for t in prev if (t["topic"], t["feed"]) not in names and (t["topic"], t["feed"]) in live]
        save_json("docs/status.json", {"checked": nowiso, "feeds": keep + STATUS})
    if changed:
        store["stories"] = [s for s in store["stories"] if s.get("ts", now) >= keep_cut or not s.get("auto")]
        # curated (hand-written) stories also expire after keep_days of being seeded
        store["stories"] = [s for s in store["stories"] if s.get("ts", now) >= keep_cut]
        store["stories"].sort(key=lambda s: -s.get("ts", 0))
        store["updated"] = datetime.now(timezone.utc).isoformat(timespec="minutes")
        save_json(STORIES, store)
        state["seen"] = list(state["seen"]) + [u for u in seen if u not in set(state["seen"])]
        state["seen"] = state["seen"][-5000:]
        save_json(STATE, state)


if __name__ == "__main__":
    main(force="--force" in sys.argv)
