import os
import requests
import pandas as pd
from dotenv import load_dotenv
import matplotlib.pyplot as plt

# La clé vient de .env, hors du dépôt : jamais en dur dans un fichier versionné.
load_dotenv()
API_KEY = os.environ["OPENAQ_API_KEY"]
HEADERS = {"X-API-Key": API_KEY}
BASE_URL = "https://api.openaq.org/v3"

# Paire retenue : Los Angeles (10 m d'écart)
# Alternative Londres : REF_LOC_ID = 154, AIR_LOC_ID = 2453304
REF_LOC_ID = 7936
AIR_LOC_ID = 2945078

# Échantillon d'un mois complet (dans la période commune 2024-07-29 -> 2026-12-07)
START_DATE = "2025-10-01T00:00:00Z"
END_DATE = "2025-11-01T00:00:00Z"


def get_pm25_sensor_info(location_id):
    """Récupère l'ID du capteur PM2.5 (parameter_id=2) et son unité pour une station."""
    resp = requests.get(f"{BASE_URL}/locations/{location_id}", headers=HEADERS)
    resp.raise_for_status()
    loc = resp.json()["results"][0]
    for s in loc.get("sensors", []):
        if s.get("parameter", {}).get("id") == 2:
            return {
                "location_name": loc["name"],
                "timezone": loc.get("timezone"),
                "sensor_id": s["id"],
                "unit": s["parameter"]["units"],
            }
    raise ValueError(f"Aucun capteur PM2.5 trouvé pour la station {location_id}")


def fetch_hourly_sample(sensor_id, start_utc, end_utc):
    """Télécharge 1 mois de moyennes horaires via /v3/sensors/{id}/hours."""
    params = {
        "datetime_from": start_utc,
        "datetime_to": end_utc,
        "limit": 1000,  # 1 mois = 744 heures max -> tient en 1 seule requête
    }
    resp = requests.get(f"{BASE_URL}/sensors/{sensor_id}/hours", headers=HEADERS, params=params)
    resp.raise_for_status()
    results = resp.json().get("results", [])

    rows = []
    for item in results:
        dt_info = item.get("period", {}).get("datetimeFrom", {})
        rows.append({
            "datetime_utc": dt_info.get("utc"),
            "datetime_local": dt_info.get("local"),
            "value": item.get("value"),
            "unit": item.get("parameter", {}).get("units"),
        })
    return pd.DataFrame(rows)


# 1. Récupération des métadonnées et des échantillons
ref_info = get_pm25_sensor_info(REF_LOC_ID)
air_info = get_pm25_sensor_info(AIR_LOC_ID)

df_ref_raw = fetch_hourly_sample(ref_info["sensor_id"], START_DATE, END_DATE)
df_air_raw = fetch_hourly_sample(air_info["sensor_id"], START_DATE, END_DATE)

# 2. Inspection des colonnes, unités et fuseaux horaires
print("=== 1. COLONNES, UNITÉS & FUSEAUX HORAIRES ===")
print("Colonnes brutes API :", list(df_ref_raw.columns))
print(f"Référence ({ref_info['location_name']}) -> Unité: {ref_info['unit']} | Fuseau local: {ref_info['timezone']}")
print(f"Capteur   ({air_info['location_name']}) -> Unité: {air_info['unit']} | Fuseau local: {air_info['timezone']}")
print("\nAperçu des 3 premières lignes (Référence) :")
print(df_ref_raw.head(3).to_string(index=False))

# 3. Alignement sur une grille horaire UTC complète (pour détecter les heures absentes)
full_grid = pd.date_range(start=START_DATE, end=END_DATE, freq="1h", inclusive="left", tz="UTC")

def align_to_grid(df_raw, col_name):
    df = df_raw.copy()
    df["datetime_utc"] = pd.to_datetime(df["datetime_utc"], utc=True)
    df = df.drop_duplicates(subset=["datetime_utc"]).set_index("datetime_utc")
    return df.reindex(full_grid)[["value"]].rename(columns={"value": col_name})

df_aligned = pd.concat([
    align_to_grid(df_ref_raw, "pm25_ref"),
    align_to_grid(df_air_raw, "pm25_air")
], axis=1)
df_aligned.index.name = "datetime_utc"

# 4. Taux de valeurs manquantes et valeurs aberrantes
print("\n=== 2. VALEURS MANQUANTES (SUR 744 HEURES) ===")
missing_pct = df_aligned.isna().mean() * 100
both_valid_pct = df_aligned.dropna().shape[0] / len(df_aligned) * 100
print(f"Manquants Référence : {missing_pct['pm25_ref']:.2f} %")
print(f"Manquants Capteur   : {missing_pct['pm25_air']:.2f} %")
print(f"Paires simultanées utilisables : {both_valid_pct:.2f} % ({df_aligned.dropna().shape[0]} heures)")

print("\n=== 3. STATISTIQUES & VALEURS ABERRANTES ===")
print(df_aligned.describe().round(2))
for col in ["pm25_ref", "pm25_air"]:
    neg = (df_aligned[col] < 0).sum()
    extreme = (df_aligned[col] > 500).sum()
    print(f"{col} -> Valeurs négatives (< 0) : {neg} | Pics extrêmes (> 500 µg/m³) : {extreme}")

# Sauvegarde de l'échantillon propre
df_aligned.to_csv("echantillon_1mois_pm25.csv")

# 5. Tracé des deux séries temporelles sur le même graphique
corr = df_aligned["pm25_ref"].corr(df_aligned["pm25_air"])

plt.figure(figsize=(14, 5))
plt.plot(df_aligned.index, df_aligned["pm25_ref"], label="Station de Référence (PM2.5)", color="#1f77b4", linewidth=1.5)
plt.plot(df_aligned.index, df_aligned["pm25_air"], label="Capteur Bas Coût (PM2.5)", color="#ff7f0e", linewidth=1.2, alpha=0.85)

plt.title(f"Comparaison horaire PM2.5 — {ref_info['location_name']} (Corrélation r = {corr:.2f})")
plt.xlabel("Date (UTC)")
plt.ylabel(f"Concentration PM2.5 ({ref_info['unit']})")
plt.legend()
plt.grid(True, linestyle="--", alpha=0.4)
plt.tight_layout()
plt.savefig("verification_calibration.png", dpi=150)
plt.show()