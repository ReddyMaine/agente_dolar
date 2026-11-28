import atexit
import os
import subprocess
import sys
import time
from pathlib import Path
import requests

BASE_DIR = Path(__file__).resolve().parent.parent
WA_DIR = BASE_DIR / "whatsapp_service"
WA_PORT = int(os.getenv("WA_PORT", "3001"))
WA_BASE_URL = f"http://127.0.0.1:{WA_PORT}"
PYTHON_PORT = int(os.getenv("PORT", "8000"))
OWNER_DEFAULT_PHONE = os.getenv("OWNER_WHATSAPP", "")

_bridge_proc: subprocess.Popen | None = None


def is_bridge_alive() -> bool:
    try:
        r = requests.get(f"{WA_BASE_URL}/status", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


def stop_bridge():
    """Cleanly terminates the spawned Node/Baileys WhatsApp bridge if owned by this process."""
    global _bridge_proc
    if _bridge_proc is not None and _bridge_proc.poll() is None:
        try:
            _bridge_proc.terminate()
            _bridge_proc.wait(timeout=3)
        except Exception:
            try:
                _bridge_proc.kill()
            except Exception:
                pass
    _bridge_proc = None


atexit.register(stop_bridge)


def ensure_bridge_running(business_phone: str | None = None) -> bool:
    """
    Ensures the local Node/Baileys WhatsApp Business bridge is running on port 3001.
    Spawns `node server.js` automatically if not already listening.
    """
    global _bridge_proc
    if is_bridge_alive():
        return True

    server_js = WA_DIR / "server.js"
    if not server_js.exists():
        return False

    try:
        env = os.environ.copy()
        env["WA_PORT"] = str(WA_PORT)
        env["PYTHON_BACKEND_URL"] = f"http://127.0.0.1:{PYTHON_PORT}"
        digits = "".join(ch for ch in str(business_phone or OWNER_DEFAULT_PHONE) if ch.isdigit())
        if len(digits) in (10, 11):
            digits = "55" + digits
        env["WA_BUSINESS_NUMBER"] = digits or ""

        creationflags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        _bridge_proc = subprocess.Popen(
            ["node", str(server_js)],
            cwd=str(WA_DIR),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        for _ in range(12):
            time.sleep(0.5)
            if is_bridge_alive():
                return True
    except Exception:
        return False
    return is_bridge_alive()


def get_whatsapp_status() -> dict:
    try:
        r = requests.get(f"{WA_BASE_URL}/status", timeout=1.5)
        if r.status_code == 200:
            data = r.json()
            data["bridgeOnline"] = True
            return data
    except Exception as e:
        return {
            "bridgeOnline": False,
            "status": "bridge_starting",
            "connected": False,
            "configuredBusinessPhone": os.getenv("OWNER_WHATSAPP", ""),
            "lastError": f"Iniciando serviço WhatsApp Business local... ({type(e).__name__})",
        }
    return {"bridgeOnline": False, "status": "bridge_offline", "connected": False}


def connect_whatsapp(reset: bool = False) -> dict:
    if not ensure_bridge_running():
        return {"ok": False, "error": "Ponte WhatsApp local não está respondendo. Verifique se o Node.js está instalado."}
    try:
        r = requests.post(f"{WA_BASE_URL}/connect", json={"reset": reset}, timeout=8)
        return r.json()
    except Exception as e:
        return {"ok": False, "error": f"Falha ao conectar ponte WhatsApp: {e}"}


def request_pairing_code(phone: str = OWNER_DEFAULT_PHONE) -> dict:
    if not ensure_bridge_running(business_phone=phone):
        return {"ok": False, "error": "Ponte WhatsApp local não está respondendo."}
    try:
        r = requests.post(f"{WA_BASE_URL}/pair", json={"phone": phone}, timeout=15)
        return r.json()
    except Exception as e:
        return {"ok": False, "error": f"Falha ao gerar código de pareamento: {e}"}


def logout_whatsapp() -> dict:
    if not ensure_bridge_running():
        return {"ok": False, "error": "Ponte WhatsApp local não está respondendo."}
    try:
        r = requests.post(f"{WA_BASE_URL}/logout", json={}, timeout=8)
        return r.json()
    except Exception as e:
        return {"ok": False, "error": f"Falha ao desconectar WhatsApp: {e}"}


def check_whatsapp_number(phone: str) -> dict:
    if not ensure_bridge_running():
        return {"ok": False, "exists": False, "error": "Ponte WhatsApp local indisponível."}
    try:
        r = requests.post(f"{WA_BASE_URL}/check-number", json={"phone": phone}, timeout=12)
        data = r.json()
        data["http_status"] = r.status_code
        return data
    except Exception as e:
        return {"ok": False, "exists": False, "error": str(e), "http_status": 500}


def send_whatsapp_message(phone: str, message: str) -> dict:
    if not ensure_bridge_running():
        return {"ok": False, "error": "Ponte WhatsApp local indisponível.", "http_status": 503}
    try:
        r = requests.post(
            f"{WA_BASE_URL}/send",
            json={"phone": phone, "message": message},
            timeout=25,
        )
        data = r.json()
        data["http_status"] = r.status_code
        return data
    except Exception as e:
        return {"ok": False, "error": str(e), "http_status": 500}
