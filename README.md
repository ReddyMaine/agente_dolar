# Agente Dólar — Sistema de Prospecção Automática B2B (Maps Scraper ➔ WhatsApp Business)

Sistema completo e automatizado para encontrar empresas locais que necessitam de um site profissional, qualificá-las automaticamente, gerar uma **Mensagem Gatilho** personalizada e realizar disparos pelo **WhatsApp Business**, com rastreamento de respostas em tempo real, sincronização híbrida (**Supabase PostgreSQL + SQLite**) e **Painel Web**.

---

## ⚙️ Arquitetura do Fluxo Automatizado

1. **Coleta & Ingestão Multi-Fonte (`app/scraper/maps_scraper.py` + `app/ingestion/ingest_excel.py`)**
   - **Maps Scraper Multi-Provedor**: Busca empresas por `Nicho + Cidade` usando **Google Places API (New)**, **Serper.dev Maps** ou fallback gratuito via **OpenStreetMap Photon + enriquecimento OSM v0.6**.
   - **Monitoramento Automático (`app/uploads/`)**: Qualquer planilha `.xlsx` ou `.csv` adicionada na pasta `app/uploads/` (ou enviada pelo painel) é ingerida automaticamente com deduplicação de telefones.
2. **Qualificação & Diagnóstico Digital (`app/utils/detector.py`, `app/agents/analyzer.py`, `app/agents/scorer.py`)**
   - Classifica automaticamente cada negócio em: `no_site` (sem site), `social_only` (só Instagram/Facebook), `aggregator_only` (Linktree/wa.me/Taplink), `amateur_builder` (Wix/Canva gratuito) ou `has_real_site` (descartado da fila).
   - Limpa nomes comerciais cheios de SEO do mapa e calcula um **Score de 0 a 100**.
3. **Geração da Mensagem Gatilho (`app/agents/message_generator.py` & `app/prompts/whatsapp.txt`)**
   - Modo híbrido: utiliza **Gemini / OpenAI** (opcional via `.env`) com fallback inteligente para templates persuasivos de micro-compromisso adaptados ao nicho, cidade e diagnóstico.
4. **Disparo WhatsApp Business & Rastreamento de Respostas (`app/whatsapp_service/server.js` + `app/automation/pipeline.py`)**
   - Ponte Node.js/Baileys multi-dispositivo conectada via **QR Code** ou **Código de Pareamento**.
   - Proteções anti-bloqueio: validação do 9º dígito brasileiro, simulação de digitação humana (`composing`), delay randômico, limite diário, trava de **horário comercial** e lock contra envio duplicado.
   - **Webhook em tempo real**: captura respostas dos clientes no WhatsApp (aba **Responderam**) e detecta pedidos de **opt-out** automaticamente.
5. **Persistência Híbrida (`app/database/supabase.py` & `app/database/schema.sql`)**
   - Sincronização bidirecional com **Supabase (PostgreSQL)** via IPv4 Session Pooler e espelho local **SQLite** para alta disponibilidade.

---

## 🚀 Como Configurar e Executar

### Pré-requisitos
- Python 3.11+
- Node.js 18+

### 1. Instalar dependências
```powershell
python -m venv venv
.\venv\Scripts\pip.exe install -r app\requirements.txt
cd app\whatsapp_service && npm install && cd ..\..
```

### 2. Configurar variáveis de ambiente
Copie o arquivo de exemplo e preencha suas credenciais:
```powershell
copy app\.env.example app\.env
```
*(Todas as chaves de API — Supabase, Gemini, OpenAI, Google Places e Serper — são opcionais; sem elas o sistema já roda 100% localmente com SQLite, templates inteligentes e OpenStreetMap).*

### 3. Iniciar o Painel
Execute na raiz do projeto:
```powershell
.\iniciar_painel.bat
```
Ou via terminal:
```powershell
.\venv\Scripts\python.exe app\main.py
```

Acesse o painel em **http://localhost:8000**, conecte seu WhatsApp Business escaneando o QR Code e ative o **Piloto Automático**.

---

## 🧪 Testes Automatizados

```powershell
# Suíte unitária (utils, scorer, gerador de mensagens, deduplicação, piloto automático, respostas e opt-out)
.\venv\Scripts\python.exe -m unittest discover -s app\tests -p "test_suite.py" -v

# Teste de integração ponta a ponta (sobe ponte Node + FastAPI e valida o ciclo completo de leads)
.\venv\Scripts\python.exe app\tests\test_e2e_server.py
```
