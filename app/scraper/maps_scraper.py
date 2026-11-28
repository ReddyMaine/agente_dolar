import html
import json
import os
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

import pandas as pd
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from database.supabase import db
from ingestion.lead_processor import process_and_save_lead

BASE_DIR = Path(__file__).resolve().parent.parent
UPLOADS_DIR = BASE_DIR / "uploads"
ENV_PATH = BASE_DIR / ".env"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
}

OSM_HEADERS = {
    "User-Agent": "AgenteDolarProspector/1.0 (local-lead-prospector)",
    "Accept": "application/json",
}


def _build_place_row(
    *,
    place_id: str,
    title: str,
    address: str = "",
    phone: str = "",
    website: str = "",
    category: str = "",
    rating=None,
    maps_url: str = "",
    lat=None,
    lon=None,
    instagram: str | None = None,
    facebook: str | None = None,
    emails: str | None = None,
) -> dict:
    if not instagram and website and "instagram.com" in website.lower():
        instagram = website
    if not facebook and website and "facebook.com" in website.lower():
        facebook = website
    return {
        "ID": place_id,
        "Name": title,
        "Address": address,
        "Featured image": None,
        "Bing Maps URL": maps_url,
        "Latitude": lat,
        "Longitude": lon,
        "Rating": rating,
        "Rating Info": None,
        "Category": category,
        "Open Hours": None,
        "Website": website,
        "Phone": phone,
        "Emails": emails,
        "Social Medias": instagram or facebook,
        "Facebook": facebook,
        "Instagram": instagram,
        "Twitter": None,
    }


def fetch_google_places(query: str, api_key: str, max_results: int = 40) -> list[dict]:
    """
    Uses official Google Places API (New) Text Search when GOOGLE_PLACES_API_KEY is configured.
    """
    results: list[dict] = []
    page_token = None
    url = "https://places.googleapis.com/v1/places:searchText"
    headers = {
        "Content-Type": "application/json",
        "X-Goog-Api-Key": api_key,
        "X-Goog-FieldMask": (
            "places.id,places.displayName,places.formattedAddress,"
            "places.nationalPhoneNumber,places.internationalPhoneNumber,"
            "places.websiteUri,places.rating,places.primaryTypeDisplayName,"
            "places.googleMapsUri,places.location,nextPageToken"
        ),
    }

    while len(results) < max_results:
        payload = {
            "textQuery": query,
            "languageCode": "pt-BR",
            "regionCode": "BR",
            "pageSize": min(20, max_results - len(results)),
        }
        if page_token:
            payload["pageToken"] = page_token

        resp = requests.post(url, headers=headers, json=payload, timeout=15)
        if resp.status_code != 200:
            break
        data = resp.json()
        places = data.get("places") or []
        if not places:
            break

        for p in places:
            loc = p.get("location") or {}
            title = (p.get("displayName") or {}).get("text") or ""
            cat = (p.get("primaryTypeDisplayName") or {}).get("text") or ""
            phone = p.get("internationalPhoneNumber") or p.get("nationalPhoneNumber") or ""
            results.append(
                _build_place_row(
                    place_id=p.get("id") or title,
                    title=title,
                    address=p.get("formattedAddress") or "",
                    phone=phone,
                    website=p.get("websiteUri") or "",
                    category=cat,
                    rating=p.get("rating"),
                    maps_url=p.get("googleMapsUri") or "",
                    lat=loc.get("latitude"),
                    lon=loc.get("longitude"),
                )
            )
            if len(results) >= max_results:
                break

        page_token = data.get("nextPageToken")
        if not page_token:
            break
        time.sleep(0.5)

    return results


def fetch_serper_maps(query: str, api_key: str, max_results: int = 40) -> list[dict]:
    """
    Uses Serper.dev Google Maps API when SERPER_API_KEY is configured.
    """
    results: list[dict] = []
    seen = set()
    pages = max(1, (max_results + 19) // 20)

    for page in range(1, pages + 1):
        resp = requests.post(
            "https://google.serper.dev/maps",
            headers={"X-API-KEY": api_key, "Content-Type": "application/json"},
            json={"q": query, "gl": "br", "hl": "pt-br", "page": page},
            timeout=15,
        )
        if resp.status_code != 200:
            break
        places = resp.json().get("places") or []
        if not places:
            break

        for p in places:
            pid = p.get("cid") or p.get("placeId") or p.get("title")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            lat = p.get("latitude")
            lon = p.get("longitude")
            q_enc = urllib.parse.quote(f"{p.get('title', '')} {p.get('address', '')}".strip())
            maps_url = f"https://www.google.com/maps/search/?api=1&query={q_enc}"
            results.append(
                _build_place_row(
                    place_id=str(pid),
                    title=p.get("title") or "",
                    address=p.get("address") or "",
                    phone=p.get("phoneNumber") or "",
                    website=p.get("website") or "",
                    category=p.get("type") or "",
                    rating=p.get("rating"),
                    maps_url=maps_url,
                    lat=lat,
                    lon=lon,
                )
            )
            if len(results) >= max_results:
                break

    return results


def _enrich_osm_element(osm_type: str, osm_id: int) -> dict:
    type_map = {"N": "node", "W": "way", "R": "relation"}
    kind = type_map.get(str(osm_type).upper())
    if not kind or not osm_id:
        return {}
    try:
        r = requests.get(
            f"https://api.openstreetmap.org/api/0.6/{kind}/{osm_id}.json",
            headers=OSM_HEADERS,
            timeout=8,
        )
        if r.status_code == 200:
            els = r.json().get("elements") or []
            if els:
                return els[0].get("tags") or {}
    except Exception:
        pass
    return {}


def fetch_osm_photon_places(query: str, max_results: int = 25) -> list[dict]:
    """
    Free, zero-API-key fallback using OpenStreetMap Photon POI search + OSM v0.6 tag enrichment.
    """
    clean_q = query.replace(" em ", " ").strip()
    resp = requests.get(
        "https://photon.komoot.io/api/",
        params={"q": clean_q, "limit": min(max_results, 30)},
        headers=OSM_HEADERS,
        timeout=12,
    )
    if resp.status_code != 200:
        return []

    features = resp.json().get("features") or []
    results: list[dict] = []
    seen = set()

    for feat in features:
        props = feat.get("properties") or {}
        if props.get("countrycode") and props.get("countrycode").upper() != "BR":
            continue
        name = props.get("name")
        if not name:
            continue

        osm_type = props.get("osm_type", "")
        osm_id = props.get("osm_id")
        pid = f"osm:{osm_type}{osm_id}" if osm_id else name
        if pid in seen:
            continue
        seen.add(pid)

        coords = (feat.get("geometry") or {}).get("coordinates") or [None, None]
        lon, lat = coords[0], coords[1]

        tags = _enrich_osm_element(osm_type, osm_id) if osm_id else {}
        phone = (
            tags.get("contact:whatsapp")
            or tags.get("phone")
            or tags.get("contact:phone")
            or tags.get("contact:mobile")
            or ""
        )
        website = tags.get("website") or tags.get("contact:website") or tags.get("url") or ""
        instagram = tags.get("contact:instagram") or tags.get("instagram") or None
        facebook = tags.get("contact:facebook") or tags.get("facebook") or None
        email = tags.get("email") or tags.get("contact:email") or None

        addr_parts = [
            p
            for p in [
                props.get("street") or tags.get("addr:street"),
                props.get("housenumber") or tags.get("addr:housenumber"),
                props.get("city") or props.get("county") or tags.get("addr:city"),
                props.get("state") or tags.get("addr:state"),
                props.get("postcode") or tags.get("addr:postcode"),
            ]
            if p
        ]
        address = ", ".join(addr_parts)
        category = props.get("osm_value") or tags.get("healthcare") or tags.get("amenity") or ""
        maps_url = (
            f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon}"
            if lat and lon
            else ""
        )

        results.append(
            _build_place_row(
                place_id=pid,
                title=name,
                address=address,
                phone=phone,
                website=website,
                category=category,
                maps_url=maps_url,
                lat=lat,
                lon=lon,
                instagram=instagram,
                facebook=facebook,
                emails=email,
            )
        )
        if len(results) >= max_results:
            break

    return results


def fetch_bing_maps_places(query: str, max_results: int = 40) -> list[dict]:
    """
    Scrapes local business listings from Bing Maps overlay endpoint (legacy fallback).
    """
    results = []
    seen_ids = set()
    page_size = 20
    offset = 0
    max_pages = max(1, (max_results + page_size - 1) // page_size)

    for _ in range(max_pages):
        params = {
            "q": query,
            "count": str(page_size),
            "first": str(offset),
            "mkt": "pt-BR",
        }
        resp = requests.get(
            "https://www.bing.com/maps/overlaybfpr",
            params=params,
            headers=HEADERS,
            timeout=12,
        )
        if resp.status_code != 200 or not resp.text:
            break

        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.find_all(attrs={"data-entity": True})
        if not cards:
            break

        new_in_page = 0
        for card in cards:
            try:
                entity_payload = json.loads(html.unescape(card["data-entity"]))
            except Exception:
                continue

            ent = entity_payload.get("entity") or {}
            routable = entity_payload.get("routablePoint") or {}
            geom = entity_payload.get("geometry") or {}

            place_id = ent.get("id") or ent.get("title")
            if not place_id or place_id in seen_ids:
                continue
            seen_ids.add(place_id)

            title = ent.get("title") or card.get("aria-label") or ""
            address = ent.get("address") or ent.get("formattedAddress") or ""
            phone = ent.get("phone") or ent.get("telephone") or ""
            website = ent.get("website") or ent.get("url") or ent.get("websiteUrl") or ""
            category = ent.get("primaryCategoryName") or ent.get("category") or ""
            lat = routable.get("latitude") or geom.get("y")
            lon = routable.get("longitude") or geom.get("x")

            if not phone:
                tel_link = card.find("a", href=lambda h: isinstance(h, str) and h.startswith("tel:"))
                if tel_link:
                    phone = tel_link["href"].replace("tel:", "").strip()
            if not website:
                web_link = card.find(
                    "a",
                    href=lambda h: isinstance(h, str)
                    and h.startswith(("http://", "https://"))
                    and "bing.com" not in h.lower(),
                )
                if web_link:
                    website = web_link["href"].strip()

            q_encoded = urllib.parse.quote(f"{title}, {address}")
            maps_url = (
                f"https://www.bing.com/maps?cp={lat}~{lon}&lvl=16.0&q={q_encoded}"
                if lat and lon
                else f"https://www.bing.com/maps?q={q_encoded}"
            )

            results.append(
                _build_place_row(
                    place_id=str(place_id),
                    title=title,
                    address=address,
                    phone=phone,
                    website=website,
                    category=category,
                    rating=ent.get("rating"),
                    maps_url=maps_url,
                    lat=lat,
                    lon=lon,
                )
            )
            new_in_page += 1
            if len(results) >= max_results:
                break

        if len(results) >= max_results or new_in_page == 0:
            break

        offset += page_size
        time.sleep(0.6)

    return results


def fetch_places_smart(query: str, max_results: int = 40) -> tuple[list[dict], str]:
    """
    Multi-provider Maps discovery pipeline:
      1. Google Places API (New) if GOOGLE_PLACES_API_KEY is configured
      2. Serper.dev Google Maps API if SERPER_API_KEY is configured
      3. Bing Maps overlay (fast probe)
      4. OpenStreetMap Photon + OSM v0.6 tag enrichment (free fallback)
    Returns (places_list, provider_name).
    """
    load_dotenv(ENV_PATH, override=True)
    google_key = os.getenv("GOOGLE_PLACES_API_KEY", "").strip()
    serper_key = os.getenv("SERPER_API_KEY", "").strip()

    if google_key:
        places = fetch_google_places(query, google_key, max_results=max_results)
        if places:
            return places, "google_places"

    if serper_key:
        places = fetch_serper_maps(query, serper_key, max_results=max_results)
        if places:
            return places, "serper_maps"

    try:
        bing_places = fetch_bing_maps_places(query, max_results=max_results)
        if bing_places:
            return bing_places, "bing_maps"
    except Exception:
        pass

    osm_places = fetch_osm_photon_places(query, max_results=max_results)
    return osm_places, "openstreetmap_photon"


def run_maps_scraper_job(query: str, location: str = "", max_results: int = 40, save_excel: bool = True) -> dict:
    """
    Executes a complete automated Maps Scraper job:
    1. Searches via configured provider (Google Places / Serper / Bing / OSM Photon)
    2. Saves backup .xlsx in app/uploads/
    3. Scores, analyzes, generates Trigger Messages, and saves leads to Supabase/DB
    """
    full_query = f"{query.strip()} em {location.strip()}" if location and location.strip() else query.strip()
    job_id = db.create_scraper_job(query=full_query, location=location)

    try:
        places, provider = fetch_places_smart(full_query, max_results=max_results)
        settings = db.get_settings()

        inserted_count = 0
        relevant_count = 0

        for place in places:
            res = process_and_save_lead(place, source=f"maps_scraper:{provider}", settings=settings)
            if res["inserted"]:
                inserted_count += 1
            if res["relevant"]:
                relevant_count += 1

        saved_filename = None
        if save_excel and places:
            UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d%H%M%S")
            saved_filename = f"Maps_Scraper_{provider}_{len(places)}__{stamp}.xlsx"
            excel_path = UPLOADS_DIR / saved_filename
            pd.DataFrame(places).to_excel(excel_path, index=False)
            db.mark_file_processed(saved_filename, len(places), inserted_count)

        db.finish_scraper_job(
            job_id=job_id,
            status="completed",
            found_count=len(places),
            inserted_count=inserted_count,
            relevant_count=relevant_count,
        )

        return {
            "ok": True,
            "job_id": job_id,
            "query": full_query,
            "provider": provider,
            "found": len(places),
            "inserted": inserted_count,
            "relevant": relevant_count,
            "saved_excel": saved_filename,
        }
    except Exception as e:
        db.finish_scraper_job(
            job_id=job_id,
            status="failed",
            error_message=str(e)[:400],
        )
        return {
            "ok": False,
            "job_id": job_id,
            "query": full_query,
            "error": str(e),
        }
