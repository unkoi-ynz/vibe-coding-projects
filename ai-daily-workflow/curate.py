"""规则筛选与排序（纯免费、无 LLM）。

流程：时效过滤 → 关键词打分 → 丢弃非 AI 内容 → 去重 → 分类 → 新词检测 → 排序取前 N。
"""
import json
import math
import os
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher

import config
from fetchers.base import Item

_CJK = re.compile(r"[一-鿿]")
_ACRONYM_RE = re.compile(r"\b[A-Z]{2,6}\b")
_AGENT_RE = re.compile(r"\b([A-Za-z][A-Za-z0-9]{0,15})[-\s]?Agent\b")
_MODEL_RE = re.compile(r"([A-Za-z一-鿿]{1,12})模型")

# 常见的大写词/缩写，非 AI 新词，直接排除（避免误报）
_FALSE_ACRONYMS = {
    "THE", "AND", "NEW", "BEST", "TOP", "HOW", "USE", "WHY", "WHAT", "DAY",
    "YOU", "YOUR", "ONE", "TWO", "FOR", "NOW", "BUT", "NOT", "ALL", "YES",
    "NO", "VS", "TV", "PC", "PRO", "MAX", "MIN", "USB", "OLED", "LED", "LCD",
    "GB", "MB", "TB", "KM", "KG", "AM", "PM", "USD", "CNY", "CEO", "CTO",
    "APP", "WEB", "MAC", "USA", "UK", "EU", "DIY", "GIF", "JPG", "PNG",
    "WIFI", "GPS", "4K", "8K", "HD", "UHD", "HDR", "OLED", "DEMO", "VIP",
}


def _load_glossary():
    path = os.path.join(os.path.dirname(__file__), "glossary.json")
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return set(), set()
    acronyms = {a.upper() for a in data.get("known_acronyms", [])}
    terms = {t.lower() for t in data.get("known_terms", [])}
    return acronyms, terms


_KNOWN_ACRONYMS, _KNOWN_TERMS = _load_glossary()


def _compile_kw():
    """预编译 ASCII 关键词为边界正则，CJK 关键词用子串匹配。"""
    compiled = {}
    for group in config.KEYWORDS.values():
        for kw, w in group.items():
            if _CJK.search(kw):
                compiled[kw] = (None, w)
            else:
                compiled[kw] = (re.compile(r"(?<![a-z0-9])" + re.escape(kw.lower()) + r"(?![a-z0-9])"), w)
    return compiled


_KW = _compile_kw()


def _keyword_score(text_lower: str) -> float:
    s = 0.0
    for kw, (rx, w) in _KW.items():
        if rx is None:
            if kw in text_lower:
                s += w
        elif rx.search(text_lower):
            s += w
    return s


def _text_of(it: Item) -> str:
    return f"{it.title} {it.summary}".lower()


def _engagement_bonus(it: Item) -> float:
    v = 0.0
    v += math.log10(it.views + 1) * 0.4
    v += math.log10(it.likes + 1) * 0.3
    v += math.log10(it.comments + 1) * 0.3
    v += math.log10(it.points + 1) * 0.6  # HN 高赞强信号
    return min(v, 5.0)


def _recency_bonus(it: Item, now: datetime) -> float:
    if not it.published:
        return 0.0
    age_h = (now - it.published).total_seconds() / 3600.0
    if age_h < 0:  # 时钟偏差，按最新处理
        return 1.0
    return max(0.0, (config.RECENCY_HOURS - age_h) / config.RECENCY_HOURS)


def _extract_new_terms(it: Item) -> list:
    """启发式新词检测：未知缩写 + X Agent + X 模型。仅供提示，不保证准确。"""
    text = it.title
    found = []
    for m in _ACRONYM_RE.findall(text):
        u = m.upper()
        if u not in _KNOWN_ACRONYMS and u not in _FALSE_ACRONYMS:
            found.append(m)
    for m in _AGENT_RE.findall(text):
        word = m + " Agent"
        if word.lower() not in _KNOWN_TERMS:
            found.append(word)
    for m in _MODEL_RE.findall(text):
        word = m + "模型"
        if word not in _KNOWN_TERMS and not word.startswith("大"):
            found.append(word)
    # 去重且保持顺序
    return list(dict.fromkeys(found))


def _classify(it: Item, text_lower: str, has_new_terms: bool) -> str:
    scores = {}
    for cat, kws in config.CATEGORY_KEYWORDS.items():
        scores[cat] = 0
        for kw in kws:
            if kw in text_lower:
                scores[cat] += 1
    if has_new_terms:
        scores["新名词概念"] += 1
    best = max(scores, key=scores.get)
    if scores[best] == 0:
        return "行业动态"  # 兜底
    return best


def _norm_title(t: str) -> str:
    t = t.lower()
    t = re.sub(r"[\s\W_]+", "", t)
    # 去掉一些常见噪声词
    for noise in ["the", "a", "an", "how", "why", "what", "is", "to", "of", "in", "and"]:
        t = t.replace(noise, "")
    return t


def _dedup(items: list) -> list:
    """标题相似度 > 0.82 视为重复，保留分数更高的一条。"""
    out = []
    for it in sorted(items, key=lambda x: x.score, reverse=True):
        nt = _norm_title(it.title)
        if not nt:
            out.append(it)
            continue
        dup = False
        for e in out:
            if SequenceMatcher(None, nt, _norm_title(e.title)).ratio() > 0.82:
                dup = True
                break
        if not dup:
            out.append(it)
    return out


def diversify(ranked: list) -> list:
    """按来源种类上限挑选，保证新闻/视频/干货都有，避免单一信源霸榜。"""
    picked = []
    counts = {}
    for it in ranked:
        cap = config.KIND_CAPS.get(it.kind, config.TOP_N)
        if counts.get(it.kind, 0) >= cap:
            continue
        picked.append(it)
        counts[it.kind] = counts.get(it.kind, 0) + 1
        if len(picked) >= config.TOP_N:
            break
    return picked


def _score_and_dedup(items: list, now: datetime) -> list:
    """规则粗筛：时效过滤 → 打分丢弃非 AI → 去重 → 按分数降序。"""
    # 1) 时效过滤（保留无发布时间的条目）
    recent = []
    for it in items:
        if it.published is None:
            recent.append(it)
        elif (now - it.published).total_seconds() <= config.RECENCY_HOURS * 3600:
            recent.append(it)

    # 2) 打分 + 丢弃非 AI 内容
    scored = []
    for it in recent:
        tl = _text_of(it)
        it.keyword_score = _keyword_score(tl)
        if it.keyword_score < config.MIN_KEYWORD_SCORE:
            continue
        it.new_terms = _extract_new_terms(it)
        it.category = _classify(it, tl, bool(it.new_terms))
        it.score = (it.tier * it.keyword_score
                    + _engagement_bonus(it)
                    + _recency_bonus(it, now))
        scored.append(it)

    # 3) 去重 + 排序
    deduped = _dedup(scored)
    deduped.sort(key=lambda x: x.score, reverse=True)
    return deduped


def curate_candidates(items: list, now: datetime | None = None, limit: int | None = None) -> list:
    """规则粗筛候选池：返回按分数降序的前 N 条（未做来源多样性上限），供 LLM 精选。"""
    now = now or datetime.now(timezone.utc)
    limit = limit if limit is not None else config.LLM_CANDIDATE_POOL
    return _score_and_dedup(items, now)[:limit]


def curate(items: list, now: datetime | None = None) -> list:
    """纯规则路径：粗筛 + 来源多样性上限，返回最终精选列表（LLM 回退时使用）。"""
    now = now or datetime.now(timezone.utc)
    return diversify(_score_and_dedup(items, now))
