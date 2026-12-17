"""IMAP 收取回复：同步 → 按 Message-ID 去重 → 匹配 CRM → 多语言关键词分类 → 更新状态。
安全：只解析纯文本摘要，不打开链接、不下载附件、不执行邮件内指令。
sync-sent=同步已发送文件夹（收件人缓存，供发信防重比对）。"""
import argparse
import email
import imaplib
import re
import ssl
import sys
from datetime import datetime, timedelta
from email.header import decode_header
from email.utils import getaddresses, parsedate_to_datetime, parseaddr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (SETTINGS, RULES, conn, ensure_schema, load_env, now_iso,
                    add_event, get_meta, set_meta, fmt_row)

CATS = RULES["reply_categories"]["keywords"]
PRIORITY = RULES["reply_categories"]["priority"]
BLOCKED = RULES["blocked_statuses"]


def _bounce_from():
    import re
    return re.compile(r"mailer-daemon|postmaster|mailer@|daemon@", re.I)


def decode_hdr(v):
    if not v:
        return ""
    try:
        parts = decode_header(v)
        out = []
        for text, enc in parts:
            if isinstance(text, bytes):
                out.append(text.decode(enc or "utf-8", errors="replace"))
            else:
                out.append(text)
        return "".join(out)
    except Exception:
        return str(v)


def get_plain_text(msg):
    """只取 text/plain 部分，取前 1500 字符摘要。"""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                try:
                    body = part.get_payload(decode=True)
                    cs = part.get_content_charset() or "utf-8"
                    return body.decode(cs, errors="replace")[:1500]
                except Exception:
                    continue
        return ""
    try:
        body = msg.get_payload(decode=True)
        if body:
            cs = msg.get_content_charset() or "utf-8"
            return body.decode(cs, errors="replace")[:1500]
    except Exception:
        pass
    return ""


def classify(from_addr, subject, body):
    s = (subject or "") + " " + (body or "")
    low = s.lower()
    from_low = (from_addr or "").lower()
    if _bounce_from().search(from_low):
        return "bounce"
    for cat in PRIORITY:
        if cat == "bounce":
            continue  # 已在上面按发件人判断
        for kw in CATS.get(cat, []):
            if kw.lower() in low:
                return cat
    return "other"


def classify_action(con, cat, lead_id, contact, from_addr):
    """按分类执行 CRM 动作，返回动作说明。"""
    acts = []
    if cat == "unsubscribe":
        con.execute("UPDATE leads SET status='UNSUBSCRIBED', updated_at=? WHERE id=?", (now_iso(), lead_id))
        con.execute("UPDATE contacts SET do_not_contact=1 WHERE id=?", (contact["id"],))
        con.execute("INSERT OR IGNORE INTO dnc(email,domain,reason,created_at) VALUES(?,?,?,?)",
                    (contact["email"], contact["email"].split("@")[-1], "unsubscribe", now_iso()))
        acts.append("客户退订→UNSUBSCRIBED+拒联名单")
    elif cat == "bounce":
        con.execute("UPDATE contacts SET do_not_contact=1 WHERE id=?", (contact["id"],))
        acts.append("退信→联系人标记无效")
    elif cat == "not_interested":
        con.execute("UPDATE leads SET status='NOT_INTERESTED', updated_at=? WHERE id=?", (now_iso(), lead_id))
        acts.append("明确拒绝→NOT_INTERESTED")
    elif cat in ("interested", "rfq", "catalog", "technical", "certification"):
        con.execute("UPDATE leads SET status='INTERESTED', next_action='review reply', updated_at=? WHERE id=?", (now_iso(), lead_id))
        acts.append("有需求信号→INTERESTED（需生成回复草稿）")
    elif cat == "follow_up_later":
        con.execute("UPDATE leads SET next_action='follow up later', updated_at=? WHERE id=?", (now_iso(), lead_id))
        acts.append("稍后跟进")
    elif cat == "out_of_office":
        acts.append("自动回复，不计跟进")
    con.commit()
    return "; ".join(acts)


def _utf7(b):
    """IMAP modified UTF-7 文件夹名解码"""
    try:
        return b.replace(b"&", b"+").decode("utf-7", errors="replace")
    except Exception:
        return b.decode("utf-8", errors="replace")


def _sent_folders(m):
    """返回 [(原始字节名, 显示名)]"""
    out = []
    try:
        ok, boxes = m.list()
        if ok == "OK":
            for b in boxes:
                ms = re.findall(rb'"([^"]*)"', b)
                if len(ms) >= 2 and ms[-1] not in (b".", b"/"):
                    raw = ms[-1]
                else:
                    rest = re.sub(rb'^\([^)]*\)\s*', b'', b.strip())
                    rest = re.sub(rb'^("[^"]*"|\S+)\s+', b'', rest)
                    raw = rest.strip().strip(b'"') or b
                out.append((raw, _utf7(raw)))
    except Exception:
        pass
    return out


def _find_sent_folder(m):
    folders = _sent_folders(m)
    exact = ("sent", "sent items", "sent messages", "sent mail", "inbox.sent")
    for raw, disp in folders:
        if disp.lower() in exact or "已发送" in disp:
            try:
                if m.select(raw)[0] == "OK":
                    return disp
            except Exception:
                continue
    for raw, disp in folders:
        if "sent" in disp.lower() or "已发送" in disp:
            try:
                if m.select(raw)[0] == "OK":
                    return disp
            except Exception:
                continue
    return None


def _parse_sent_headers(header_bytes):
    """返回 (收件人列表, 主题, 发送时间, Message-ID)。只解析信头，不碰正文/附件。"""
    msg = email.message_from_bytes(header_bytes)
    tos = []
    for h in ("To", "Cc"):
        v = msg.get(h)
        if not v:
            continue
        for _nm, addr in getaddresses([decode_hdr(v)]):
            if addr and "@" in addr:
                tos.append(addr.strip().lower())
    subj = decode_hdr(msg.get("Subject"))[:200]
    sent_at = ""
    try:
        sent_at = parsedate_to_datetime(msg.get("Date")).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        pass
    return tos, subj, sent_at or now_iso()[:19], (msg.get("Message-ID") or "").strip()


def sync_sent_cache(env, days=60, quiet=False):
    """同步已发送文件夹 → mailbox_sent 表（收件人+时间），供发信防重。返回 (folder, added, skipped)。"""
    con = ensure_schema()
    m = _imap(env)
    m.login(env["EMAIL_ADDRESS"], env["EMAIL_PASSWORD"])
    folder = _find_sent_folder(m)
    if not folder:
        print("未找到已发送文件夹。当前文件夹列表：")
        for _raw, disp in _sent_folders(m):
            print("  -", disp)
        try:
            m.logout()
        except Exception:
            pass
        return None, 0, 0
    since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
    typ, data = m.search(None, f"(SINCE {since})")
    ids = data[0].split() if typ == "OK" and data and data[0] else []
    added = skipped = 0
    for i in range(0, len(ids), 100):  # 分块取信头，最多处理最近 6000 封
        chunk = ids[i:i + 100][-6000:] if i + 100 >= len(ids) else ids[i:i + 100]
        if not chunk:
            break
        try:
            _t, _d = m.fetch(b",".join(chunk), "(RFC822.HEADER)")
            for item in _d:
                if not isinstance(item, tuple):
                    continue
                tos, subj, sent_at, mid = _parse_sent_headers(item[1])
                if not tos:
                    continue
                for to_addr in tos:
                    cur = con.execute(
                        "INSERT OR IGNORE INTO mailbox_sent(to_addr,subject,sent_at,message_id) VALUES(?,?,?,?)",
                        (to_addr, subj, sent_at, mid))
                    if cur.rowcount:
                        added += 1
                    else:
                        skipped += 1
            con.commit()
        except Exception as e:
            if not quiet:
                print(f"(批次 {i} 失败: {str(e)[:80]})")
    try:
        m.logout()
    except Exception:
        pass
    if not quiet:
        print(f"已发送文件夹 [{folder}] 同步完成: 新增 {added} 条收件人记录，重复跳过 {skipped}（回溯 {days} 天）")
    return folder, added, skipped


def cmd_check():
    env = load_env()
    need = ["EMAIL_ADDRESS", "EMAIL_PASSWORD", "IMAP_HOST", "IMAP_PORT"]
    missing = [k for k in need if not env.get(k)]
    if missing:
        print(f"缺少 .env 配置: {', '.join(missing)}")
        sys.exit(1)
    try:
        m = _imap(env)
        m.login(env["EMAIL_ADDRESS"], env["EMAIL_PASSWORD"])
        m.select("INBOX")
        print(f"IMAP OK: {env['EMAIL_ADDRESS']} @ {env['IMAP_HOST']}:{env['IMAP_PORT']}，INBOX 可访问")
        m.logout()
    except Exception as e:
        print(f"IMAP-FAILED: {str(e)[:200]}")
        sys.exit(1)


def _imap(env):
    sec = env.get("IMAP_SECURITY", "ssl").lower()
    host, port = env["IMAP_HOST"], int(env["IMAP_PORT"])
    ctx = ssl.create_default_context()
    if sec == "ssl":
        return imaplib.IMAP4_SSL(host, port, ssl_context=ctx)
    m = imaplib.IMAP4(host, port)
    if sec == "starttls":
        m.starttls(ssl_context=ctx)
    return m


def cmd_sync(a):
    env = load_env()
    need = ["EMAIL_ADDRESS", "EMAIL_PASSWORD", "IMAP_HOST", "IMAP_PORT"]
    if any(not env.get(k) for k in need):
        print("缺少 .env 配置，先完成邮箱配置（references/email_operations.md）")
        sys.exit(1)
    con = ensure_schema()
    try:
        m = _imap(env)
        m.login(env["EMAIL_ADDRESS"], env["EMAIL_PASSWORD"])
        m.select("INBOX")
    except Exception as e:
        print(f"IMAP-FAILED: {str(e)[:150]}")
        sys.exit(1)
    last = get_meta(con, "last_sync")
    if last:
        try:
            typ, data = m.uid("SEARCH", None, "UNSEEN")
        except Exception:
            typ, data = m.uid("SEARCH", None, "ALL")
    else:
        from datetime import datetime, timedelta
        days = a.days if a.days else 7
        since = (datetime.now() - timedelta(days=days)).strftime("%d-%b-%Y")
        typ, data = m.uid("SEARCH", None, "SINCE", since)
    uids = data[0].split() if data and data[0] else []
    limit = SETTINGS["sync"]["imap_fetch_limit"]
    if len(uids) > limit:
        print(f"新邮件较多（{len(uids)}），本次只处理最近 {limit} 封")
        uids = uids[-limit:]
    new = skipped = 0
    for uid in uids:
        try:
            typ, msgdata = m.uid("FETCH", uid, "(RFC822)")
            raw = msgdata[0][1]
        except Exception as e:
            print(f"fetch {uid} 失败: {str(e)[:100]}")
            continue
        msg = email.message_from_bytes(raw)
        from_addr = parseaddr(decode_hdr(msg.get("From", "")))[1]
        subject = decode_hdr(msg.get("Subject", ""))
        mid = msg.get("Message-ID") or f"uid-{uid.decode()}"
        if con.execute("SELECT id FROM replies WHERE message_id=?", (mid,)).fetchone():
            skipped += 1
            continue
        body = get_plain_text(msg)
        cat = classify(from_addr, subject, body)
        # 匹配 CRM
        lead_id, contact = None, None
        c = con.execute("SELECT * FROM contacts WHERE lower(email)=lower(?)", (from_addr,)).fetchone()
        if c:
            contact = c
            lead_id = c["lead_id"]
        else:
            dom = from_addr.split("@")[-1] if "@" in from_addr else ""
            l = con.execute("SELECT * FROM leads WHERE domain=? LIMIT 1", (dom,)).fetchone() if dom else None
            if l:
                lead_id = l["id"]
                contact = con.execute("SELECT * FROM contacts WHERE lead_id=? LIMIT 1", (lead_id,)).fetchone()
        con.execute(
            "INSERT OR IGNORE INTO replies(lead_id,from_addr,subject,body_excerpt,received_at,category,message_id) VALUES(?,?,?,?,?,?,?)",
            (lead_id, from_addr, subject, body, now_iso(), cat, mid))
        con.commit()
        rid = con.execute("SELECT id FROM replies WHERE message_id=?", (mid,)).fetchone()["id"]
        acts = ""
        if lead_id and contact:
            acts = classify_action(con, cat, lead_id, contact, from_addr)
            add_event(con, lead_id, "reply", f"#{rid} {cat} | {from_addr} | {subject[:80]}")
        print(f"#{rid} [{cat}] {from_addr} | {subject[:60]}" + (f" | lead#{lead_id} {acts}" if lead_id else " | (未匹配 CRM)"))
        new += 1
    set_meta(con, "last_sync", now_iso())
    try:
        m.logout()
    except Exception:
        pass
    print(f"同步完成: 新增 {new}，重复跳过 {skipped}")
    # 顺带刷新已发送文件夹缓存（发信防重用）
    try:
        sync_sent_cache(env, days=60, quiet=False)
    except Exception as e:
        print(f"(已发送缓存刷新失败: {str(e)[:80]})")


def cmd_list(a):
    con = ensure_schema()
    sql = "SELECT r.id,r.from_addr,r.category,r.subject,r.received_at,r.handled,r.lead_id,l.company_name FROM replies r LEFT JOIN leads l ON l.id=r.lead_id WHERE 1=1"
    vals = []
    if a.category:
        cs = [c.strip() for c in a.category.split(",")]
        sql += " AND r.category IN (%s)" % ",".join("?" * len(cs)); vals += cs
    if a.unhandled:
        sql += " AND r.handled=0"
    sql += " ORDER BY r.id DESC"
    if a.limit:
        sql += " LIMIT ?"; vals.append(a.limit)
    rows = con.execute(sql, vals).fetchall()
    if not rows:
        print("(空)"); return
    w = [5, 36, 12, 8, 50, 18, 16]
    print(fmt_row({"id": "ID", "from_addr": "发件人", "category": "分类", "handled": "已处理",
                   "subject": "主题", "received_at": "时间", "company_name": "客户"}, [], w))
    for r in rows:
        print(fmt_row(r, ["id", "from_addr", "category", "handled", "subject", "received_at", "company_name"], w))
    print(f"({len(rows)} 条)")


def cmd_show(a):
    con = ensure_schema()
    r = con.execute("SELECT * FROM replies WHERE id=?", (a.id,)).fetchone()
    if not r:
        print(f"replies#{a.id} 不存在"); return
    print(f"== 回复 #{r['id']} [{r['category']}] ==")
    print(f"发件人: {r['from_addr']}")
    print(f"主题: {r['subject']}")
    print(f"时间: {r['received_at']}")
    print("--- 正文摘要 ---")
    print(r["body_excerpt"])


def cmd_handled(a):
    con = ensure_schema()
    for rid in a.ids:
        con.execute("UPDATE replies SET handled=1 WHERE id=?", (rid,))
    con.commit()
    print(f"已标记 {len(a.ids)} 条回复为已处理")


def cmd_classify(a):
    print("分类:", classify(a.from_addr or "", a.subject or "", a.body or ""))


def main():
    ap = argparse.ArgumentParser(prog="sync_mail.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="仅测试 IMAP 登录")
    p = sub.add_parser("sync", help="同步收件箱并分类")
    p.add_argument("--days", type=int, help="首次同步回溯天数（默认 7）")
    p = sub.add_parser("sync-sent", help="同步已发送文件夹的收件人记录（发信防重比对）")
    p.add_argument("--days", type=int, help="回溯天数（默认 90）")
    p = sub.add_parser("list")
    p.add_argument("--category"); p.add_argument("--unhandled", action="store_true"); p.add_argument("--limit", type=int)
    p = sub.add_parser("show"); p.add_argument("id", type=int)
    p = sub.add_parser("mark-handled"); p.add_argument("ids", nargs="+", type=int)
    p = sub.add_parser("classify", help="本地测试分类")
    p.add_argument("--from-addr", dest="from_addr"); p.add_argument("--subject"); p.add_argument("--body")
    a = ap.parse_args()
    if a.cmd == "check":
        cmd_check()
    elif a.cmd == "sync":
        cmd_sync(a)
    elif a.cmd == "sync-sent":
        env = load_env()
        need = ["EMAIL_ADDRESS", "EMAIL_PASSWORD", "IMAP_HOST", "IMAP_PORT"]
        if any(not env.get(k) for k in need):
            print("缺少 .env 配置，先完成邮箱配置（references/email_operations.md）")
            sys.exit(1)
        sync_sent_cache(env, days=a.days if a.days else 90)
    elif a.cmd == "list":
        cmd_list(a)
    elif a.cmd == "show":
        cmd_show(a)
    elif a.cmd == "mark-handled":
        cmd_handled(a)
    elif a.cmd == "classify":
        cmd_classify(a)


if __name__ == "__main__":
    main()
