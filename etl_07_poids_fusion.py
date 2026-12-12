# ============================================================
# TITRE   : Export des poids de fusion, heure par heure
# BUT     : produire results/fusion_poids.csv pour que la base, l'API et le
#           tableau de bord puissent montrer la contribution de chaque capteur
#           à chaque heure, et pas seulement la valeur fusionnée.
# MÉTHODE : on rejoue exactement les cellules 1 à 6 du notebook 06 en relisant
#           les modèles de calibration déjà sauvegardés (models/fusion_calibrateur.pkl),
#           puis on recalcule les poids des trois méthodes et on les écrit en
#           format long : une ligne par (heure, méthode, capteur).
# POURQUOI: le notebook 06 n'a exporté que les séries fusionnées. Les poids
#           n'existaient donc que dans sa mémoire, et le graphique des poids du
#           tableau de bord aurait été vide pour deux méthodes sur trois.
#           On ne réentraîne pas : on relit le .pkl, le même fichier que les
#           outils de src/tools/ chargent à l'exécution. Le script vérifie
#           ensuite que la fusion recalculée est identique au CSV du notebook ;
#           si l'écart dépasse la tolérance, il s'arrête au lieu de publier des
#           poids qui ne correspondraient pas aux valeurs déjà en base.
# ============================================================
from __future__ import annotations

import sys

import joblib
import numpy as np
import pandas as pd

CHEMIN_CLEAN = "data/processed/la_multi_clean.csv"
CHEMIN_PKL = "models/fusion_calibrateur.pkl"
CHEMIN_SERIES = "results/fusion_series.csv"
SORTIE = "results/fusion_poids.csv"

CAPTEURS = ["pm25_air_main", "pm25_air_park", "pm25_air_solano"]
FUSEAU_LOCAL = "America/Los_Angeles"

# Le nom de colonne du notebook 06 -> le nom de méthode utilisé en base.
METHODES = {"Moyenne simple": "moyenne_simple",
            "Fusion poids fixes": "poids_fixes",
            "Fusion poids adaptatifs": "poids_adaptatifs"}

TOLERANCE = 1e-6   # µg/m³ : on reproduit un calcul, pas une estimation


def lire_horaire(chemin: str) -> pd.DataFrame:
    """Lit un CSV dont l'index est une heure UTC."""
    d = pd.read_csv(chemin, index_col="datetime_utc")
    d.index = pd.to_datetime(d.index, utc=True)
    return d.sort_index()


def construire_variables(serie: pd.Series, local) -> pd.DataFrame:
    """Reproduit `build_features` du notebook 06, à l'identique.

    Entrée : la série brute d'un capteur, et l'index converti en heure locale.
    Sortie : les cinq variables attendues par le modèle de calibration.
    """
    d = pd.DataFrame(index=serie.index)
    d["air"] = serie
    d["air_lag1"] = serie.shift(1).fillna(serie)
    d["air_moy3h"] = serie.rolling(3, min_periods=1).mean().shift(1).fillna(serie)
    d["hour_local"] = local.hour
    d["dayofweek"] = local.dayofweek
    return d


def calibrer(df: pd.DataFrame, bundle: dict) -> pd.DataFrame:
    """Applique les modèles sauvegardés : un capteur brut -> un capteur calibré."""
    local = df.index.tz_convert(FUSEAU_LOCAL)
    feats = bundle["features"]
    cal = pd.DataFrame(index=df.index, columns=CAPTEURS, dtype=float)
    for s in CAPTEURS:
        X = construire_variables(df[s], local)
        dispo = X["air"].notna()
        cal.loc[dispo, s] = bundle["models"][s].predict(X.loc[dispo, feats])
    return cal


def poids_effectifs(cal: pd.DataFrame, poids: pd.DataFrame) -> pd.DataFrame:
    """Masque les capteurs absents puis renormalise à 1 sur ceux qui restent.

    Entrée : les valeurs calibrées, et les poids théoriques (même forme).
    Sortie : les poids réellement appliqués ; une heure sans aucun capteur donne
             une ligne entièrement NaN, qui ne sera pas exportée.
    POURQUOI: c'est la définition utilisée par `fuse()` dans le notebook et par
             `fuser_zone` dans src/tools/calibration.py. Exporter les poids
             théoriques donnerait une somme différente de 1 dès qu'un capteur
             manque, c'est-à-dire la plupart du temps.
    """
    w = poids.where(cal.notna())
    return w.div(w.sum(axis=1), axis=0)


def main() -> int:
    df = lire_horaire(CHEMIN_CLEAN)
    bundle = joblib.load(CHEMIN_PKL)
    cal = calibrer(df, bundle)

    # --- les trois jeux de poids, dans l'ordre du notebook ---
    w_stat = pd.Series(bundle["poids_statiques"])[CAPTEURS]
    w_fixed = pd.DataFrame(np.tile(w_stat.values, (len(df), 1)),
                           index=df.index, columns=CAPTEURS)

    fenetre = int(bundle.get("fenetre_poids_adaptatifs_h", 24 * 7))
    err2 = (cal.sub(df["pm25_ref"], axis=0)) ** 2
    mse_roll = err2.rolling(fenetre, min_periods=24).mean().shift(1)
    w_adapt = (1 / mse_roll.clip(lower=0.1)).fillna(w_fixed)

    # La moyenne simple est une fusion à poids égaux : l'écrire comme telle rend
    # les trois méthodes comparables dans le même graphique.
    w_simple = pd.DataFrame(1.0, index=df.index, columns=CAPTEURS)

    jeux = {"Moyenne simple": w_simple,
            "Fusion poids fixes": w_fixed,
            "Fusion poids adaptatifs": w_adapt}

    # --- contrôle : la fusion recalculée doit redonner le CSV du notebook ---
    attendu = lire_horaire(CHEMIN_SERIES)
    lignes, ecarts = [], {}
    for colonne, methode in METHODES.items():
        eff = poids_effectifs(cal, jeux[colonne])
        recalcule = (cal * eff).sum(axis=1, min_count=1)

        commun = attendu.index.intersection(recalcule.index)
        a, b = attendu.loc[commun, colonne], recalcule.loc[commun]
        ecarts[methode] = float(np.nanmax(np.abs(a - b))) if len(commun) else float("nan")

        long = eff.stack().rename("poids").reset_index()
        long.columns = ["datetime_utc", "capteur", "poids"]
        long["methode"] = methode
        lignes.append(long)

    print("Écart maximal entre la fusion recalculée et results/fusion_series.csv :")
    for m, e in ecarts.items():
        print(f"  {m:<18} : {e:.3e} µg/m³")

    pires = [m for m, e in ecarts.items() if not (e <= TOLERANCE)]
    if pires:
        print(f"\nARRÊT : {', '.join(pires)} ne reproduit pas le notebook "
              f"(tolérance {TOLERANCE:.0e}). Les poids ne sont pas écrits.", file=sys.stderr)
        print("Cause probable : models/fusion_calibrateur.pkl a été entraîné avec "
              "une autre version de scikit-learn. Réexécuter le notebook 06.",
              file=sys.stderr)
        return 1

    table = pd.concat(lignes, ignore_index=True).dropna(subset=["poids"])
    table = table[["datetime_utc", "methode", "capteur", "poids"]].sort_values(
        ["datetime_utc", "methode", "capteur"])
    table.to_csv(SORTIE, index=False)

    print(f"\n{SORTIE} : {len(table)} lignes")
    print(table.groupby("methode")["poids"].agg(
        heures="count", somme_moyenne="mean").assign(
        heures_distinctes=table.groupby("methode")["datetime_utc"].nunique()))
    verif = table.groupby(["datetime_utc", "methode"])["poids"].sum()
    print(f"Somme des poids par heure : min {verif.min():.6f}, max {verif.max():.6f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
