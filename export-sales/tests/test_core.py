"""核心功能自测（不联网）：数据库/去重/评分/邮件校验/回复分类/跟进。
运行: python tests/test_core.py   （自动使用临时数据库，不影响真实数据）"""
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

TMPDB = Path(tempfile.gettempdir()) / "qh_skill_test.db"
if TMPDB.exists():
    TMPDB.unlink()
os.environ["EXPORT_SALES_DB"] = str(TMPDB)

from common import conn, ensure_schema, norm_domain, valid_email, now_iso  # noqa: E402
from crm import add_lead  # noqa: E402
from score_leads import compute_score  # noqa: E402
from generate_email import validate_draft, banned_scan  # noqa: E402
from sync_mail import classify  # noqa: E402
from followup import candidates  # noqa: E402

PASS = FAIL = 0


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"PASS {name}")
    else:
        FAIL += 1
        print(f"FAIL {name}  {detail}")


con = ensure_schema()

# 1. 客户新增与去重
r1 = add_lead(con, {"company_name": "Solar GmbH", "website": "https://www.solar-gmbh.de", "country": "Germany"})
r2 = add_lead(con, {"company_name": "Solar GmbH (dup)", "website": "http://solar-gmbh.de/contact"})
check("新增客户", r1.startswith("ADD"), r1)
check("域名去重", r2.startswith("DUP"), r2)
check("域名规范化", norm_domain("HTTPS://WWW.Solar-Gmbh.de/products?a=1") == "solar-gmbh.de")
check("邮箱校验", valid_email("info@solar.de") and not valid_email("not-an-email"))

# 2. 评分
s = compute_score({"product_match": 25, "dealer_attr": 20, "scale_channels": 10, "brand_fit": 10,
                   "purchase_opportunity": 8, "authenticity_activity": 8, "contact_quality": 5})
check("满分86→A", s["total"] == 86 and s["grade"] == "A", str(s))
s = compute_score({"product_match": 5, "dealer_attr": 2, "scale_channels": 1, "brand_fit": 1,
                   "purchase_opportunity": 1, "authenticity_activity": 1, "contact_quality": 1}, veto="主营不相关")
check("否决→D", s["grade"] == "D" and s["veto"], str(s))
s = compute_score({"product_match": 25, "dealer_attr": 20, "scale_channels": 15, "brand_fit": 15,
                   "purchase_opportunity": 10, "authenticity_activity": 10, "contact_quality": 5})
check("满分100→S", s["total"] == 100 and s["grade"] == "S", str(s))

# 3. 邮件校验
lid = int(r1.split("id=")[1])
con.execute("INSERT INTO contacts(lead_id,name,role,email,email_source,created_at) VALUES(?,?,?,?,?,?)",
            (lid, "Anna", "Purchasing", "anna@solar-gmbh.de", "VERIFIED", now_iso()))
con.commit()
cid = con.execute("SELECT id FROM contacts WHERE lead_id=?", (lid,)).fetchone()["id"]
base = {"lead_id": lid, "contact_id": cid, "kind": "outreach", "language": "de",
        "subject": "LiFePO4 batteries for your portfolio", "body": "Sehr geehrte Frau Anna, ..."}
ok, msg = validate_draft(con, dict(base))
check("合法草稿通过", ok, msg)
ok, msg = validate_draft(con, dict(base, body="We have all certifications available for you."))
check("禁用夸大词拦截", not ok and "夸大词" in msg, msg)
con.execute("""INSERT INTO emails(lead_id,contact_id,kind,subject,body,status,created_at)
               VALUES(?,?,?,?,?,'DRAFT',?)""",
            (lid, cid, "outreach", "LiFePO4 batteries for your portfolio", "body", now_iso()))
con.commit()
ok, msg = validate_draft(con, dict(base))
check("重复草稿拦截", not ok and "重复" in msg, msg)
check("禁用词扫描函数", banned_scan("We have ALL International Certifications") == "all international certifications")

# 4. 回复分类
check("bounce", classify("mailer-daemon@googlemail.com", "Undelivered Mail Returned", "") == "bounce")
check("unsubscribe", classify("anna@solar.de", "Unsubscribe", "") == "unsubscribe")
check("ooo", classify("anna@solar.de", "Automatische Antwort: Abwesenheit", "") == "out_of_office")
check("rfq", classify("anna@solar.de", "Angebot / Preisliste", "") == "rfq")
check("not_interested 优先于 interested", classify("anna@solar.de", "not interested, thanks", "") == "not_interested")
check("interested", classify("anna@solar.de", "yes we are very interested", "") == "interested")
check("catalog", classify("anna@solar.de", "please send your product catalog", "") == "catalog")
check("technical", classify("anna@solar.de", "is it compatible with Deye 5kW? BMS protocol?", "") == "technical")
check("certification", classify("anna@solar.de", "do you have IEC62619 certificate?", "") == "certification")
check("other 兜底", classify("anna@solar.de", "thanks", "") == "other")

# 5. 跟进候选（刚发过邮件的不应入选）
con.execute("UPDATE emails SET status='SENT', sent_at=? WHERE lead_id=?", (now_iso(), lid))
con.commit()
check("刚发送不跟进", len(candidates(con)) == 0)

con.close()
TMPDB.unlink(missing_ok=True)
print(f"\n结果: {PASS} 通过, {FAIL} 失败")
sys.exit(1 if FAIL else 0)
