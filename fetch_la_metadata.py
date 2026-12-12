# -*- coding: utf-8 -*-
"""
Récupère les métadonnées OpenAQ des 4 stations de Los Angeles utilisées par le projet
(référence + 3 capteurs bas coût) : coordonnées, fournisseur, licence, période couverte.

Ces informations complètent le dossier datasets (point resté en suspens à cause d'une
erreur 500 côté OpenAQ) et alimentent la table `capteurs` de la base de données.

Sortie : results/la_stations_metadata.csv
"""

import os
import time

import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv(".env")
HEADERS = {"X-API-Key": os.environ["OPENAQ_API_KEY"]}
BASE_URL = "https://api.openaq.org/v3"

STATIONS = {
    "pm25_ref":        {"loc_id": 7936,    "type": "reference", "role": "Station de référence (cible de calibration)"},
    "pm25_air_main":   {"loc_id": 2945078, "type": "bas_cout",  "role": "Capteur principal, co-localisé (0,01 km)"},
    "pm25_air_park":   {"loc_id": 4433531, "type": "bas_cout",  "role": "LA State Historic Park (0,26 km)"},
    "pm25_air_solano": {"loc_id": 947235,  "type": "bas_cout",  "role": "Solano ES (1,18 km)"},
}

os.makedirs("results", exist_ok=True)


def fetch(loc_id):
    for attempt in range(4):
        try:
            time.sleep(1.1)
            r = requests.get(f"{BASE_URL}/locations/{loc_id}", headers=HEADERS, timeout=45)
            if r.status_code == 429:
                print("   429, pause 60 s...")
                time.sleep(60)
                continue
            r.raise_for_status()
            return r.json()["results"][0]
        except requests.exceptions.RequestException as e:
            code = getattr(e.response, "status_code", None)
            print(f"   tentative {attempt + 1}/4 échouée ({type(e).__name__}, code={code})")
            time.sleep(4 * (attempt + 1))
    return None


lignes = []
for code, info in STATIONS.items():
    loc = fetch(info["loc_id"])
    if loc is None:
        print(f"{code} : échec de récupération")
        continue
    sensor = next((s for s in loc.get("sensors", [])
                   if s.get("parameter", {}).get("id") == 2), {})
    autres = sorted({s.get("parameter", {}).get("name")
                     for s in loc.get("sensors", [])
                     if s.get("parameter", {}).get("id") != 2})
    lignes.append({
        "code": code,
        "nom": loc.get("name"),
        "ville": "Los Angeles",
        "pays": "US",
        "type": info["type"],
        "role": info["role"],
        "location_id": loc.get("id"),
        "sensor_id": sensor.get("id"),
        "is_monitor": loc.get("isMonitor"),
        "latitude": (loc.get("coordinates") or {}).get("latitude"),
        "longitude": (loc.get("coordinates") or {}).get("longitude"),
        "provider": (loc.get("provider") or {}).get("name"),
        "proprietaire": (loc.get("owner") or {}).get("name"),
        "instruments": "; ".join(i.get("name", "") for i in (loc.get("instruments") or [])),
        "licences": "; ".join(l.get("name", "") for l in (loc.get("licenses") or [])),
        "timezone": loc.get("timezone"),
        "datetime_first": ((sensor.get("datetimeFirst") or {}) or {}).get("utc"),
        "datetime_last": ((sensor.get("datetimeLast") or {}) or {}).get("utc"),
        "autres_parametres": "; ".join(a for a in autres if a) or "aucun",
    })
    print(f"{code:<16} {loc.get('name')}")

df = pd.DataFrame(lignes)
df.to_csv("results/la_stations_metadata.csv", index=False)
print("\n=== MÉTADONNÉES LOS ANGELES ===")
print(df[["code", "nom", "type", "location_id", "sensor_id", "latitude", "longitude",
          "provider", "licences"]].to_string(index=False))
print("\nAutres paramètres disponibles (température / humidité ?) :")
print(df[["code", "autres_parametres"]].to_string(index=False))
print("\nÉcrit : results/la_stations_metadata.csv")
