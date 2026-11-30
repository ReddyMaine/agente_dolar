import pandas as pd

SOCIAL_DOMAINS = [
    "instagram.com",
    "facebook.com",
    "fb.com",
    "tiktok.com",
    "linkedin.com",
]

AGGREGATOR_DOMAINS = [
    "wa.me",
    "api.whatsapp.com",
    "whatsapp.com",
    "linktr.ee",
    "beacons.ai",
    "bio.site",
    "taplink",
    "taplink.cc",
    "linklist.bio",
    "instabio.cc",
    "msha.ke",
    "hoo.be",
    "bit.ly",
    "abre.ai",
    "encurtador.com.br",
]

AMATEUR_BUILDER_DOMAINS = [
    "wixsite.com",
    "negocio.site",
    "business.site",
    "sites.google.com",
    "canva.site",
    "carrd.co",
    "blogspot.com",
    "wordpress.com",
    "webnode.page",
    "ueniweb.com",
]

BAD_DOMAINS = SOCIAL_DOMAINS + AGGREGATOR_DOMAINS + AMATEUR_BUILDER_DOMAINS


def clean_field(value):
    if value is None or pd.isna(value):
        return None
    text = str(value).strip()
    if not text or text.lower() in ("nan", "none", "null", "### in progress ###", "-"):
        return None
    return text


def classify_website(url):
    """
    Returns (has_real_website: bool, diagnosis: str)
    diagnosis values:
      - 'no_site': no URL listed at all
      - 'social_only': URL points to Instagram/Facebook/TikTok
      - 'aggregator_only': URL points to WhatsApp link / Linktree / Beacons
      - 'amateur_builder': URL uses free subdomain (wixsite, canva.site, negocio.site)
      - 'has_real_site': has own domain website
    """
    cleaned = clean_field(url)
    if not cleaned:
        return False, "no_site"

    lower = cleaned.lower()

    if any(d in lower for d in SOCIAL_DOMAINS):
        return False, "social_only"

    if any(d in lower for d in AGGREGATOR_DOMAINS):
        return False, "aggregator_only"

    if any(d in lower for d in AMATEUR_BUILDER_DOMAINS):
        return False, "amateur_builder"

    return True, "has_real_site"


def has_real_site(url):
    has_site, _ = classify_website(url)
    return has_site
