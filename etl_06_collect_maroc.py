# -*- coding: utf-8 -*-
"""
ETL 06 — Collecte et nettoyage des capteurs PM2.5 de Benguerir et Marrakech.

BUT      : donner au projet sa dimension locale (Maroc) pour la partie application
           de l'agent : collecte, détection d'anomalies et alertes.
MÉTHODE  : même pipeline que etl_04 (collecte mensuelle via l'API OpenAQ v3) et
           etl_05 (bornes physiques + suppression des pics isolés d'une heure),
           puis audit de qualité et application du détecteur d'anomalies du notebook 07.

AVERTISSEMENT IMPORTANT
-----------------------
Aucune station de référence (reference monitor) n'existe au Maroc dans OpenAQ.
Les mesures collectées ici proviennent UNIQUEMENT de capteurs bas coût
(isMonitor = False) : elles ne sont PAS calibrées contre une référence et ne
peuvent pas l'être. Elles ne sont donc pas comparables en valeur absolue aux
mesures calibrées de Los Angeles. Le modèle de calibration entraîné à Los Angeles
n'est volontairement PAS appliqué ici : une calibration dépend du capteur, du site
et du climat, et rien ne permettrait de la valider au Maroc.
Ces données servent à la collecte, à la détection d'anomalies (variations
inhabituelles, relatives à l'historique du capteur lui-même) et aux alertes.
"""

import os
import time

import joblib
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import requests
from dotenv import load_dotenv

# ------------------------------------------------------------------
# 1. Paramètres
# ------------------------------------------------------------------
load_dotenv(".env")
API_KEY = os.environ["OPENAQ_API_KEY"]
HEADERS = {"X-API-Key": API_KEY}
BASE_URL = "https://api.openaq.org/v3"

# Capteurs retenus (tous bas coût, isMonitor = False), repérés via /v3/locations
# dans un rayon de 25 km autour de chaque ville.
LOCATIONS = {
    "benguerir_um6p2": {"loc_id": 3171796, "ville": "Benguerir", "nom": "UM6P_Bengeurir2"},
    "benguerir_arc":   {"loc_id": 3847229, "ville": "Benguerir", "nom": "ARC Air"},
    "benguerir_um6p1": {"loc_id": 2707661, "ville": "Benguerir", "nom": "UM6P_Bengeurir1"},
    "marrakech_mima":  {"loc_id": 2851582, "ville": "Marrakech", "nom": "Marrakech-Residence Mima"},
}
# Écarté : location 6393858 ("sap3"), une seule heure de mesure disponible.

START_DATE = "2024-04-01T00:00:00Z"
END_DATE = "2026-12-10T23:00:00Z"
TZ_LOCALE = "Africa/Casablanca"

# Mêmes règles de nettoyage que etl_05_clean_multi.py
BORNE_MIN, BORNE_MAX = 0.0, 500.0
SPIKE_WINDOW, SPIKE_ABS, SPIKE_RATIO = 5, 15.0, 3.0

os.makedirs("data/raw", exist_ok=True)
os.makedirs("data/processed", exist_ok=True)
os.makedirs("results", exist_ok=True)


# ------------------------------------------------------------------
# 2. Appels API (mêmes garde-fous que etl_04 : pause anti-limite, retries)
# ------------------------------------------------------------------
def request_with_retry(url, params=None, max_retries=4):
    for attempt in range(max_retries):
        try:
            time.sleep(1.1)  # 60 requêtes/min maximum
            resp = requests.get(url, headers=HEADERS, params=params, timeout=45)
            if resp.status_code == 429:
                print("   Limite API atteinte (429), pause de 60 s...")
                time.sleep(60)
                continue
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.RequestException as e:
            code = getattr(e.response, "status_code", None)
            wait = 3 * (attempt + 1)
            print(f"   Erreur ({type(e).__name__}, code={code}), nouvelle tentative dans {wait}s...")
            time.sleep(wait)
    raise RuntimeError(f"Échec définitif sur {url}")


def get_pm25_sensor(location_id):
    """Renvoie (sensor_id, métadonnées) du capteur PM2.5 d'une location."""
    for url in (f"{BASE_URL}/locations/{location_id}",
                f"{BASE_URL}/locations/{location_id}/sensors"):
        try:
            data = request_with_retry(url, max_retries=2)
        except RuntimeError:
            continue
        res = data["results"]
        loc = res[0] if "sensors" in res[0] else None
        sensors = res[0].get("sensors", []) if loc else res
        for s in sensors:
            if s.get("parameter", {}).get("id") == 2:
                meta = {
                    "sensor_id": s["id"],
                    "is_monitor": (loc or {}).get("isMonitor"),
                    "latitude": ((loc or {}).get("coordinates") or {}).get("latitude"),
                    "longitude": ((loc or {}).get("coordinates") or {}).get("longitude"),
                    "provider": ((loc or {}).get("provider") or {}).get("name"),
                    "licences": "; ".join(l.get("name", "") for l in ((loc or {}).get("licenses") or [])),
                    "timezone": (loc or {}).get("timezone"),
                    "datetime_first": ((s.get("datetimeFirst") or {}) or {}).get("utc"),
                    "datetime_last": ((s.get("datetimeLast") or {}) or {}).get("utc"),
                }
                return s["id"], meta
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


def download_history(sensor_id, label, debut, fin, cache=None):
    # Cache : si le CSV brut existe déjà, on ne retélécharge pas (environ 120 requêtes
    # sinon). Supprimer le fichier pour forcer une collecte fraîche.
    if cache and os.path.exists(cache):
        print(f"\n[{label}] cache trouvé ({cache}), téléchargement ignoré")
        return pd.read_csv(cache)
    chunks = monthly_chunks(debut, fin)
    rows, mois_vides = [], 0
    print(f"\n[{label}] sensor_id={sensor_id} — {len(chunks)} mois à télécharger")
    for i, (dt_from, dt_to) in enumerate(chunks, start=1):
        params = {"datetime_from": dt_from, "datetime_to": dt_to, "limit": 1000}
        data = request_with_retry(f"{BASE_URL}/sensors/{sensor_id}/hours", params=params)
        results = data.get("results", [])
        if not results:
            mois_vides += 1
        for item in results:
            dt_info = item.get("period", {}).get("datetimeFrom", {})
            rows.append({
                "datetime_utc": dt_info.get("utc"),
                "datetime_local": dt_info.get("local"),
                "value": item.get("value"),
                "unit": item.get("parameter", {}).get("units"),
            })
        print(f"   [{i:02d}/{len(chunks)}] {dt_from[:7]} : {len(results):4d} heures")
    print(f"   -> {len(rows)} heures au total, {mois_vides} mois sans aucune donnée")
    return pd.DataFrame(rows)


# ------------------------------------------------------------------
# 3. Collecte
# ------------------------------------------------------------------
grille = pd.date_range(START_DATE, END_DATE, freq="1h", tz="UTC")
series, metas = {}, []

for label, info in LOCATIONS.items():
    sensor_id, meta = get_pm25_sensor(info["loc_id"])
    meta.update({"label": label, "ville": info["ville"], "nom": info["nom"],
                 "location_id": info["loc_id"]})
    metas.append(meta)

    # On borne la période au cycle de vie réel du capteur : inutile d'interroger
    # des mois où il n'existait pas encore.
    debut = max(pd.Timestamp(START_DATE), pd.Timestamp(meta["datetime_first"] or START_DATE))
    fin = min(pd.Timestamp(END_DATE), pd.Timestamp(meta["datetime_last"] or END_DATE))

    chemin_brut = f"data/raw/raw_maroc_{label}_{info['loc_id']}_pm25.csv"
    brut = download_history(sensor_id, label, debut.strftime("%Y-%m-%dT%H:%M:%SZ"),
                            fin.strftime("%Y-%m-%dT%H:%M:%SZ"), cache=chemin_brut)
    brut.to_csv(chemin_brut, index=False)

    if brut.empty:
        series[label] = pd.Series(np.nan, index=grille)
        continue
    d = brut.copy()
    d["datetime_utc"] = pd.to_datetime(d["datetime_utc"], utc=True)
    d = (d.sort_values("datetime_utc")
           .drop_duplicates("datetime_utc")
           .set_index("datetime_utc"))
    series[label] = d.reindex(grille)["value"]

df_meta = pd.DataFrame(metas)[["label", "ville", "nom", "location_id", "sensor_id",
                               "is_monitor", "latitude", "longitude", "provider",
                               "licences", "timezone", "datetime_first", "datetime_last"]]
df_meta.to_csv("results/maroc_stations_metadata.csv", index=False)

df = pd.DataFrame(series, index=grille)
df.index.name = "datetime_utc"
df.to_csv("data/processed/aligned_maroc_pm25_utc.csv")
COLS = list(df.columns)

print("\n=== MÉTADONNÉES DES STATIONS ===")
print(df_meta[["label", "ville", "nom", "location_id", "sensor_id", "is_monitor",
               "provider"]].to_string(index=False))
print("\nRappel : is_monitor = False pour toutes -> aucune station de référence, "
      "donc aucune calibration possible.")


# ------------------------------------------------------------------
# 4. Nettoyage (règles identiques à etl_05_clean_multi.py)
# ------------------------------------------------------------------
print("\n=== NETTOYAGE (mêmes règles qu'etl_05) ===")
for c in COLS:
    hors = (df[c] < BORNE_MIN) | (df[c] > BORNE_MAX)
    print(f"{c:<18} -> hors bornes [{BORNE_MIN:.0f}, {BORNE_MAX:.0f}] : {int(hors.sum())}")
    df.loc[hors, c] = np.nan


def remove_isolated_spikes(serie, window=SPIKE_WINDOW,
                           abs_diff_thresh=SPIKE_ABS, ratio_thresh=SPIKE_RATIO):
    med = serie.rolling(window=window, center=True, min_periods=3).median()
    is_spike = ((serie - med) > abs_diff_thresh) & ((serie / med.clip(lower=1.0)) > ratio_thresh)
    return serie.mask(is_spike, np.nan), is_spike


clean = pd.DataFrame(index=df.index)
flags = pd.DataFrame(index=df.index)
for c in COLS:
    clean[c], flags[f"spike_{c}"] = remove_isolated_spikes(df[c])
    print(f"{c:<18} -> pics isolés retirés : {int(flags[f'spike_{c}'].sum())}")

clean.index.name = "datetime_utc"
pd.concat([df, flags], axis=1).to_csv("data/processed/maroc_full_flagged.csv")
clean.to_csv("data/processed/maroc_pm25_clean.csv")


# ------------------------------------------------------------------
# 5. Audit : trous et niveaux
# ------------------------------------------------------------------
lignes = []
for c in COLS:
    s = clean[c]
    actif = s.dropna()
    lignes.append({
        "Capteur": c,
        "Ville": LOCATIONS[c]["ville"],
        "Heures valides": int(s.notna().sum()),
        "Trous (%)": round(s.isna().mean() * 100, 2),
        "Début": actif.index.min() if len(actif) else None,
        "Fin": actif.index.max() if len(actif) else None,
        "Trous sur période active (%)": (
            round(s.loc[actif.index.min():actif.index.max()].isna().mean() * 100, 2)
            if len(actif) else np.nan),
        "Moyenne": round(s.mean(), 2),
        "Médiane": round(s.median(), 2),
        "p95": round(s.quantile(0.95), 2),
        "Max": round(s.max(), 2),
        "Heures > 35 µg/m³": int((s >= 35).sum()),
    })
audit = pd.DataFrame(lignes)
audit.to_csv("results/maroc_audit.csv", index=False)
print("\n=== AUDIT QUALITÉ ET NIVEAUX ===")
print(audit.to_string(index=False))

print("\nHeures valides par mois (0 = trou complet) :")
mensuel = clean.notna().groupby(clean.index.strftime("%Y-%m")).sum()
print(mensuel.to_string())
mensuel.to_csv("results/maroc_couverture_mensuelle.csv")


# ------------------------------------------------------------------
# 6. Détection d'anomalies avec le modèle du notebook 07
# ------------------------------------------------------------------
print("\n=== DÉTECTION D'ANOMALIES (modèle du notebook 07) ===")
print("Attention : le modèle a été entraîné sur la série fusionnée de Los Angeles.")
print("Il est appliqué ici tel quel, en transfert. Ses variables sont relatives")
print("(variation horaire, écart à la médiane glissante), ce qui le rend transposable,")
print("mais le seuil d'anomalie n'a pas été réglé sur le climat marocain : c'est une limite.")

bundle = joblib.load("models/anomaly_detector.pkl")
iforest = bundle["model"]
FEATS_ANO = bundle["features"]
SEUIL_ABS = bundle["seuil_absolu"]

anomalies = []
for c in COLS:
    s = clean[c]
    a = pd.DataFrame(index=s.index)
    a["pm25"] = s
    a["variation_1h"] = s.diff()
    a["ecart_mediane_24h"] = s - s.rolling(24, min_periods=6).median().shift(1)
    a["heure_locale"] = s.index.tz_convert(TZ_LOCALE).hour
    a = a.dropna(subset=FEATS_ANO)
    if a.empty:
        continue
    a["score_iforest"] = -iforest.score_samples(a[FEATS_ANO])
    a["anomalie_iforest"] = iforest.predict(a[FEATS_ANO]) == -1
    a["depasse_seuil"] = a["pm25"] >= SEUIL_ABS
    a["anomalie"] = a["anomalie_iforest"] | a["depasse_seuil"]
    a["capteur"] = c
    a["ville"] = LOCATIONS[c]["ville"]
    anomalies.append(a)

ano = pd.concat(anomalies)
ano.index.name = "datetime_utc"
ano.to_csv("results/maroc_anomalies.csv")

bilan_ano = ano.groupby("capteur").agg(
    heures_analysees=("pm25", "size"),
    anomalies_iforest=("anomalie_iforest", "sum"),
    depassements_35=("depasse_seuil", "sum"),
    anomalies_total=("anomalie", "sum"),
    pm25_max=("pm25", "max"),
).reindex(COLS)
bilan_ano["taux anomalies (%)"] = (
    bilan_ano["anomalies_total"] / bilan_ano["heures_analysees"] * 100).round(2)
print()
print(bilan_ano.round(2).to_string())

print("\n10 heures les plus anormales (toutes stations) :")
top = ano.sort_values("score_iforest", ascending=False).head(10)
print(top[["capteur", "pm25", "variation_1h", "ecart_mediane_24h",
           "score_iforest", "depasse_seuil"]].round(2).to_string())

# --- Seuil adapté au site -------------------------------------------------
# Le seuil absolu de 35 µg/m³ et le modèle entraîné à Los Angeles signalent ici
# beaucoup trop d'heures, parce que le niveau de fond marocain est nettement plus
# élevé (poussières, climat semi-aride). Un seuil relatif, calculé sur l'historique
# du capteur lui-même, donne un taux d'alerte utilisable.
print("\n=== SEUIL D'ALERTE ADAPTÉ À CHAQUE SITE ===")
lignes_seuils = []
for c in COLS:
    s = clean[c].dropna()
    if s.empty:
        continue
    sous = ano[ano["capteur"] == c]
    lignes_seuils.append({
        "Capteur": c,
        "Médiane du site": round(s.median(), 1),
        "p90 du site": round(s.quantile(0.90), 1),
        "p99 du site": round(s.quantile(0.99), 1),
        "Heures >= 35 (seuil LA)": int((s >= SEUIL_ABS).sum()),
        "% du temps (seuil LA)": round((s >= SEUIL_ABS).mean() * 100, 1),
        "Heures >= p99 du site": int((s >= s.quantile(0.99)).sum()),
        "% du temps (p99 site)": round((s >= s.quantile(0.99)).mean() * 100, 1),
        "Taux anomalies modèle LA (%)": round(sous["anomalie"].mean() * 100, 1) if len(sous) else np.nan,
    })
seuils = pd.DataFrame(lignes_seuils)
seuils.to_csv("results/maroc_seuils_sites.csv", index=False)
print(seuils.to_string(index=False))
print("\nLecture : avec le seuil de 35 µg/m³ hérité de Los Angeles, Marrakech serait")
print("en alerte plus de 10 % du temps, ce qui n'est pas exploitable pour un agent")
print("d'alerte citoyenne. Pour la partie marocaine, l'agent doit utiliser un seuil")
print("relatif calculé sur l'historique de chaque capteur (p99 du site).")


# ------------------------------------------------------------------
# 7. Graphiques
# ------------------------------------------------------------------
fig, ax = plt.subplots(len(COLS), 1, figsize=(15, 3.2 * len(COLS)), sharex=True)
for a_, c in zip(np.atleast_1d(ax), COLS):
    a_.plot(clean.index, clean[c], linewidth=0.6, label=c)
    sous = ano[ano["capteur"] == c]
    pts = sous[sous["anomalie"]]
    a_.scatter(pts.index, pts["pm25"], color="red", s=10, zorder=3, label="Anomalie")
    a_.axhline(SEUIL_ABS, color="gray", linestyle="--", linewidth=0.8)
    a_.set_title(f"{LOCATIONS[c]['ville']} — {LOCATIONS[c]['nom']} "
                 f"(capteur bas coût, NON calibré)", fontsize=10)
    a_.set_ylabel("PM2.5 (µg/m³)")
    a_.legend(fontsize=7, loc="upper right")
plt.tight_layout()
plt.savefig("results/maroc_series_anomalies.png", dpi=150)
plt.close()

fig, ax = plt.subplots(1, 2, figsize=(15, 5))
mois = clean.groupby(clean.index.strftime("%Y-%m")).mean()
mois.plot(ax=ax[0], marker="o")
ax[0].set_title("PM2.5 moyen par mois (non calibré)")
ax[0].set_ylabel("µg/m³")
ax[0].tick_params(axis="x", rotation=90, labelsize=7)
ax[0].grid(True, linestyle="--", alpha=0.4)

heure = clean.groupby(clean.index.tz_convert(TZ_LOCALE).hour).mean()
heure.plot(ax=ax[1], marker="o")
ax[1].set_title("Profil journalier moyen (heure locale Maroc)")
ax[1].set_xlabel("Heure locale")
ax[1].set_ylabel("µg/m³")
ax[1].grid(True, linestyle="--", alpha=0.4)

plt.tight_layout()
plt.savefig("results/maroc_profils.png", dpi=150)
plt.close()

print("\n=== FICHIERS PRODUITS ===")
print("data/raw/raw_maroc_*.csv                     : mesures brutes par capteur")
print("data/processed/aligned_maroc_pm25_utc.csv    : séries alignées sur la grille horaire UTC")
print("data/processed/maroc_pm25_clean.csv          : séries nettoyées (trous conservés en NaN)")
print("data/processed/maroc_full_flagged.csv        : séries brutes + marqueurs de pics retirés")
print("results/maroc_stations_metadata.csv          : fournisseur, licence, coordonnées")
print("results/maroc_audit.csv                      : trous et niveaux par capteur")
print("results/maroc_couverture_mensuelle.csv       : heures valides par mois")
print("results/maroc_anomalies.csv                  : anomalies horodatées")
print("results/maroc_series_anomalies.png, maroc_profils.png")
print("\nRAPPEL FINAL : ces mesures ne sont PAS calibrées contre une station de référence")
print("(aucune n'existe au Maroc dans OpenAQ). À utiliser pour les tendances, les anomalies")
print("et les alertes relatives, jamais comme valeur absolue de référence.")
