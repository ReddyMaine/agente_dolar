const express = require("express");
const cors = require("cors");
const QRCode = require("qrcode");
const pino = require("pino");
const fs = require("fs");
const path = require("path");
const {
  default: makeWASocket,
  useMultiFileAuthState,
  DisconnectReason,
  fetchLatestBaileysVersion,
  Browsers,
  delay,
} = require("@whiskeysockets/baileys");

const app = express();
app.use(cors());
app.use(express.json());

const PORT = process.env.WA_PORT || 3001;
const DEFAULT_BUSINESS_PHONE = process.env.WA_BUSINESS_NUMBER || "";
const PYTHON_BACKEND_URL = process.env.PYTHON_BACKEND_URL || "http://127.0.0.1:8000";
const AUTH_DIR = path.join(__dirname, "auth_info");

const logger = pino({ level: "silent" });

let sock = null;
let server = null;
let stateInfo = {
  status: "disconnected", // disconnected | connecting | qr_ready | pairing_ready | connected
  connected: false,
  connectedPhone: null,
  connectedName: null,
  configuredBusinessPhone: DEFAULT_BUSINESS_PHONE,
  qrDataUrl: null,
  pairingCode: null,
  lastError: null,
  updatedAt: new Date().toISOString(),
};

let reconnectTimer = null;
let isStarting = false;

function extractMessageText(message) {
  if (!message) return "";
  if (message.conversation) return message.conversation;
  if (message.extendedTextMessage?.text) return message.extendedTextMessage.text;
  if (message.imageMessage?.caption) return message.imageMessage.caption;
  if (message.videoMessage?.caption) return message.videoMessage.caption;
  if (message.buttonsResponseMessage?.selectedDisplayText) {
    return message.buttonsResponseMessage.selectedDisplayText;
  }
  if (message.listResponseMessage?.title) return message.listResponseMessage.title;
  return "";
}

async function forwardIncomingReply({ jid, phone, text, pushName, timestamp }) {
  try {
    await fetch(`${PYTHON_BACKEND_URL}/api/whatsapp/webhook/incoming`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ jid, phone, text, pushName, timestamp }),
      signal: AbortSignal.timeout(4000),
    });
  } catch (_) {
    // Non-fatal: Python backend may be restarting
  }
}

function normalizeBrPhone(rawPhone) {
  if (!rawPhone) return null;
  let digits = String(rawPhone).replace(/\D/g, "");
  if (!digits) return null;

  // Remove leading zeros like 011...
  digits = digits.replace(/^0+/, "");

  // Add Brazil country code 55 if missing (10 or 11 digits)
  if (digits.length === 10 || digits.length === 11) {
    digits = "55" + digits;
  }
  return digits;
}

function clearAuthDir() {
  try {
    if (fs.existsSync(AUTH_DIR)) {
      fs.rmSync(AUTH_DIR, { recursive: true, force: true });
    }
  } catch (err) {
    console.error("[WA] Error clearing auth_info:", err.message);
  }
}

async function startWhatsApp({ reset = false } = {}) {
  if (isStarting) return;
  isStarting = true;

  try {
    if (reconnectTimer) {
      clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }

    if (sock) {
      try {
        sock.ev.removeAllListeners();
        sock.end(undefined);
      } catch (_) {}
      sock = null;
    }

    if (reset) {
      clearAuthDir();
      stateInfo.pairingCode = null;
      stateInfo.qrDataUrl = null;
    }

    stateInfo.status = "connecting";
    stateInfo.connected = false;
    stateInfo.lastError = null;
    stateInfo.updatedAt = new Date().toISOString();

    const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
    let version = [2, 3000, 1015901307];
    try {
      const latest = await fetchLatestBaileysVersion();
      if (latest && latest.version) {
        version = latest.version;
      }
    } catch (_) {}

    sock = makeWASocket({
      version,
      logger,
      auth: state,
      printQRInTerminal: false,
      browser: Browsers.ubuntu("Chrome"),
      syncFullHistory: false,
      markOnlineOnConnect: false,
      generateHighQualityLinkPreview: true,
    });

    sock.ev.on("creds.update", saveCreds);

    sock.ev.on("messages.upsert", async ({ messages, type }) => {
      if (type !== "notify" || !Array.isArray(messages)) return;
      for (const msg of messages) {
        try {
          if (!msg?.key || msg.key.fromMe) continue;
          const jid = msg.key.remoteJid || "";
          if (!jid || jid.endsWith("@g.us") || jid === "status@broadcast") continue;
          const text = extractMessageText(msg.message).trim();
          if (!text) continue;
          const phone = jid.split("@")[0].split(":")[0].replace(/\D/g, "");
          if (!phone) continue;
          forwardIncomingReply({
            jid,
            phone,
            text,
            pushName: msg.pushName || null,
            timestamp: new Date().toISOString(),
          });
        } catch (_) {}
      }
    });

    sock.ev.on("connection.update", async (update) => {
      const { connection, lastDisconnect, qr } = update;

      if (qr) {
        try {
          const qrUrl = await QRCode.toDataURL(qr, { margin: 2, width: 300 });
          stateInfo.qrDataUrl = qrUrl;
          if (stateInfo.status !== "pairing_ready") {
            stateInfo.status = "qr_ready";
          }
          stateInfo.updatedAt = new Date().toISOString();
        } catch (err) {
          console.error("[WA] QR generation error:", err.message);
        }
      }

      if (connection === "open") {
        const userId = sock?.user?.id || "";
        const phoneNum = userId.split(":")[0].split("@")[0];
        stateInfo.status = "connected";
        stateInfo.connected = true;
        stateInfo.connectedPhone = phoneNum || DEFAULT_BUSINESS_PHONE;
        stateInfo.connectedName = sock?.user?.name || "WhatsApp Business";
        stateInfo.qrDataUrl = null;
        stateInfo.pairingCode = null;
        stateInfo.lastError = null;
        stateInfo.updatedAt = new Date().toISOString();
        console.log(`[WA] Connected successfully as ${stateInfo.connectedPhone}`);
      }

      if (connection === "close") {
        const statusCode = lastDisconnect?.error?.output?.statusCode;
        const shouldReconnect = statusCode !== DisconnectReason.loggedOut;
        const errMsg = lastDisconnect?.error?.message || "Connection closed";

        stateInfo.connected = false;
        stateInfo.qrDataUrl = null;
        stateInfo.updatedAt = new Date().toISOString();

        if (statusCode === DisconnectReason.loggedOut) {
          console.log("[WA] Logged out. Clearing session and awaiting new scan.");
          clearAuthDir();
          stateInfo.status = "disconnected";
          stateInfo.connectedPhone = null;
          stateInfo.connectedName = null;
          stateInfo.lastError = "Sessão desconectada pelo aparelho. Escaneie o QR Code novamente.";
          reconnectTimer = setTimeout(() => startWhatsApp({ reset: true }), 2000);
        } else if (shouldReconnect) {
          stateInfo.status = "connecting";
          stateInfo.lastError = errMsg;
          reconnectTimer = setTimeout(() => startWhatsApp({ reset: false }), 4000);
        } else {
          stateInfo.status = "disconnected";
          stateInfo.lastError = errMsg;
        }
      }
    });
  } catch (err) {
    stateInfo.status = "disconnected";
    stateInfo.lastError = err.message;
    stateInfo.updatedAt = new Date().toISOString();
    console.error("[WA] Startup error:", err);
  } finally {
    isStarting = false;
  }
}

async function resolveWhatsAppJid(phoneDigits) {
  const candidates = [phoneDigits];
  // Brazilian numbers: 55 + DDD (2) + 9 + 8 digits (13 total) vs 55 + DDD (2) + 8 digits (12 total)
  if (phoneDigits.startsWith("55") && phoneDigits.length === 13 && phoneDigits[4] === "9") {
    candidates.push(phoneDigits.slice(0, 4) + phoneDigits.slice(5));
  } else if (phoneDigits.startsWith("55") && phoneDigits.length === 12) {
    candidates.push(phoneDigits.slice(0, 4) + "9" + phoneDigits.slice(4));
  }

  for (const num of candidates) {
    try {
      const results = await sock.onWhatsApp(`${num}@s.whatsapp.net`);
      if (results && results.length > 0 && results[0].exists) {
        return results[0].jid;
      }
    } catch (_) {}
  }
  return null;
}

app.get("/health", (req, res) => {
  res.json({ ok: true, status: stateInfo.status, connected: stateInfo.connected });
});

app.get("/status", (req, res) => {
  res.json(stateInfo);
});

app.post("/check-number", async (req, res) => {
  try {
    if (!sock || !stateInfo.connected) {
      return res.status(503).json({
        ok: false,
        error: "WhatsApp Business não está conectado.",
      });
    }
    const phoneDigits = normalizeBrPhone(req.body?.phone);
    if (!phoneDigits || phoneDigits.length < 10) {
      return res.status(400).json({ ok: false, exists: false, error: "Telefone inválido." });
    }
    const resolvedJid = await resolveWhatsAppJid(phoneDigits);
    res.json({
      ok: true,
      exists: Boolean(resolvedJid),
      jid: resolvedJid,
      phoneDigits,
    });
  } catch (err) {
    res.status(500).json({ ok: false, exists: false, error: err.message });
  }
});

app.post("/connect", async (req, res) => {
  const reset = Boolean(req.body?.reset);
  await startWhatsApp({ reset });
  res.json({ ok: true, state: stateInfo });
});

app.post("/pair", async (req, res) => {
  try {
    const rawPhone = req.body?.phone || DEFAULT_BUSINESS_PHONE;
    const phoneDigits = normalizeBrPhone(rawPhone);
    if (!phoneDigits || phoneDigits.length < 12) {
      return res.status(400).json({ ok: false, error: "Número inválido para pareamento." });
    }

    // Fresh session needed to request a pairing code cleanly
    await startWhatsApp({ reset: true });

    // Wait briefly for socket initialization
    await delay(2500);

    if (!sock) {
      return res.status(500).json({ ok: false, error: "Socket WhatsApp ainda não inicializado." });
    }

    const code = await sock.requestPairingCode(phoneDigits);
    const formatted = code?.match(/.{1,4}/g)?.join("-") || code;
    stateInfo.pairingCode = formatted;
    stateInfo.status = "pairing_ready";
    stateInfo.configuredBusinessPhone = phoneDigits;
    stateInfo.updatedAt = new Date().toISOString();

    res.json({
      ok: true,
      phone: phoneDigits,
      pairingCode: formatted,
      state: stateInfo,
    });
  } catch (err) {
    stateInfo.lastError = err.message;
    res.status(500).json({ ok: false, error: err.message });
  }
});

app.post("/logout", async (req, res) => {
  try {
    if (sock && stateInfo.connected) {
      await sock.logout();
    }
  } catch (_) {}
  clearAuthDir();
  stateInfo.status = "disconnected";
  stateInfo.connected = false;
  stateInfo.connectedPhone = null;
  stateInfo.connectedName = null;
  stateInfo.qrDataUrl = null;
  stateInfo.pairingCode = null;
  stateInfo.updatedAt = new Date().toISOString();
  await startWhatsApp({ reset: true });
  res.json({ ok: true, state: stateInfo });
});

app.post("/send", async (req, res) => {
  try {
    if (!sock || !stateInfo.connected) {
      return res.status(503).json({
        ok: false,
        error: "WhatsApp Business não está conectado. Escaneie o QR Code ou use o Código de Pareamento no painel.",
      });
    }

    const { phone, message } = req.body || {};
    if (!phone || !message) {
      return res.status(400).json({ ok: false, error: "Campos 'phone' e 'message' são obrigatórios." });
    }

    const phoneDigits = normalizeBrPhone(phone);
    if (!phoneDigits || phoneDigits.length < 10) {
      return res.status(400).json({ ok: false, error: `Telefone inválido: ${phone}` });
    }

    const resolvedJid = await resolveWhatsAppJid(phoneDigits);
    if (!resolvedJid) {
      return res.status(404).json({
        ok: false,
        code: "NO_WHATSAPP",
        error: `O número ${phoneDigits} não possui conta ativa no WhatsApp.`,
      });
    }

    // Human-like typing indicator (anti-ban protection)
    try {
      await sock.sendPresenceUpdate("composing", resolvedJid);
      const typingMs = Math.min(3500, Math.max(1200, message.length * 12));
      await delay(typingMs);
      await sock.sendPresenceUpdate("paused", resolvedJid);
    } catch (_) {}

    const sent = await sock.sendMessage(resolvedJid, { text: message });

    res.json({
      ok: true,
      jid: resolvedJid,
      phoneDigits,
      messageId: sent?.key?.id || null,
      sentAt: new Date().toISOString(),
    });
  } catch (err) {
    console.error("[WA] Send error:", err);
    res.status(500).json({ ok: false, error: err.message });
  }
});

server = app.listen(PORT, () => {
  console.log(`[WA Bridge] Listening on http://127.0.0.1:${PORT} (Target Business: ${DEFAULT_BUSINESS_PHONE})`);
  startWhatsApp({ reset: false });
});

function shutdown() {
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
  if (sock) {
    try {
      sock.ev.removeAllListeners();
      sock.end(undefined);
    } catch (_) {}
  }
  if (server) {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 1500);
  } else {
    process.exit(0);
  }
}

process.on("SIGINT", shutdown);
process.on("SIGTERM", shutdown);
