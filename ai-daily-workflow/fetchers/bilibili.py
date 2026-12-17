"""B站搜索抓取：用公开搜索接口按关键词取最新视频。

注意：B站接口可能有反爬。若返回 code != 0 会打印原因并优雅跳过（不影响整体）。
可选环境变量 BILIBILI_COOKIE：登录后复制浏览器 Cookie，可提高成功率。
"""
import os
import re
import time
from datetime import datetime, timezone

import requests

import config
from .base import Item

_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
_EM_RE = re.compile(r"</?em[^>]*>")


def fetch_bilibili() -> list:
    items = []
    session = requests.Session()
    session.headers.update({"User-Agent": _UA, "Referer": "https://www.bilibili.com/"})
    cookie = os.environ.get("BILIBILI_COOKIE")
    if cookie:
        session.headers["Cookie"] = cookie
    else:
        # 预热：先访问首页拿到 buvid3，否则搜索接口会被风控拦截
        try:
            session.get("https://www.bilibili.com/", timeout=10)
        except Exception:
            pass

    seen = set()
    for kw in config.BILIBILI_KEYWORDS:
        params = {"search_type": "video", "keyword": kw, "order": "pubdate", "page": 1}
        try:
            r = session.get(config.BILIBILI_API, params=params, timeout=15)
            data = r.json()
        except Exception as e:
            print(f"[bilibili] 关键词「{kw}」抓取失败: {e}")
            continue
        if data.get("code") != 0:
            print(f"[bilibili] 关键词「{kw}」返回 code={data.get('code')} msg={data.get('message')}")
            continue
        results = (data.get("data") or {}).get("result") or []
        time.sleep(1.2)  # 降低请求频率，减少触发风控的概率
        for v in results:
            bvid = v.get("bvid")
            if not bvid or bvid in seen:
                continue
            seen.add(bvid)
            title = _EM_RE.sub("", v.get("title", "") or "").strip()
            if not title:
                continue
            published = None
            if v.get("pubdate"):
                published = datetime.fromtimestamp(int(v["pubdate"]), tz=timezone.utc)
            summary = _EM_RE.sub("", v.get("description", "") or "").strip()[:300]
            author = _EM_RE.sub("", v.get("author", "") or "").strip()
            items.append(Item(
                title=title,
                url=f"https://www.bilibili.com/video/{bvid}",
                source=f"B站·{kw}",
                published=published,
                summary=summary,
                kind="bilibili",
                lang="zh",
                tier=1.0,
                author=author,
                views=int(v.get("play") or 0),
                likes=int(v.get("like") or 0),
                comments=int(v.get("video_review") or 0),
            ))
    return items
