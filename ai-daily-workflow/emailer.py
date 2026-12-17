"""生成 HTML 日报并通过 Resend 事务邮件服务发送（免 Gmail 应用密码）。

HTML 全部使用内联样式（Gmail 会剥离 <style> 标签），手机端友好。
"""
import html as _html
from datetime import datetime, timezone, timedelta
from urllib.parse import quote

import requests

import config
from fetchers.base import Item

_SECTION_COLORS = {
    "行业动态": "#2563eb",
    "新名词概念": "#d97706",
    "工具干货": "#059669",
    "AI 产品经理视角": "#7c3aed",
}


def _esc(s) -> str:
    return _html.escape(str(s), quote=True)


def _fmt_num(n: int) -> str:
    if n >= 100_000_000:
        return f"{n / 100_000_000:.1f}亿"
    if n >= 10_000:
        return f"{n / 10_000:.1f}万"
    if n >= 1000:
        return f"{n / 1000:.1f}k"
    return str(n)


def _cn_date(now: datetime) -> str:
    cst = now.astimezone(timezone(timedelta(hours=config.TZ_OFFSET_HOURS)))
    return cst.strftime("%Y-%m-%d")


def _card(it: Item) -> str:
    stats = []
    if it.views:
        stats.append(f"👁 {_fmt_num(it.views)}")
    if it.likes:
        stats.append(f"👍 {_fmt_num(it.likes)}")
    if it.points:
        stats.append(f"▲ {_fmt_num(it.points)}")
    if it.comments:
        stats.append(f"💬 {_fmt_num(it.comments)}")
    stats_html = " · ".join(stats) if stats else "—"

    new_badge = ""
    if it.new_terms:
        new_badge = (
            f' <span style="color:#d97706;font-size:12px;">⚠️ 疑似新词：'
            f'{_esc("、".join(it.new_terms[:4]))}</span>'
        )

    author_html = f' · <span style="color:#111827;">{_esc(it.author)}</span>' if it.author else ""

    summary = _esc(it.summary[:140]) if it.summary else ""
    summary_html = (
        f'<div style="font-size:12px;color:#4b5563;margin-top:4px;line-height:1.55;">{summary}</div>'
        if summary else ""
    )

    why_html = ""
    if it.why:
        why_html = (
            f'<div style="font-size:12px;color:#7c3aed;margin-top:3px;line-height:1.5;">'
            f'💡 {_esc(it.why)}</div>'
        )

    search_html = ""
    if it.kind == "bilibili":
        search_html = (
            f'<div style="font-size:12px;margin-top:3px;">'
            f'<a href="https://search.bilibili.com/all?keyword={quote(it.title)}" '
            f'style="color:#059669;text-decoration:none;">🔍 链接被风控打不开？点此用标题搜 B站观看</a></div>'
        )

    return f'''
    <div style="padding:10px 12px;border-bottom:1px solid #eef0f2;">
      <a href="{_esc(it.url)}" style="font-size:14px;font-weight:600;color:#2563eb;text-decoration:none;line-height:1.4;">{_esc(it.title)}</a>
      <div style="font-size:12px;color:#6b7280;margin-top:3px;">
        <span style="color:#111827;font-weight:500;">{_esc(it.source)}</span>{author_html}
        <span style="color:#d1d5db;">·</span> {stats_html}{new_badge}
      </div>
      {summary_html}
      {why_html}
      {search_html}
    </div>'''


def _section(title: str, emoji: str, items: list) -> str:
    if not items:
        return ""
    color = _SECTION_COLORS.get(title, "#2563eb")
    cards = "\n".join(_card(it) for it in items)
    return f'''
    <div style="margin:18px 0 6px;">
      <div style="font-size:15px;font-weight:700;color:#1f2937;padding:8px 12px;border-left:4px solid {color};background:#f9fafb;border-radius:4px;">
        {emoji} {title} <span style="color:#9ca3af;font-weight:400;font-size:12px;">{len(items)}</span>
      </div>
      {cards}
    </div>'''


def build_html(items: list, now: datetime, stats: dict) -> str:
    date_str = _cn_date(now)
    top = items[: config.TOP_HIGHLIGHT]

    groups = {}
    for it in items:
        groups.setdefault(it.category, []).append(it)

    sections = ""
    sections += _section("今日必读", "📌", top)
    for cat in ["行业动态", "新名词概念", "工具干货", "AI 产品经理视角"]:
        # 今日必读已在顶部展示，这里跳过重复展示，但保留在各自分区里会重复；
        # 为简洁：分区里仍展示，用户可快速定位（重复可接受）。
        sections += _section(cat, _emoji(cat), groups.get(cat, []))

    action = config.ACTIONS[now.timetuple().tm_yday % len(config.ACTIONS)]

    # 新词速览：收集所有条目的疑似新词
    term_map = {}
    for it in items:
        for t in it.new_terms:
            term_map.setdefault(t, it.title)
    new_terms_html = ""
    if term_map:
        chips = "".join(
            f'<span style="display:inline-block;background:#fef3c7;color:#92400e;border-radius:4px;padding:2px 8px;margin:3px 6px 3px 0;font-size:12px;">{_esc(t)}</span>'
            for t in term_map
        )
        new_terms_html = f'''
      <div style="margin:12px 0 4px;padding:10px 12px;background:#fffbeb;border:1px solid #fde68a;border-radius:6px;">
        <div style="font-size:13px;font-weight:700;color:#92400e;margin-bottom:6px;">🧠 今日新词速览（疑似，请自行核实）</div>
        {chips}
      </div>'''

    return f'''<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:-apple-system,'PingFang SC','Microsoft YaHei',Segoe UI,Roboto,sans-serif;">
  <div style="max-width:640px;margin:0 auto;background:#ffffff;">
    <div style="background:#111827;color:#ffffff;padding:20px 16px;">
      <div style="font-size:18px;font-weight:700;">📬 AI 信息差日报</div>
      <div style="font-size:13px;color:#9ca3af;margin-top:4px;">{date_str} · 通勤 5 分钟，追上 AI 前沿</div>
    </div>
    <div style="padding:4px 16px 20px;">
      <div style="margin:14px 0 4px;font-size:12px;color:#6b7280;">
        今日抓取 {stats.get("fetched", 0)} 条 → 精选 {stats.get("kept", 0)} 条 · 疑似新词 {stats.get("new_terms", 0)} 个
      </div>
      {new_terms_html}
      {sections}
      <div style="margin-top:20px;padding:12px 14px;background:#fef9ec;border:1px solid #fde68a;border-radius:6px;font-size:13px;color:#92400e;">
        <b>🎯 今日行动（目标：顶尖 AI 产品经理）</b><br>{action}
      </div>
      <div style="margin-top:16px;font-size:11px;color:#9ca3af;line-height:1.6;">
        信源：机器之心 / 量子位 / 36氪 / 少数派 / 虎嗅 / TechCrunch AI / The Verge AI / VentureBeat AI /
        Hacker News / Simon Willison / YouTube 口碑频道 / B站。<br>
        ⚠️ 「疑似新词」为规则启发式识别，请自行核实；互动数据（播放/点赞/评论/HN 分）作为内容口碑的参考。
      </div>
    </div>
  </div>
</body></html>'''


def _emoji(cat: str) -> str:
    return {
        "行业动态": "🔥",
        "新名词概念": "🧠",
        "工具干货": "🛠️",
        "AI 产品经理视角": "👔",
    }.get(cat, "📌")


def send_email(html: str, to_addr: str, api_key: str, now: datetime) -> bool:
    date_str = _cn_date(now)
    subject = f"【AI 信息差日报】{date_str} · 通勤 5 分钟追上 AI 前沿"

    payload = {
        "from": config.RESEND_FROM,
        "to": [to_addr],
        "subject": subject,
        "html": html,
    }
    r = requests.post(
        config.RESEND_API,
        json=payload,
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=30,
    )
    if r.status_code not in (200, 201):
        raise RuntimeError(f"Resend 发送失败: {r.status_code} {r.text}")
    return True
