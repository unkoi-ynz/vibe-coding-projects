"""客户官网研究：抓取（多语言 slug 识别）+ 缓存（30 天默认）+ 输出文本供 Claude 阅读。
只抓首页 + 至多 5 个关键页（about/products/brands/projects/contact），命中即止。"""
import argparse
import gzip
import json
import re
import ssl
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SETTINGS, cache_dir, now_iso, norm_domain

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

# 各语言关键页 slug 候选（about/products/brands/projects/contact）
SLUGS = {
    "about": ["about-us", "about", "company", "about-us.html", "about.html", "uber-uns", "ueber-uns",
              "sobre-nosotros", "sobre-nos", "chi-siamo", "a-propos", "who-we-are", "o-nas", "o-nama",
              "quienes-somos", "firma", "unternehmen"],
    "products": ["products", "product", "products.html", "produkte", "productos", "produits", "prodotti",
                 "produkty", "productos.html", "unsere-produkte", "product-range", "sortiment", "assortiment"],
    "brands": ["brands", "brand", "marken", "marcas", "marques", "our-brands", "brands.html", "marki"],
    "projects": ["projects", "project", "references", "referenzen", "referencias", "projets", "progetti",
                 "realisations", "realizacje", "proyectos", "case-studies"],
    "contact": ["contact", "contact-us", "contact.html", "contact-us.html", "kontakt", "contacto",
                "contatti", "contato", "contactez-nous", "contacts", "impressum"],
}


def http_get(url, timeout=20):
    req = urllib.request.Request(url, headers={
        "User-Agent": UA, "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "en-US,en;q=0.9", "Accept-Encoding": "identity"})
    with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
        data = r.read()
        if r.headers.get("Content-Encoding", "").lower() == "gzip":
            data = gzip.decompress(data)
        charset = "utf-8"
        m = re.search(r"charset=([\w-]+)", r.headers.get("Content-Type", ""))
        if m:
            charset = m.group(1)
        return r.status, data, charset, r.geturl()


def extract(html: str, url: str):
    """提取标题、meta、标题行、正文段落、邮箱、电话、站内链接。"""
    def strip(s):
        return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s)).strip()

    title = strip(re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I).group(1)) \
        if re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I) else ""
    meta = strip(re.search(r'<meta[^>]*name=["\']description["\'][^>]*content=["\'](.*?)["\']', html, re.S | re.I).group(1)) \
        if re.search(r'<meta[^>]*name=["\']description["\'][^>]*content=["\'](.*?)["\']', html, re.S | re.I) else ""
    body = re.sub(r"<script.*?</script>|<style.*?</style>|<noscript.*?</noscript>", " ", html, flags=re.S | re.I)
    heads = [strip(h) for h in re.findall(r"<h[12][^>]*>(.*?)</h[12]>", body, re.S | re.I)]
    heads = [h for h in heads if h][:30]
    paras = [strip(p) for p in re.findall(r"<p[^>]*>(.*?)</p>", body, re.S | re.I)]
    paras = [p for p in paras if len(p) > 40]
    text = "\n".join(heads + paras)
    emails = sorted(set(re.findall(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", body)))
    emails = [e for e in emails if not re.search(r"\.(png|jpg|jpeg|gif|svg|webp|css|js|woff2?)$", e) and "sentry" not in e]
    phones = sorted(set(re.findall(r"tel:([+\d][\d()\-\s]{6,})", body, re.I)))[:5]
    links = sorted(set(re.findall(r'href=["\']([^"\']+)["\']', body)))
    return {"url": url, "title": title, "meta": meta, "headings": heads,
            "text": text[:30000], "emails": emails, "phones": phones, "links": links}


def cache_path(url):
    dom = norm_domain(url)
    slug = re.sub(r"[^\w\-]", "_", url.split(dom)[-1] if dom in url else "home")
    return cache_dir() / dom / f"{slug[:60]}.json"


def page_fresh(p: Path):
    if not p.exists():
        return False
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        at = datetime.fromisoformat(d["fetched_at"])
        ttl = SETTINGS["cache_ttl_days"]["website_research"]
        return datetime.now() - at < timedelta(days=ttl)
    except Exception:
        return False


def fetch_page(url, force=False):
    p = cache_path(url)
    if page_fresh(p) and not force:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d, "cache"
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        st, data, charset, final = http_get(url)
        try:
            html = data.decode(charset, errors="replace")
        except LookupError:
            html = data.decode("utf-8", errors="replace")
        if "charset=" in html[:2000]:
            m = re.search(r'charset=["\']?([\w-]+)', html[:2000], re.I)
            if m:
                try:
                    html = data.decode(m.group(1), errors="replace")
                except LookupError:
                    pass
        d = extract(html, final)
        d["fetched_at"] = now_iso()
        d["status"] = st
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return d, "fetched"
    except urllib.error.HTTPError as e:
        d = {"url": url, "error": e.code, "fetched_at": now_iso()}
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return d, f"http-{e.code}"
    except Exception as e:
        d = {"url": url, "error": str(e)[:200], "fetched_at": now_iso()}
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        return d, "error"


def find_matching_link(links, url, category):
    base = norm_domain(url)
    for l in links:
        if not l.startswith("http"):
            continue
        if norm_domain(l) != base:
            continue
        path = re.sub(r"^https?://[^/]+", "", l).strip("/").lower()
        segs = [s for s in path.split("/") if s]
        for cand in SLUGS[category]:
            if cand in segs:
                return l
    return None


def cmd_fetch(a):
    url = a.url if a.url.startswith("http") else "https://" + a.url
    max_pages = a.pages or 6
    d, src = fetch_page(url, a.refresh)
    print(f"[{src}] home: {d.get('title', '')[:70]} | {len(d.get('text', ''))} 字符 | 邮箱 {len(d.get('emails', []))} 个")
    if "error" in d:
        return
    done = 1
    for cat in ["about", "products", "brands", "projects", "contact"]:
        if done >= max_pages:
            break
        link = find_matching_link(d.get("links", []), url, cat)
        if not link:
            continue
        dd, s2 = fetch_page(link, a.refresh)
        if "error" in dd:
            print(f"[{s2}] {cat}: {link} (跳过)")
            continue
        print(f"[{s2}] {cat}: {link} | {len(dd.get('text', ''))} 字符")
        done += 1
    print(f"完成: 共 {done} 页。用 read 子命令读取内容。")


def cmd_read(a):
    url = a.url if a.url.startswith("http") else "https://" + a.url
    chars = a.chars or 6000
    if a.all:
        dom = norm_domain(url)
        files = sorted((cache_dir() / dom).glob("*.json")) if (cache_dir() / dom).exists() else []
    else:
        p = cache_path(url)
        files = [p] if p.exists() else []
    if not files:
        d, src = fetch_page(url)
        print(f"(缓存无记录，已抓取 {src})")
        files = [cache_path(url)]
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        if "error" in d:
            print(f"===== {d['url']} [错误: {d.get('error')}] =====")
            continue
        print(f"===== {d['url']} | {d.get('title', '')} =====")
        if d.get("meta"):
            print("META:", d["meta"][:300])
        txt = d.get("text", "")
        print(txt[:chars] + ("..." if len(txt) > chars else ""))
        if d.get("emails"):
            print("EMAILS:", ", ".join(d["emails"][:10]))
        if d.get("phones"):
            print("PHONES:", ", ".join(d["phones"][:5]))
        print()


def cmd_status(a):
    dom = norm_domain(a.url)
    d = cache_dir() / dom
    if not d.exists():
        print("无缓存记录")
        return
    for f in sorted(d.glob("*.json")):
        data = json.loads(f.read_text(encoding="utf-8"))
        at = data.get("fetched_at", "?")
        err = data.get("error", "")
        print(f"{f.name:40s} {at}  {'错误:' + str(err) if err else 'OK'}")


def cmd_invalidate(a):
    import shutil
    dom = norm_domain(a.url)
    d = cache_dir() / dom
    if d.exists():
        shutil.rmtree(d)
        print(f"已清除 {dom} 缓存")
    else:
        print("无缓存")


def main():
    ap = argparse.ArgumentParser(prog="research_website.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch"); p.add_argument("url"); p.add_argument("--pages", type=int); p.add_argument("--refresh", action="store_true")
    p = sub.add_parser("read"); p.add_argument("url"); p.add_argument("--chars", type=int); p.add_argument("--all", action="store_true")
    p = sub.add_parser("status"); p.add_argument("url")
    p = sub.add_parser("invalidate"); p.add_argument("url")
    a = ap.parse_args()
    if a.cmd == "fetch":
        cmd_fetch(a)
    elif a.cmd == "read":
        cmd_read(a)
    elif a.cmd == "status":
        cmd_status(a)
    elif a.cmd == "invalidate":
        cmd_invalidate(a)


if __name__ == "__main__":
    main()
