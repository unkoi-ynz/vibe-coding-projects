"""RSS 抓取：新闻媒体 RSS、YouTube 频道 RSS、Hacker News（Algolia API）。"""
import html as _html
import re
import time
from datetime import datetime, timezone

import feedparser
import requests

import config
from .base import Item

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


def _clean(text) -> str:
    if not text:
        return ""
    text = _TAG_RE.sub(" ", text)
    text = _html.unescape(text)
    return _WS_RE.sub(" ", text).strip()


def _to_dt(parsed):
    if not parsed:
        return None
    try:
        return datetime.fromtimestamp(time.mktime(parsed), tz=timezone.utc)
    except Exception:
        return None


def _int(v) -> int:
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return 0


def _entry_views(entry) -> int:
    ms = entry.get("media_statistics") or entry.get("yt_statistics")
    if isinstance(ms, dict):
        return _int(ms.get("views"))
    if isinstance(ms, str):
        return _int(ms)
    return 0


def _fetch_feed(url):
    """用 requests（带超时）抓取并交给 feedparser 解析，避免无超时挂起。"""
    try:
        r = requests.get(url, headers={"User-Agent": _UA}, timeout=20)
        r.raise_for_status()
        return feedparser.parse(r.content)
    except Exception as e:
        print(f"[feed] 抓取失败 {url}: {e}")
        return None


def fetch_rss_sources() -> list:
    """抓取 config.RSS_SOURCES 里的所有新闻媒体 RSS。单个失败不影响整体。"""
    items = []
    for src in config.RSS_SOURCES:
        feed = _fetch_feed(src["url"])
        if feed is None:
            print(f"[rss] 跳过 {src['name']}")
            continue
        for e in feed.entries:
            title = _clean(e.get("title", ""))
            link = e.get("link", "")
            if not title or not link:
                continue
            published = _to_dt(e.get("published_parsed") or e.get("updated_parsed"))
            summary = _clean(
                e.get("summary") or e.get("description") or e.get("media_description") or ""
            )
            items.append(Item(
                title=title, url=link, source=src["name"], published=published,
                summary=summary, kind="rss", lang=src["lang"], tier=src["tier"],
            ))
    return items


def fetch_youtube() -> list:
    """抓取口碑 YouTube 频道过去 24h 的视频（走频道 RSS，免 API key）。"""
    items = []
    for ch in config.YOUTUBE_CHANNELS:
        url = config.YOUTUBE_RSS.format(channel_id=ch["channel_id"])
        feed = _fetch_feed(url)
        if feed is None:
            print(f"[youtube] 跳过 {ch['name']}")
            continue
        for e in feed.entries:
            title = _clean(e.get("title", ""))
            link = e.get("link", "")
            if not title or not link:
                continue
            published = _to_dt(e.get("published_parsed"))
            summary = _clean(e.get("media_description") or e.get("summary") or "")
            items.append(Item(
                title=title, url=link, source=ch["name"], published=published,
                summary=summary, kind="youtube", lang=ch["lang"], tier=ch["tier"],
                views=_entry_views(e),
            ))
    return items


def fetch_hackernews() -> list:
    """Hacker News：取过去 24h 内与 AI 相关、点赞（points）靠前的帖子。

    points 高 = 社区认可度高，作为「评论区积极反馈」的代理指标。
    """
    items = []
    since = int(time.time()) - config.RECENCY_HOURS * 3600
    params = {
        "query": config.HN_QUERY,
        "tags": "story",
        "numericFilters": f"created_at_i>{since}",
        "hitsPerPage": config.HN_HITS,
    }
    try:
        r = requests.get(config.HN_API, params=params, headers={"User-Agent": _UA}, timeout=20)
        data = r.json()
    except Exception as e:
        print(f"[hn] 抓取失败: {e}")
        return items
    for h in data.get("hits", []):
        title = _clean(h.get("title") or h.get("story_title") or "")
        url = h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}"
        if not title:
            continue
        published = None
        if h.get("created_at"):
            try:
                published = datetime.fromisoformat(h["created_at"].replace("Z", "+00:00"))
            except ValueError:
                published = None
        summary = _clean(h.get("story_text") or "")[:300]
        items.append(Item(
            title=title, url=url, source="Hacker News", published=published,
            summary=summary, kind="hn", lang="en", tier=1.5,
            points=_int(h.get("points")), comments=_int(h.get("num_comments")),
        ))
    return items
