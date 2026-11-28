from contextlib import asynccontextmanager
import os
from pathlib import Path
import shutil
import sys

from dotenv import set_key, load_dotenv
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from automation.pipeline import engine
from automation.whatsapp_client import (
    check_whatsapp_number,
    connect_whatsapp,
    get_whatsapp_status,
    logout_whatsapp,
    request_pairing_code,
    send_whatsapp_message,
)
from database.supabase import db
from ingestion.ingest_excel import ingest_all_pending_uploads, ingest_excel_file
from ingestion.lead_processor import process_and_save_lead

STATIC_DIR = BASE_DIR / "static"
UPLOADS_DIR = BASE_DIR / "uploads"
ENV_PATH = BASE_DIR / ".env"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Background worker handles initial uploads scan & WhatsApp bridge startup non-blockingly
    engine.start()
    yield
    engine.stop()


app = FastAPI(
    title="Agente Dólar - Automação de Leads & WhatsApp Business",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


class ScraperRunRequest(BaseModel):
    query: str
    location: str = ""
    max_results: int = 40


class LeadCreateRequest(BaseModel):
    company_name: str
    phone: str
    category: str = ""
    city: str = ""
    website: str = ""
    instagram: str = ""
    emails: str = ""


class LeadUpdateRequest(BaseModel):
    trigger_message: str | None = None
    message_status: str | None = None


class LeadSendRequest(BaseModel):
    custom_message: str | None = None
    force: bool = False


class PairRequest(BaseModel):
    phone: str | None = None


class ConnectRequest(BaseModel):
    reset: bool = False


class CheckNumberRequest(BaseModel):
    phone: str


class IncomingWebhookPayload(BaseModel):
    jid: str | None = None
    phone: str
    text: str
    pushName: str | None = None
    timestamp: str | None = None


class TestMessageRequest(BaseModel):
    phone: str | None = None
    message: str | None = None


class EnvConfigRequest(BaseModel):
    database_url: str | None = None
    postgres_host: str | None = None
    postgres_password: str | None = None
    gemini_api_key: str | None = None
    openai_api_key: str | None = None
    google_places_api_key: str | None = None
    serper_api_key: str | None = None


@app.get("/")
def serve_dashboard():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/overview")
def get_overview():
    return {
        "stats": db.get_dashboard_stats(),
        "whatsapp": get_whatsapp_status(),
        "settings": db.get_settings(),
        "runtime": engine.get_runtime_state(),
        "logs": engine.get_logs()[:40],
        "scraper_jobs": db.list_scraper_jobs(limit=10),
    }


@app.get("/api/leads")
def api_list_leads(
    bucket: str = Query("relevant", description="relevant | will_receive | sent | replied | failed | all"),
    search: str | None = Query(None),
    category: str | None = Query(None),
    min_score: int | None = Query(None),
    limit: int = Query(500),
):
    leads = db.list_leads(
        bucket=bucket,
        search=search,
        category=category,
        min_score=min_score,
        limit=limit,
    )
    return {"bucket": bucket, "count": len(leads), "leads": leads}


@app.post("/api/leads")
def api_create_lead(body: LeadCreateRequest):
    if not body.company_name.strip():
        raise HTTPException(status_code=400, detail="Informe o nome da empresa.")
    if not body.phone.strip():
        raise HTTPException(status_code=400, detail="Informe o telefone/WhatsApp do lead.")

    res = process_and_save_lead(
        {
            "company_name": body.company_name.strip(),
            "phone": body.phone.strip(),
            "category": body.category.strip() or None,
            "address": body.city.strip() or None,
            "website": body.website.strip() or None,
            "instagram": body.instagram.strip() or None,
            "emails": body.emails.strip() or None,
        },
        source="manual",
    )
    if not res.get("inserted"):
        raise HTTPException(status_code=409, detail="Já existe um lead cadastrado com este telefone.")

    lead = db.get_lead_by_id(res["lead_id"])
    engine.log(
        "success",
        f"➕ Lead manual adicionado: {lead.get('clean_name') or lead['company_name']} (score {lead['score']}).",
    )
    return {"ok": True, "lead": lead, "relevant": res["relevant"]}


@app.get("/api/leads/export")
def api_export_leads(
    bucket: str = Query("relevant"),
    search: str | None = Query(None),
):
    csv_content = db.export_leads_csv(bucket=bucket, search=search)
    # UTF-8 BOM so Excel opens Portuguese accents properly
    return Response(
        content=("\ufeff" + csv_content).encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="leads_{bucket}.csv"'},
    )


@app.post("/api/leads/requeue-failed")
def api_requeue_failed():
    count = db.requeue_failed_leads()
    engine.log("info", f"🔁 {count} lead(s) com falha recolocados na fila 'Ainda Vão Receber'.")
    return {"ok": True, "requeued": count}


@app.patch("/api/leads/{lead_id}")
def api_update_lead(lead_id: int, body: LeadUpdateRequest):
    lead = db.get_lead_by_id(lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado.")
    msg = body.trigger_message if body.trigger_message is not None else (lead.get("trigger_message") or "")
    db.update_lead_message(lead_id, msg, message_status=body.message_status)
    return {"ok": True, "lead": db.get_lead_by_id(lead_id)}


@app.delete("/api/leads/{lead_id}")
def api_delete_lead(lead_id: int):
    lead = db.get_lead_by_id(lead_id)
    if not lead:
        raise HTTPException(status_code=404, detail="Lead não encontrado.")
    db.delete_lead(lead_id)
    engine.log("info", f"🗑️ Lead removido: {lead.get('clean_name') or lead['company_name']}.")
    return {"ok": True, "deleted_id": lead_id}


@app.post("/api/leads/{lead_id}/send")
def api_send_lead_now(lead_id: int, body: LeadSendRequest | None = None):
    custom_msg = body.custom_message if body else None
    force = bool(body.force) if body else False
    result = engine.dispatch_lead(lead_id, custom_message=custom_msg, force=force)
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("error") or "Erro ao enviar mensagem.")
    return result


@app.post("/api/scraper/run")
def api_run_scraper(body: ScraperRunRequest):
    if not body.query.strip():
        raise HTTPException(status_code=400, detail="Informe o nicho/termo de busca.")
    started = engine.trigger_scrape_background(
        query=body.query.strip(),
        location=body.location.strip(),
        max_results=max(5, min(int(body.max_results), 120)),
    )
    if not started:
        raise HTTPException(status_code=409, detail="Já existe uma coleta do Maps Scraper em andamento.")
    return {"ok": True, "message": "Coleta iniciada em segundo plano."}


@app.get("/api/scraper/jobs")
def api_scraper_jobs():
    return {"jobs": db.list_scraper_jobs(limit=25)}


@app.post("/api/uploads/file")
async def api_upload_excel(file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith((".xlsx", ".csv")):
        raise HTTPException(status_code=400, detail="Envie um arquivo .xlsx ou .csv válido.")
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    dest = UPLOADS_DIR / file.filename
    with dest.open("wb") as f:
        shutil.copyfileobj(file.file, f)

    res = ingest_excel_file(dest, force=True)
    engine.log(
        "success",
        f"📂 Planilha '{file.filename}' importada: {res['inserted']} novos leads ({res['relevant']} relevantes).",
    )
    return {"ok": True, "result": res}


@app.post("/api/uploads/scan")
def api_scan_uploads():
    summary = ingest_all_pending_uploads(force=False)
    return {"ok": True, "summary": summary}


@app.get("/api/whatsapp/status")
def api_wa_status():
    return get_whatsapp_status()


@app.post("/api/whatsapp/connect")
def api_wa_connect(body: ConnectRequest):
    return connect_whatsapp(reset=body.reset)


@app.post("/api/whatsapp/pair")
def api_wa_pair(body: PairRequest):
    phone = (body.phone or db.get_settings().get("owner_whatsapp") or os.getenv("OWNER_WHATSAPP", "")).strip()
    if not phone:
        raise HTTPException(
            status_code=400,
            detail="Configure seu número de WhatsApp Business em 'Configurar Gatilho' (ou OWNER_WHATSAPP no .env) antes de gerar o código.",
        )
    res = request_pairing_code(phone=phone)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Falha ao solicitar código de pareamento.")
    engine.log("info", f"📱 Código de pareamento WhatsApp Business gerado para {phone}: {res.get('pairingCode')}")
    return res


@app.post("/api/whatsapp/logout")
def api_wa_logout():
    engine.log("warning", "Sessão do WhatsApp desconectada manualmente pelo painel.")
    return logout_whatsapp()


@app.post("/api/whatsapp/check")
def api_wa_check(body: CheckNumberRequest):
    res = check_whatsapp_number(body.phone)
    if not res.get("ok"):
        raise HTTPException(status_code=res.get("http_status", 400), detail=res.get("error") or "Erro ao validar número.")
    return res


@app.post("/api/whatsapp/webhook/incoming")
def api_wa_incoming_webhook(body: IncomingWebhookPayload):
    return engine.handle_incoming_reply(
        phone=body.phone,
        text=body.text,
        push_name=body.pushName,
        jid=body.jid,
    )


@app.post("/api/whatsapp/test")
def api_wa_test(body: TestMessageRequest):
    wa_state = get_whatsapp_status()
    owner_phone = (
        body.phone
        or db.get_settings().get("owner_whatsapp")
        or os.getenv("OWNER_WHATSAPP", "")
        or wa_state.get("connectedPhone")
        or ""
    ).strip()
    if not owner_phone:
        raise HTTPException(
            status_code=400,
            detail="Configure seu número em 'Configurar Gatilho' ou conecte o WhatsApp antes de testar.",
        )
    msg = body.message or (
        "✅ *Agente Dólar conectado com sucesso!*\n\n"
        f"Seu WhatsApp Business ({owner_phone}) está pronto para disparar mensagens gatilho automáticas para os leads sem site."
    )
    res = send_whatsapp_message(owner_phone, msg)
    if not res.get("ok"):
        raise HTTPException(status_code=400, detail=res.get("error") or "Falha no envio de teste.")
    engine.log("success", f"📲 Mensagem de teste enviada com sucesso para {owner_phone}!")
    return res


@app.post("/api/settings")
def api_update_settings(updates: dict):
    prev = db.get_settings()
    updated = db.update_settings(updates)
    engine.on_settings_updated(prev, updated)
    return {"ok": True, "settings": updated}


@app.post("/api/messages/regenerate")
def api_regenerate_messages():
    count = engine.regenerate_pending_messages()
    return {"ok": True, "regenerated": count}


@app.post("/api/supabase/sync")
def api_supabase_sync():
    res = db.sync_with_supabase()
    if res.get("ok"):
        engine.log(
            "success",
            f"☁️ Sincronização Supabase concluída ({res['pushed']} enviados, {res['pulled']} recebidos).",
        )
    else:
        engine.log(
            "warning",
            f"☁️ Supabase indisponível no momento: {res.get('status', {}).get('last_error')}",
        )
    return res


@app.post("/api/supabase/config")
def api_update_env_config(body: EnvConfigRequest):
    ENV_PATH.touch(exist_ok=True)
    if body.database_url is not None:
        set_key(str(ENV_PATH), "DATABASE_URL", body.database_url.strip())
    if body.postgres_host is not None and body.postgres_host.strip():
        set_key(str(ENV_PATH), "POSTGRES_HOST", body.postgres_host.strip())
    if body.postgres_password is not None and body.postgres_password.strip():
        set_key(str(ENV_PATH), "POSTGRES_PASSWORD", body.postgres_password.strip())
    if body.gemini_api_key is not None:
        set_key(str(ENV_PATH), "GEMINI_API_KEY", body.gemini_api_key.strip())
    if body.openai_api_key is not None:
        set_key(str(ENV_PATH), "OPENAI_API_KEY", body.openai_api_key.strip())
    if body.google_places_api_key is not None:
        set_key(str(ENV_PATH), "GOOGLE_PLACES_API_KEY", body.google_places_api_key.strip())
    if body.serper_api_key is not None:
        set_key(str(ENV_PATH), "SERPER_API_KEY", body.serper_api_key.strip())

    load_dotenv(ENV_PATH, override=True)
    sync_res = db.sync_with_supabase()
    return {"ok": True, "sync": sync_res}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000, reload=False)
