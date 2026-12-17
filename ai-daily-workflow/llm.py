"""DeepSeek 接入：用 LLM 做最终精选、中文一句话摘要、AI 产品经理视角点评与新词解释。

设计：规则打分先粗筛出一个候选池（约 LLM_CANDIDATE_POOL 条），DeepSeek 从候选池里挑出
最有价值的 LLM_TOP_N 条，并为每条生成中文摘要 + PM 视角点评 + 分类 + 新词。
无 DEEPSEEK_API_KEY 或调用失败时返回 None，由 main.py 回退到纯规则结果，保证每天都能发。

接口为 OpenAI 兼容格式：https://api.deepseek.com/chat/completions
"""
import json
import os
import re

import requests

import config
from fetchers.base import Item

DEEPSEEK_API = "https://api.deepseek.com/chat/completions"
# deepseek-chat = DeepSeek-V3（快、便宜，适合每日摘要）
# 如需更深推理可换 deepseek-reasoner（更慢、更贵）
DEEPSEEK_MODEL = "deepseek-chat"


def _extract_json(text: str):
    """从模型输出里稳健地抠出 JSON，容忍 ```json 围栏与前后缀说明。"""
    if not text:
        return None
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start = min([i for i in (text.find("["), text.find("{")) if i >= 0], default=-1)
    if start < 0:
        return None
    for end in range(len(text), start, -1):
        try:
            return json.loads(text[start:end])
        except json.JSONDecodeError:
            continue
    return None


def _build_prompt(candidates: list) -> str:
    lines = []
    for i, it in enumerate(candidates):
        stats = []
        if it.views:
            stats.append(f"播放{it.views}")
        if it.likes:
            stats.append(f"赞{it.likes}")
        if it.points:
            stats.append(f"HN赞{it.points}")
        if it.comments:
            stats.append(f"评论{it.comments}")
        stat = " ".join(stats) if stats else ""
        summary = (it.summary or "").strip()[:120]
        lines.append(f"{i}|{it.title}|{it.source}|{it.lang}|{stat}|{summary}")
    items_block = "\n".join(lines)
    return f'''你是资深 AI 产品经理的内容编辑，帮一位立志成为顶尖 AI 产品经理的新手，从以下候选中挑出今日最值得读的内容，并做精炼加工。

候选列表（格式：编号|标题|来源|语言|互动数据|摘要）：
{items_block}

要求：
1. 从候选里挑出 8～10 条最值得看的（宁缺毋滥；明显广告、低质搬运、纯营销软文要剔除）。
2. 兼顾多样性：行业动态、工具干货、新名词概念、AI 产品经理视角四类尽量都有覆盖。
3. 对每条选中项，输出：
   - "i": 候选编号（整数）
   - "summary": 用中文写一句话摘要，点出这条内容的核心信息/结论（≤45字）；英文内容请翻译成中文。
   - "why": 用一句"AI 产品经理视角"点评，讲清这条对做 AI 产品的人为什么值得看、能带来什么启发（≤45字）；不要复述标题，要给判断或增量信息。
   - "category": 从 {json.dumps(config.CATEGORY_NAMES, ensure_ascii=False)} 里选一个最贴切的。
   - "terms": 内容里真正新、值得记住的 AI 概念，最多 3 个，每个 ≤6 字（中文或英文缩写均可）；没有就留空数组。
4. 只输出一个 json 对象（不要任何多余文字、解释或 markdown 代码围栏），格式：
{{"items":[{{"i":0,"summary":"...","why":"...","category":"工具干货","terms":["MCP"]}}]}}
按"值得看程度"从高到低排序，"items" 里放选中项。'''


def enhance(candidates: list):
    """输入规则粗筛后的候选（已按分数降序），返回 LLM 增强后的条目列表。

    返回 list[dict]，每个 dict 含 item/summary/why/category/terms；
    未配置 key、调用失败或解析失败时返回 None（调用方回退纯规则）。
    """
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key:
        return None
    if not candidates:
        return []

    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [{"role": "user", "content": _build_prompt(candidates)}],
        "temperature": 0.3,
        "max_tokens": 2000,
        "response_format": {"type": "json_object"},
    }
    try:
        r = requests.post(
            DEEPSEEK_API,
            json=payload,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=60,
        )
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
    except Exception as e:
        print(f"[llm] DeepSeek 调用失败，回退到规则结果: {e}")
        return None

    parsed = _extract_json(content)
    if isinstance(parsed, dict):
        rows = parsed.get("items")
    elif isinstance(parsed, list):
        rows = parsed
    else:
        rows = None
    if not isinstance(rows, list):
        print("[llm] 未能从返回中解析出 items 数组，回退到规则结果")
        return None

    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            idx = int(row.get("i"))
            it = candidates[idx]
        except (KeyError, ValueError, IndexError, TypeError):
            continue
        out.append({
            "item": it,
            "summary": str(row.get("summary", "")).strip(),
            "why": str(row.get("why", "")).strip(),
            "category": str(row.get("category", "")).strip(),
            "terms": [str(t).strip() for t in (row.get("terms") or [])][:3],
        })
    return out
