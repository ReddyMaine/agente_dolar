import re
from utils.detector import classify_website, clean_field

GENERIC_ROLE_PREFIXES = (
    "advogado",
    "advocacia",
    "escritório de advocacia",
    "dentista",
    "clínica odontológica",
    "clínica de estética",
    "arquiteto",
    "contabilidade",
)


def extract_clean_company_name(raw_name: str) -> str:
    """
    Cleans SEO-stuffed Maps titles so WhatsApp outreach reads naturally.
    """
    if not raw_name:
        return "sua empresa"

    name = str(raw_name).strip()

    if "|" in name:
        parts = [p.strip() for p in name.split("|") if p.strip()]
        if len(parts) >= 2:
            first_lower = parts[0].lower()
            if any(first_lower == g or first_lower.startswith(g + " ") for g in GENERIC_ROLE_PREFIXES) and len(parts[0].split()) <= 3:
                name = parts[1]
            else:
                name = parts[0]

    name = re.sub(
        r"\s+(em|no|na)\s+(São\s+[\wÀ-ú\s]+|Santo\s+[\wÀ-ú\s]+|SBC|SP|RJ|MG|PR|SC|RS|BA|DF|Campinas|Guarulhos|Diadema|Mauá|Osasco|Barueri|Alphaville)([\s\-–,/].*)?$",
        "",
        name,
        flags=re.IGNORECASE,
    )
    name = re.sub(
        r"\s+(em|no|na)\s+[\wÀ-ú\s]+\s*[-–/]\s*(SP|RJ|MG|PR|SC|RS|BA|DF|GO|PE|CE|ES)\b.*$",
        "",
        name,
        flags=re.IGNORECASE,
    )

    if ". " in name:
        first_sent = name.split(". ")[0].strip()
        if len(first_sent) >= 4 and first_sent.lower() not in ("dr", "dra", "prof"):
            name = first_sent

    name = re.sub(r"\s*[-–—]\s*(SP|RJ|MG|PR|SC|RS|BA|DF|GO|PE|CE|ES|SBC|SP\b).*$", "", name, flags=re.IGNORECASE)

    return name.strip(" -–|.,") or str(raw_name).strip()


def extract_city_from_address(address: str) -> str:
    cleaned = clean_field(address)
    if not cleaned:
        return "sua região"

    parts = [p.strip() for p in cleaned.split(",") if p.strip()]
    parts_no_cep = [p for p in parts if not re.match(r"^\d{5}-?\d{3}$", p)]

    if len(parts_no_cep) >= 3:
        candidate = parts_no_cep[-2]
        if not candidate.isdigit() and len(candidate) > 2:
            return candidate
    if len(parts_no_cep) == 2:
        return parts_no_cep[-1]
    return parts_no_cep[0] if parts_no_cep else "sua região"


DIAGNOSIS_META = {
    "no_site": {
        "label": "Sem site cadastrado no Maps",
        "hook": "vocês têm presença local no Maps, mas ainda estão sem um site oficial cadastrado",
        "summary": "Negócio sem site no Maps. Alta oportunidade: perde clientes que pesquisam no Google e querem validar credibilidade antes de chamar.",
    },
    "social_only": {
        "label": "Usa rede social no lugar de site",
        "hook": "o botão de site de vocês no Maps direciona apenas para rede social, sem uma página própria de alta conversão",
        "summary": "Usa Instagram/Facebook como site. Já investe em imagem digital, mas perde conversões de busca orgânica e Google Ads.",
    },
    "aggregator_only": {
        "label": "Usa Linktree / link de WhatsApp",
        "hook": "hoje o link do perfil leva apenas para um agregador rápido, sem um site institucional próprio que passe mais autoridade",
        "summary": "Usa apenas agregador de links (Linktree/wa.me). Público quente para landing page profissional.",
    },
    "amateur_builder": {
        "label": "Site gratuito/provisório (Wix/Canva)",
        "hook": "hoje o endereço web usa um domínio gratuito/provisório, o que acaba reduzindo o posicionamento no Google e a percepção de autoridade",
        "summary": "Utiliza construtor gratuito sem domínio profissional. Fácil argumentação de upgrade para site profissional.",
    },
    "has_real_site": {
        "label": "Já possui site próprio",
        "hook": "vocês já contam com site próprio",
        "summary": "Já possui domínio próprio cadastrado. Descartado da fila prioritária de criação de primeiro site.",
    },
}


def analyze_lead(lead_data: dict) -> dict:
    raw_name = lead_data.get("company_name") or lead_data.get("Name") or ""
    clean_name = extract_clean_company_name(raw_name)

    raw_address = lead_data.get("address") or lead_data.get("city") or ""
    clean_city = extract_city_from_address(raw_address)

    website = lead_data.get("website")
    has_site, diagnosis = classify_website(website)
    meta = DIAGNOSIS_META.get(diagnosis, DIAGNOSIS_META["no_site"])

    category = clean_field(lead_data.get("category")) or "serviços locais"
    instagram = clean_field(lead_data.get("instagram"))
    if not instagram and website and "instagram.com" in str(website).lower():
        instagram = website

    return {
        "clean_name": clean_name,
        "clean_city": clean_city,
        "category_clean": category,
        "has_site": has_site,
        "site_diagnosis": diagnosis,
        "diagnosis_label": meta["label"],
        "diagnosis_hook": meta["hook"],
        "has_instagram": bool(instagram),
        "analysis_summary": f"[{meta['label']}] {meta['summary']}",
    }
