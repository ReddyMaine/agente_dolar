from utils.score import calculate_score, is_lead_relevant
from utils.detector import classify_website


def score_lead(lead_data: dict, min_score: int = 50) -> dict:
    website = lead_data.get("website")
    has_site, diagnosis = classify_website(website)

    score = calculate_score(
        has_site=has_site,
        phone=lead_data.get("phone"),
        category=lead_data.get("category"),
        instagram=lead_data.get("instagram"),
        email=lead_data.get("emails"),
        website=website,
        rating=lead_data.get("rating"),
    )

    relevant = is_lead_relevant(
        has_site=has_site,
        phone=lead_data.get("phone"),
        score=score,
        min_score=min_score,
    )

    return {
        "has_site": has_site,
        "site_diagnosis": diagnosis,
        "score": score,
        "is_relevant": relevant,
    }
