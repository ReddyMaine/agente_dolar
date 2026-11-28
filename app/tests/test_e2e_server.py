import os
from pathlib import Path
import subprocess
import sys
import time
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
APP_DIR = ROOT_DIR / "app"
WA_DIR = APP_DIR / "whatsapp_service"

TEST_API_PORT = 8099
TEST_WA_PORT = 3099
API_BASE = f"http://127.0.0.1:{TEST_API_PORT}"
WA_BASE = f"http://127.0.0.1:{TEST_WA_PORT}"


def wait_for_http(url: str, timeout: float = 12.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(url, timeout=1.5)
            if r.status_code == 200:
                return True
        except Exception:
            pass
        time.sleep(0.4)
    return False


def run_e2e():
    env = os.environ.copy()
    env["WA_PORT"] = str(TEST_WA_PORT)
    env["PORT"] = str(TEST_API_PORT)
    env["PYTHON_BACKEND_URL"] = API_BASE

    wa_proc = None
    api_proc = None
    created_lead_id = None

    try:
        print("[1/5] Starting Node WhatsApp Bridge on port", TEST_WA_PORT)
        wa_proc = subprocess.Popen(
            ["node", str(WA_DIR / "server.js")],
            cwd=str(WA_DIR),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert wait_for_http(f"{WA_BASE}/health", timeout=10.0), "WhatsApp Bridge failed to start!"
        wa_health = requests.get(f"{WA_BASE}/health", timeout=3).json()
        wa_status = requests.get(f"{WA_BASE}/status", timeout=3).json()
        assert wa_health.get("ok") is True
        assert "status" in wa_status
        print(f"      -> Bridge OK (status={wa_status['status']}, configured={wa_status.get('configuredBusinessPhone')})")

        print("[2/5] Starting FastAPI Server on port", TEST_API_PORT)
        api_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(TEST_API_PORT),
            ],
            cwd=str(APP_DIR),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert wait_for_http(f"{API_BASE}/api/overview", timeout=12.0), "FastAPI server failed to start!"
        print("      -> FastAPI OK")

        print("[3/5] Verifying Dashboard & Static Assets")
        r_html = requests.get(f"{API_BASE}/", timeout=5)
        assert r_html.status_code == 200 and "Agente Dólar" in r_html.text
        r_js = requests.get(f"{API_BASE}/static/app.js", timeout=5)
        assert r_js.status_code == 200 and "createManualLead" in r_js.text
        r_css = requests.get(f"{API_BASE}/static/styles.css", timeout=5)
        assert r_css.status_code == 200 and "badge-replied" in r_css.text

        ov = requests.get(f"{API_BASE}/api/overview", timeout=5).json()
        assert ov["whatsapp"]["bridgeOnline"] is True
        assert ov["stats"]["total_leads"] > 0
        assert "within_business_hours" in ov["runtime"]
        print(
            f"      -> Overview OK (total={ov['stats']['total_leads']}, "
            f"relevant={ov['stats']['relevant_leads']}, bridgeOnline={ov['whatsapp']['bridgeOnline']})"
        )

        print("[4/5] Testing Full Lead Lifecycle (Create -> Patch -> Reply Webhook -> Export -> Delete)")
        create_resp = requests.post(
            f"{API_BASE}/api/leads",
            json={
                "company_name": "Clínica Teste E2E | Estética em São Paulo",
                "phone": "(11) 99000-1234",
                "category": "Clínica de Estética",
                "city": "Rua Teste, 100, São Paulo, SP",
                "website": "",
            },
            timeout=5,
        )
        assert create_resp.status_code == 200, f"Create failed: {create_resp.text}"
        created = create_resp.json()["lead"]
        created_lead_id = created["id"]
        assert created["clean_name"] == "Clínica Teste E2E"
        assert created["is_relevant"] is True
        assert created["message_status"] == "queued"
        assert created["trigger_message"] and "Clínica Teste E2E" in created["trigger_message"]

        # Update lead trigger message
        patch_resp = requests.patch(
            f"{API_BASE}/api/leads/{created_lead_id}",
            json={"trigger_message": "Mensagem gatilho ajustada E2E"},
            timeout=5,
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["lead"]["trigger_message"] == "Mensagem gatilho ajustada E2E"

        # Simulate incoming WhatsApp reply webhook (using 12-digit BR variant without 9th digit)
        webhook_resp = requests.post(
            f"{API_BASE}/api/whatsapp/webhook/incoming",
            json={
                "phone": "551190001234",
                "text": "Olá! Tenho interesse sim, pode mandar a prévia!",
                "pushName": "Dra Teste",
            },
            timeout=5,
        )
        assert webhook_resp.status_code == 200
        wh_data = webhook_resp.json()
        assert wh_data["matched"] is True and wh_data["status"] == "replied"

        # Verify replied bucket shows the lead
        replied_list = requests.get(f"{API_BASE}/api/leads?bucket=replied", timeout=5).json()
        assert any(l["id"] == created_lead_id for l in replied_list["leads"])

        # Verify CSV export
        csv_resp = requests.get(f"{API_BASE}/api/leads/export?bucket=replied", timeout=5)
        assert csv_resp.status_code == 200
        assert "Clínica Teste E2E" in csv_resp.text

        # Requeue-failed endpoint
        req_resp = requests.post(f"{API_BASE}/api/leads/requeue-failed", timeout=5)
        assert req_resp.status_code == 200 and req_resp.json()["ok"] is True

        # Clean up test lead
        del_resp = requests.delete(f"{API_BASE}/api/leads/{created_lead_id}", timeout=5)
        assert del_resp.status_code == 200
        created_lead_id = None
        print("      -> Full Lead Lifecycle + Webhook + CSV Export OK")

        print("[5/5] Shutting down test servers cleanly")
    finally:
        if created_lead_id is not None:
            try:
                requests.delete(f"{API_BASE}/api/leads/{created_lead_id}", timeout=3)
            except Exception:
                pass
        for proc in (api_proc, wa_proc):
            if proc and proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=4)
                except Exception:
                    proc.kill()

    print("\n✅ ALL END-TO-END INTEGRATION TESTS PASSED!")


if __name__ == "__main__":
    run_e2e()
