"""Keep feed.xml in sync with Prof. Pankaj Jain's other platforms.

Sources (all free):
  * SHEET_CSV_URL - published Google Sheet that IFTTT fills with Instagram and
    Patreon posts. Each row: CreatedAt ||| Text ||| Url ||| type
  * SOURCE_FEEDS  - space-separated RSS/Atom feeds (Substack, Medium, Spotify).

Only items published on or after SINCE are added, so old posts never flood
the feed (and the social accounts that follow it). Items already in feed.xml
(matched by link) are skipped; manual items are kept.
"""
import csv
import email.utils
import html
import io
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

FEED = "feed.xml"
MAX_ITEMS = 80
CSV_URL = os.environ.get("SHEET_CSV_URL", "").strip()
SOURCE_FEEDS = os.environ.get("SOURCE_FEEDS", "").split()
SINCE = datetime.fromisoformat(os.environ.get("SINCE", "2026-12-10T00:00:00+00:00"))
UA = {"User-Agent": "Mozilla/5.0 (feed-sync for profpankajjain.github.io)"}


def fetch(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def parse_date(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        d = email.utils.parsedate_to_datetime(text)
        if d:
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        pass
    for fmt in ("%B %d, %Y at %I:%M%p", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ",
                "%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(text, fmt)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def clean(text, limit=None):
    text = html.unescape(re.sub(r"<[^>]+>", " ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text


def title_from(text):
    lines = [l for l in (text or "").strip().splitlines() if l.strip()]
    return clean(lines[0] if lines else "New post", 90)


def from_sheet():
    if not CSV_URL:
        return []
    out = []
    for row in csv.reader(io.StringIO(fetch(CSV_URL).decode("utf-8", "replace"))):
        cells = [c for c in row if c.strip()]
        if not cells:
            continue
        parts = [p.strip() for p in (cells[0].split("|||") if len(cells) == 1 else cells)]
        if len(parts) < 3 or not parts[2].startswith("http"):
            continue
        out.append({"date": parse_date(parts[0]), "title": title_from(parts[1]),
                    "desc": clean(parts[1], 600), "url": parts[2]})
    return out


def from_feed(url):
    root = ET.fromstring(fetch(url))
    out = []
    for it in root.iter("item"):  # RSS
        out.append({"date": parse_date(it.findtext("pubDate")),
                    "title": clean(it.findtext("title"), 120),
                    "desc": clean(it.findtext("description"), 600),
                    "url": (it.findtext("link") or "").strip().split("?")[0]})
    ns = "{http://www.w3.org/2005/Atom}"
    for en in root.iter(ns + "entry"):  # Atom
        link = en.find(ns + "link")
        out.append({"date": parse_date(en.findtext(ns + "published") or en.findtext(ns + "updated")),
                    "title": clean(en.findtext(ns + "title"), 120),
                    "desc": clean(en.findtext(ns + "summary") or en.findtext(ns + "content"), 600),
                    "url": (link.get("href", "") if link is not None else "").split("?")[0]})
    return out


def main():
    candidates = []
    try:
        candidates += from_sheet()
    except Exception as e:  # keep going if one source is down
        print("Sheet error:", e)
    for f in SOURCE_FEEDS:
        try:
            candidates += from_feed(f)
        except Exception as e:
            print("Feed error", f, e)

    fresh = [c for c in candidates if c["url"] and c["date"] and c["date"] >= SINCE]

    ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
    tree = ET.parse(FEED)
    channel = tree.getroot().find("channel")
    # Tidy existing items: drop tracking query strings, and keep one item per
    # title (the same post cross-published on Substack and Medium).
    seen_titles = set()
    changed = False
    for i in reversed(channel.findall("item")):  # oldest first
        for tag in ("link", "guid"):
            el = i.find(tag)
            if el is not None and el.text and "?" in el.text and "goodreads" not in el.text:
                el.text = el.text.split("?")[0]
                changed = True
        key = (i.findtext("title") or "").strip().lower()
        if key and key in seen_titles:
            channel.remove(i)
            changed = True
        else:
            seen_titles.add(key)
    existing = {(i.findtext("link") or "").strip() for i in channel.findall("item")}

    added = 0
    for c in sorted(fresh, key=lambda x: x["date"]):
        key = (c["title"] or "").strip().lower()
        if c["url"] in existing or (key and key in seen_titles):
            continue
        item = ET.Element("item")
        ET.SubElement(item, "title").text = c["title"] or "New post"
        ET.SubElement(item, "link").text = c["url"]
        ET.SubElement(item, "guid", isPermaLink="true").text = c["url"]
        ET.SubElement(item, "pubDate").text = email.utils.format_datetime(c["date"])
        ET.SubElement(item, "description").text = c["desc"]
        items = channel.findall("item")
        channel.insert(list(channel).index(items[0]) if items else len(channel), item)
        existing.add(c["url"])
        seen_titles.add(key)
        added += 1

    if not added and not changed:
        print("Nothing new.")
        return 0
    for extra in channel.findall("item")[MAX_ITEMS:]:
        channel.remove(extra)
    lbd = channel.find("lastBuildDate")
    if lbd is not None:
        lbd.text = email.utils.format_datetime(datetime.now(timezone.utc))
    ET.indent(tree, space="  ")
    tree.write(FEED, encoding="UTF-8", xml_declaration=True)
    print(f"Added {added} item(s) to {FEED}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
