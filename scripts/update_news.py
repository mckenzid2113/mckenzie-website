#!/usr/bin/env python3
"""Refresh the Industry news page (news.html) from official FDA RSS feeds.

Run several times a day by .github/workflows/update-news.yml. Rewrites only the block between
<!-- NEWS:START --> and <!-- NEWS:END -->. Uses the Python standard library only.
"""
import html
from datetime import datetime, timedelta, timezone
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
from pathlib import Path

FEEDS = [
    # (url, keep every item?)
    ("https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/press-releases/rss.xml", True),
    ("https://www.fda.gov/about-fda/contact-fda/stay-informed/rss-feeds/drugs/rss.xml", False),
]
# Items from the busy "What's new: drugs" feed are kept only if they touch compliance topics.
# (That feed also lists routine page updates, so it needs a news-like compliance title.)
KEYWORDS = re.compile(
    r"guidance|warning letter|concerns|recall|alert|cgmp|gmp|inspection|compounding risk|"
    r"\bFDA (issues|warns|finalizes|announces|launches|takes action)",
    re.I,
)
SKIP = re.compile(r"advisory committee|roster|meeting materials|data files|what's new|webinar|workshop|- \d\d/\d\d/\d{4}", re.I)
MAX_ITEMS = 6      # most cards shown
MIN_ITEMS = 3      # always show at least this many, even early in a quiet month
DAYS = 31          # "this month's news": items from the last 31 days
ROOT = Path(__file__).resolve().parent.parent
INDEX = ROOT / "news.html"
HIGHLIGHTS = ROOT / "news-highlights.json"   # the News dropdown list (hand-picked + new items added here)
DD_PAGES = [ROOT / "index.html", ROOT / "news.html"]
DD_START, DD_END = "<!-- DD:START -->", "<!-- DD:END -->"
DD_MAX = 9
DD_SINCE = "2026-12-19"   # only news released after the hand-picked list was made gets added
# New items go into the dropdown only if they are drug / sterile / compliance news (not product approvals).
DD_TOPICS = re.compile(
    r"drug|sterile|aseptic|compound|outsourcing|guidance|warning letter|recall|contamina|manufactur|"
    r"quality|inspect|cgmp|gmp|glp-1|shortage|import|biolog|biosimilar|injectable",
    re.I,
)
DD_SKIP = re.compile(r"\bapprov", re.I)
START, END = "<!-- NEWS:START -->", "<!-- NEWS:END -->"


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (site news updater)"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def all_items():
    seen, out = set(), []
    for url, keep_all in FEEDS:
        try:
            root = ET.fromstring(fetch(url))
        except Exception as e:  # one bad feed should not stop the update
            print(f"warning: {url}: {e}", file=sys.stderr)
            continue
        for it in root.iter("item"):
            title = " ".join((it.findtext("title") or "").split())
            link = (it.findtext("link") or "").strip().replace("http://", "https://", 1)
            try:
                date = parsedate_to_datetime(it.findtext("pubDate") or "")
            except Exception:
                continue
            if not title or not link.startswith("https://www.fda.gov/") or link in seen:
                continue
            if SKIP.search(title) or (not keep_all and not KEYWORDS.search(title)):
                continue
            seen.add(link)
            out.append((date, title, link))
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def items(out):
    cutoff = datetime.now(timezone.utc) - timedelta(days=DAYS)
    recent = [x for x in out if x[0] >= cutoff]
    return (recent if len(recent) >= MIN_ITEMS else out[:MIN_ITEMS])[:MAX_ITEMS]


def render(news):
    cards = []
    for date, title, link in news:
        cards.append(
            '<a href="{l}" target="_blank" rel="noopener" style="background: #FFFFFF; border: 1px solid #E6D3C8; '
            'padding: 24px; display: flex; flex-direction: column; gap: 10px; text-decoration: none; color: #3A3A3A">'
            '<p style="margin: 0; font-size: 12px; letter-spacing: 0.16em; text-transform: uppercase; color: #A0522D">{d}</p>'
            '<p style="margin: 0; font-family: Italiana, serif; font-size: 21px; line-height: 1.35; color: #1E1E1E">{t}</p>'
            '<p style="margin: 0; font-size: 13px; color: #7A6A60">Read more &rarr;</p></a>'.format(
                l=html.escape(link), d=date.strftime("%b %-d, %Y"), t=html.escape(title)
            )
        )
    return "\n".join(cards)


def update_dropdown(feed):
    """Add new drug/sterile news to the top of the News dropdown and rewrite it on every page."""
    import json
    picks = json.loads(HIGHLIGHTS.read_text(encoding="utf-8"))
    known = {p["link"] for p in picks}
    for date, title, link in feed:
        day = date.strftime("%Y-%m-%d")
        if day < DD_SINCE or link in known or DD_SKIP.search(title) or not DD_TOPICS.search(title):
            continue
        picks.append({"title": title, "label": date.strftime("%b %-d, %Y"), "sort": day, "link": link})
        known.add(link)
    picks.sort(key=lambda p: p["sort"], reverse=True)
    HIGHLIGHTS.write_text(json.dumps(picks, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    links = "\n".join(
        '<a href="{l}" target="_blank" rel="noopener"><small>{d}</small><span>{t}</span></a>'.format(
            l=html.escape(p["link"]), d=html.escape(p["label"]), t=html.escape(p["title"])
        )
        for p in picks[:DD_MAX]
    )
    pattern = re.compile(re.escape(DD_START) + r".*?" + re.escape(DD_END), re.S)
    for page_path in DD_PAGES:
        page = page_path.read_text(encoding="utf-8")
        if pattern.search(page):
            page_path.write_text(pattern.sub(lambda _: f"{DD_START}\n{links}\n{DD_END}", page), encoding="utf-8")


def main():
    feed = all_items()
    if feed:
        update_dropdown(feed)
    news = items(feed)
    if len(news) < MIN_ITEMS:
        print("Too few news items fetched; leaving the page unchanged.", file=sys.stderr)
        return 0
    page = INDEX.read_text(encoding="utf-8")
    pattern = re.compile(re.escape(START) + r".*?" + re.escape(END), re.S)
    if not pattern.search(page):
        print("News markers not found in news.html", file=sys.stderr)
        return 1
    page = pattern.sub(lambda _: f"{START}\n{render(news)}\n{END}", page)
    INDEX.write_text(page, encoding="utf-8")
    print(f"Wrote {len(news)} news items.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
