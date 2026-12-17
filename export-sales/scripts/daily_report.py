"""每日客户线索日报：从 CRM 取 N 条「网站/邮箱/电话」三列齐全的目标国线索 → 导出 Excel → 邮件附件发送。

纯脚本、无网络搜索，供 Windows 计划任务每天 08:00 调用。
品类无关：只依赖 CRM 里的线索数据 + settings.yaml 的 report 配置（收件人/国家/条数）。
"""
import argparse
import sys
from datetime import datetime
from email.header import Header
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (SETTINGS, RULES, ROOT, conn, ensure_schema, valid_email, now_iso, norm_domain)
from send_email import get_mail_config, smtp_connect

# 邮箱来源可信度（复用 sales_rules.yaml；INFERRED 直接跳过，保证「真实有效」）
_SRC_LEVEL = RULES.get("email_source_levels", {})
BLOCKED = tuple(RULES.get("blocked_statuses", ["UNSUBSCRIBED", "INVALID", "NOT_INTERESTED"]))
# 目录/黄页域名（enfsolar/alibaba 等）不是客户真实官网，日报里整条排除
DIRECTORY_DOMAINS = set(RULES.get("directory_domains", []))


def log(msg):
    line = f"[{now_iso()}] {msg}"
    print(line)
    try:
        with open(ROOT / "logs" / "daily_report.log", "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def pick_best_contact(contacts):
    """同一 lead 的多个联系人里：最优非空邮箱 + 第一条非空电话（可能来自不同联系人）。"""
    best_email = None  # (email, level)
    best_phone = None
    for c in contacts:
        em = (c["email"] or "").strip()
        src = (c["email_source"] or "UNKNOWN").upper()
        if em and valid_email(em) and src != "INFERRED":
            lvl = _SRC_LEVEL.get(src, 0)
            if best_email is None or lvl > best_email[1]:
                best_email = (em, lvl)
        if best_phone is None:
            ph = (c["phone"] or "").strip()
            if ph:
                best_phone = ph
    return (best_email[0] if best_email else None), best_phone


def select_leads(con, cfg):
    countries = [c for c in (cfg.get("target_countries") or []) if c]
    count = int(cfg.get("daily_count") or 50)
    if not countries:
        return [], []
    ph = ",".join("?" * len(countries))
    sql = (
        f"SELECT l.id, l.company_name, l.country, l.website, l.grade, l.score "
        f"FROM leads l WHERE l.country IN ({ph}) "
        f"AND l.website IS NOT NULL AND l.website != '' "
        f"AND l.status NOT IN ({','.join('?' * len(BLOCKED))}) "
        f"AND l.id NOT IN (SELECT lead_id FROM daily_report) "
        f"ORDER BY CASE WHEN l.status='NEW' THEN 0 ELSE 1 END, "
        f"l.grade DESC, l.score DESC, l.id"
    )
    rows = con.execute(sql, tuple(countries) + BLOCKED).fetchall()
    if not rows:
        return [], []
    ids = [r["id"] for r in rows]
    qmarks = ",".join("?" * len(ids))
    contacts = con.execute(
        f"SELECT lead_id, email, email_source, phone FROM contacts "
        f"WHERE lead_id IN ({qmarks}) AND (email != '' OR phone != '')"
    , tuple(ids)).fetchall()
    by_lead = {}
    for c in contacts:
        by_lead.setdefault(c["lead_id"], []).append(c)
    # 按国家分组（每个国家内部已按 NEW/等级/评分/ID 排序）
    grouped = {}
    for r in rows:
        email, phone = pick_best_contact(by_lead.get(r["id"], []))
        website = (r["website"] or "").strip()
        if norm_domain(website) in DIRECTORY_DOMAINS:
            continue  # 目录页不算真实官网
        if website and email and phone:  # 严格三列齐全
            grouped.setdefault(r["country"], []).append({
                "id": r["id"], "company": r["company_name"], "country": r["country"],
                "website": website, "email": email, "phone": phone,
            })
    # 轮转取数：每轮每个国家各取 1 条，保证多市场均衡覆盖
    picked = []
    idx = {c: 0 for c in grouped}
    progressed = True
    while len(picked) < count and progressed:
        progressed = False
        for c in countries:
            lst = grouped.get(c, [])
            if idx[c] < len(lst):
                picked.append(lst[idx[c]])
                idx[c] += 1
                progressed = True
                if len(picked) >= count:
                    break
    return picked, rows


def build_message(cfg, to_addr, subject, body, xlsx_path):
    name = cfg.get("SENDER_NAME") or ""
    msg = MIMEMultipart()
    msg["From"] = formataddr((Header(name, "utf-8").encode(), cfg["EMAIL_ADDRESS"])) if name else cfg["EMAIL_ADDRESS"]
    msg["To"] = to_addr
    msg["Subject"] = Header(subject, "utf-8")
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=cfg["EMAIL_ADDRESS"].split("@")[-1])
    msg.attach(MIMEText(body, "plain", "utf-8"))
    if xlsx_path:
        with open(xlsx_path, "rb") as f:
            part = MIMEApplication(f.read(),
                                   _subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        part.add_header("Content-Disposition", "attachment", filename=("utf-8", "", xlsx_path.name))
        msg.attach(part)
    return msg


def run(dry_run=False, limit=None):
    cfg = SETTINGS.get("report", {})
    recipient = cfg.get("recipient") or "your-mail@gmail.com"
    daily = limit if limit else int(cfg.get("daily_count") or 50)
    countries = cfg.get("target_countries") or []
    report_dir = ROOT / (cfg.get("report_dir") or "reports")

    con = ensure_schema()
    picked, all_rows = select_leads(con, {**cfg, "daily_count": daily})

    today = datetime.now().strftime("%Y-%m-%d")
    fname = f"储能客户线索_{today}.xlsx"
    xlsx_path = report_dir / fname

    # 各国分布
    from collections import Counter
    dist = Counter(p["country"] for p in picked)

    dist_lines = "、".join(f"{k} {v} 家" for k, v in sorted(dist.items())) or "无"
    subject = f"储能客户线索 {len(picked)}条 {today}"
    if len(picked) < daily:
        body = (f"今日三列齐全线索 {len(picked)} 条（目标 {daily} 条），分布：{dist_lines}。\n"
                f"池子已偏低，请导入新名单或开 VPN 后补充搜索。")
    else:
        body = f"今日储能客户线索 {len(picked)} 条，分布：{dist_lines}。详见附件 Excel。\n\n（自动化发送，无需回复）"

    if dry_run:
        log(f"[dry-run] 将发送给 {recipient}，{len(picked)} 条，附件 {fname}")
        print(subject)
        print(body)
        for p in picked[:10]:
            print(f"  {p['country']} | {p['website']} | {p['email']} | {p['phone']}")
        if len(picked) > 10:
            print(f"  ... 共 {len(picked)} 条")
        return

    # 真实运行：先导出 Excel，再发邮件，最后标记已发
    if picked:
        from openpyxl import Workbook
        report_dir.mkdir(parents=True, exist_ok=True)
        wb = Workbook()
        ws = wb.active
        ws.title = "客户线索"
        ws.append(["网站", "邮箱", "电话"])
        for p in picked:
            ws.append([p["website"], p["email"], p["phone"]])
        wb.save(xlsx_path)
        log(f"生成 {xlsx_path} 共 {len(picked)} 条")
    else:
        log(f"池子已空，发送提醒邮件到 {recipient}（无附件）")
    cfg_mail = get_mail_config()
    try:
        s = smtp_connect(cfg_mail)
    except Exception as e:
        log(f"SMTP-FAILED: {str(e)[:200]}")
        sys.exit(1)
    try:
        msg = build_message(cfg_mail, recipient, subject, body, xlsx_path if picked else None)
        s.sendmail(cfg_mail["EMAIL_ADDRESS"], [recipient], msg.as_string())
        s.quit()
    except Exception as e:
        log(f"SEND-FAILED: {str(e)[:200]}")
        sys.exit(1)

    if picked:
        now = now_iso()
        for p in picked:
            con.execute("INSERT OR IGNORE INTO daily_report(lead_id, reported_on) VALUES(?,?)",
                        (p["id"], now))
        con.commit()
    log(f"已发送 {len(picked)} 条到 {recipient}")


def main():
    ap = argparse.ArgumentParser(prog="daily_report.py")
    ap.add_argument("--dry-run", action="store_true", help="只预演，不发送、不标记")
    ap.add_argument("--limit", type=int, help="覆盖每日条数（测试用）")
    a = ap.parse_args()
    run(dry_run=a.dry_run, limit=a.limit)


if __name__ == "__main__":
    main()
