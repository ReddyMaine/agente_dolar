import csv
import io
import json
import os
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from dotenv import load_dotenv

from database.postgres import get_connection

BASE_DIR = Path(__file__).resolve().parent.parent
LOCAL_DB_PATH = Path(__file__).resolve().parent / "agente_dolar.db"
SCHEMA_SQL_PATH = Path(__file__).resolve().parent / "schema.sql"
ENV_PATH = BASE_DIR / ".env"

DEFAULT_SETTINGS = {
    "owner_whatsapp": os.getenv("OWNER_WHATSAPP", ""),
    "autopilot_enabled": False,
    "auto_ingest_uploads": True,
    "auto_scrape_enabled": False,
    "auto_scrape_interval_min": 60,
    "auto_scrape_queries": (
        "Advogado em São Bernardo do Campo\n"
        "Clínica de Estética em Santo André\n"
        "Dentista em São Caetano do Sul\n"
        "Arquiteto em São Paulo"
    ),
    "min_delay_sec": 35,
    "max_delay_sec": 75,
    "daily_limit": 80,
    "min_score": 50,
    "business_hours_enabled": True,
    "work_start_hour": 8,
    "work_end_hour": 20,
    "work_weekdays_only": False,
    "use_ai_generator": True,
    "custom_trigger_template": "",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class LeadRepository:
    """
    Hybrid Supabase PostgreSQL + Local Mirror Repository.
    """

    def __init__(self, db_path: Path | str | None = None):
        self._db_path = Path(db_path) if db_path else LOCAL_DB_PATH
        self._lock = threading.RLock()
        self._pg_available: bool | None = None
        self._pg_last_check: float = 0.0
        self._pg_last_error: str | None = None
        self._pg_last_sync: str | None = None
        self._pg_schema_initialized: bool = False
        self._init_local_db()

    def _get_sqlite(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self._db_path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_local_db(self):
        with self._lock:
            conn = self._get_sqlite()
            cur = conn.cursor()
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS leads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    company_name TEXT NOT NULL,
                    clean_name TEXT,
                    phone TEXT UNIQUE,
                    raw_phone TEXT,
                    website TEXT,
                    has_site INTEGER DEFAULT 0,
                    site_diagnosis TEXT DEFAULT 'no_site',
                    category TEXT,
                    city TEXT,
                    address TEXT,
                    rating REAL,
                    maps_url TEXT,
                    instagram TEXT,
                    facebook TEXT,
                    emails TEXT,
                    score INTEGER DEFAULT 0,
                    is_relevant INTEGER DEFAULT 0,
                    analysis_summary TEXT,
                    trigger_message TEXT,
                    message_status TEXT DEFAULT 'pending',
                    sent_at TEXT,
                    replied_at TEXT,
                    last_reply_text TEXT,
                    whatsapp_jid TEXT,
                    error_reason TEXT,
                    source TEXT DEFAULT 'maps_scraper',
                    synced_to_supabase INTEGER DEFAULT 0,
                    created_at TEXT,
                    updated_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_local_leads_bucket
                ON leads (is_relevant, message_status, score DESC);

                CREATE TABLE IF NOT EXISTS scraper_jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    query TEXT NOT NULL,
                    location TEXT,
                    status TEXT DEFAULT 'running',
                    found_count INTEGER DEFAULT 0,
                    inserted_count INTEGER DEFAULT 0,
                    relevant_count INTEGER DEFAULT 0,
                    error_message TEXT,
                    created_at TEXT,
                    finished_at TEXT
                );

                CREATE TABLE IF NOT EXISTS processed_files (
                    filename TEXT PRIMARY KEY,
                    total_rows INTEGER DEFAULT 0,
                    inserted_rows INTEGER DEFAULT 0,
                    processed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT
                );
                """
            )
            existing_cols = {row[1] for row in cur.execute("PRAGMA table_info(leads)").fetchall()}
            if "replied_at" not in existing_cols:
                cur.execute("ALTER TABLE leads ADD COLUMN replied_at TEXT")
            if "last_reply_text" not in existing_cols:
                cur.execute("ALTER TABLE leads ADD COLUMN last_reply_text TEXT")

            for k, v in DEFAULT_SETTINGS.items():
                cur.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
                    (k, json.dumps(v)),
                )
            conn.commit()
            conn.close()

    def check_supabase(self, force: bool = False) -> dict:
        load_dotenv(ENV_PATH, override=True)
        host_display = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL") or os.getenv("POSTGRES_HOST", "não configurado")
        if "@" in host_display:
            host_display = host_display.split("@")[-1]

        now = time.time()
        if not force and self._pg_available is not None and (now - self._pg_last_check) < 45:
            return {
                "connected": self._pg_available,
                "host": host_display,
                "last_error": self._pg_last_error,
                "last_sync": self._pg_last_sync,
            }

        self._pg_last_check = now
        try:
            pg = get_connection(connect_timeout=6)
            cur = pg.cursor()
            if not self._pg_schema_initialized:
                sql = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
                cur.execute(sql)
                pg.commit()
                self._pg_schema_initialized = True
            else:
                cur.execute("SELECT 1;")
            cur.close()
            pg.close()
            self._pg_available = True
            self._pg_last_error = None
        except Exception as e:
            self._pg_available = False
            err_str = str(e).strip()
            if "could not translate host name" in err_str or "Name or service not known" in err_str or "getaddrinfo" in err_str:
                self._pg_last_error = (
                    f"Host '{host_display}' não resolveu no DNS (projeto Supabase possivelmente pausado no plano Free "
                    "ou necessita da URL do Connection Pooler IPv4). Operando com espelho local ativo."
                )
            else:
                self._pg_last_error = err_str[:240]

        return {
            "connected": self._pg_available,
            "host": host_display,
            "last_error": self._pg_last_error,
            "last_sync": self._pg_last_sync,
        }

    def sync_with_supabase(self) -> dict:
        status = self.check_supabase(force=True)
        if not status["connected"]:
            return {
                "ok": False,
                "pushed": 0,
                "pulled": 0,
                "status": status,
            }

        pushed = 0
        pulled = 0
        try:
            pg = get_connection(connect_timeout=8)
            pcur = pg.cursor()

            with self._lock:
                lconn = self._get_sqlite()
                lcur = lconn.cursor()
                rows = lcur.execute("SELECT * FROM leads WHERE phone IS NOT NULL").fetchall()

                for r in rows:
                    d = dict(r)
                    pcur.execute(
                        """
                        INSERT INTO public.leads (
                            company_name, clean_name, phone, raw_phone, website,
                            has_site, site_diagnosis, category, city, address,
                            rating, maps_url, instagram, facebook, emails,
                            score, is_relevant, analysis_summary, trigger_message,
                            message_status, sent_at, replied_at, last_reply_text,
                            whatsapp_jid, error_reason, source
                        ) VALUES (
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s, %s,
                            %s, %s, %s
                        )
                        ON CONFLICT (phone) DO UPDATE SET
                            score = EXCLUDED.score,
                            is_relevant = EXCLUDED.is_relevant,
                            site_diagnosis = EXCLUDED.site_diagnosis,
                            analysis_summary = EXCLUDED.analysis_summary,
                            trigger_message = COALESCE(EXCLUDED.trigger_message, public.leads.trigger_message),
                            message_status = CASE
                                WHEN EXCLUDED.message_status IN ('replied', 'opt_out') THEN EXCLUDED.message_status
                                WHEN public.leads.message_status IN ('replied', 'opt_out', 'sent') THEN public.leads.message_status
                                ELSE EXCLUDED.message_status
                            END,
                            sent_at = COALESCE(EXCLUDED.sent_at, public.leads.sent_at),
                            replied_at = COALESCE(EXCLUDED.replied_at, public.leads.replied_at),
                            last_reply_text = COALESCE(EXCLUDED.last_reply_text, public.leads.last_reply_text),
                            whatsapp_jid = COALESCE(EXCLUDED.whatsapp_jid, public.leads.whatsapp_jid),
                            error_reason = EXCLUDED.error_reason,
                            updated_at = NOW()
                        """,
                        (
                            d["company_name"],
                            d["clean_name"],
                            d["phone"],
                            d["raw_phone"],
                            d["website"],
                            bool(d["has_site"]),
                            d["site_diagnosis"],
                            d["category"],
                            d["city"],
                            d["address"],
                            d["rating"],
                            d["maps_url"],
                            d["instagram"],
                            d["facebook"],
                            d["emails"],
                            d["score"],
                            bool(d["is_relevant"]),
                            d["analysis_summary"],
                            d["trigger_message"],
                            d["message_status"],
                            d["sent_at"] or None,
                            d.get("replied_at") or None,
                            d.get("last_reply_text"),
                            d["whatsapp_jid"],
                            d["error_reason"],
                            d["source"],
                        ),
                    )
                    pushed += 1

                pg.commit()
                lcur.execute("UPDATE leads SET synced_to_supabase = 1")
                lconn.commit()

                pcur.execute(
                    """
                    SELECT company_name, clean_name, phone, raw_phone, website,
                           has_site, site_diagnosis, category, city, address,
                           rating, maps_url, instagram, facebook, emails,
                           score, is_relevant, analysis_summary, trigger_message,
                           message_status, sent_at, replied_at, last_reply_text,
                           whatsapp_jid, error_reason, source
                    FROM public.leads
                    WHERE phone IS NOT NULL
                    """
                )
                for pr in pcur.fetchall():
                    lcur.execute(
                        """
                        INSERT OR IGNORE INTO leads (
                            company_name, clean_name, phone, raw_phone, website,
                            has_site, site_diagnosis, category, city, address,
                            rating, maps_url, instagram, facebook, emails,
                            score, is_relevant, analysis_summary, trigger_message,
                            message_status, sent_at, replied_at, last_reply_text,
                            whatsapp_jid, error_reason, source,
                            synced_to_supabase, created_at, updated_at
                        ) VALUES (
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?,
                            ?, ?, ?, ?,
                            ?, ?, ?,
                            1, ?, ?
                        )
                        """,
                        (
                            pr[0], pr[1], pr[2], pr[3], pr[4],
                            1 if pr[5] else 0, pr[6] or "no_site", pr[7], pr[8], pr[9],
                            pr[10], pr[11], pr[12], pr[13], pr[14],
                            pr[15] or 0, 1 if pr[16] else 0, pr[17], pr[18],
                            pr[19] or "pending", str(pr[20]) if pr[20] else None,
                            str(pr[21]) if pr[21] else None, pr[22],
                            pr[23], pr[24], pr[25] or "supabase",
                            now_iso(), now_iso(),
                        ),
                    )
                    if lcur.rowcount > 0:
                        pulled += 1

                lconn.commit()
                lconn.close()

            pcur.close()
            pg.close()
            self._pg_last_sync = now_iso()
            return {
                "ok": True,
                "pushed": pushed,
                "pulled": pulled,
                "status": self.check_supabase(force=False),
            }
        except Exception as e:
            self._pg_last_error = str(e)[:240]
            return {
                "ok": False,
                "pushed": pushed,
                "pulled": pulled,
                "error": str(e),
                "status": self.check_supabase(force=False),
            }

    def _push_single_to_supabase_if_online(self, lead_dict: dict):
        if self._pg_available is False and (time.time() - self._pg_last_check) < 45:
            return False
        status = self.check_supabase(force=False)
        if not status["connected"] or not lead_dict.get("phone"):
            return False
        try:
            pg = get_connection(connect_timeout=5)
            cur = pg.cursor()
            cur.execute(
                """
                INSERT INTO public.leads (
                    company_name, clean_name, phone, raw_phone, website,
                    has_site, site_diagnosis, category, city, address,
                    rating, maps_url, instagram, facebook, emails,
                    score, is_relevant, analysis_summary, trigger_message,
                    message_status, sent_at, replied_at, last_reply_text,
                    whatsapp_jid, error_reason, source
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s, %s,
                    %s, %s, %s
                )
                ON CONFLICT (phone) DO UPDATE SET
                    score = EXCLUDED.score,
                    is_relevant = EXCLUDED.is_relevant,
                    trigger_message = EXCLUDED.trigger_message,
                    message_status = EXCLUDED.message_status,
                    sent_at = COALESCE(EXCLUDED.sent_at, public.leads.sent_at),
                    replied_at = COALESCE(EXCLUDED.replied_at, public.leads.replied_at),
                    last_reply_text = COALESCE(EXCLUDED.last_reply_text, public.leads.last_reply_text),
                    whatsapp_jid = COALESCE(EXCLUDED.whatsapp_jid, public.leads.whatsapp_jid),
                    error_reason = EXCLUDED.error_reason,
                    updated_at = NOW()
                """,
                (
                    lead_dict.get("company_name"),
                    lead_dict.get("clean_name"),
                    lead_dict.get("phone"),
                    lead_dict.get("raw_phone"),
                    lead_dict.get("website"),
                    bool(lead_dict.get("has_site")),
                    lead_dict.get("site_diagnosis", "no_site"),
                    lead_dict.get("category"),
                    lead_dict.get("city"),
                    lead_dict.get("address"),
                    lead_dict.get("rating"),
                    lead_dict.get("maps_url"),
                    lead_dict.get("instagram"),
                    lead_dict.get("facebook"),
                    lead_dict.get("emails"),
                    lead_dict.get("score", 0),
                    bool(lead_dict.get("is_relevant")),
                    lead_dict.get("analysis_summary"),
                    lead_dict.get("trigger_message"),
                    lead_dict.get("message_status", "pending"),
                    lead_dict.get("sent_at") or None,
                    lead_dict.get("replied_at") or None,
                    lead_dict.get("last_reply_text"),
                    lead_dict.get("whatsapp_jid"),
                    lead_dict.get("error_reason"),
                    lead_dict.get("source", "maps_scraper"),
                ),
            )
            pg.commit()
            cur.close()
            pg.close()
            return True
        except Exception as e:
            self._pg_available = False
            self._pg_last_error = str(e)[:240]
            return False

    def upsert_lead(self, lead_data: dict) -> tuple[bool, int | None]:
        phone = lead_data.get("phone")
        ts = now_iso()

        with self._lock:
            conn = self._get_sqlite()
            cur = conn.cursor()

            if phone:
                existing = cur.execute("SELECT id, message_status FROM leads WHERE phone = ?", (phone,)).fetchone()
                if existing:
                    conn.close()
                    return False, existing["id"]
            else:
                comp = lead_data.get("company_name") or "Sem Nome"
                addr = lead_data.get("address") or ""
                existing = cur.execute(
                    "SELECT id FROM leads WHERE phone IS NULL AND company_name = ? AND COALESCE(address, '') = ?",
                    (comp, addr),
                ).fetchone()
                if existing:
                    conn.close()
                    return False, existing["id"]

            cur.execute(
                """
                INSERT INTO leads (
                    company_name, clean_name, phone, raw_phone, website,
                    has_site, site_diagnosis, category, city, address,
                    rating, maps_url, instagram, facebook, emails,
                    score, is_relevant, analysis_summary, trigger_message,
                    message_status, source, synced_to_supabase, created_at, updated_at
                ) VALUES (
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?,
                    ?, ?, ?, ?,
                    ?, ?, 0, ?, ?
                )
                """,
                (
                    lead_data.get("company_name") or "Sem Nome",
                    lead_data.get("clean_name"),
                    phone,
                    lead_data.get("raw_phone"),
                    lead_data.get("website"),
                    1 if lead_data.get("has_site") else 0,
                    lead_data.get("site_diagnosis", "no_site"),
                    lead_data.get("category"),
                    lead_data.get("city"),
                    lead_data.get("address"),
                    lead_data.get("rating"),
                    lead_data.get("maps_url"),
                    lead_data.get("instagram"),
                    lead_data.get("facebook"),
                    lead_data.get("emails"),
                    int(lead_data.get("score") or 0),
                    1 if lead_data.get("is_relevant") else 0,
                    lead_data.get("analysis_summary"),
                    lead_data.get("trigger_message"),
                    lead_data.get("message_status", "queued" if lead_data.get("is_relevant") else "skipped"),
                    lead_data.get("source", "maps_scraper"),
                    ts,
                    ts,
                ),
            )
            lead_id = cur.lastrowid
            conn.commit()
            conn.close()

        synced = self._push_single_to_supabase_if_online(lead_data)
        if synced and lead_id:
            with self._lock:
                conn = self._get_sqlite()
                conn.execute("UPDATE leads SET synced_to_supabase = 1 WHERE id = ?", (lead_id,))
                conn.commit()
                conn.close()

        return True, lead_id

    def _row_to_dict(self, row: sqlite3.Row) -> dict:
        d = dict(row)
        d["has_site"] = bool(d.get("has_site"))
        d["is_relevant"] = bool(d.get("is_relevant"))
        d["synced_to_supabase"] = bool(d.get("synced_to_supabase"))
        return d

    def list_leads(
        self,
        bucket: str = "relevant",
        search: str | None = None,
        category: str | None = None,
        min_score: int | None = None,
        limit: int = 500,
    ) -> list[dict]:
        clauses = []
        params = []

        if bucket == "relevant":
            clauses.append("is_relevant = 1")
        elif bucket == "will_receive":
            clauses.append("is_relevant = 1 AND message_status IN ('pending', 'queued')")
        elif bucket == "sent":
            clauses.append("message_status IN ('sent', 'replied')")
        elif bucket == "replied":
            clauses.append("message_status = 'replied'")
        elif bucket == "failed":
            clauses.append("message_status IN ('failed', 'opt_out')")

        if search and search.strip():
            q = f"%{search.strip()}%"
            clauses.append("(company_name LIKE ? OR clean_name LIKE ? OR phone LIKE ? OR city LIKE ? OR category LIKE ?)")
            params.extend([q, q, q, q, q])

        if category and category.strip():
            clauses.append("category LIKE ?")
            params.append(f"%{category.strip()}%")

        if min_score is not None:
            clauses.append("score >= ?")
            params.append(int(min_score))

        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        if bucket == "replied":
            order_sql = "ORDER BY replied_at DESC, id DESC"
        elif bucket == "sent":
            order_sql = "ORDER BY sent_at DESC, id DESC"
        else:
            order_sql = "ORDER BY score DESC, id DESC"

        with self._lock:
            conn = self._get_sqlite()
            rows = conn.execute(
                f"SELECT * FROM leads {where_sql} {order_sql} LIMIT ?",
                (*params, int(limit)),
            ).fetchall()
            conn.close()
            return [self._row_to_dict(r) for r in rows]

    def get_lead_by_id(self, lead_id: int) -> dict | None:
        with self._lock:
            conn = self._get_sqlite()
            row = conn.execute("SELECT * FROM leads WHERE id = ?", (lead_id,)).fetchone()
            conn.close()
            return self._row_to_dict(row) if row else None

    def find_lead_by_phone_variants(self, raw_phone: str) -> dict | None:
        digits = re.sub(r"\D", "", str(raw_phone or ""))
        if not digits:
            return None
        digits = digits.lstrip("0")
        if len(digits) in (10, 11):
            digits = "55" + digits

        candidates = [digits]
        if digits.startswith("55") and len(digits) == 13 and digits[4] == "9":
            candidates.append(digits[:4] + digits[5:])
        elif digits.startswith("55") and len(digits) == 12:
            candidates.append(digits[:4] + "9" + digits[4:])

        with self._lock:
            conn = self._get_sqlite()
            placeholders = ",".join("?" for _ in candidates)
            row = conn.execute(
                f"SELECT * FROM leads WHERE phone IN ({placeholders}) ORDER BY id DESC LIMIT 1",
                tuple(candidates),
            ).fetchone()
            conn.close()
            return self._row_to_dict(row) if row else None

    def get_next_lead_to_send(self, min_score: int = 50) -> dict | None:
        with self._lock:
            conn = self._get_sqlite()
            row = conn.execute(
                """
                SELECT * FROM leads
                WHERE is_relevant = 1
                  AND message_status IN ('pending', 'queued')
                  AND phone IS NOT NULL
                  AND score >= ?
                ORDER BY score DESC, id ASC
                LIMIT 1
                """,
                (min_score,),
            ).fetchone()
            conn.close()
            return self._row_to_dict(row) if row else None

    def count_sent_today(self) -> int:
        local_now = datetime.now().astimezone()
        local_start = local_now.replace(hour=0, minute=0, second=0, microsecond=0)
        start_utc_iso = local_start.astimezone(timezone.utc).isoformat()
        with self._lock:
            conn = self._get_sqlite()
            c = conn.execute(
                "SELECT COUNT(*) FROM leads WHERE message_status IN ('sent', 'replied', 'opt_out') AND sent_at IS NOT NULL AND sent_at >= ?",
                (start_utc_iso,),
            ).fetchone()[0]
            conn.close()
            return int(c)

    def mark_lead_sent(self, lead_id: int, whatsapp_jid: str | None = None, message_text: str | None = None):
        ts = now_iso()
        with self._lock:
            conn = self._get_sqlite()
            if message_text:
                conn.execute(
                    """
                    UPDATE leads
                    SET message_status = 'sent',
                        sent_at = ?,
                        whatsapp_jid = ?,
                        trigger_message = ?,
                        error_reason = NULL,
                        synced_to_supabase = 0,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (ts, whatsapp_jid, message_text, ts, lead_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE leads
                    SET message_status = 'sent',
                        sent_at = ?,
                        whatsapp_jid = ?,
                        error_reason = NULL,
                        synced_to_supabase = 0,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (ts, whatsapp_jid, ts, lead_id),
                )
            conn.commit()
            conn.close()

        lead = self.get_lead_by_id(lead_id)
        if lead and self._push_single_to_supabase_if_online(lead):
            with self._lock:
                conn = self._get_sqlite()
                conn.execute("UPDATE leads SET synced_to_supabase = 1 WHERE id = ?", (lead_id,))
                conn.commit()
                conn.close()

    def mark_lead_replied(self, lead_id: int, reply_text: str, opt_out: bool = False):
        ts = now_iso()
        new_status = "opt_out" if opt_out else "replied"
        err = "Cliente solicitou não receber mais mensagens (opt-out)." if opt_out else None
        with self._lock:
            conn = self._get_sqlite()
            conn.execute(
                """
                UPDATE leads
                SET message_status = ?,
                    replied_at = ?,
                    last_reply_text = ?,
                    error_reason = COALESCE(?, error_reason),
                    synced_to_supabase = 0,
                    updated_at = ?
                WHERE id = ?
                """,
                (new_status, ts, (reply_text or "")[:1000], err, ts, lead_id),
            )
            conn.commit()
            conn.close()

        lead = self.get_lead_by_id(lead_id)
        if lead and self._push_single_to_supabase_if_online(lead):
            with self._lock:
                conn = self._get_sqlite()
                conn.execute("UPDATE leads SET synced_to_supabase = 1 WHERE id = ?", (lead_id,))
                conn.commit()
                conn.close()

    def mark_lead_failed(self, lead_id: int, error_reason: str):
        ts = now_iso()
        with self._lock:
            conn = self._get_sqlite()
            conn.execute(
                """
                UPDATE leads
                SET message_status = 'failed',
                    error_reason = ?,
                    synced_to_supabase = 0,
                    updated_at = ?
                WHERE id = ?
                """,
                (error_reason[:500], ts, lead_id),
            )
            conn.commit()
            conn.close()

        lead = self.get_lead_by_id(lead_id)
        if lead and self._push_single_to_supabase_if_online(lead):
            with self._lock:
                conn = self._get_sqlite()
                conn.execute("UPDATE leads SET synced_to_supabase = 1 WHERE id = ?", (lead_id,))
                conn.commit()
                conn.close()

    def update_lead_message(self, lead_id: int, trigger_message: str, message_status: str | None = None):
        ts = now_iso()
        with self._lock:
            conn = self._get_sqlite()
            if message_status:
                if message_status in ("queued", "pending"):
                    conn.execute(
                        """
                        UPDATE leads
                        SET trigger_message = ?,
                            message_status = ?,
                            is_relevant = CASE WHEN phone IS NOT NULL AND phone != '' THEN 1 ELSE is_relevant END,
                            error_reason = NULL,
                            synced_to_supabase = 0,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (trigger_message, message_status, ts, lead_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE leads
                        SET trigger_message = ?,
                            message_status = ?,
                            error_reason = CASE WHEN ? IN ('skipped', 'opt_out') THEN error_reason ELSE NULL END,
                            synced_to_supabase = 0,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (trigger_message, message_status, message_status, ts, lead_id),
                    )
            else:
                conn.execute(
                    "UPDATE leads SET trigger_message = ?, synced_to_supabase = 0, updated_at = ? WHERE id = ?",
                    (trigger_message, ts, lead_id),
                )
            conn.commit()
            conn.close()

        lead = self.get_lead_by_id(lead_id)
        if lead and self._push_single_to_supabase_if_online(lead):
            with self._lock:
                conn = self._get_sqlite()
                conn.execute("UPDATE leads SET synced_to_supabase = 1 WHERE id = ?", (lead_id,))
                conn.commit()
                conn.close()

    def delete_lead(self, lead_id: int) -> bool:
        with self._lock:
            conn = self._get_sqlite()
            cur = conn.execute("DELETE FROM leads WHERE id = ?", (lead_id,))
            deleted = cur.rowcount > 0
            conn.commit()
            conn.close()
            return deleted

    def requeue_failed_leads(self) -> int:
        ts = now_iso()
        with self._lock:
            conn = self._get_sqlite()
            cur = conn.execute(
                """
                UPDATE leads
                SET message_status = 'queued',
                    is_relevant = 1,
                    error_reason = NULL,
                    synced_to_supabase = 0,
                    updated_at = ?
                WHERE message_status = 'failed'
                  AND phone IS NOT NULL
                  AND phone != ''
                """,
                (ts,),
            )
            count = cur.rowcount
            conn.commit()
            conn.close()
            return int(count)

    def export_leads_csv(self, bucket: str = "relevant", search: str | None = None) -> str:
        leads = self.list_leads(bucket=bucket, search=search, limit=5000)
        buf = io.StringIO()
        fields = [
            "id",
            "company_name",
            "clean_name",
            "phone",
            "category",
            "city",
            "site_diagnosis",
            "website",
            "score",
            "message_status",
            "sent_at",
            "replied_at",
            "last_reply_text",
            "trigger_message",
            "source",
        ]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for l in leads:
            writer.writerow(l)
        return buf.getvalue()

    def get_dashboard_stats(self) -> dict:
        with self._lock:
            conn = self._get_sqlite()
            cur = conn.cursor()

            total = cur.execute("SELECT COUNT(*) FROM leads").fetchone()[0]
            relevant = cur.execute("SELECT COUNT(*) FROM leads WHERE is_relevant = 1").fetchone()[0]
            will_receive = cur.execute(
                "SELECT COUNT(*) FROM leads WHERE is_relevant = 1 AND message_status IN ('pending', 'queued')"
            ).fetchone()[0]
            sent = cur.execute("SELECT COUNT(*) FROM leads WHERE message_status IN ('sent', 'replied')").fetchone()[0]
            replied = cur.execute("SELECT COUNT(*) FROM leads WHERE message_status = 'replied'").fetchone()[0]
            failed = cur.execute("SELECT COUNT(*) FROM leads WHERE message_status IN ('failed', 'opt_out')").fetchone()[0]
            has_site_count = cur.execute("SELECT COUNT(*) FROM leads WHERE has_site = 1").fetchone()[0]
            avg_score_row = cur.execute("SELECT AVG(score) FROM leads WHERE is_relevant = 1").fetchone()[0]

            diag_rows = cur.execute(
                """
                SELECT site_diagnosis, COUNT(*) as cnt
                FROM leads
                GROUP BY site_diagnosis
                """
            ).fetchall()

            top_cats = cur.execute(
                """
                SELECT COALESCE(category, 'Outros') as cat, COUNT(*) as cnt
                FROM leads
                WHERE is_relevant = 1
                GROUP BY COALESCE(category, 'Outros')
                ORDER BY cnt DESC
                LIMIT 6
                """
            ).fetchall()

            conn.close()

        return {
            "total_leads": total,
            "relevant_leads": relevant,
            "will_receive": will_receive,
            "sent_leads": sent,
            "replied_leads": replied,
            "failed_leads": failed,
            "has_site_leads": has_site_count,
            "sent_today": self.count_sent_today(),
            "avg_relevant_score": round(float(avg_score_row or 0), 1),
            "diagnosis_breakdown": {r["site_diagnosis"]: r["cnt"] for r in diag_rows},
            "top_categories": [{"category": r["cat"], "count": r["cnt"]} for r in top_cats],
            "supabase": self.check_supabase(force=False),
        }

    def get_settings(self) -> dict:
        with self._lock:
            conn = self._get_sqlite()
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
            conn.close()
        result = dict(DEFAULT_SETTINGS)
        for r in rows:
            try:
                result[r["key"]] = json.loads(r["value"])
            except Exception:
                result[r["key"]] = r["value"]
        return result

    def update_settings(self, updates: dict) -> dict:
        with self._lock:
            conn = self._get_sqlite()
            for k, v in updates.items():
                if k in DEFAULT_SETTINGS:
                    conn.execute(
                        "INSERT OR REPLACE INTO app_settings (key, value) VALUES (?, ?)",
                        (k, json.dumps(v)),
                    )
            conn.commit()
            conn.close()
        return self.get_settings()

    def is_file_processed(self, filename: str) -> bool:
        with self._lock:
            conn = self._get_sqlite()
            row = conn.execute("SELECT 1 FROM processed_files WHERE filename = ?", (filename,)).fetchone()
            conn.close()
            return row is not None

    def mark_file_processed(self, filename: str, total_rows: int, inserted_rows: int):
        with self._lock:
            conn = self._get_sqlite()
            conn.execute(
                """
                INSERT OR REPLACE INTO processed_files (filename, total_rows, inserted_rows, processed_at)
                VALUES (?, ?, ?, ?)
                """,
                (filename, total_rows, inserted_rows, now_iso()),
            )
            conn.commit()
            conn.close()

    def create_scraper_job(self, query: str, location: str = "") -> int:
        with self._lock:
            conn = self._get_sqlite()
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO scraper_jobs (query, location, status, created_at)
                VALUES (?, ?, 'running', ?)
                """,
                (query, location, now_iso()),
            )
            job_id = cur.lastrowid
            conn.commit()
            conn.close()
            return job_id

    def finish_scraper_job(
        self,
        job_id: int,
        status: str,
        found_count: int = 0,
        inserted_count: int = 0,
        relevant_count: int = 0,
        error_message: str | None = None,
    ):
        with self._lock:
            conn = self._get_sqlite()
            conn.execute(
                """
                UPDATE scraper_jobs
                SET status = ?, found_count = ?, inserted_count = ?, relevant_count = ?,
                    error_message = ?, finished_at = ?
                WHERE id = ?
                """,
                (status, found_count, inserted_count, relevant_count, error_message, now_iso(), job_id),
            )
            conn.commit()
            conn.close()

    def list_scraper_jobs(self, limit: int = 20) -> list[dict]:
        with self._lock:
            conn = self._get_sqlite()
            rows = conn.execute(
                "SELECT * FROM scraper_jobs ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            conn.close()
            return [dict(r) for r in rows]


db = LeadRepository()
