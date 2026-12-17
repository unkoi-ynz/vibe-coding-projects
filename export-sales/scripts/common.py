"""共享工具：路径、配置、数据库。所有脚本的公共基础。"""
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

# 中文 Windows 控制台默认 GBK，统一转 UTF-8 输出，避免打印报错
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def load_yaml(name):
    import yaml
    with open(ROOT / "config" / name, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


SETTINGS = load_yaml("settings.yaml")
RULES = load_yaml("sales_rules.yaml")


def load_env():
    """读取 skill 根目录 .env（KEY=VALUE，支持 # 注释）。密码不出现在任何日志。"""
    env = {}
    p = ROOT / ".env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def db_path() -> Path:
    p = os.environ.get("EXPORT_SALES_DB")
    if p:
        return Path(p)
    return ROOT / SETTINGS["paths"]["db"]


def cache_dir() -> Path:
    return ROOT / SETTINGS["paths"]["cache_dir"]


def log_dir() -> Path:
    return ROOT / "logs"


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


SCHEMA = """
CREATE TABLE IF NOT EXISTS leads(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 company_name TEXT NOT NULL,
 website TEXT,
 domain TEXT,
 country TEXT,
 region TEXT,
 lead_type TEXT,
 business_summary TEXT,
 products_sold TEXT,
 brands_sold TEXT,
 own_brand TEXT,
 channel TEXT,
 markets TEXT,
 match_analysis TEXT,
 match_direction TEXT,
 score INTEGER,
 grade TEXT,
 veto TEXT,
 language TEXT,
 researched_at TEXT,
 research_expires_at TEXT,
 info_sources TEXT,
 status TEXT NOT NULL DEFAULT 'NEW',
 next_action TEXT,
 notes TEXT,
 source TEXT,
 created_at TEXT,
 updated_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_leads_domain ON leads(domain) WHERE domain IS NOT NULL AND domain != '';
CREATE INDEX IF NOT EXISTS idx_leads_status ON leads(status);
CREATE INDEX IF NOT EXISTS idx_leads_grade ON leads(grade);

CREATE TABLE IF NOT EXISTS contacts(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 lead_id INTEGER NOT NULL REFERENCES leads(id),
 name TEXT,
 role TEXT,
 email TEXT,
 email_source TEXT DEFAULT 'UNKNOWN',
 phone TEXT,
 linkedin TEXT,
 do_not_contact INTEGER DEFAULT 0,
 created_at TEXT,
 UNIQUE(lead_id, email)
);

CREATE TABLE IF NOT EXISTS emails(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 lead_id INTEGER REFERENCES leads(id),
 contact_id INTEGER REFERENCES contacts(id),
 kind TEXT DEFAULT 'outreach',
 language TEXT,
 subject TEXT,
 body TEXT,
 body_cn TEXT,
 personalization TEXT,
 fact_check TEXT,
 status TEXT DEFAULT 'DRAFT',
 message_id TEXT,
 sent_at TEXT,
 error TEXT,
 created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_emails_status ON emails(status);

CREATE TABLE IF NOT EXISTS replies(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 lead_id INTEGER,
 email_id INTEGER,
 from_addr TEXT,
 subject TEXT,
 body_excerpt TEXT,
 received_at TEXT,
 category TEXT DEFAULT 'other',
 handled INTEGER DEFAULT 0,
 message_id TEXT UNIQUE
);

CREATE TABLE IF NOT EXISTS events(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 lead_id INTEGER,
 ts TEXT,
 kind TEXT,
 detail TEXT
);

CREATE TABLE IF NOT EXISTS dnc(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 email TEXT,
 domain TEXT,
 reason TEXT,
 created_at TEXT
);

CREATE TABLE IF NOT EXISTS mailbox_sent(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 to_addr TEXT,
 subject TEXT,
 sent_at TEXT,
 message_id TEXT,
 UNIQUE(message_id, to_addr)
);

CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS daily_report(
 lead_id INTEGER PRIMARY KEY,
 reported_on TEXT
);
"""


def conn():
    db = db_path()
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def ensure_schema(con=None):
    con = con or conn()
    con.executescript(SCHEMA)
    con.commit()
    return con


def get_meta(con, key, default=None):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(con, key, value):
    con.execute(
        "INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value))
    con.commit()


def add_event(con, lead_id, kind, detail):
    con.execute("INSERT INTO events(lead_id,ts,kind,detail) VALUES(?,?,?,?)",
                (lead_id, now_iso(), kind, (detail or "")[:500]))
    con.commit()


def norm_domain(website: str):
    """把 URL 规范成域名（小写、去 www 与端口/路径）。"""
    import re
    if not website:
        return ""
    s = website.strip().lower()
    s = re.sub(r"^[a-z]+://", "", s)
    s = s.split("/")[0].split("?")[0].split("#")[0].split(":")[0]
    if s.startswith("www."):
        s = s[4:]
    return s


def norm_name(name: str):
    import re
    return re.sub(r"[\W_]+", "", (name or "").strip().lower())


def valid_email(email: str) -> bool:
    import re
    return bool(email) and re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", email.strip()) is not None


def fmt_row(r, cols, widths=None):
    vals = []
    for c in cols:
        v = r[c] if c in r.keys() else ""
        v = "" if v is None else str(v)
        vals.append(v)
    if widths:
        return " | ".join(v[:w].ljust(w) for v, w in zip(vals, widths))
    return " | ".join(vals)
