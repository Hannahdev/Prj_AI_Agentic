import os
import numpy as np
import pandas as pd
import matplotlib.pyplot as plt

os.makedirs("results", exist_ok=True)
os.makedirs("data/processed", exist_ok=True)

COLS = ["pm25_ref", "pm25_air_main", "pm25_air_park", "pm25_air_solano"]

# 1. Chargement (index forcé en UTC)
df = pd.read_csv("data/processed/aligned_multi_pm25_utc.csv", index_col="datetime_utc")
df.index = pd.to_datetime(df.index, utc=True)
df.index.name = "datetime_utc"
print(f"Lignes chargées : {len(df)} h | {df.index.min()} -> {df.index.max()}")

# 2. Bornes physiques
for c in COLS:
    hors = (df[c] < 0) | (df[c] > 500)
    print(f"{c} -> hors bornes [0, 500] : {hors.sum()}")
    df.loc[hors, c] = np.nan


# 3. Pics isolés d'une heure (mêmes règles que etl_02)
def remove_isolated_spikes(series, window=5, abs_diff_thresh=15.0, ratio_thresh=3.0):
    med = series.rolling(window=window, center=True, min_periods=3).median()
    is_spike = ((series - med) > abs_diff_thresh) & ((series / med.clip(lower=1.0)) > ratio_thresh)
    return series.mask(is_spike, np.nan), is_spike


clean = pd.DataFrame(index=df.index)
flags = pd.DataFrame(index=df.index)
for c in COLS:
    clean[c], flags[f"spike_{c}"] = remove_isolated_spikes(df[c])
    print(f"Pics isolés retirés -> {c} : {int(flags[f'spike_{c}'].sum())}")

# 4. Sauvegardes (les trous restent des NaN, aucune imputation)
pd.concat([df, flags], axis=1).to_csv("data/processed/la_multi_full_flagged.csv")
clean.to_csv("data/processed/la_multi_clean.csv")

# 5. Bilan avant / après pour chaque capteur
lignes = []
for c in COLS[1:]:
    brut = df[["pm25_ref", c]].dropna()
    net = clean[["pm25_ref", c]].dropna()
    lignes.append({
        "Capteur": c,
        "Paires brut": len(brut), "Paires nettoyé": len(net),
        "r brut": round(brut["pm25_ref"].corr(brut[c]), 4),
        "r nettoyé": round(net["pm25_ref"].corr(net[c]), 4),
        "MAE brut": round((brut["pm25_ref"] - brut[c]).abs().mean(), 2),
        "MAE nettoyé": round((net["pm25_ref"] - net[c]).abs().mean(), 2),
        "RMSE nettoyé": round(np.sqrt(((net["pm25_ref"] - net[c]) ** 2).mean()), 2),
    })
print("\n=== BILAN AVANT / APRÈS NETTOYAGE ===")
print(pd.DataFrame(lignes).to_string(index=False))

# 6. Diagnostic du capteur Park
print("\n=== DIAGNOSTIC DU CAPTEUR PARK ===")
d = clean[["pm25_ref", "pm25_air_park"]].dropna().copy()
d["erreur"] = d["pm25_air_park"] - d["pm25_ref"]
d["erreur_abs"] = d["erreur"].abs()

# Comparaison équitable : les 3 capteurs sur les mêmes heures
communes = clean[COLS].dropna()
print("MAE sur les mêmes heures (réf + 3 capteurs disponibles) :")
for c in COLS[1:]:
    print(f"  {c:<16}: {(communes['pm25_ref'] - communes[c]).abs().mean():.2f}")

print(f"\nPark : biais moyen = {d['erreur'].mean():.2f} | médiane de l'erreur = {d['erreur'].median():.2f}")
print(f"Part des heures avec erreur > 10 µg/m³ : {(d['erreur_abs'] > 10).mean() * 100:.2f} %")
seuil = d["erreur_abs"].quantile(0.99)
print(f"MAE complète : {d['erreur_abs'].mean():.2f} | MAE sans les 1 % pires erreurs : "
      f"{d.loc[d['erreur_abs'] <= seuil, 'erreur_abs'].mean():.2f}")

par_mois = d.groupby(d.index.strftime("%Y-%m")).agg(
    biais=("erreur", "mean"), mae=("erreur_abs", "mean"), heures=("erreur", "size")
).round(2)
print("\nErreur de Park par mois :")
print(par_mois.to_string())

fig, ax = plt.subplots(1, 2, figsize=(14, 5))
ax[0].scatter(d["pm25_air_park"], d["pm25_ref"], s=3, alpha=0.3)
lim = d[["pm25_air_park", "pm25_ref"]].max().max()
ax[0].plot([0, lim], [0, lim], "r--", label="y = x")
ax[0].set_title("Park vs référence")
ax[0].set_xlabel("Park (µg/m³)")
ax[0].set_ylabel("Référence (µg/m³)")
ax[0].legend()
par_mois["biais"].plot(kind="bar", ax=ax[1], color="tab:orange")
ax[1].axhline(0, color="gray", linestyle="--")
ax[1].set_title("Biais mensuel de Park (capteur - référence)")
ax[1].set_ylabel("µg/m³")
plt.tight_layout()
plt.savefig("results/diagnostic_park.png", dpi=150)
plt.show()