"""客户搜索：cn.bing 国际结果（无 API key）。
结果做本地缓存（当天重复查询不重复请求）。搜索失败时明确报错，改用现有名单或用户提供的网站。"""
import argparse
import base64
import hashlib
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SETTINGS, cache_dir, now_iso

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def bing_search(query, n=15, mkt="en-US"):
    q = urllib.parse.quote(query)
    url = f"https://cn.bing.com/search?q={q}&mkt={mkt}&ensearch=1&count={n}"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=25) as r:
        html = r.read().decode("utf-8", errors="replace")
    results = []
    for block in html.split('class="b_algo"')[1:]:
        def clean(s):
            s = re.sub(r"<[^>]+>", "", s)
            import html as H
            return H.unescape(re.sub(r"\s+", " ", s)).strip()

        tm = re.search(r"<h2[^>]*>(.*?)</h2>", block, re.S)
        title = clean(tm.group(1)) if tm else ""
        href = ""
        hm = re.search(r"<a[^>]*href=\"([^\"]+)\"", block)
        if hm:
            href = hm.group(1)
        url_out = ""
        if href and "bing.com/ck/a" not in href and href.startswith("http"):
            url_out = href
        else:
            um = re.search(r"[?&]u=([^&]+)", href)
            if um:
                try:
                    url_out = base64.b64decode(um.group(1) + "==").decode("utf-8", "replace")
                except Exception:
                    url_out = ""
        if not url_out:
            cm = re.search(r"<cite[^>]*>(.*?)</cite>", block, re.S)
            if cm:
                url_out = clean(cm.group(1))
        pm = re.search(r"<p[^>]*>(.*?)</p>", block, re.S)
        snippet = clean(pm.group(1)) if pm else ""
        if title:
            results.append({"title": title, "url": url_out, "snippet": snippet[:200]})
    return results


def search_cache_path(query, mkt):
    h = hashlib.md5(f"{query}|{mkt}".encode()).hexdigest()[:16]
    return cache_dir() / "search" / f"{h}.json"


def cmd_web(a):
    query = " ".join(a.query)
    mkt = a.mkt or "en-US"
    n = a.n or 15
    p = search_cache_path(query, mkt)
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            if d.get("date") == datetime.now().strftime("%Y-%m-%d"):
                print(f"(当日缓存 {len(d['results'])} 条，--refresh 强制重搜)")
                print_results(d["results"])
                return
        except Exception:
            pass
    try:
        results = bing_search(query, n, mkt)
    except Exception as e:
        print(f"SEARCH-FAILED: 搜索引擎不可用（{str(e)[:120]}）。")
        print("原因通常是当前网络无法访问国际搜索引擎（Google/DDG/Bing 国际版）。")
        print("替代方案：1) 导入现有客户名单 2) 用户提供的网站/展会名录 3) 设置代理环境变量")
        print("（HTTPS_PROXY，如开启 VPN/代理后搜索自动恢复可用）")
        sys.exit(1)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"date": datetime.now().strftime("%Y-%m-%d"), "query": query,
                             "results": results}, ensure_ascii=False), encoding="utf-8")
    print(f"共 {len(results)} 条（{query}）")
    print_results(results)


def print_results(results):
    for i, r in enumerate(results, 1):
        print(f"{i}. {r['title'][:80]}")
        if r["url"]:
            print(f"   {r['url'][:110]}")
        if r["snippet"]:
            print(f"   {r['snippet'][:160]}")


def main():
    ap = argparse.ArgumentParser(prog="search_leads.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("web", help="关键词搜索（可多词并列）")
    p.add_argument("query", nargs="+")
    p.add_argument("--n", type=int, default=15)
    p.add_argument("--mkt", default="en-US", help="Bing 市场码，如 de-DE / fr-FR / en-GB")
    p.add_argument("--refresh", action="store_true")
    a = ap.parse_args()
    if a.cmd == "web":
        cmd_web(a)


if __name__ == "__main__":
    main()
