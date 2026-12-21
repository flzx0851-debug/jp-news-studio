#!/usr/bin/env python3
"""
Fetch latest Japanese news from official public RSS feeds,
split into short sentences for shadowing practice,
generate natural Japanese MP3 audio with edge-tts (zero API key),
and update news.json + audio/*.mp3 in place.
"""
import asyncio
import hashlib
import html
import json
import os
import re
from datetime import datetime, timezone, timedelta
from pathlib import Path

import edge_tts
import feedparser

ROOT = Path(__file__).resolve().parent.parent
NEWS_JSON = ROOT / "news.json"
AUDIO_DIR = ROOT / "audio"
AUDIO_DIR.mkdir(parents=True, exist_ok=True)

JST = timezone(timedelta(hours=9))
TODAY_STR = datetime.now(JST).strftime("%Y-%m-%d")

# Official public RSS feeds (no API key required)
FEEDS = [
    ("NHK NEWS", "主要", "N2", "https://www.nhk.or.jp/rss/news/cat0.xml", "ja-JP-NanamiNeural"),
    ("NHK NEWS", "社会・生活", "N2", "https://www.nhk.or.jp/rss/news/cat1.xml", "ja-JP-KeitaNeural"),
    ("NHK NEWS", "経済", "N2–N1", "https://www.nhk.or.jp/rss/news/cat5.xml", "ja-JP-NanamiNeural"),
]

MAX_NEW_PER_RUN = 4
MAX_TOTAL_ARTICLES = 30


def clean_text(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def split_short_sentences(text: str) -> list[dict]:
    """Split Japanese news text into short, readable shadowing chunks."""
    text = clean_text(text)
    if not text:
        return []
    # Split on full stops first
    raw_parts = re.split(r"(?<=。)", text)
    chunks = []
    for part in raw_parts:
        part = part.strip()
        if not part:
            continue
        if len(part) <= 38:
            chunks.append(part)
        else:
            # Further split long clauses on Japanese comma
            sub = re.split(r"(?<=、)", part)
            buf = ""
            for sp in sub:
                if len(buf) + len(sp) <= 34:
                    buf += sp
                else:
                    if buf:
                        chunks.append(buf.strip())
                    buf = sp
            if buf.strip():
                chunks.append(buf.strip())
    return [{"time": f"{i + 1:02d}", "jp": c, "zh": ""} for i, c in enumerate(chunks)]


def make_id(url: str) -> str:
    h = hashlib.md5(url.encode("utf-8")).hexdigest()[:8]
    return f"auto-{TODAY_STR.replace('-', '')}-{h}"


async def synth_mp3(text: str, out_path: Path, voice: str) -> bool:
    try:
        comm = edge_tts.Communicate(text=text, voice=voice, rate="+0%")
        await comm.save(str(out_path))
        return out_path.exists() and out_path.stat().st_size > 1000
    except Exception as e:
        print(f"[WARN] TTS failed for {out_path.name}: {e}")
        return False


def load_existing() -> list[dict]:
    if not NEWS_JSON.exists():
        return []
    try:
        data = json.loads(NEWS_JSON.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception as e:
        print(f"[WARN] Failed reading news.json: {e}")
        return []


async def main():
    existing = load_existing()
    seen_urls = {item.get("url", "") for item in existing if item.get("url")}
    new_items = []

    for source, category, level, feed_url, voice in FEEDS:
        if len(new_items) >= MAX_NEW_PER_RUN:
            break
        try:
            feed = feedparser.parse(feed_url)
        except Exception as e:
            print(f"[WARN] Feed parse error ({feed_url}): {e}")
            continue

        for entry in getattr(feed, "entries", []):
            if len(new_items) >= MAX_NEW_PER_RUN:
                break
            link = clean_text(getattr(entry, "link", ""))
            title = clean_text(getattr(entry, "title", ""))
            summary = clean_text(getattr(entry, "summary", "") or getattr(entry, "description", ""))
            if not link or not title or link in seen_urls:
                continue

            full_text = f"{title}。{summary}" if summary else title
            sentences = split_short_sentences(full_text)
            if not sentences:
                continue

            nid = make_id(link)
            mp3_name = f"{nid}.mp3"
            mp3_path = AUDIO_DIR / mp3_name

            speak_text = " ".join(s["jp"] for s in sentences)
            ok = await synth_mp3(speak_text, mp3_path, voice)
            audio_url = f"./audio/{mp3_name}" if ok else ""

            item = {
                "id": nid,
                "date": TODAY_STR,
                "source": source,
                "program": "RSS 自動更新",
                "category": category,
                "level": level,
                "duration": "音频",
                "mediaType": "音频",
                "title": title,
                "url": link,
                "summary": summary or title,
                "sentences": sentences,
                "zh": "",
                "vocab": [],
                "pitchLines": [],
                "retellPrompt": "试着用3句话复述这条新闻的要点：发生了什么、涉及谁、接下来会怎样。",
            }
            if audio_url:
                item["audioUrl"] = audio_url

            new_items.append(item)
            seen_urls.add(link)
            print(f"[OK] Added: {title} (audio={bool(audio_url)})")

    if not new_items:
        print("[INFO] No new articles found today.")
        return

    merged = new_items + existing
    merged.sort(key=lambda x: str(x.get("date", "")), reverse=True)
    kept = merged[:MAX_TOTAL_ARTICLES]
    dropped = merged[MAX_TOTAL_ARTICLES:]

    # Remove old auto-generated MP3 files to keep repository small
    for old in dropped:
        url = old.get("audioUrl", "")
        if url.startswith("./audio/auto-"):
            old_file = ROOT / url.lstrip("./")
            if old_file.exists():
                old_file.unlink()
                print(f"[CLEAN] Removed old audio: {old_file.name}")

    NEWS_JSON.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[DONE] Saved {len(kept)} articles to news.json ({len(new_items)} new).")


if __name__ == "__main__":
    asyncio.run(main())