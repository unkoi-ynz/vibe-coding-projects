"""100 分制评分：Claude 给子项打分，脚本计算总分/等级并入库。"""
import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import RULES, conn, ensure_schema, now_iso, add_event

WEIGHTS = RULES["scoring"]["weights"]
GRADES = RULES["scoring"]["grades"]


def compute_score(subscores, veto=None):
    """subscores: {product_match: 20, dealer_attr: 15, ...}；veto 非空则等级强制 D。"""
    total = 0
    errors = []
    for k, w in WEIGHTS.items():
        v = subscores.get(k, 0)
        try:
            v = int(v)
        except (TypeError, ValueError):
            errors.append(f"{k} 非法值: {v}")
            v = 0
        if v < 0 or v > w:
            errors.append(f"{k}={v} 超出 0~{w}")
            v = max(0, min(v, w))
        total += v
    grade = "D"
    for g, floor in sorted(GRADES.items(), key=lambda x: -x[1]):
        if total >= floor:
            grade = g
            break
    if veto:
        grade = "D"
    return {"total": total, "grade": grade, "veto": bool(veto), "errors": errors}


def main():
    ap = argparse.ArgumentParser(prog="score_leads.py")
    ap.add_argument("--json", required=True, help='子项分数，如 {"product_match":20,"dealer_attr":15,...}')
    ap.add_argument("--lead-id", type=int, help="同时写入 CRM")
    ap.add_argument("--veto", help="一票否决理由（触发则等级强制 D）")
    a = ap.parse_args()

    subs = json.loads(a.json)
    r = compute_score(subs, a.veto)
    print(f"总分 {r['total']}/100  等级 {r['grade']}" + ("  [否决: " + a.veto + "]" if a.veto else ""))
    for e in r["errors"]:
        print("WARN:", e)

    if a.lead_id:
        con = ensure_schema()
        con.execute("UPDATE leads SET score=?, grade=?, veto=?, updated_at=? WHERE id=?",
                    (r["total"], r["grade"], a.veto or None, now_iso(), a.lead_id))
        con.commit()
        add_event(con, a.lead_id, "scored",
                  f"{r['total']}/100 -> {r['grade']}" + (f" | 否决: {a.veto}" if a.veto else ""))
        print(f"已写入 lead id={a.lead_id}")
    else:
        print("提示: 加 --lead-id <id> 可写入 CRM")


if __name__ == "__main__":
    main()
