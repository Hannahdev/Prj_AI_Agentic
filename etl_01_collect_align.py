from dotenv import load_dotenv
load_dotenv()
import os
import time
import requests
import pandas as pd

try:
    API_KEY = os.environ["OPENAQ_API_KEY"]
except KeyError as exc:
    raise RuntimeError(
        "Variable d'environnement OPENAQ_API_KEY introuvable. "
        "Définis-la avant d'exécuter le script (ex. $env:OPENAQ_API_KEY='ta_cle' sous PowerShell)."
    ) from exc

HEADERS = {"X-API-Key": API_KEY}
BASE_URL = "https://api.openaq.org/v3"

REF_LOC_ID = 7936
AIR_LOC_ID = 2945078
START_DATE = "2024-07-29T00:00:00Z"
END_DATE = "2026-12-06T23:00:00Z"

os.makedirs("data/raw", exist_ok=True)
os.makedirs("data/processed", exist_ok=True)


def request_with_retry(url, params=None, max_retries=4):
    """Exécute une requête GET avec pause anti-rate-limit et reprise sur erreur serveur."""
    for attempt in range(max_retries):
        try:
            time.sleep(1.1)  # Max ~54 req/min (< 60 req/min autorisés)
            resp = requests.get(url, headers=HEADERS, params=params, timeout=30)
            if resp.status_code == 429:
                print("Limite API atteinte (429), pause de 60 secondes...")
                time.sleep(60)
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.RequestException as e:
            wait = 3 * (attempt + 1)
            print(f"Erreur réseau/API ({type(e).__name__}), nouvelle tentative dans {wait}s...")
            time.sleep(wait)
    raise RuntimeError(f"Échec définitif après {max_retries} tentatives sur {url}")


def get_pm25_sensor_id(location_id):
    """Récupère le sensor_id PM2.5 (parameter_id=2) via /locations/{id} puis /locations/{id}/sensors."""
    for url in (
        f"{BASE_URL}/locations/{location_id}",
        f"{BASE_URL}/locations/{location_id}/sensors",
    ):
        try:
            data = request_with_retry(url, max_retries=2)
        except RuntimeError:
            continue
        res = data.get("results", [])
        if not res:
            continue
        sensors = res[0].get("sensors", []) if "sensors" in res[0] else res
        for s in sensors:
            if s.get("parameter", {}).get("id") == 2:
                return s["id"]
    raise ValueError(f"Capteur PM2.5 introuvable pour la station {location_id}")


def generate_monthly_chunks(start_str, end_str):
    """Découpe l'intervalle global en tranches mensuelles UTC."""
    start = pd.Timestamp(start_str)
    end = pd.Timestamp(end_str)
    chunks = []
    cur = start
    while cur <= end:
        next_month = (cur + pd.offsets.MonthBegin(1)).normalize()
        chunk_end = min(next_month - pd.Timedelta(hours=1), end)
        chunks.append((cur.strftime("%Y-%m-%dT%H:%M:%SZ"), chunk_end.strftime("%Y-%m-%dT%H:%M:%SZ")))
        cur = next_month
    return chunks


def download_full_history(sensor_id, label):
    """Télécharge tout l'historique horaire mois par mois."""
    chunks = generate_monthly_chunks(START_DATE, END_DATE)
    all_rows = []
    print(f"\nTéléchargement {label} (sensor_id={sensor_id}) sur {len(chunks)} mois...")

    for i, (dt_from, dt_to) in enumerate(chunks, start=1):
        params = {"datetime_from": dt_from, "datetime_to": dt_to, "limit": 1000}
        data = request_with_retry(f"{BASE_URL}/sensors/{sensor_id}/hours", params=params)
        results = data.get("results", [])

        for item in results:
            dt_info = item.get("period", {}).get("datetimeFrom", {})
            all_rows.append({
                "datetime_utc": dt_info.get("utc"),
                "datetime_local": dt_info.get("local"),
                "value": item.get("value"),
                "unit": item.get("parameter", {}).get("units"),
            })
        print(f"  [{i:02d}/{len(chunks)}] {dt_from[:10]} -> {dt_to[:10]} : {len(results)} heures")

    return pd.DataFrame(all_rows)


# 1. Récupération des sensor_id (remplaçables directement par des entiers si les 2 endpoints échouent)
ref_sensor_id = get_pm25_sensor_id(REF_LOC_ID)
air_sensor_id = get_pm25_sensor_id(AIR_LOC_ID)

# 2. Téléchargement et sauvegarde des données brutes (immuables)
df_ref_raw = download_full_history(ref_sensor_id, "Référence LA (7936)")
df_air_raw = download_full_history(air_sensor_id, "Capteur LA (2945078)")

df_ref_raw.to_csv("data/raw/raw_ref_7936_pm25.csv", index=False)
df_air_raw.to_csv("data/raw/raw_air_2945078_pm25.csv", index=False)
print("\nFichiers bruts sauvegardés dans data/raw/.")

# 3. Alignement sur une grille horaire UTC continue
full_grid = pd.date_range(start=START_DATE, end=END_DATE, freq="1h", tz="UTC")


def align_series(df_raw, col_name):
    df = df_raw.copy()
    df["datetime_utc"] = pd.to_datetime(df["datetime_utc"], utc=True)
    df = df.sort_values("datetime_utc").drop_duplicates(subset=["datetime_utc"]).set_index("datetime_utc")
    return df.reindex(full_grid)[["value"]].rename(columns={"value": col_name})


df_aligned = pd.concat([
    align_series(df_ref_raw, "pm25_ref"),
    align_series(df_air_raw, "pm25_air"),
], axis=1)
df_aligned.index.name = "datetime_utc"

df_aligned.to_csv("data/processed/aligned_la_pm25_utc.csv")

# 4. Bilan de complétude réel sur toute la période
total_h = len(df_aligned)
valid_both = df_aligned.dropna().shape[0]
print("\n=== BILAN COMPLET SUR LA PÉRIODE COMMUNE ===")
print(f"Grille totale          : {total_h} heures")
print(f"Manquants Référence    : {df_aligned['pm25_ref'].isna().mean() * 100:.2f} %")
print(f"Manquants Capteur      : {df_aligned['pm25_air'].isna().mean() * 100:.2f} %")
print(f"Paires valides (brut)  : {valid_both} heures ({valid_both / total_h * 100:.2f} %)")