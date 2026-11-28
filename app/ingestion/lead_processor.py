from utils.detector import clean_field
from utils.phone import normalize_phone
from agents.analyzer import analyze_lead
from agents.scorer import score_lead
from agents.message_generator import generate_trigger_message
from database.supabase import db


def process_and_save_lead(raw: dict, source: str = "maps_scraper", settings: dict | None = None) -> dict:
    """
    End-to-end processing of a single raw lead from Maps Scraper or Excel upload:
    1. Field normalization (phone, social links, website)
    2. Business context analysis (clean name, city, website diagnosis)
    3. Lead relevance scoring (0-100)
    4. Personalized WhatsApp Trigger Message generation (for relevant leads)
    5. Upsert into Supabase + Local Mirror
    """
    if settings is None:
        settings = db.get_settings()

    company_name = clean_field(raw.get("Name") or raw.get("company_name") or raw.get("title"))
    if not company_name:
        return {"inserted": False, "relevant": False, "reason": "missing_name"}

    raw_phone = clean_field(raw.get("Phone") or raw.get("phone"))
    norm_phone = normalize_phone(raw_phone)

    website = clean_field(raw.get("Website") or raw.get("website"))
    category = clean_field(raw.get("Category") or raw.get("category") or raw.get("primaryCategoryName"))
    address = clean_field(raw.get("Address") or raw.get("address") or raw.get("city"))
    instagram = clean_field(raw.get("Instagram") or raw.get("instagram"))
    facebook = clean_field(raw.get("Facebook") or raw.get("facebook"))
    emails = clean_field(raw.get("Emails") or raw.get("emails"))
    maps_url = clean_field(raw.get("Bing Maps URL") or raw.get("maps_url"))

    rating_raw = raw.get("Rating") if "Rating" in raw else raw.get("rating")
    rating = None
    if rating_raw is not None:
        try:
            rating = float(str(rating_raw).replace(",", "."))
        except (ValueError, TypeError):
            rating = None

    # Extract Instagram/Facebook from Social Medias or Website if missing
    socials = clean_field(raw.get("Social Medias"))
    if socials:
        for part in str(socials).split(","):
            p = part.strip()
            if not instagram and "instagram.com" in p.lower():
                instagram = p
            if not facebook and "facebook.com" in p.lower():
                facebook = p
    if not instagram and website and "instagram.com" in website.lower():
        instagram = website
    if not facebook and website and "facebook.com" in website.lower():
        facebook = website

    lead_input = {
        "company_name": company_name,
        "phone": norm_phone,
        "raw_phone": raw_phone,
        "website": website,
        "category": category,
        "address": address,
        "instagram": instagram,
        "facebook": facebook,
        "emails": emails,
        "rating": rating,
        "maps_url": maps_url,
    }

    min_score = int(settings.get("min_score") or 50)
    analysis = analyze_lead(lead_input)
    scoring = score_lead(lead_input, min_score=min_score)

    is_relevant = bool(scoring["is_relevant"])

    trigger_msg = None
    if is_relevant:
        trigger_msg = generate_trigger_message(
            lead_input,
            custom_template=settings.get("custom_trigger_template") or None,
            use_ai=bool(settings.get("use_ai_generator", True)),
        )
        msg_status = "queued"
    else:
        msg_status = "skipped"

    record = {
        "company_name": company_name,
        "clean_name": analysis["clean_name"],
        "phone": norm_phone,
        "raw_phone": raw_phone,
        "website": website,
        "has_site": scoring["has_site"],
        "site_diagnosis": scoring["site_diagnosis"],
        "category": category,
        "city": analysis["clean_city"],
        "address": address,
        "rating": rating,
        "maps_url": maps_url,
        "instagram": instagram,
        "facebook": facebook,
        "emails": emails,
        "score": scoring["score"],
        "is_relevant": is_relevant,
        "analysis_summary": analysis["analysis_summary"],
        "trigger_message": trigger_msg,
        "message_status": msg_status,
        "source": source,
    }

    inserted, lead_id = db.upsert_lead(record)
    return {
        "inserted": inserted,
        "lead_id": lead_id,
        "relevant": is_relevant,
        "score": scoring["score"],
        "record": record,
    }
