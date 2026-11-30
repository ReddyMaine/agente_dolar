import os
from pathlib import Path
import requests
from dotenv import load_dotenv

from agents.analyzer import analyze_lead

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "whatsapp.txt"


def _get_niche_benefit(category: str) -> str:
    cat = (category or "").lower()
    if any(k in cat for k in ("advog", "juríd", "jurid", "trabalhist", "previdenc", "direito")):
        return "transmitir mais autoridade jurídica e captar clientes que pesquisam no Google já precisando de atendimento"
    if any(k in cat for k in ("dentist", "odont", "estétic", "estetic", "clínic", "clinic", "médic", "psicól", "fisioter")):
        return "passar mais confiança para novos pacientes e facilitar o agendamento direto pelo Google"
    if any(k in cat for k in ("arquitet", "engenh", "construt", "imobili", "decor")):
        return "apresentar seu portfólio de forma profissional e atrair orçamentos mais qualificados"
    if any(k in cat for k in ("contáb", "contab", "consultor", "seguro")):
        return "gerar mais credibilidade corporativa e converter empresas que buscam atendimento na região"
    return "passar muito mais credibilidade profissional e aparecer na frente da concorrência nas buscas do Google"


def _generate_with_llm(context: dict) -> str | None:
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip()
    openai_key = os.getenv("OPENAI_API_KEY", "").strip()

    if not gemini_key and not openai_key:
        return None

    try:
        prompt_template = PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return None

    prompt = prompt_template.format(
        clean_name=context["clean_name"],
        category=context["category_clean"],
        city=context["clean_city"],
        diagnosis_label=context["diagnosis_label"],
        diagnosis_hook=context["diagnosis_hook"],
        has_instagram="Sim" if context["has_instagram"] else "Não",
    )

    if gemini_key:
        try:
            resp = requests.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={gemini_key}",
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.7, "maxOutputTokens": 350},
                },
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                if text:
                    return text
        except Exception:
            pass

    if openai_key:
        try:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_key}"},
                json={
                    "model": os.getenv("OPENAI_MODEL", "gpt-4o-mini"),
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.7,
                    "max_tokens": 350,
                },
                timeout=10,
            )
            if resp.status_code == 200:
                text = resp.json()["choices"][0]["message"]["content"].strip()
                if text:
                    return text
        except Exception:
            pass

    return None


def generate_trigger_message(lead_data: dict, custom_template: str | None = None, use_ai: bool = True) -> str:
    analysis = analyze_lead(lead_data)
    clean_name = analysis["clean_name"]
    city = analysis["clean_city"]
    category = analysis["category_clean"]
    diagnosis = analysis["site_diagnosis"]
    benefit = _get_niche_benefit(category)

    if custom_template and custom_template.strip():
        try:
            return (
                custom_template.strip()
                .replace("{nome}", clean_name)
                .replace("{empresa}", clean_name)
                .replace("{cidade}", city)
                .replace("{categoria}", category)
                .replace("{diagnostico}", analysis["diagnosis_hook"])
                .replace("{beneficio}", benefit)
            )
        except Exception:
            pass

    if use_ai:
        ai_msg = _generate_with_llm(analysis)
        if ai_msg:
            return ai_msg

    if diagnosis == "social_only":
        return (
            f"Olá, tudo bem? Falo com a equipe da *{clean_name}*? 👋\n\n"
            f"Estava pesquisando por *{category.lower()}* em *{city}* no Maps e encontrei o perfil de vocês, "
            f"mas notei que o botão de site está direcionando apenas para rede social, sem uma página própria.\n\n"
            f"Ter um site rápido e estratégico ajuda muito a {benefit}.\n\n"
            f"Eu separei uma ideia de estrutura de site pensada especificamente para o perfil da *{clean_name}*. "
            f"Posso te mandar uma prévia rápida por aqui, sem compromisso?"
        )

    if diagnosis in ("aggregator_only", "amateur_builder"):
        return (
            f"Olá, tudo bem? Pessoal da *{clean_name}*? 👋\n\n"
            f"Encontrei vocês buscando por *{category.lower()}* em *{city}* e vi que hoje utilizam um link provisório "
            f"no lugar de um site com domínio próprio.\n\n"
            f"Uma página oficial bem posicionada faz total diferença para {benefit}.\n\n"
            f"Montei um modelo de como ficaria a página profissional da *{clean_name}* já integrada ao WhatsApp de vocês. "
            f"Posso te enviar aqui rapidinho para você avaliar?"
        )

    return (
        f"Olá, tudo bem? Falo com o responsável pela *{clean_name}*? 👋\n\n"
        f"Pesquisei por *{category.lower()}* em *{city}* no Maps e vi que vocês têm presença na região, "
        f"mas ainda estão *sem um site oficial* cadastrado por lá.\n\n"
        f"Hoje grande parte dos clientes pesquisa no Google antes de fechar, e um site próprio ajuda diretamente a {benefit}.\n\n"
        f"Preparei uma demonstração rápida de como ficaria o site da *{clean_name}* pronto para receber contatos no WhatsApp. "
        f"Posso te mostrar por aqui sem compromisso?"
    )
