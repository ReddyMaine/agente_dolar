import random
import threading
import time
import unicodedata
from collections import deque
from datetime import datetime

from agents.message_generator import generate_trigger_message
from automation.whatsapp_client import (
    ensure_bridge_running,
    get_whatsapp_status,
    send_whatsapp_message,
    stop_bridge,
)
from database.supabase import db
from ingestion.ingest_excel import ingest_all_pending_uploads
from scraper.maps_scraper import run_maps_scraper_job

OPT_OUT_KEYWORDS = (
    "pare",
    "parar",
    "sair",
    "remover",
    "descadastrar",
    "nao tenho interesse",
    "nao quero",
    "bloquear",
    "nao mande mais",
    "nao enviar mais",
    "stop",
)


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in nfkd if not unicodedata.combining(c)).lower().strip()


def is_opt_out_message(text: str) -> bool:
    norm = _strip_accents(text)
    if not norm:
        return False
    return any(k in norm for k in OPT_OUT_KEYWORDS)


def is_within_business_hours(settings: dict, now_dt: datetime | None = None) -> tuple[bool, str | None]:
    if not settings.get("business_hours_enabled", True):
        return True, None
    dt = now_dt or datetime.now()
    if settings.get("work_weekdays_only", False) and dt.weekday() >= 5:
        return False, "Fora dos dias úteis (seg–sex)"
    start_h = max(0, min(23, int(settings.get("work_start_hour", 8))))
    end_h = max(1, min(24, int(settings.get("work_end_hour", 20))))
    if start_h <= dt.hour < end_h:
        return True, None
    return False, f"Fora do horário comercial ({start_h:02d}h–{end_h:02d}h)"


class AutomationEngine:
    """
    Coordinates the complete automated pipeline:
      1. Automatic Maps Scraper execution (scheduled rotation + on-demand)
      2. Automatic Excel/CSV uploads folder ingestion
      3. Personalized Trigger Message generation
      4. Automated WhatsApp Business queue dispatching with business-hours & anti-ban cadence
      5. Incoming reply & opt-out tracking from WhatsApp Business
    """

    def __init__(self):
        self._running = False
        self._thread: threading.Thread | None = None
        self._send_lock = threading.Lock()
        self._logs = deque(maxlen=150)
        self._next_send_at: float = 0.0
        self._last_upload_scan: float = 0.0
        self._last_auto_scrape: float = 0.0
        self._scrape_query_idx: int = 0
        self._is_scraping: bool = False
        self._is_sending: bool = False
        self._autopilot_pause_reason: str | None = None

    def log(self, level: str, message: str):
        stamp = datetime.now().strftime("%H:%M:%S")
        self._logs.appendleft(
            {
                "time": stamp,
                "level": level,  # info | success | warning | error
                "message": message,
            }
        )

    def get_logs(self) -> list[dict]:
        return list(self._logs)

    def get_runtime_state(self) -> dict:
        settings = db.get_settings()
        in_hours, hours_reason = is_within_business_hours(settings)
        remaining_wait = max(0, int(self._next_send_at - time.time()))
        pause_reason = self._autopilot_pause_reason
        if settings.get("autopilot_enabled") and not in_hours:
            pause_reason = hours_reason
        return {
            "worker_running": self._running,
            "is_scraping": self._is_scraping,
            "is_sending": self._is_sending,
            "next_dispatch_in_sec": remaining_wait,
            "within_business_hours": in_hours,
            "autopilot_pause_reason": pause_reason,
        }

    def on_settings_updated(self, prev: dict, updated: dict):
        if prev.get("autopilot_enabled") != updated.get("autopilot_enabled"):
            if updated.get("autopilot_enabled"):
                self._next_send_at = 0.0
                self._autopilot_pause_reason = None
                self.log("info", "Piloto Automático de disparos WhatsApp foi ATIVADO 🚀.")
            else:
                self._autopilot_pause_reason = None
                self.log("info", "Piloto Automático de disparos WhatsApp foi PAUSADO ⏸️.")

    def start(self):
        if self._running:
            return
        self._running = True
        owner = db.get_settings().get("owner_whatsapp") or "não configurado"
        self.log("info", f"Motor de automação iniciado (WhatsApp Business alvo: {owner}).")
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        stop_bridge()

    def run_autopilot_tick(self, settings: dict | None = None, now: float | None = None) -> dict:
        """
        Executes a single autopilot dispatch evaluation step.
        Returns a structured dict describing the outcome (for observability and testing).
        """
        if settings is None:
            settings = db.get_settings()
        now = time.time() if now is None else now

        if not settings.get("autopilot_enabled", False):
            self._autopilot_pause_reason = None
            return {"action": "disabled"}

        if self._is_sending or now < self._next_send_at:
            return {"action": "waiting"}

        in_hours, hours_reason = is_within_business_hours(settings)
        if not in_hours:
            self._autopilot_pause_reason = hours_reason
            self._next_send_at = now + 30
            return {"action": "outside_hours", "reason": hours_reason}

        daily_limit = int(settings.get("daily_limit") or 80)
        sent_today = db.count_sent_today()
        if sent_today >= daily_limit:
            self._autopilot_pause_reason = f"Limite diário atingido ({sent_today}/{daily_limit})"
            self._next_send_at = now + 60
            return {"action": "daily_limit_reached", "sent_today": sent_today, "daily_limit": daily_limit}

        wa = get_whatsapp_status()
        if not wa.get("connected"):
            self._autopilot_pause_reason = "WhatsApp Business desconectado"
            self._next_send_at = now + 15
            return {"action": "wa_disconnected"}

        min_score = int(settings.get("min_score") or 50)
        lead = db.get_next_lead_to_send(min_score=min_score)
        if not lead:
            self._autopilot_pause_reason = "Fila vazia — aguardando novos leads qualificados"
            self._next_send_at = now + 15
            return {"action": "queue_empty"}

        self._autopilot_pause_reason = None
        res = self.dispatch_lead(lead["id"], settings=settings)
        min_d = max(10, int(settings.get("min_delay_sec") or 35))
        max_d = max(min_d, int(settings.get("max_delay_sec") or 75))
        if res.get("ok"):
            wait_s = random.randint(min_d, max_d)
            self._next_send_at = time.time() + wait_s
            self.log("info", f"Próximo disparo automático agendado em {wait_s}s (proteção anti-bloqueio).")
            return {"action": "sent", "lead_id": lead["id"], "next_wait": wait_s}

        # Shorter pause on invalid number so queue advances smoothly
        self._next_send_at = time.time() + 8
        return {"action": "failed", "lead_id": lead["id"], "error": res.get("error")}

    def _loop(self):
        # Start WhatsApp bridge in background
        owner = db.get_settings().get("owner_whatsapp") or ""
        ensure_bridge_running(business_phone=owner)

        while self._running:
            try:
                settings = db.get_settings()
                now = time.time()

                # 1. Watch app/uploads/ folder automatically
                if settings.get("auto_ingest_uploads", True) and (now - self._last_upload_scan) >= 20:
                    self._last_upload_scan = now
                    summary = ingest_all_pending_uploads(force=False)
                    if summary["files_processed"] > 0:
                        self.log(
                            "success",
                            f"Importação automática: {summary['files_processed']} planilha(s), "
                            f"{summary['inserted']} novos leads ({summary['relevant']} relevantes na fila).",
                        )

                # 2. Scheduled Maps Scraper
                if settings.get("auto_scrape_enabled", False) and not self._is_scraping:
                    interval_sec = max(5, int(settings.get("auto_scrape_interval_min") or 60)) * 60
                    if (now - self._last_auto_scrape) >= interval_sec:
                        self._last_auto_scrape = now
                        queries = [
                            q.strip()
                            for q in str(settings.get("auto_scrape_queries") or "").splitlines()
                            if q.strip()
                        ]
                        if queries:
                            q = queries[self._scrape_query_idx % len(queries)]
                            self._scrape_query_idx += 1
                            self.trigger_scrape_background(query=q, location="", max_results=30)

                # 3. Autopilot WhatsApp Business Queue Dispatcher
                self.run_autopilot_tick(settings=settings, now=now)
            except Exception as e:
                self.log("error", f"Erro no ciclo de automação: {e}")

            time.sleep(3)

    def dispatch_lead(
        self,
        lead_id: int,
        custom_message: str | None = None,
        settings: dict | None = None,
        force: bool = False,
    ) -> dict:
        with self._send_lock:
            lead = db.get_lead_by_id(lead_id)
            if not lead:
                return {"ok": False, "error": "Lead não encontrado."}
            if not lead.get("phone"):
                db.mark_lead_failed(lead_id, "Lead sem telefone válido.")
                return {"ok": False, "error": "Lead sem telefone válido."}
            if not force and lead.get("message_status") in ("sent", "replied", "opt_out"):
                return {
                    "ok": False,
                    "error": f"Lead já possui status '{lead.get('message_status')}'. Reenfileire antes de reenviar.",
                }

            if settings is None:
                settings = db.get_settings()

            msg = (custom_message or "").strip() or lead.get("trigger_message")
            if not msg:
                msg = generate_trigger_message(
                    lead,
                    custom_template=settings.get("custom_trigger_template") or None,
                    use_ai=bool(settings.get("use_ai_generator", True)),
                )
                db.update_lead_message(lead_id, msg)

            self._is_sending = True
            try:
                res = send_whatsapp_message(lead["phone"], msg)
                if res.get("ok"):
                    db.mark_lead_sent(
                        lead_id=lead_id,
                        whatsapp_jid=res.get("jid"),
                        message_text=msg,
                    )
                    self.log(
                        "success",
                        f"✅ Mensagem gatilho enviada para {lead.get('clean_name') or lead['company_name']} ({lead['phone']}).",
                    )
                    return {"ok": True, "lead_id": lead_id, "jid": res.get("jid")}
                else:
                    err = res.get("error") or "Falha no envio WhatsApp"
                    # Only mark lead failed if number doesn't have WhatsApp; if WhatsApp is disconnected keep in queue!
                    if res.get("code") == "NO_WHATSAPP" or res.get("http_status") in (400, 404):
                        db.mark_lead_failed(lead_id, err)
                        self.log("warning", f"⚠️ {lead.get('clean_name') or lead['company_name']}: {err}")
                    else:
                        self.log("error", f"❌ Não enviado para {lead.get('clean_name') or lead['company_name']}: {err}")
                    return {"ok": False, "error": err}
            finally:
                self._is_sending = False

    def handle_incoming_reply(
        self,
        phone: str,
        text: str,
        push_name: str | None = None,
        jid: str | None = None,
    ) -> dict:
        lead = db.find_lead_by_phone_variants(phone)
        if not lead:
            return {"matched": False, "phone": phone}

        opt_out = is_opt_out_message(text)
        db.mark_lead_replied(lead["id"], reply_text=text, opt_out=opt_out)
        name = lead.get("clean_name") or lead.get("company_name") or push_name or phone
        snippet = (text or "").replace("\n", " ")[:90]
        if opt_out:
            self.log("warning", f"🛑 Opt-out recebido de {name} ({lead['phone']}): \"{snippet}\"")
        else:
            self.log("success", f"💬 Nova resposta de {name} ({lead['phone']}): \"{snippet}\"")
        return {
            "matched": True,
            "lead_id": lead["id"],
            "opt_out": opt_out,
            "status": "opt_out" if opt_out else "replied",
        }

    def trigger_scrape_background(self, query: str, location: str = "", max_results: int = 40):
        if self._is_scraping:
            return False

        def _worker():
            self._is_scraping = True
            full_q = f"{query} em {location}".strip() if location else query
            self.log("info", f"🔍 Iniciando Maps Scraper para: '{full_q}' (até {max_results} resultados)...")
            try:
                res = run_maps_scraper_job(query=query, location=location, max_results=max_results, save_excel=True)
                if res.get("ok"):
                    if res["found"] == 0:
                        self.log(
                            "warning",
                            f"⚠️ Scraper ('{res['query']}') retornou 0 resultados. Tente outro nicho/cidade ou suba uma planilha .xlsx/.csv.",
                        )
                    else:
                        self.log(
                            "success",
                            f"🎯 Scraper concluído ('{res['query']}'): {res['found']} encontrados, "
                            f"{res['inserted']} novos salvos, {res['relevant']} relevantes prontos para disparo!",
                        )
                else:
                    self.log("error", f"Falha no Scraper ('{full_q}'): {res.get('error')}")
            finally:
                self._is_scraping = False

        threading.Thread(target=_worker, daemon=True).start()
        return True

    def regenerate_pending_messages(self) -> int:
        settings = db.get_settings()
        pending = db.list_leads(bucket="will_receive", limit=1000)
        count = 0
        for lead in pending:
            msg = generate_trigger_message(
                lead,
                custom_template=settings.get("custom_trigger_template") or None,
                use_ai=bool(settings.get("use_ai_generator", True)),
            )
            db.update_lead_message(lead["id"], msg)
            count += 1
        self.log("info", f"✨ Mensagens gatilho regeneradas para {count} leads na fila.")
        return count


engine = AutomationEngine()
