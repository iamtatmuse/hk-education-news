#!/usr/bin/env python3
"""Fetch latest Hong Kong education news and write news.json.

Special-education news is classified first; other education news follows.
Run by GitHub Actions every 15 minutes (see .github/workflows/update-news.yml).
"""
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path

HKT = timezone(timedelta(hours=8))
SEN_KEYWORDS = [
    "特殊教育", "SEN", "融合教育", "特殊學習", "讀寫障礙", "自閉症",
    "過度活躍", "專注力不足", "言語障礙", "智障", "肢體傷殘",
    "視障", "聽障", "學前康復", "特殊學校", "共融",
]
FEEDS = [
    ("香港 (特殊教育 OR 融合教育 OR SEN 學生 OR 特殊學校) when:14d", "sen"),
    ("香港 (教育局 OR 學校 OR 學生 OR 幼稚園 OR 大學) 教育 when:3d", None),
]


def strip_html(text):
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", text or ""))).strip()


def fetch_feed(query, forced_cat):
    rss = (
        "https://news.google.com/rss/search?q="
        + urllib.parse.quote(query)
        + "&hl=zh-HK&gl=HK&ceid=HK:zh-Hant"
    )
    req = urllib.request.Request(rss, headers={"User-Agent": "Mozilla/5.0 hk-education-news"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        xml_text = resp.read().decode("utf-8", "replace")
    root = ET.fromstring(xml_text)
    items = []
    for it in root.iter("item"):
        def txt(tag):
            el = it.find(tag)
            return (el.text or "").strip() if el is not None and el.text else ""

        title, link, source = txt("title"), txt("link"), txt("source")
        desc = strip_html(txt("description"))
        if not title or not link:
            continue
        if source and title.endswith(" - " + source):
            title = title[: -(len(source) + 3)].strip()
        if len(desc) > 240:
            desc = desc[:240].strip() + "…"
        if not desc or desc == title:
            desc = "撳標題前往來源網站閱讀全文。"
        try:
            date_obj = parsedate_to_datetime(txt("pubDate"))
        except Exception:
            date_obj = datetime.now(timezone.utc)
        cat = forced_cat or ("sen" if any(k in title + desc for k in SEN_KEYWORDS) else "general")
        items.append({
            "cat": cat,
            "date": date_obj.astimezone(HKT).strftime("%Y-%m-%d"),
            "time": int(date_obj.timestamp() * 1000),
            "source": source or "新聞來源",
            "title": title,
            "summary": desc,
            "url": link,
        })
    return items


def main():
    all_items = []
    for query, forced in FEEDS:
        try:
            all_items.extend(fetch_feed(query, forced))
        except Exception as exc:  # keep going with the other feed
            print(f"feed failed ({forced}): {exc}")
    if len(all_items) < 3:
        raise SystemExit("not enough live items; keeping existing news.json")

    all_items.sort(key=lambda n: n["time"], reverse=True)
    seen, deduped = set(), []
    for n in all_items:
        key = re.sub(r"\s+", "", n["title"]).lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(n)

    sen = [n for n in deduped if n["cat"] == "sen"][:12]
    gen = [n for n in deduped if n["cat"] == "general"][:12]
    if not sen or not gen:
        raise SystemExit("missing category; keeping existing news.json")
    sen[0]["featured"] = True

    payload = {
        "generated_at": datetime.now(HKT).isoformat(timespec="seconds"),
        "items": sen + gen,
    }
    out = Path(__file__).resolve().parent.parent / "news.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}: {len(sen)} SEN + {len(gen)} general")


if __name__ == "__main__":
    main()
