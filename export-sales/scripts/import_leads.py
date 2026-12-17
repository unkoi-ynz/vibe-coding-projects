"""导入现有客户名单（xlsx）：自动识别表头列 → 去重 → 入库。"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import conn, ensure_schema
from crm import add_lead, contact_add

HEADER_MAP = {
    "company_name": ["公司名称", "公司名", "公司", "客户名称", "客户公司", "企业名称", "company name", "company", "name"],
    "website": ["公司网站", "网站", "官网", "网址", "website", "site", "主页", "web"],
    "country": ["国家", "country", "地区", "region", "nation", "国别"],
    "email": ["邮箱", "邮件", "email", "mail", "e-mail", "电子邮件", "联系邮箱"],
    "contact": ["联系人", "决策人", "contact", "姓名", "名字", "person"],
    "phone": ["电话", "phone", "tel", "手机", "联系电话"],
    "lead_type": ["类型", "type", "客户类型", "性质", "category"],
    "next_action": ["下一步", "下一步动作", "动作", "action", "next"],
    "note": ["备注", "note", "说明", "remark", "comment", "补充", "待核实", "核实", "口径",
             "客户等级", "线索评分", "评分", "对口", "证据来源", "证据", "城市", "数据来源", "来源"],
}


def detect_columns(header_row):
    """返回 {field: col_index 或 [col_index,...]}。
    第一遍：非 note 字段按得分降序贪心分配（每列至多一个字段）。
    第二遍：所有 note 命中的未占用列合并为备注列表。
    得分 = 关键词长度*2 +（company_name 扣 1 分，防止宽泛词"公司"抢走"公司网站"等专有列）。"""
    cands = []
    for idx, cell in enumerate(header_row):
        c = str(cell or "").strip().lower()
        if not c:
            continue
        for field, kws in HEADER_MAP.items():
            for kw in kws:
                if kw.lower() in c:
                    score = len(kw) * 2 + (0 if field == "company_name" else 1)
                    cands.append((score, field, idx))
    cands.sort(key=lambda x: -x[0])
    mapping = {}
    used_cols = set()
    for score, field, idx in cands:
        if field == "note":
            continue
        if field in mapping or idx in used_cols:
            continue
        mapping[field] = idx
        used_cols.add(idx)
    note_cols = []
    for score, field, idx in cands:
        if field == "note" and idx not in used_cols and idx not in note_cols:
            note_cols.append(idx)
    if note_cols:
        mapping["note"] = note_cols
    return mapping


def extract_email(v):
    """从复合文本（如 'Tel: xxx；Email: a@b.de'）中提取邮箱。"""
    if not v:
        return None
    m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", v)
    return m.group(0) if m else None


def extract_lid(res):
    m = re.search(r"id=(\d+)", res)
    return int(m.group(1)) if m else None


COUNTRY_ALIAS = {
    "germany": "德国", "deutschland": "德国", "poland": "波兰", "polska": "波兰",
    "ukraine": "乌克兰", "romania": "罗马尼亚", "france": "法国", "spain": "西班牙",
    "italy": "意大利", "netherlands": "荷兰", "holland": "荷兰", "belgium": "比利时",
    "austria": "奥地利", "czech": "捷克", "czech republic": "捷克", "slovakia": "斯洛伐克",
    "hungary": "匈牙利", "uk": "英国", "united kingdom": "英国", "australia": "澳大利亚",
    "usa": "美国", "united states": "美国", "japan": "日本", "korea": "韩国",
    "south korea": "韩国", "brazil": "巴西", "mexico": "墨西哥", "uae": "阿联酋",
    "dubai": "阿联酋", "philippines": "菲律宾", "vietnam": "越南", "thailand": "泰国",
    "indonesia": "印尼", "india": "印度", "south africa": "南非", "turkey": "土耳其",
    "greece": "希腊", "portugal": "葡萄牙", "sweden": "瑞典", "norway": "挪威",
    "denmark": "丹麦", "finland": "芬兰", "lithuania": "立陶宛", "latvia": "拉脱维亚",
    "estonia": "爱沙尼亚", "bulgaria": "保加利亚", "croatia": "克罗地亚", "serbia": "塞尔维亚",
}


def norm_country(c):
    if not c:
        return ""
    s = str(c).strip()
    return COUNTRY_ALIAS.get(s.lower(), s)


def run(a):
    import openpyxl
    path = Path(a.file)
    if not path.exists():
        print(f"文件不存在: {path}")
        sys.exit(1)
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheets = wb.worksheets if a.all_sheets else ([wb[a.sheet]] if a.sheet else [wb.worksheets[0]])
    con = ensure_schema()
    t_ins = t_dup = t_bad = 0
    for ws in sheets:
        print(f"===== 工作表: {ws.title} =====")
        rows = ws.iter_rows(values_only=True)
        header = next(rows, None)
        if not header:
            print("空表"); continue
        mapping = detect_columns(header)
        if "company_name" not in mapping:
            print("未识别到公司名称列，跳过。表头:", [str(h) for h in header if h][:12])
            continue
        show = {}
        for k, v in mapping.items():
            if isinstance(v, list):
                show[k] = [header[i] for i in v]
            else:
                show[k] = header[v]
        print(f"表头识别: {show}")
        ins, dup, bad = _import_sheet(con, rows, mapping, path, a)
        t_ins += ins; t_dup += dup; t_bad += bad
    print(f"\n导入完成: 新增 {t_ins}，重复 {t_dup}，无效行 {t_bad}")


def _import_sheet(con, rows, mapping, path, a):
    ins = dup = bad = 0
    added = []
    for row in rows:
        def g(field):
            idx = mapping.get(field)
            if idx is None:
                return None
            if field == "note" and isinstance(idx, list):
                vals = []
                for i in idx:
                    if i < len(row):
                        v = row[i]
                        if isinstance(v, float) and v.is_integer():
                            v = int(v)
                        v = str(v or "").strip()
                        if v and v not in ("None", "nan"):
                            vals.append(v)
                return " | ".join(vals) or None
            if idx >= len(row):
                return None
            v = row[idx]
            if v is None:
                return None
            if isinstance(v, float) and v.is_integer():
                v = int(v)
            return str(v).strip()

        name = g("company_name")
        if not name or name in ("None", "nan") or "分界线" in name:
            bad += 1
            continue
        email = extract_email(g("email"))
        notes = []
        for f in ("note",):
            v = g(f)
            if v:
                notes.append(v)
        notes.append(f"[导入自 {path.name}]")
        lead = {
            "company_name": name,
            "website": g("website"),
            "country": norm_country(g("country")) or (a.country or ""),
            "lead_type": g("lead_type") or "",
            "notes": " | ".join(notes),
            "next_action": g("next_action") or "",
            "source": f"import:{path.name}",
            "status": "NEW",
        }
        res = add_lead(con, lead, update=True)
        lid = extract_lid(res)
        if res.startswith("DUP"):
            dup += 1
        if lid:
            if res.startswith("ADD"):
                ins += 1
                added.append((lid, name, g("country") or "", email or ""))
            if email and not con.execute("SELECT id FROM contacts WHERE lead_id=? AND email=?",
                                         (lid, email)).fetchone():
                # 已有则跳过（UNIQUE(lead_id,email)），重复客户也尝试补联系人
                contact_add(con, argparse.Namespace(lead_id=lid, name=g("contact"), role="",
                                                    email=email, source="USER_LIST",
                                                    phone=g("phone"), linkedin=None))
    print(f"本表: 新增 {ins}，重复 {dup}，无效行 {bad}")
    if not a.quiet:
        for lid, nm, ct, em in added[:15]:
            print(f"  #{lid} {nm[:30]} | {ct} | {em}")
        if len(added) > 15:
            print(f"  ... 共 {len(added)} 条")
    return ins, dup, bad


def main():
    ap = argparse.ArgumentParser(prog="import_leads.py")
    ap.add_argument("file")
    ap.add_argument("--country", help="文件缺少国家列时的默认国家")
    ap.add_argument("--sheet", help="只导入指定工作表")
    ap.add_argument("--all-sheets", action="store_true", help="导入全部工作表（自动跳过无法识别表头的表）")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    run(a)


if __name__ == "__main__":
    main()
