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
from concurrent.futures import ThreadPoolExecutor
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


def truncate(text, limit=150):
    text = re.sub(r"\s+", " ", (text or "")).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def clean_summary(text, title, source):
    text = strip_html(text)
    if source and text.endswith(source):
        text = text[: -len(source)].strip(" -｜|")
    if title and text.startswith(title):
        text = text[len(title):].strip(" -｜|：:")
    if not text or text == title or len(text) < 12:
        return ""
    return truncate(text, 150)


def extract_summary(item):
    """Fetch the article page and extract a <=150-character summary."""
    fallback = truncate(f"摘要暫缺，來源：{item['source']}。撳標題閱讀原文，了解詳情。", 150)
    existing = clean_summary(item.get("summary", ""), item["title"], item["source"])
    if existing:
        return existing
    try:
        req = urllib.request.Request(
            item["url"],
            headers={
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/120 Safari/537.36",
                "Accept-Language": "zh-HK,zh;q=0.9",
            },
        )
        with urllib.request.urlopen(req, timeout=12) as resp:
            raw = resp.read(600_000)
            charset = resp.headers.get_content_charset() or "utf-8"
        page = raw.decode(charset, "replace")
    except Exception:
        return fallback

    candidates = []
    for pattern in (
        r'<meta[^>]+(?:property|name)=["\'](?:og:description|description|twitter:description)["\'][^>]+content=["\']([^"\']+)["\']',
        r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:description|description|twitter:description)["\']',
        r'"description"\s*:\s*"((?:[^"\\]|\\.){20,})"',
    ):
        for match in re.finditer(pattern, page, re.I):
            try:
                candidates.append(json.loads('"' + match.group(1) + '"'))
            except Exception:
                candidates.append(match.group(1))
    page_no_script = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.I | re.S)
    for match in re.finditer(r"<p[^>]*>(.*?)</p>", page_no_script, re.I | re.S):
        text = strip_html(match.group(1))
        if len(text) >= 40:
            candidates.append(text)
            if len(candidates) > 12:
                break
    for cand in candidates:
        summary = clean_summary(cand, item["title"], item["source"])
        if summary:
            return summary
    return fallback


def fetch_feed(query, forced_cat):
    # Bing News RSS provides real description snippets; Google News is fallback.
    plain_query = re.sub(r"\s*when:\S+", "", query).replace("(", "").replace(")", "")
    urls = [
        "https://www.bing.com/news/search?q=" + urllib.parse.quote(plain_query)
        + "&format=rss&cc=HK&setlang=zh-HK",
        "https://news.google.com/rss/search?q=" + urllib.parse.quote(query)
        + "&hl=zh-HK&gl=HK&ceid=HK:zh-Hant",
    ]
    root = None
    last_exc = None
    for rss in urls:
        try:
            req = urllib.request.Request(
                rss, headers={"User-Agent": "Mozilla/5.0 hk-education-news",
                              "Accept-Language": "zh-HK,zh;q=0.9"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                xml_text = resp.read().decode("utf-8", "replace")
            candidate = ET.fromstring(xml_text)
            if list(candidate.iter("item")):
                root = candidate
                break
        except Exception as exc:
            last_exc = exc
    if root is None:
        raise last_exc or RuntimeError("no feed items")
    items = []
    for it in root.iter("item"):
        def txt(tag):
            el = it.find(tag)
            if el is None:
                for child in it:
                    if child.tag.rsplit("}", 1)[-1].lower() == tag.lower():
                        el = child
                        break
            return (el.text or "").strip() if el is not None and el.text else ""

        title, link = txt("title"), txt("link")
        source = txt("source") or txt("Source")
        # Unwrap Bing redirect links to the publisher URL.
        parsed = urllib.parse.urlparse(link)
        qs = urllib.parse.parse_qs(parsed.query)
        if qs.get("url"):
            link = qs["url"][0]
        desc = strip_html(txt("description"))
        if not title or not link:
            continue
        if source and title.endswith(" - " + source):
            title = title[: -(len(source) + 3)].strip()
        desc = truncate(desc, 150)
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

    selected = sen + gen
    with ThreadPoolExecutor(max_workers=8) as pool:
        summaries = list(pool.map(extract_summary, selected))
    for item, summary in zip(selected, summaries):
        item["summary"] = truncate(summary, 150)

    payload = {
        "generated_at": datetime.now(HKT).isoformat(timespec="seconds"),
        "items": sen + gen,
    }
    out = Path(__file__).resolve().parent.parent / "news.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {out}: {len(sen)} SEN + {len(gen)} general")


if __name__ == "__main__":
    main()
