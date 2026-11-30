from utils.detector import classify_website, clean_field
from utils.phone import normalize_phone, is_mobile_phone

PRIORITY_CATEGORIES = [
    "advogado",
    "advocacia",
    "jurídic",
    "juridic",
    "trabalhista",
    "previdenci",
    "dentista",
    "odontolog",
    "estética",
    "estetica",
    "clínica",
    "clinica",
    "médic",
    "medic",
    "psicólog",
    "psicolog",
    "fisioterap",
    "nutricion",
    "arquiteto",
    "arquitetura",
    "engenhari",
    "contábil",
    "contabil",
    "imobiliári",
    "imobiliari",
    "construtor",
    "solar",
    "seguro",
    "veterinári",
    "pet",
    "oficina",
    "estúdio",
    "salão",
    "barbearia",
    "restaurante",
    "academia",
]


def calculate_score(
    has_site,
    phone,
    category,
    instagram=None,
    email=None,
    website=None,
    rating=None,
):
    norm_phone = normalize_phone(phone)
    if not norm_phone:
        return 0

    _, diagnosis = classify_website(website) if website is not None else (
        (True, "has_real_site") if has_site else (False, "no_site")
    )

    if has_site or diagnosis == "has_real_site":
        return 15

    score = 0

    if diagnosis == "no_site":
        score += 45
    elif diagnosis in ("social_only", "aggregator_only"):
        score += 45
    elif diagnosis == "amateur_builder":
        score += 35

    score += 15
    if is_mobile_phone(norm_phone):
        score += 5

    if clean_field(instagram) or diagnosis == "social_only":
        score += 15

    if category:
        cat_lower = str(category).lower()
        if any(item in cat_lower for item in PRIORITY_CATEGORIES):
            score += 20
        else:
            score += 8

    try:
        if rating is not None and float(rating) >= 4.0:
            score += 5
    except (ValueError, TypeError):
        pass

    return max(0, min(score, 100))


def is_lead_relevant(has_site, phone, score, min_score=50):
    norm_phone = normalize_phone(phone)
    return bool(norm_phone and (not has_site) and score >= int(min_score))
