import os
import time
import requests
import numpy as np
import pandas as pd

from dotenv import load_dotenv
load_dotenv()
API_KEY = os.environ["OPENAQ_API_KEY"]
HEADERS = {"X-API-Key": API_KEY}
BASE_URL = "https://api.openaq.org/v3"

# Nouveaux capteurs (IDs de locations OpenAQ)
NEW_LOCATIONS = {
    "pm25_air_park": 4433531,     # LA State Historic Park (0,26 km)
    "pm25_air_solano": 947235,    # Solano ES (1,18 km)
}

# Période commune aux 3 capteurs et à la référence
START_DATE = "2025-05-17T00:00:00Z"
END_DATE = "2026-12-06T23:00:00Z"

os.makedirs("data/raw", exist_ok=True)
os.makedirs("data/processed", exist_ok=True)


def request_with_retry(url, params=None, max_retries=4):
    for attempt in range(max_retries):
        try:
            time.sleep(1.1)
            resp = requests.get(url, headers=HEADERS, params=params, timeout=30)
            if resp.status_code == 429:
                print("Limite API atteinte (429), pause de 60 s...")
                time.sleep(60)
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.RequestException as e:
            code = getattr(e.response, "status_code", None)
            wait = 3 * (attempt + 1)
            print(f"Erreur ({type(e).__name__}, code={code}), nouvelle tentative dans {wait}s...")
            time.sleep(wait)
    raise RuntimeError(f"Échec définitif sur {url}")


def get_pm25_sensor_id(location_id):
    for url in (f"{BASE_URL}/locations/{location_id}",
                f"{BASE_URL}/locations/{location_id}/sensors"):
        try:
            data = request_with_retry(url, max_retries=2)
        except RuntimeError:
            continue
        res = data["results"]
        sensors = res[0].get("sensors", []) if "sensors" in res[0] else res
        for s in sensors:
            if s.get("parameter", {}).get("id") == 2:
                return s["id"]
    raise ValueError(f"Capteur PM2.5 introuvable pour la location {location_id}")


def monthly_chunks(start_str, end_str):
    start, end = pd.Timestamp(start_str), pd.Timestamp(end_str)
    chunks, cur = [], start
    while cur <= end:
        nxt = (cur + pd.offsets.MonthBegin(1)).normalize()
        chunk_end = min(nxt - pd.Timedelta(hours=1), end)
        chunks.append((cur.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       chunk_end.strftime("%Y-%m-%dT%H:%M:%SZ")))
        cur = nxt
    return chunks


def download_history(sensor_id, label):
    chunks = monthly_chunks(START_DATE, END_DATE)
    rows = []
    print(f"\nTéléchargement {label} (sensor_id={sensor_id}) sur {len(chunks)} mois...")
    for i, (dt_from, dt_to) in enumerate(chunks, start=1):
        params = {"datetime_from": dt_from, "datetime_to": dt_to, "limit": 1000}
        data = request_with_retry(f"{BASE_URL}/sensors/{sensor_id}/hours", params=params)
        results = data.get("results", [])
        for item in results:
            dt_info = item.get("period", {}).get("datetimeFrom", {})
            rows.append({
                "datetime_utc": dt_info.get("utc"),
                "datetime_local": dt_info.get("local"),
                "value": item.get("value"),
                "unit": item.get("parameter", {}).get("units"),
            })
        print(f"  [{i:02d}/{len(chunks)}] {dt_from[:10]} -> {dt_to[:10]} : {len(results)} heures")
    return pd.DataFrame(rows)


# 1. Téléchargement des 2 nouveaux capteurs
grille = pd.date_range(START_DATE, END_DATE, freq="1h", tz="UTC")
series = {}

for col, loc_id in NEW_LOCATIONS.items():
    sensor_id = get_pm25_sensor_id(loc_id)
    df_raw = download_history(sensor_id, f"{col} (location {loc_id})")
    df_raw.to_csv(f"data/raw/raw_{col}_{loc_id}_pm25.csv", index=False)

    d = df_raw.copy()
    d["datetime_utc"] = pd.to_datetime(d["datetime_utc"], utc=True)
    d = d.sort_values("datetime_utc").drop_duplicates("datetime_utc").set_index("datetime_utc")
    series[col] = d.reindex(grille)["value"]

# 2. Réutilisation de la référence et du capteur principal déjà collectés
base = pd.read_csv("data/processed/aligned_la_pm25_utc.csv", index_col="datetime_utc")
base.index = pd.to_datetime(base.index, utc=True)
base = base.reindex(grille).rename(columns={"pm25_air": "pm25_air_main"})

df_multi = pd.concat([
    base[["pm25_ref", "pm25_air_main"]],
    pd.DataFrame(series),
], axis=1)
df_multi.index.name = "datetime_utc"
df_multi.to_csv("data/processed/aligned_multi_pm25_utc.csv")

# 3. Audit de qualité
capteurs = ["pm25_air_main", "pm25_air_park", "pm25_air_solano"]
print("\n=== AUDIT SUR LA PÉRIODE COMMUNE ===")
print(f"Grille : {len(df_multi)} heures ({START_DATE[:10]} -> {END_DATE[:10]})")
print(f"Manquants référence : {df_multi['pm25_ref'].isna().mean() * 100:.2f} %")

lignes = []
for c in capteurs:
    v = df_multi[["pm25_ref", c]].dropna()
    lignes.append({
        "Capteur": c,
        "Manquants (%)": round(df_multi[c].isna().mean() * 100, 2),
        "Paires avec réf (h)": len(v),
        "Négatifs": int((df_multi[c] < 0).sum()),
        "> 500": int((df_multi[c] > 500).sum()),
        "Moyenne": round(df_multi[c].mean(), 2),
        "r vs réf": round(v["pm25_ref"].corr(v[c]), 4),
        "MAE vs réf": round((v["pm25_ref"] - v[c]).abs().mean(), 2),
    })
print(pd.DataFrame(lignes).to_string(index=False))

tous = df_multi.dropna()
print(f"\nHeures où la référence ET les 3 capteurs sont disponibles : "
      f"{len(tous)} h ({len(tous) / len(df_multi) * 100:.1f} %)")

print("\nHeures valides par mois (0 = trou à examiner) :")
mensuel = df_multi.notna().groupby(df_multi.index.strftime("%Y-%m")).sum()
print(mensuel.to_string())