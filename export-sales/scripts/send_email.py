"""SMTP 发送（只发 APPROVED 草稿）。
check=仅测试登录；send=发送并记录；dry-run=预演不发送。
内置：拒联/状态/重复/频率/日限量检查、UTF-8、纯文本+HTML 双格式、失败重试开关。"""
import argparse
import html as H
import imaplib
import smtplib
import ssl
import sys
import time
from datetime import datetime
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SETTINGS, RULES, conn, ensure_schema, load_env, valid_email, now_iso, add_event, fmt_row

BLOCKED = RULES["blocked_statuses"]


def get_mail_config():
    env = load_env()
    need = ["EMAIL_ADDRESS", "EMAIL_PASSWORD", "SMTP_HOST", "SMTP_PORT", "IMAP_HOST", "IMAP_PORT"]
    missing = [k for k in need if not env.get(k)]
    if missing:
        print(f"缺少 .env 配置: {', '.join(missing)}")
        print("请复制 .env.example 为 .env 并填写（见 references/email_operations.md）")
        sys.exit(1)
    env.setdefault("SMTP_SECURITY", "ssl")
    env.setdefault("SENDER_NAME", "")
    return env


def smtp_connect(cfg):
    sec = cfg["SMTP_SECURITY"].lower()
    host, port = cfg["SMTP_HOST"], int(cfg["SMTP_PORT"])
    ctx = ssl.create_default_context()
    if sec == "ssl":
        s = smtplib.SMTP_SSL(host, port, timeout=30, context=ctx)
    elif sec == "starttls":
        s = smtplib.SMTP(host, port, timeout=30)
        s.starttls(context=ctx)
    else:
        s = smtplib.SMTP(host, port, timeout=30)
    s.login(cfg["EMAIL_ADDRESS"], cfg["EMAIL_PASSWORD"])
    return s


def imap_connect(cfg):
    """登录 IMAP，仅用于把已发邮件追加到已发送文件夹。"""
    sec = (cfg.get("IMAP_SECURITY") or "ssl").lower()
    host, port = cfg["IMAP_HOST"], int(cfg["IMAP_PORT"])
    ctx = ssl.create_default_context()
    if sec == "ssl":
        m = imaplib.IMAP4_SSL(host, port, timeout=30, ssl_context=ctx)
    else:
        m = imaplib.IMAP4(host, port, timeout=30)
        if sec == "starttls":
            m.starttls(ssl_context=ctx)
    m.login(cfg["EMAIL_ADDRESS"], cfg["EMAIL_PASSWORD"])
    return m


def find_sent_folder(m):
    """返回可用于 APPEND 的已发送文件夹名，找不到返回 None。"""
    try:
        from sync_mail import _sent_folders
        folders = _sent_folders(m)
    except Exception:
        folders = []
    exact = ("sent", "sent items", "sent messages", "sent mail", "inbox.sent")
    for raw, disp in folders:
        if disp.lower() in exact or "已发送" in disp:
            return raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
    for raw, disp in folders:
        if "sent" in disp.lower() or "已发送" in disp:
            return raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else str(raw)
    return None


def archive_to_sent(m, folder, msg):
    """APPEND 到已发送文件夹。返回 (ok, 说明)。"""
    try:
        typ, data = m.append(folder, "(\\Seen)", imaplib.Time2Internaldate(time.time()), msg.as_bytes())
        detail = data[0].decode("utf-8", errors="replace") if data and isinstance(data[0], bytes) else ""
        return typ == "OK", detail
    except Exception as ex:
        return False, str(ex)[:160]


def build_message(cfg, to_addr, subject, body):
    name = cfg.get("SENDER_NAME") or ""
    msg = MIMEMultipart("alternative")
    msg["From"] = formataddr((Header(name, "utf-8").encode(), cfg["EMAIL_ADDRESS"])) if name else cfg["EMAIL_ADDRESS"]
    msg["To"] = to_addr
    msg["Subject"] = Header(subject, "utf-8")
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=cfg["EMAIL_ADDRESS"].split("@")[-1])
    msg["X-Mailer"] = "QH-export-sales/1.0"
    plain = MIMEText(body, "plain", "utf-8")
    paras = "".join(f"<p>{H.escape(p)}</p>" for p in body.split("\n\n") if p.strip())
    hbody = (f'<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#222;">'
             f'{paras.replace("\n", "<br>")}</div>')
    msg.attach(plain)
    msg.attach(MIMEText(hbody, "html", "utf-8"))
    return msg


def send_guards(con, e, cfg):
    """返回 (ok, msg)。"""
    lead = con.execute("SELECT * FROM leads WHERE id=?", (e["lead_id"],)).fetchone()
    contact = con.execute("SELECT * FROM contacts WHERE id=?", (e["contact_id"],)).fetchone()
    if not lead or not contact:
        return False, "lead/contact 已删除"
    if lead["status"] in BLOCKED:
        return False, f"客户状态 {lead['status']}"
    if contact["do_not_contact"]:
        return False, "联系人拒联"
    if not valid_email(contact["email"]):
        return False, "邮箱无效"
    if contact["email_source"] == "INFERRED":
        return False, "推测邮箱禁止发送"
    hit = con.execute("SELECT id FROM dnc WHERE email=? OR (domain!='' AND domain=?)",
                      (contact["email"], contact["email"].split("@")[-1])).fetchone()
    if hit:
        return False, f"拒联名单 dnc#{hit['id']}"
    days = SETTINGS["email"]["resend_block_days"]
    dup = con.execute(
        """SELECT id FROM emails WHERE lead_id=? AND contact_id=? AND kind=? AND status='SENT'
           AND sent_at >= datetime('now', ?)""",
        (e["lead_id"], e["contact_id"], e["kind"], f"-{days} days")).fetchone()
    if dup:
        return False, f"{days} 天内已发送过同类邮件（emails#{dup['id']}）"
    # 邮箱级防重：同一邮箱（跨客户/跨联系人）N 天内已发过即拦
    em = contact["email"].strip().lower()
    dup2 = con.execute(
        """SELECT e.id FROM emails e JOIN contacts c ON c.id=e.contact_id
           WHERE lower(c.email)=? AND e.status='SENT' AND e.sent_at >= datetime('now', ?)""",
        (em, f"-{days} days")).fetchone()
    if dup2:
        return False, f"{days} 天内已向该邮箱发送过邮件（emails#{dup2['id']}）"
    # 域名级防重：同企业域名（排除公共邮箱域）N 天内已发过即拦
    dom = em.split("@")[-1]
    PUBLIC_DOMAINS = {"gmail.com", "googlemail.com", "yahoo.com", "hotmail.com", "outlook.com",
                      "live.com", "msn.com", "aol.com", "icloud.com", "163.com", "126.com",
                      "qq.com", "yeah.net", "sina.com", "foxmail.com", "mail.ru", "proton.me",
                      "protonmail.com", "zoho.com", "gmx.de", "gmx.net", "web.de", "t-online.de",
                      "interia.pl", "wp.pl", "o2.pl", "onet.pl", "gmail.vn", "gmail.ru", "gmail.com.vn"}
    if dom and dom not in PUBLIC_DOMAINS:
        dup3 = con.execute(
            """SELECT e.id FROM emails e JOIN contacts c ON c.id=e.contact_id
               WHERE lower(c.email) LIKE '%@'||? AND e.status='SENT' AND e.sent_at >= datetime('now', ?)""",
            (dom, f"-{days} days")).fetchone()
        if dup3:
            return False, f"{days} 天内已向该域名({dom})发送过邮件（emails#{dup3['id']}）"
        dup4 = con.execute(
            """SELECT e.id FROM emails e JOIN leads l ON l.id=e.lead_id
               WHERE l.domain=? AND e.status='SENT' AND e.sent_at >= datetime('now', ?)""",
            (dom, f"-{days} days")).fetchone()
        if dup4:
            return False, f"{days} 天内已向该域名客户({dom})发送过邮件（emails#{dup4['id']}）"
    # 邮箱账号发件记录防重：手动发送/其他渠道发送也会记录在已发送文件夹缓存里
    hit5 = con.execute(
        "SELECT id FROM mailbox_sent WHERE lower(to_addr)=? AND sent_at >= datetime('now', ?) LIMIT 1",
        (em, f"-{days} days")).fetchone()
    if hit5:
        return False, f"邮箱发件记录显示 {days} 天内已给该邮箱发过邮件（mailbox_sent#{hit5['id']}）"
    if dom and dom not in PUBLIC_DOMAINS:
        hit6 = con.execute(
            "SELECT id FROM mailbox_sent WHERE lower(to_addr) LIKE '%@'||? AND sent_at >= datetime('now', ?) LIMIT 1",
            (dom, f"-{days} days")).fetchone()
        if hit6:
            return False, f"邮箱发件记录显示 {days} 天内已给该域名({dom})发过邮件（mailbox_sent#{hit6['id']}）"
    today = datetime.now().strftime("%Y-%m-%d")
    sent_today = con.execute("SELECT COUNT(*) c FROM emails WHERE status='SENT' AND sent_at LIKE ?",
                             (today + "%",)).fetchone()["c"]
    if sent_today >= SETTINGS["send"]["daily_limit"]:
        return False, f"已达今日发送上限 {SETTINGS['send']['daily_limit']}"
    return True, ""


def cmd_check():
    cfg = get_mail_config()
    try:
        s = smtp_connect(cfg)
        print(f"SMTP OK: 已登录 {cfg['EMAIL_ADDRESS']} @ {cfg['SMTP_HOST']}:{cfg['SMTP_PORT']}（未发送任何邮件）")
        s.quit()
    except Exception as e:
        print(f"SMTP-FAILED: {str(e)[:200]}")
        print("提示: 检查授权码（非登录密码）、端口与加密方式")
        sys.exit(1)


def cmd_send(a):
    cfg = get_mail_config()
    con = ensure_schema()
    # 发前刷新邮箱已发送文件夹缓存（最近7天），防止与手动发送撞车
    try:
        from sync_mail import sync_sent_cache
        sync_sent_cache(cfg, days=7, quiet=True)
    except Exception as e:
        print(f"(发件缓存刷新失败，继续使用现有缓存: {str(e)[:80]})")
    if a.all_approved:
        rows = con.execute("SELECT * FROM emails WHERE status='APPROVED' ORDER BY id").fetchall()
    else:
        ids = a.ids or []
        rows = [con.execute("SELECT * FROM emails WHERE id=?", (i,)).fetchone() for i in ids]
        rows = [r for r in rows if r]
    if not rows:
        print("没有待发送邮件（需先 approve）")
        return
    bad_status = [r for r in rows if r["status"] != "APPROVED"]
    if bad_status:
        print(f"REJECT: {len(bad_status)} 封不是 APPROVED 状态，已整体中止（只允许发 APPROVED）")
        return
    if a.dry_run:
        print("== 预演（不发送）==")
        for e in rows:
            lead = con.execute("SELECT company_name FROM leads WHERE id=?", (e["lead_id"],)).fetchone()
            contact = con.execute("SELECT email FROM contacts WHERE id=?", (e["contact_id"],)).fetchone()
            ok, msg = send_guards(con, e, cfg)
            print(f"#{e['id']} {lead['company_name'][:22]} -> {contact['email']} | {'OK' if ok else 'BLOCKED: ' + msg}")
        return
    # 真实发送
    try:
        s = smtp_connect(cfg)
    except Exception as e:
        print(f"SMTP-FAILED: 登录失败，整体中止（{str(e)[:150]}）")
        sys.exit(1)
    imap = None
    sent_folder = None
    if SETTINGS["email"].get("archive_sent", True):
        try:
            imap = imap_connect(cfg)
            sent_folder = find_sent_folder(imap)
            if sent_folder:
                print(f"已连接 IMAP，发送后自动存入 [{sent_folder}]")
            else:
                print("(未找到已发送文件夹，发送继续，但不存档)")
        except Exception as e:
            print(f"(IMAP 连接失败，发送继续，但不存档: {str(e)[:120]})")
            imap = None
    results = []
    for i, e in enumerate(rows):
        lead = con.execute("SELECT company_name, status FROM leads WHERE id=?", (e["lead_id"],)).fetchone()
        contact = con.execute("SELECT email FROM contacts WHERE id=?", (e["contact_id"],)).fetchone()
        ok, msg = send_guards(con, e, cfg)
        if not ok:
            results.append((e["id"], lead["company_name"], contact["email"], "SKIP", msg))
            continue
        try:
            m = build_message(cfg, contact["email"], e["subject"], e["body"])
            s.sendmail(cfg["EMAIL_ADDRESS"], [contact["email"]], m.as_string())
            sent_at = now_iso()
            con.execute("UPDATE emails SET status='SENT', sent_at=?, message_id=? WHERE id=?",
                        (sent_at, m["Message-ID"], e["id"]))
            if lead["status"] not in BLOCKED:
                con.execute("UPDATE leads SET status='SENT', updated_at=? WHERE id=?", (now_iso(), e["lead_id"]))
            con.execute("INSERT OR IGNORE INTO mailbox_sent(to_addr,subject,sent_at,message_id) VALUES(?,?,?,?)",
                        (contact["email"].strip().lower(), e["subject"], sent_at.replace("T", " "), m["Message-ID"]))
            add_event(con, e["lead_id"], "email_sent", f"emails#{e['id']} -> {contact['email']}")
            if imap and sent_folder:
                archived, detail = archive_to_sent(imap, sent_folder, m)
                if archived:
                    add_event(con, e["lead_id"], "email_archived", f"emails#{e['id']} -> {sent_folder}")
                else:
                    print(f"[ARCHIVE-FAILED emails#{e['id']}] {detail}")
                    add_event(con, e["lead_id"], "email_archive_failed", f"emails#{e['id']}: {detail[:120]}")
            con.commit()
            results.append((e["id"], lead["company_name"], contact["email"], "SENT", ""))
        except Exception as ex:
            import traceback
            tb = traceback.format_exc()
            con.execute("UPDATE emails SET status='FAILED', error=? WHERE id=?",
                        (str(ex)[:200] + " | " + tb[-400:], e["id"]))
            add_event(con, e["lead_id"], "email_failed", f"emails#{e['id']}: {str(ex)[:150]}")
            con.commit()
            results.append((e["id"], lead["company_name"], contact["email"], "FAILED", str(ex)[:100]))
            print(f"[DEBUG emails#{e['id']}] {tb[-500:]}")
        if i < len(rows) - 1:
            time.sleep(SETTINGS["send"]["rate_limit_seconds"])
    try:
        s.quit()
    except Exception:
        pass
    if imap:
        try:
            imap.logout()
        except Exception:
            pass
    w = [5, 24, 34, 7, 40]
    cols = ["id", "company_name", "email", "status", "error"]
    print(fmt_row({"id": "ID", "company_name": "客户", "email": "收件人", "status": "结果", "error": "说明"}, cols, w))
    for r in results:
        print(fmt_row({"id": r[0], "company_name": r[1], "email": r[2], "status": r[3], "error": r[4]}, cols, w))
    sent = sum(1 for r in results if r[3] == "SENT")
    print(f"结果: 成功 {sent}，跳过/失败 {len(results) - sent}。SMTP 接受≠对方已读，以回复为准。")


def main():
    ap = argparse.ArgumentParser(prog="send_email.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check", help="仅测试 SMTP 登录")
    p = sub.add_parser("send", help="发送 APPROVED 邮件")
    p.add_argument("ids", nargs="*", type=int)
    p.add_argument("--all-approved", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    if a.cmd == "check":
        cmd_check()
    elif a.cmd == "send":
        cmd_send(a)


if __name__ == "__main__":
    main()
