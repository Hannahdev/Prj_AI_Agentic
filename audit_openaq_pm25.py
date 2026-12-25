import os
import requests
import pandas as pd
from dotenv import load_dotenv
from datetime import datetime
from math import radians, sin, cos, sqrt, atan2

# La clé vient de .env, hors du dépôt : jamais en dur dans un fichier versionné.
load_dotenv()
API_KEY = os.environ["OPENAQ_API_KEY"]
HEADERS = {"X-API-Key": API_KEY}
BASE_URL = "https://api.openaq.org/v3/locations"

# Liste de villes candidates : "Nom": "latitude,longitude"
CANDIDATE_CITIES = {
    "Los Angeles": "34.0522,-118.2437",
    "San Francisco": "37.7749,-122.4194",
    "Londres": "51.5074,-0.1278",
    "Paris": "48.8566,2.3522",
    "Berlin": "52.5200,13.4050",
    "New Delhi": "28.6139,77.2090",
}

def haversine_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2)**2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2)**2
    return R * 2 * atan2(sqrt(a), sqrt(1 - a))

def get_pm25_dates(location):
    """Récupère les dates début/fin spécifiques au capteur PM2.5 (id=2)."""
    for s in location.get("sensors", []):
        if s.get("parameter", {}).get("id") == 2:
            first = s.get("datetimeFirst", {}) or location.get("datetimeFirst", {})
            last = s.get("datetimeLast", {}) or location.get("datetimeLast", {})
            if first and last and first.get("utc") and last.get("utc"):
                start = datetime.fromisoformat(first["utc"].replace("Z", "+00:00"))
                end = datetime.fromisoformat(last["utc"].replace("Z", "+00:00"))
                return start, end
    return None, None

pairs = []

for city, coords in CANDIDATE_CITIES.items():
    params = {
        "coordinates": coords,
        "radius": 10000,       # Rayon de recherche de 10 km autour du centre
        "parameters_id": 2,    # 2 = PM2.5
        "limit": 1000
    }
    resp = requests.get(BASE_URL, headers=HEADERS, params=params)
    resp.raise_for_status()
    results = resp.json().get("results", [])

    # Séparer stations de référence (isMonitor=True) et capteurs bas coût (isMonitor=False)
    refs = [loc for loc in results if loc.get("isMonitor") is True and not loc.get("isMobile")]
    airs = [loc for loc in results if loc.get("isMonitor") is False and not loc.get("isMobile")]

    for r in refs:
        r_start, r_end = get_pm25_dates(r)
        if not r_start:
            continue
        for a in airs:
            a_start, a_end = get_pm25_dates(a)
            if not a_start:
                continue

            # Calcul de la distance entre la référence et le capteur
            dist = haversine_km(
                r["coordinates"]["latitude"], r["coordinates"]["longitude"],
                a["coordinates"]["latitude"], a["coordinates"]["longitude"]
            )
            if dist > 1.5:  # Garder uniquement les paires à moins de 1.5 km
                continue

            # Calcul du chevauchement temporel
            overlap_start = max(r_start, a_start)
            overlap_end = min(r_end, a_end)
            overlap_days = (overlap_end - overlap_start).days

            if overlap_days >= 365:  # Minimum 1 an  (365 jours)
                pairs.append({
                    "Ville": city,
                    "Ref_ID": r["id"],
                    "Ref_Nom": r["name"],
                    "Air_ID": a["id"],
                    "Air_Nom": a["name"],
                    "Distance_km": round(dist, 2),
                    "Debut_Commun": overlap_start.strftime("%Y-%m-%d"),
                    "Fin_Commune": overlap_end.strftime("%Y-%m-%d"),
                    "Chevauchement_jours": overlap_days
                })

df_candidates = pd.DataFrame(pairs).sort_values(
    by=["Distance_km", "Chevauchement_jours"], ascending=[True, False]
)

# 1. Afficher seulement les 10 meilleures paires toutes villes confondues
print("=== TOP 10 GLOBAL ===")
print(df_candidates.head(10).to_string(index=False))

# 2. Garder uniquement la meilleure paire pour chaque ville
print("\n=== MEILLEURE PAIRE PAR VILLE ===")
best_per_city = df_candidates.drop_duplicates(subset=["Ville"])
print(best_per_city.to_string(index=False))

# 3. Sauvegarder en CSV pour l'ouvrir proprement dans Excel ou VS Code
df_candidates.to_csv("candidats_calibration.csv", index=False)