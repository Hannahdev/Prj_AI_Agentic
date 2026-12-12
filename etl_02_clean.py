import pandas as pd
import numpy as np

# 1. Chargement de la série alignée (index forcé en UTC)
df = pd.read_csv("data/processed/aligned_la_pm25_utc.csv", index_col="datetime_utc")
df.index = pd.to_datetime(df.index, utc=True)
df.index.name = "datetime_utc"

print(f"Lignes chargées (grille UTC) : {len(df)}")

# Métriques brutes (avant tout nettoyage), pour comparer plus tard
raw_pairs = df[["pm25_ref", "pm25_air"]].dropna()
r_raw = raw_pairs["pm25_ref"].corr(raw_pairs["pm25_air"])
mae_raw = np.mean(np.abs(raw_pairs["pm25_ref"] - raw_pairs["pm25_air"]))
rmse_raw = np.sqrt(np.mean((raw_pairs["pm25_ref"] - raw_pairs["pm25_air"]) ** 2))

# 2. Bornes physiques (< 0 ou > 500 µg/m³)
for col in ["pm25_ref", "pm25_air"]:
    invalid_bounds = (df[col] < 0) | (df[col] > 500)
    print(f"{col} -> hors bornes physiques [0, 500] : {invalid_bounds.sum()}")
    df.loc[invalid_bounds, col] = np.nan


# 3. Détection des pics isolés d'1 heure
def remove_isolated_spikes(series, window=5, abs_diff_thresh=15.0, ratio_thresh=3.0):
    rolling_med = series.rolling(window=window, center=True, min_periods=3).median()
    diff = series - rolling_med
    ratio = series / rolling_med.clip(lower=1.0)
    is_spike = (diff > abs_diff_thresh) & (ratio > ratio_thresh)
    cleaned = series.mask(is_spike, np.nan)
    return cleaned, is_spike


df["pm25_ref_clean"], spike_ref = remove_isolated_spikes(df["pm25_ref"])
df["pm25_air_clean"], spike_air = remove_isolated_spikes(df["pm25_air"])

# Traçabilité des pics retirés
df["spike_ref"] = spike_ref
df["spike_air"] = spike_air

print(f"Pics isolés retirés -> Référence : {spike_ref.sum()} | Capteur : {spike_air.sum()}")

# Vérification sur les deux cas connus (octobre 2025)
for label, ts in [("Pic référence 28 oct. (29 oct. 03h UTC)", "2025-10-29 03:00:00+00:00"),
                  ("Pic capteur 15 oct. (06h UTC)", "2025-10-15 06:00:00+00:00")]:
    t = pd.Timestamp(ts)
    if t in df.index:
        print(f"{label} -> détecté ref : {bool(df.loc[t, 'spike_ref'])} | détecté capteur : {bool(df.loc[t, 'spike_air'])}")

# 4. Sauvegarde de la grille complète annotée
df.to_csv("data/processed/la_pm25_full_flagged.csv")

# 5. Dataset final propre (paires simultanées valides, sans imputation)
df_train = df[["pm25_ref_clean", "pm25_air_clean"]].dropna().copy()
df_train.columns = ["pm25_ref", "pm25_air"]

local_dt = df_train.index.tz_convert("America/Los_Angeles")
df_train["hour_local"] = local_dt.hour
df_train["dayofweek"] = local_dt.dayofweek
df_train["month"] = local_dt.month

df_train.to_csv("data/processed/la_pm25_clean_etl.csv")

# 6. Comparaison avant / après nettoyage
r_clean = df_train["pm25_ref"].corr(df_train["pm25_air"])
mae_clean = np.mean(np.abs(df_train["pm25_ref"] - df_train["pm25_air"]))
rmse_clean = np.sqrt(np.mean((df_train["pm25_ref"] - df_train["pm25_air"]) ** 2))

print("\n=== DATASET PROPRE FINAL (ETL) ===")
print(f"Période couverte : {df_train.index.min()} -> {df_train.index.max()}")
print(f"Paires simultanées : brut = {len(raw_pairs)} h | propre = {len(df_train)} h")
print(f"{'Métrique':<10}{'Brut':>10}{'Nettoyé':>10}")
print(f"{'r':<10}{r_raw:>10.4f}{r_clean:>10.4f}")
print(f"{'MAE':<10}{mae_raw:>10.2f}{mae_clean:>10.2f}")
print(f"{'RMSE':<10}{rmse_raw:>10.2f}{rmse_clean:>10.2f}")