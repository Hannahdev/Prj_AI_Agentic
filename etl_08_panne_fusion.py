# ============================================================
# TITRE   : Panne simulée d'un capteur — ce que la fusion y perd (étape 14)
# BUT     : mesurer ce qui arrive quand un capteur s'arrête : la fusion
#           continue-t-elle à fournir une valeur, et avec quelle erreur ?
# MÉTHODE : sur la PÉRIODE DE TEST uniquement, on coupe un capteur (ses valeurs
#           calibrées deviennent NaN), on renormalise les poids sur les capteurs
#           restants, et on compare la fusion obtenue à la station de référence.
#           On fait de même pour chaque capteur seul, et pour deux pannes
#           simultanées.
# POURQUOI: la fusion est vendue dans le rapport pour deux raisons — elle réduit
#           l'erreur, et elle continue de répondre quand un capteur tombe. La
#           première est déjà mesurée (notebook 06). La seconde ne l'était pas :
#           c'est l'objet de cette étape.
#           On ne coupe pas au hasard : chaque scénario est explicite et rejouable,
#           et la comparaison se fait toujours contre `pm25_ref`, qui n'est jamais
#           coupée puisqu'elle est la vérité de terrain.
#
# CE QUE CE SCRIPT NE PROUVE PAS : il simule une panne sur des données passées.
# Il ne dit rien d'une panne qui durerait des semaines et qui dégraderait les
# modèles eux-mêmes, puisque ceux-ci restent entraînés sur la période complète.
# ============================================================
from __future__ import annotations

import itertools
import sys

import joblib
import numpy as np
import pandas as pd

CHEMIN_CLEAN = "data/processed/la_multi_clean.csv"
CHEMIN_PKL = "models/fusion_calibrateur.pkl"
SORTIE = "results/panne_fusion.csv"

CAPTEURS = ["pm25_air_main", "pm25_air_park", "pm25_air_solano"]
REFERENCE = "pm25_ref"
FUSEAU_LOCAL = "America/Los_Angeles"

# Mêmes bornes que partout dans le projet : jamais de découpage aléatoire.
FIN_VALIDATION = pd.Timestamp("2026-07-31 23:00", tz="UTC")

COURT = {"pm25_air_main": "main", "pm25_air_park": "park",
         "pm25_air_solano": "solano"}


def lire_horaire(chemin):
    d = pd.read_csv(chemin, index_col="datetime_utc")
    d.index = pd.to_datetime(d.index, utc=True)
    return d.sort_index()


def construire_variables(serie, local):
    """Reproduit `build_features` du notebook 06, à l'identique."""
    d = pd.DataFrame(index=serie.index)
    d["air"] = serie
    d["air_lag1"] = serie.shift(1).fillna(serie)
    d["air_moy3h"] = serie.rolling(3, min_periods=1).mean().shift(1).fillna(serie)
    d["hour_local"] = local.hour
    d["dayofweek"] = local.dayofweek
    return d


def calibrer(df, bundle):
    local = df.index.tz_convert(FUSEAU_LOCAL)
    cal = pd.DataFrame(index=df.index, columns=CAPTEURS, dtype=float)
    for s in CAPTEURS:
        X = construire_variables(df[s], local)
        dispo = X["air"].notna()
        cal.loc[dispo, s] = bundle["models"][s].predict(X.loc[dispo, bundle["features"]])
    return cal


def fuser(cal, poids):
    """Fusion pondérée, poids renormalisés sur les capteurs présents à l'heure."""
    w = poids.where(cal.notna())
    return (cal * w).sum(axis=1, min_count=1) / w.sum(axis=1)


def scores(serie, reference):
    """MAE, RMSE, biais et couverture d'une série face à la référence.

    La couverture est comptée sur les heures où la référence existe : c'est le
    seul dénominateur qui permette de comparer les scénarios entre eux.
    """
    commun = reference.notna()
    total = int(commun.sum())
    m = commun & serie.notna()
    n = int(m.sum())
    if n == 0:
        return {"n_heures": 0, "couverture_pct": 0.0, "mae": None, "rmse": None,
                "biais": None}
    ecart = serie[m] - reference[m]
    return {"n_heures": n,
            "couverture_pct": round(100.0 * n / total, 2),
            "mae": round(float(ecart.abs().mean()), 3),
            "rmse": round(float(np.sqrt((ecart ** 2).mean())), 3),
            "biais": round(float(ecart.mean()), 3)}


def main() -> int:
    df = lire_horaire(CHEMIN_CLEAN)
    bundle = joblib.load(CHEMIN_PKL)
    cal = calibrer(df, bundle)

    # --- période de test seulement ---
    test = df.index > FIN_VALIDATION
    cal, df = cal.loc[test], df.loc[test]
    reference = df[REFERENCE]
    print(f"Période de test : {df.index.min()} -> {df.index.max()}  "
          f"({len(df)} heures, dont {int(reference.notna().sum())} avec référence)")

    w_stat = pd.Series(bundle["poids_statiques"])[CAPTEURS]
    poids = pd.DataFrame(np.tile(w_stat.values, (len(cal), 1)),
                         index=cal.index, columns=CAPTEURS)

    lignes = []

    # --- scénario de base : aucun capteur coupé ---
    base = scores(fuser(cal, poids), reference)
    lignes.append({"scenario": "fusion complète", "coupes": "", "n_restants": 3,
                   "serie": "fusion", **base})

    # --- chaque capteur seul, pour situer la fusion ---
    for s in CAPTEURS:
        lignes.append({"scenario": f"capteur seul {COURT[s]}", "coupes": "",
                       "n_restants": 1, "serie": COURT[s],
                       **scores(cal[s], reference)})

    # --- pannes : un capteur, puis deux ---
    for k in (1, 2):
        for coupes in itertools.combinations(CAPTEURS, k):
            restants = [s for s in CAPTEURS if s not in coupes]
            ampute = cal.copy()
            ampute[list(coupes)] = np.nan
            nom = "+".join(COURT[s] for s in coupes)
            lignes.append({
                "scenario": f"panne de {nom}", "coupes": nom,
                "n_restants": len(restants), "serie": "fusion",
                **scores(fuser(ampute, poids), reference)})

    # --- les trois coupés : la fusion ne peut plus rien dire ---
    tout_coupe = cal.copy()
    tout_coupe[CAPTEURS] = np.nan
    lignes.append({"scenario": "panne des 3", "coupes": "main+park+solano",
                   "n_restants": 0, "serie": "fusion",
                   **scores(fuser(tout_coupe, poids), reference)})

    table = pd.DataFrame(lignes)
    table.to_csv(SORTIE, index=False)

    # --- affichage ---
    colonnes = ["scenario", "n_restants", "n_heures", "couverture_pct", "mae",
                "rmse", "biais"]
    print()
    print(table[colonnes].to_string(index=False))

    # --- les deux questions auxquelles l'étape doit répondre ---
    print()
    print("1) La fusion continue-t-elle de répondre quand un capteur tombe ?")
    print("   (couverture = part des heures avec référence où une valeur sort)")
    for r in table[table["coupes"].str.count(r"\+").eq(0)
                   & table["coupes"].ne("")].itertuples():
        ecart = r.couverture_pct - base["couverture_pct"]
        print(f"   panne de {r.coupes:<7} : couverture {r.couverture_pct:6.2f} % "
              f"({ecart:+.2f} pt)")

    print()
    print("2) À heures COMPARABLES, la fusion vaut-elle mieux qu'un capteur seul ?")
    print("   POURQUOI cette restriction : les RMSE du tableau ci-dessus portent")
    print("   sur des nombres d'heures différents. Un capteur absent 23 % du temps")
    print("   n'est noté que sur les heures où il fonctionne, souvent les plus")
    print("   faciles. Le comparer tel quel à la fusion, qui répond presque")
    print("   toujours, avantage mécaniquement le capteur. On restreint donc aux")
    print("   heures où TOUT est disponible.")

    fusion_complete = fuser(cal, poids)
    commun = reference.notna() & fusion_complete.notna()
    for s in CAPTEURS:
        commun &= cal[s].notna()
    print(f"   {int(commun.sum())} heures communes aux 3 capteurs et à la référence "
          f"(sur {int(reference.notna().sum())})")

    equitable = [{"serie": "fusion complète",
                  **scores(fusion_complete[commun], reference[commun])}]
    for s in CAPTEURS:
        equitable.append({"serie": f"{COURT[s]} seul",
                          **scores(cal[s][commun], reference[commun])})
    for coupes in itertools.combinations(CAPTEURS, 1):
        ampute = cal.copy()
        ampute[list(coupes)] = np.nan
        equitable.append({"serie": f"fusion sans {COURT[coupes[0]]}",
                          **scores(fuser(ampute, poids)[commun], reference[commun])})
    eq = pd.DataFrame(equitable).sort_values("rmse")
    print()
    print(eq[["serie", "n_heures", "mae", "rmse", "biais"]].to_string(index=False))
    eq.to_csv(SORTIE.replace(".csv", "_heures_communes.csv"), index=False)

    meilleur = eq.iloc[0]["serie"]
    rmse_fusion = float(eq[eq["serie"] == "fusion complète"]["rmse"].iloc[0])
    print()
    if meilleur == "fusion complète":
        print(f"   -> la fusion complète est la meilleure (RMSE {rmse_fusion}).")
    else:
        rmse_meilleur = float(eq.iloc[0]["rmse"])
        print(f"   -> À RETENIR POUR LE RAPPORT : sur ces heures, le meilleur est "
              f"« {meilleur} » (RMSE {rmse_meilleur}) et non la fusion "
              f"(RMSE {rmse_fusion}, {(rmse_fusion / rmse_meilleur - 1) * 100:+.1f} %). "
              f"L'intérêt de la fusion ici est la DISPONIBILITÉ, pas la précision.")

    print()
    print("3) Contrôle de cohérence : avec un seul capteur restant, la fusion doit")
    print("   redonner exactement ce capteur (les poids se renormalisent à 1).")
    seuls = {r.serie: r for r in
             table[table["scenario"].str.startswith("capteur seul")].itertuples()}
    for r in table[table["coupes"].str.count(r"\+").eq(1)].itertuples():
        restant = [c for c in COURT.values() if c not in r.coupes.split("+")][0]
        seul = seuls[restant]
        identique = (r.rmse == seul.rmse and r.n_heures == seul.n_heures)
        print(f"   panne de {r.coupes:<13} -> fusion RMSE {r.rmse}, "
              f"{restant} seul {seul.rmse} : "
              f"{'identique, comme attendu' if identique else 'DIFFÉRENT - anomalie'}")
        if not identique:
            return 1

    print()
    print(f"Écrit : {SORTIE}")
    print(f"Écrit : {SORTIE.replace('.csv', '_heures_communes.csv')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
