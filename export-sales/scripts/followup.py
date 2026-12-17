"""跟进助手：找出该跟进的客户（未回复、已到间隔、未超上限）。"""
import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import SETTINGS, conn, ensure_schema, fmt_row, now_iso


def candidates(con):
    fu = SETTINGS["followup"]
    rows = con.execute(
        """SELECT l.id,l.company_name,l.country,l.grade,l.status,l.website,
                  (SELECT COUNT(*) FROM emails e WHERE e.lead_id=l.id AND e.kind='followup') f_count,
                  (SELECT MAX(e.sent_at) FROM emails e WHERE e.lead_id=l.id AND e.status='SENT') last_sent,
                  (SELECT e.subject FROM emails e WHERE e.lead_id=l.id AND e.status='SENT' ORDER BY e.sent_at DESC LIMIT 1) last_subject
           FROM leads l
           WHERE l.status='SENT'
             AND l.id NOT IN (SELECT DISTINCT lead_id FROM replies WHERE category IN
                              ('interested','rfq','catalog','technical','certification'))
           ORDER BY l.grade DESC, last_sent""").fetchall()
    out = []
    now = datetime.now()
    for r in rows:
        if not r["last_sent"]:
            continue
        try:
            sent = datetime.fromisoformat(r["last_sent"])
        except ValueError:
            continue
        days = (now - sent).days
        n = r["f_count"] or 0
        if n >= fu["max_followups"]:
            continue
        interval = fu["first_followup_days"] if n == 0 else fu["second_followup_days"]
        if days < interval:
            continue
        out.append((r, days, n))
    return out


def cmd_candidates():
    con = ensure_schema()
    rows = candidates(con)
    if not rows:
        print("暂无需要跟进的客户")
        return
    w = [5, 28, 10, 5, 8, 8, 30]
    print(fmt_row({"id": "ID", "company_name": "客户", "country": "国家", "grade": "级",
                   "days": "距上次", "fups": "已跟进", "last_subject": "上次主题"}, [], w))
    for r, days, n in rows:
        print(fmt_row({"id": r["id"], "company_name": r["company_name"], "country": r["country"],
                       "grade": r["grade"], "days": days, "fups": n,
                       "last_subject": r["last_subject"] or ""}, [], w))
    print(f"({len(rows)} 条，跟进邮件须有新价值，禁止重发首封)")


def cmd_interests():
    con = ensure_schema()
    rows = con.execute(
        """SELECT l.id,l.company_name,l.country,l.grade,l.status,l.next_action,
                  (SELECT MAX(e.ts) FROM events e WHERE e.lead_id=l.id) last_ts
           FROM leads l WHERE l.status IN ('INTERESTED','QUOTATION','NEGOTIATION')
           ORDER BY l.grade DESC, l.id""").fetchall()
    if not rows:
        print("暂无采购意向客户")
        return
    w = [5, 28, 10, 5, 12, 22, 16]
    print(fmt_row({"id": "ID", "company_name": "客户", "country": "国家", "grade": "级",
                   "status": "状态", "next_action": "下一步", "last_ts": "最近动态"}, [], w))
    for r in rows:
        print(fmt_row(r, ["id", "company_name", "country", "grade", "status", "next_action", "last_ts"], w))
    print(f"({len(rows)} 条意向客户)")


def main():
    ap = argparse.ArgumentParser(prog="followup.py")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("candidates", help="该做第二次跟进的客户")
    sub.add_parser("interests", help="有采购意向待推进的客户")
    a = ap.parse_args()
    if a.cmd == "candidates":
        cmd_candidates()
    elif a.cmd == "interests":
        cmd_interests()


if __name__ == "__main__":
    main()
