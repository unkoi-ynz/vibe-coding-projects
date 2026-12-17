"""开发信草稿生成与审批：
draft（校验+入库 DRAFT）→ show（给用户看）→ approve（用户批准）→ send_email.py 发送。
校验项：拒联名单、客户状态、禁用夸大词、重复发送、正文长度告警。"""
import argparse
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (SETTINGS, RULES, conn, ensure_schema, valid_email, now_iso,
                    add_event, fmt_row)

BLOCKED = RULES["blocked_statuses"]
BANNED = RULES["banned_claims"]


def banned_scan(text):
    low = (text or "").lower()
    for b in BANNED:
        if b.lower() in low:
            return b
    return None


def validate_draft(con, item):
    """返回 (ok, msg)。"""
    lid = item.get("lead_id")
    lead = con.execute("SELECT * FROM leads WHERE id=?", (lid,)).fetchone() if lid else None
    if not lead:
        return False, "lead_id 不存在"
    if lead["status"] in BLOCKED:
        return False, f"客户状态 {lead['status']} 禁止发送"
    cid = item.get("contact_id")
    contact = con.execute("SELECT * FROM contacts WHERE id=?", (cid,)).fetchone() if cid else None
    if not contact:
        return False, "contact_id 不存在（先 crm.py contact-add）"
    if contact["do_not_contact"]:
        return False, "联系人在拒联名单"
    if not valid_email(contact["email"]):
        return False, f"邮箱无效: {contact['email']}"
    if contact["email_source"] == "INFERRED":
        return False, "INFERRED 推测邮箱禁止发送"
    dnc_hit = con.execute("SELECT id FROM dnc WHERE email=? OR (domain!='' AND domain=?)",
                          (contact["email"], contact["email"].split("@")[-1])).fetchone()
    if dnc_hit:
        return False, f"命中拒联名单 (dnc#{dnc_hit['id']})"
    subject = (item.get("subject") or "").strip()
    body = (item.get("body") or "").strip()
    if not subject or not body:
        return False, "subject/body 不能为空"
    hit = banned_scan(subject) or banned_scan(body)
    if hit:
        return False, f"命中禁用夸大词: '{hit}'（改写后重试）"
    kind = item.get("kind") or "outreach"
    days = SETTINGS["email"]["resend_block_days"]
    since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    dup = con.execute(
        "SELECT id FROM emails WHERE lead_id=? AND contact_id=? AND kind=? AND subject=? AND created_at>?",
        (lid, cid, kind, subject, since)).fetchone()
    if dup:
        return False, f"重复草稿（emails#{dup['id']}，{days} 天内同主题同客户）"
    return True, ""


def word_warn(item):
    words = len(re.findall(r"\w+", item.get("body") or ""))
    mx, mn = SETTINGS["email"]["max_words"], SETTINGS["email"]["min_words"]
    if words > mx:
        return f"WARN: 正文 {words} 词 > {mx}（建议精简）"
    if words < mn:
        return f"WARN: 正文 {words} 词 < {mn}（信息量偏少）"
    return ""


def cmd_draft(a):
    con = ensure_schema()
    if a.file:
        batch = json.loads(Path(a.file).read_text(encoding="utf-8"))
        items = batch.get("items", batch if isinstance(batch, list) else [])
    else:
        items = [json.loads(a.json)]
    ok = fail = 0
    for item in items:
        passed, msg = validate_draft(con, item)
        if not passed:
            print(f"REJECT lead#{item.get('lead_id')}: {msg}")
            fail += 1
            continue
        lead = con.execute("SELECT company_name FROM leads WHERE id=?", (item["lead_id"],)).fetchone()
        con.execute(
            """INSERT INTO emails(lead_id,contact_id,kind,language,subject,body,body_cn,
               personalization,fact_check,status,created_at) VALUES(?,?,?,?,?,?,?,?,?,'DRAFT',?)""",
            (item["lead_id"], item["contact_id"], item.get("kind") or "outreach",
             item.get("language") or "", item["subject"].strip(), item["body"].strip(),
             item.get("body_cn") or "", item.get("personalization") or "",
             json.dumps(item.get("fact_check") or {}, ensure_ascii=False), now_iso()))
        con.commit()
        eid = con.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        w = word_warn(item)
        print(f"DRAFT #{eid} {lead['company_name'][:24]} | {item['subject'][:50]} | {item.get('language','')}"
              + (f" | {w}" if w else ""))
        ok += 1
    print(f"结果: 保存 {ok}，拒绝 {fail}。用户批准后 approve，再 send_email.py 发送。")


def cmd_show(a):
    con = ensure_schema()
    e = con.execute("SELECT * FROM emails WHERE id=?", (a.id,)).fetchone()
    if not e:
        print(f"emails#{a.id} 不存在"); return
    lead = con.execute("SELECT * FROM leads WHERE id=?", (e["lead_id"],)).fetchone()
    contact = con.execute("SELECT * FROM contacts WHERE id=?", (e["contact_id"],)).fetchone()
    print(f"== 邮件 #{e['id']} [{e['status']}] {e['kind']} ==")
    print(f"客户: #{lead['id']} {lead['company_name']} ({lead['country'] or '?'}, grade={lead['grade']}, {lead['status']})")
    print(f"收件人: {contact['name'] or ''} <{contact['email']}> (src={contact['email_source']})")
    print(f"语言: {e['language']}")
    print(f"主题: {e['subject']}")
    print("--- 正文 ---")
    print(e["body"])
    if e["body_cn"]:
        print("--- 中文对照 ---")
        print(e["body_cn"])
    if e["personalization"]:
        print(f"个性化依据: {e['personalization']}")
    if e["fact_check"]:
        print(f"事实核查: {e['fact_check']}")
    if e["sent_at"]:
        print(f"已发送: {e['sent_at']} (message_id={e['message_id']})")
    if e["error"]:
        print(f"错误: {e['error']}")


def cmd_list(a):
    con = ensure_schema()
    sql = """SELECT e.id,e.lead_id,l.company_name,l.country,l.grade,e.kind,e.language,e.status,e.subject
             FROM emails e LEFT JOIN leads l ON l.id=e.lead_id WHERE 1=1"""
    vals = []
    if a.status:
        ss = [s.strip().upper() for s in a.status.split(",")]
        sql += " AND e.status IN (%s)" % ",".join("?" * len(ss)); vals += ss
    if a.country:
        sql += " AND l.country LIKE ?"; vals.append(f"%{a.country}%")
    if a.grade:
        gs = [g.strip().upper() for g in a.grade.split(",")]
        sql += " AND l.grade IN (%s)" % ",".join("?" * len(gs)); vals += gs
    sql += " ORDER BY e.id"
    if a.limit:
        sql += " LIMIT ?"; vals.append(a.limit)
    rows = con.execute(sql, vals).fetchall()
    if not rows:
        print("(空)"); return
    w = [5, 5, 26, 10, 5, 10, 5, 7, 44]
    print(fmt_row({"id": "ID", "lead_id": "LID", "company_name": "客户", "country": "国家", "grade": "级",
                   "kind": "类型", "language": "语言", "status": "状态", "subject": "主题"}, [], w))
    for r in rows:
        print(fmt_row(r, ["id", "lead_id", "company_name", "country", "grade", "kind", "language", "status", "subject"], w))
    print(f"({len(rows)} 条)")


def cmd_approve(a):
    con = ensure_schema()
    ids = a.ids or []
    if a.all_draft:
        ids = [r["id"] for r in con.execute("SELECT id FROM emails WHERE status='DRAFT'").fetchall()]
    for eid in ids:
        con.execute("UPDATE emails SET status='APPROVED' WHERE id=? AND status='DRAFT'", (eid,))
        add_event(con, None, "email_approved", f"emails#{eid}")
    con.commit()
    print(f"已批准: {len(ids)} 封（DRAFT->APPROVED）。下一步: send_email.py send")


def cmd_reject(a):
    con = ensure_schema()
    for eid in a.ids:
        con.execute("UPDATE emails SET status='SKIPPED' WHERE id=? AND status='DRAFT'", (eid,))
    con.commit()
    print(f"已跳过: {len(a.ids)} 封")


def main():
    ap = argparse.ArgumentParser(prog="generate_email.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("draft"); p.add_argument("--file"); p.add_argument("--json")
    p = sub.add_parser("show"); p.add_argument("id", type=int)
    p = sub.add_parser("list")
    p.add_argument("--status"); p.add_argument("--country"); p.add_argument("--grade"); p.add_argument("--limit", type=int)
    p = sub.add_parser("approve"); p.add_argument("ids", nargs="*", type=int); p.add_argument("--all-draft", action="store_true")
    p = sub.add_parser("reject"); p.add_argument("ids", nargs="+", type=int)
    a = ap.parse_args()
    if a.cmd == "draft":
        cmd_draft(a)
    elif a.cmd == "show":
        cmd_show(a)
    elif a.cmd == "list":
        cmd_list(a)
    elif a.cmd == "approve":
        cmd_approve(a)
    elif a.cmd == "reject":
        cmd_reject(a)


if __name__ == "__main__":
    main()
