"""每日 AI 信息差日报 —— 编排入口。

用法：
    python main.py             # 抓取 → 筛选 → 发邮件（需环境变量）
    python main.py --dry-run   # 抓取 → 筛选 → 生成本地 preview.html，不发邮件（用于测试）

环境变量：
    RESEND_API_KEY   （Resend API Key，必需）
    TO_ADDRESS       （收件邮箱，默认 your-mail@gmail.com）
    BILIBILI_COOKIE  （可选，B站反爬时用）
    DEEPSEEK_API_KEY （可选，配置后由 DeepSeek 精选+摘要，否则走纯规则）
"""
import os
import sys
from datetime import datetime, timezone

# Windows 控制台默认 GBK，打印含 emoji/生僻字会崩；统一转 UTF-8 输出
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import config
from curate import curate_candidates, diversify
from emailer import build_html, send_email
from fetchers.bilibili import fetch_bilibili
from fetchers.rss import fetch_hackernews, fetch_rss_sources, fetch_youtube
from llm import enhance as llm_enhance


def _count_new_terms(items) -> int:
    return sum(1 for it in items if it.new_terms)


def _apply_llm(candidates: list) -> list:
    """用 DeepSeek 从候选池精选并写回摘要/点评/分类/新词；失败或未配置返回空列表。"""
    enriched = llm_enhance(candidates)
    if not enriched:
        return []
    out = []
    for row in enriched:
        it = row["item"]
        if row.get("summary"):
            it.summary = row["summary"]
        it.why = row.get("why", "")
        if row.get("category") in config.CATEGORY_NAMES:
            it.category = row["category"]
        if row.get("terms"):
            it.new_terms = row["terms"]
        out.append(it)
        if len(out) >= config.LLM_TOP_N:
            break
    return out


def main() -> None:
    dry_run = "--dry-run" in sys.argv
    now = datetime.now(timezone.utc)

    print("== 开始抓取信源 ==")
    items = []
    items += fetch_rss_sources()
    items += fetch_hackernews()
    items += fetch_youtube()
    items += fetch_bilibili()
    print(f"  原始抓取 {len(items)} 条")

    ranked = curate_candidates(items, now)
    use_llm = bool(os.environ.get("DEEPSEEK_API_KEY"))
    if use_llm:
        curated = _apply_llm(ranked)
        if curated:
            print(f"  ✅ 已用 DeepSeek 精选与摘要，最终 {len(curated)} 条")
        else:
            curated = diversify(ranked)
            print(f"  ⚠️ LLM 未生效，回退规则结果 {len(curated)} 条")
    else:
        curated = diversify(ranked)
        print(f"  （未配置 DEEPSEEK_API_KEY，走纯规则）{len(curated)} 条")

    n_terms = _count_new_terms(curated)
    print(f"  筛选后保留 {len(curated)} 条，疑似新词 {n_terms} 个")
    for it in curated:
        print(f"  - [{it.score:5.1f}] [{it.category}] {it.title[:50]}  ({it.source})")

    stats = {"fetched": len(items), "kept": len(curated), "new_terms": n_terms}
    html = build_html(curated, now, stats)

    if dry_run:
        out = os.path.join(os.path.dirname(__file__), "preview.html")
        with open(out, "w", encoding="utf-8") as f:
            f.write(html)
        print(f"\n[dry-run] 已生成预览文件：{out}（浏览器打开即可查看效果）")
        return

    address = os.environ.get("TO_ADDRESS") or "your-mail@gmail.com"
    api_key = os.environ.get("RESEND_API_KEY")
    if not api_key:
        print("\n❌ 缺少环境变量 RESEND_API_KEY，无法发送。"
              "\n   本地测试请先用 `python main.py --dry-run` 预览。")
        sys.exit(1)

    send_email(html, address, api_key, now)
    print(f"\n✅ 日报已发送至 {address}")


if __name__ == "__main__":
    main()
