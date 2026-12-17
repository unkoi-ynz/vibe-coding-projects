"""轻量 CRM（SQLite）。用法见 SKILL.md 命令表，或运行 python scripts/crm.py 看帮助。"""
import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import (SETTINGS, RULES, conn, ensure_schema, norm_domain, norm_name,
                    valid_email, now_iso, add_event, get_meta, set_meta, fmt_row)

UPDATABLE = [
    "company_name", "website", "country", "region", "lead_type", "business_summary",
    "products_sold", "brands_sold", "own_brand", "channel", "markets", "match_analysis",
    "match_direction", "language", "notes", "source", "next_action", "info_sources",
]
STATUSES = RULES["lead_statuses"]


def find_duplicate(con, name, website):
    dom = norm_domain(website)
    if dom:
        row = con.execute("SELECT id FROM leads WHERE domain=?", (dom,)).fetchone()
        if row:
            return row["id"], "domain"
    nm = norm_name(name)
    if nm:
        row = con.execute(
            "SELECT id FROM leads WHERE lower(replace(replace(replace(replace(company_name,' ',''),'  ',''),',',''),'.',''))=?",
            (nm,)).fetchone()
        if row:
            return row["id"], "name"
    return None, None


DIRECTORY_DOMAINS = set(RULES.get("directory_domains", []))


def add_lead(con, d, update=False):
    name = (d.get("company_name") or "").strip()
    if not name:
        return "REJECT: company_name 必填"
    dom = norm_domain(d.get("website") or "")
    if dom in DIRECTORY_DOMAINS:
        # 目录页不算官网：不按域名去重，domain 留空（待核实真实官网）
        d["notes"] = (d.get("notes") or "") + f" [网站为目录页 {dom}，真实官网待核实]"
        d["website"] = d.get("website") or ""
        dom = ""
    dup_id, why = find_duplicate(con, name, d.get("website") if dom else None)
    if dup_id:
        if update:
            sets = []
            vals = []
            for k in UPDATABLE:
                if k in d and d[k]:
                    sets.append(f"{k}=?")
                    vals.append(d[k])
            if sets:
                vals.append(now_iso())
                vals.append(dup_id)
                con.execute(f"UPDATE leads SET {', '.join(sets)}, updated_at=? WHERE id=?", vals)
                con.commit()
            return f"UPDATE id={dup_id} (duplicate by {why})"
        return f"DUP id={dup_id} (by {why}; 用 --update 补全字段)"
    ts = now_iso()
    ttl = SETTINGS["cache_ttl_days"]["company"]
    con.execute(
        """INSERT INTO leads(company_name,website,domain,country,region,lead_type,business_summary,
           products_sold,brands_sold,own_brand,channel,markets,match_analysis,match_direction,
           language,notes,source,status,created_at,updated_at,researched_at,research_expires_at)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (name, d.get("website") or "", dom,
         d.get("country") or "", d.get("region") or "", d.get("lead_type") or "",
         d.get("business_summary") or "", json.dumps(d.get("products_sold") or [], ensure_ascii=False),
         json.dumps(d.get("brands_sold") or [], ensure_ascii=False),
         d.get("own_brand") or "unknown", d.get("channel") or "",
         d.get("markets") or "", d.get("match_analysis") or "", d.get("match_direction") or "",
         d.get("language") or "", d.get("notes") or "", d.get("source") or "",
         d.get("status") or "NEW", ts, ts, d.get("researched_at") or ts,
         d.get("research_expires_at") or (datetime.now() + timedelta(days=ttl)).isoformat(timespec="seconds")))
    con.commit()
    lid = con.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
    return f"ADD id={lid}"


def list_leads(con, a):
    sql = "SELECT id,company_name,country,grade,score,status,lead_type,website FROM leads WHERE 1=1"
    vals = []
    if a.country:
        sql += " AND country LIKE ?"; vals.append(f"%{a.country}%")
    if a.grade:
        gs = [g.strip().upper() for g in a.grade.split(",")]
        sql += " AND grade IN (%s)" % ",".join("?" * len(gs)); vals += gs
    if a.status:
        ss = [s.strip().upper() for s in a.status.split(",")]
        sql += " AND status IN (%s)" % ",".join("?" * len(ss)); vals += ss
    if a.type:
        sql += " AND lead_type LIKE ?"; vals.append(f"%{a.type}%")
    if a.stale:
        sql += " AND research_expires_at < ? AND status NOT IN ('UNSUBSCRIBED','INVALID','NOT_INTERESTED')"
        vals.append(now_iso())
    sql += " ORDER BY grade DESC, score DESC, id"
    if a.limit:
        sql += " LIMIT ?"; vals.append(a.limit)
    rows = con.execute(sql, vals).fetchall()
    if not rows:
        print("(空)")
        return
    w = [5, 30, 14, 6, 5, 16, 18, 34]
    print(fmt_row({"id": "ID", "company_name": "公司", "country": "国家", "grade": "等级",
                   "score": "评分", "status": "状态", "lead_type": "类型", "website": "网站"}, [], w))
    for r in rows:
        print(fmt_row(r, ["id", "company_name", "country", "grade", "score", "status", "lead_type", "website"], w))
    print(f"({len(rows)} 条)")


def show_lead(con, lid):
    r = con.execute("SELECT * FROM leads WHERE id=?", (lid,)).fetchone()
    if not r:
        print(f"未找到 lead id={lid}")
        return
    for k in r.keys():
        v = r[k]
        if v in (None, ""):
            continue
        if k in ("products_sold", "brands_sold", "info_sources"):
            try:
                v = json.dumps(json.loads(v), ensure_ascii=False)
            except Exception:
                pass
        print(f"{k}: {v}")
    cs = con.execute("SELECT * FROM contacts WHERE lead_id=?", (lid,)).fetchall()
    if cs:
        print("contacts:")
        for c in cs:
            print(f"  #{c['id']} {c['name'] or ''} | {c['role'] or ''} | {c['email']} | src={c['email_source']}"
                  f" | dnc={c['do_not_contact']} | {c['phone'] or ''}")
    es = con.execute("SELECT id,kind,status,subject,sent_at FROM emails WHERE lead_id=? ORDER BY id DESC LIMIT 10", (lid,)).fetchall()
    if es:
        print("emails:")
        for e in es:
            print(f"  #{e['id']} {e['kind']} {e['status']} | {e['subject']} | sent={e['sent_at']}")


def contact_add(con, a):
    lid = int(a.lead_id)
    r = con.execute("SELECT id FROM leads WHERE id=?", (lid,)).fetchone()
    if not r:
        print(f"lead {lid} 不存在"); return
    email = (a.email or "").strip()
    if not valid_email(email):
        print(f"REJECT: 邮箱格式无效: {email}"); return
    src = a.source.upper() if a.source in ("VERIFIED", "PUBLIC", "INFERRED", "UNKNOWN", "USER_LIST") else "UNKNOWN"
    try:
        con.execute("INSERT INTO contacts(lead_id,name,role,email,email_source,phone,linkedin,created_at) VALUES(?,?,?,?,?,?,?,?)",
                    (lid, a.name or "", a.role or "", email, src, a.phone or "", a.linkedin or "", now_iso()))
        con.commit()
        cid = con.execute("SELECT last_insert_rowid() AS id").fetchone()["id"]
        print(f"contact # {cid} 已添加: {email} (src={src})")
    except Exception as e:
        print(f"SKIP: {e}")


def set_status(con, a):
    lid = int(a.lead_id)
    st = a.status.upper()
    if st not in STATUSES:
        print(f"非法状态: {st}，可选: {','.join(STATUSES)}"); return
    con.execute("UPDATE leads SET status=?, updated_at=? WHERE id=?", (st, now_iso(), lid))
    add_event(con, lid, "status", f"{st}" + (f" | {a.note}" if a.note else ""))
    print(f"lead {lid} -> {st}")


def stats(con):
    total = con.execute("SELECT COUNT(*) c FROM leads").fetchone()["c"]
    print(f"客户总数: {total}")
    for label, sql in [
        ("状态", "SELECT status s, COUNT(*) c FROM leads GROUP BY status ORDER BY c DESC"),
        ("等级", "SELECT grade g, COUNT(*) c FROM leads GROUP BY grade ORDER BY c DESC"),
        ("国家Top10", "SELECT country g, COUNT(*) c FROM leads WHERE country!='' GROUP BY country ORDER BY c DESC LIMIT 10"),
        ("邮件", "SELECT status s, COUNT(*) c FROM emails GROUP BY status ORDER BY c DESC"),
        ("回复分类", "SELECT category s, COUNT(*) c FROM replies GROUP BY category ORDER BY c DESC"),
    ]:
        print(f"-- {label} --")
        for r in con.execute(sql).fetchall():
            print(f"  {r[0] or '(空)'}: {r[1]}")


def dnc_cmd(con, a):
    if a.action == "add":
        dom = norm_domain(a.email if "@" not in (a.email or "") else "") or (a.domain or "")
        email = a.email if "@" in (a.email or "") else ""
        con.execute("INSERT INTO dnc(email,domain,reason,created_at) VALUES(?,?,?,?)",
                    (email, dom, a.reason or "", now_iso()))
        con.commit()
        print(f"dnc 已添加: {email or dom}")
    elif a.action == "check":
        email = a.email or ""
        dom = email.split("@")[-1] if "@" in email else norm_domain(a.domain or "")
        hits = con.execute("SELECT * FROM dnc WHERE email=? OR (domain!=? AND domain=?)", (email, "", dom)).fetchall()
        if hits:
            print("BLOCKED:"); [print(f"  #{h['id']} {h['email']} {h['domain']} {h['reason']}") for h in hits]
        else:
            print("OK: 不在拒联名单")
    else:
        rows = con.execute("SELECT * FROM dnc ORDER BY id").fetchall()
        if not rows:
            print("(空)"); return
        for h in rows:
            print(f"#{h['id']} {h['email'] or ''} {h['domain'] or ''} | {h['reason']}")


def export_csv(con, path):
    import csv
    rows = con.execute("SELECT * FROM leads ORDER BY id").fetchall()
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(rows[0].keys())
        for r in rows:
            w.writerow([r[k] if r[k] is not None else "" for k in r.keys()])
    print(f"已导出 {len(rows)} 条 -> {path}")


def main():
    ap = argparse.ArgumentParser(prog="crm.py")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="初始化数据库")
    p = sub.add_parser("add", help="新增客户（JSON 传入）")
    p.add_argument("--json", required=True)
    p.add_argument("--update", action="store_true", help="重复时补全缺失字段")
    p = sub.add_parser("get"); p.add_argument("id", type=int)
    p = sub.add_parser("find"); p.add_argument("kw")
    p = sub.add_parser("list")
    p.add_argument("--country"); p.add_argument("--grade"); p.add_argument("--status")
    p.add_argument("--type"); p.add_argument("--limit", type=int); p.add_argument("--stale", action="store_true")
    p = sub.add_parser("update"); p.add_argument("id", type=int); p.add_argument("--set", action="append")
    p = sub.add_parser("set-status"); p.add_argument("lead_id"); p.add_argument("status"); p.add_argument("--note")
    p = sub.add_parser("contact-add")
    p.add_argument("lead_id"); p.add_argument("--name"); p.add_argument("--role"); p.add_argument("--email", required=True)
    p.add_argument("--source", default="PUBLIC"); p.add_argument("--phone"); p.add_argument("--linkedin")
    p = sub.add_parser("contacts"); p.add_argument("lead_id", type=int)
    p = sub.add_parser("stats")
    p = sub.add_parser("stale")
    p = sub.add_parser("export"); p.add_argument("--csv", default="data/leads_export.csv")
    p = sub.add_parser("dnc")
    p.add_argument("action", choices=["list", "add", "check"])
    p.add_argument("--email"); p.add_argument("--domain"); p.add_argument("--reason")
    p = sub.add_parser("event"); p.add_argument("lead_id", type=int); p.add_argument("kind"); p.add_argument("detail")

    a = ap.parse_args()
    con = ensure_schema()

    if a.cmd == "init":
        print(f"OK: 数据库已初始化 {con.execute('PRAGMA database_list').fetchone()['file']}")
    elif a.cmd == "add":
        d = json.loads(a.json)
        print(add_lead(con, d, a.update))
    elif a.cmd == "get":
        show_lead(con, a.id)
    elif a.cmd == "find":
        rows = con.execute("SELECT id,company_name,country,grade,status,website FROM leads WHERE company_name LIKE ? OR domain LIKE ? LIMIT 10",
                           (f"%{a.kw}%", f"%{a.kw.lower()}%")).fetchall()
        if not rows:
            print("(无匹配)")
        for r in rows:
            print(fmt_row(r, ["id", "company_name", "country", "grade", "status", "website"]))
    elif a.cmd == "list":
        list_leads(con, a)
    elif a.cmd == "update":
        lid = int(a.id)
        for kv in a.set or []:
            if "=" not in kv:
                print(f"SKIP 无效 {kv}"); continue
            k, v = kv.split("=", 1)
            if k not in UPDATABLE:
                print(f"SKIP 不可更新字段 {k}"); continue
            con.execute(f"UPDATE leads SET {k}=?, updated_at=? WHERE id=?", (v, now_iso(), lid))
        con.commit()
        print(f"lead {lid} 已更新")
    elif a.cmd == "set-status":
        set_status(con, a)
    elif a.cmd == "contact-add":
        contact_add(con, a)
    elif a.cmd == "contacts":
        for c in con.execute("SELECT * FROM contacts WHERE lead_id=?", (a.lead_id,)).fetchall():
            print(f"#{c['id']} {c['name'] or ''} | {c['role'] or ''} | {c['email']} | {c['email_source']} | dnc={c['do_not_contact']}")
    elif a.cmd == "stats":
        stats(con)
    elif a.cmd == "stale":
        list_leads(con, argparse.Namespace(country=None, grade=None, status=None, type=None, stale=True, limit=a.limit if hasattr(a, "limit") else None))
    elif a.cmd == "export":
        export_csv(con, a.csv)
    elif a.cmd == "dnc":
        dnc_cmd(con, a)
    elif a.cmd == "event":
        add_event(con, a.lead_id, a.kind, a.detail)
        print("event 已记录")


if __name__ == "__main__":
    main()
