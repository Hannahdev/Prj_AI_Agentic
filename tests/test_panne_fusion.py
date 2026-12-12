# -*- coding: utf-8 -*-
"""
Tests de la panne simulée de la fusion (étape 14).

DEUX FAMILLES :
1. La logique de `fuser` et `scores`, sur des données construites à la main :
   rapide, et c'est là que les erreurs de calcul se cachent.
2. Les invariants des résultats produits (`results/panne_fusion*.csv`). Le script
   met environ 40 s — il recalibre trois modèles sur 30 000 heures — donc on ne le
   relance pas ici : on vérifie ses sorties. Si elles manquent, les tests sont
   ignorés avec la commande à lancer.
"""

import os

import numpy as np
import pandas as pd
import pytest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SORTIE = os.path.join(RACINE, "results", "panne_fusion.csv")
SORTIE_COMMUNE = os.path.join(RACINE, "results",
                              "panne_fusion_heures_communes.csv")

import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "etl_08", os.path.join(RACINE, "etl_08_panne_fusion.py"))
etl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(etl)


# =====================================================================
# 1. la logique, sur des données construites
# =====================================================================
def _cadre(valeurs):
    idx = pd.date_range("2026-08-01", periods=len(valeurs[0]), freq="h", tz="UTC")
    return pd.DataFrame(dict(zip(etl.CAPTEURS, valeurs)), index=idx)


def test_fuser_renormalise_sur_les_capteurs_presents():
    """Un capteur absent ne doit pas tirer la fusion vers le bas.

    POURQUOI c'est le cœur de l'étape : si les poids n'étaient pas renormalisés,
    une panne ferait chuter la valeur fusionnée au lieu de la laisser intacte.
    """
    cal = _cadre([[10.0, 10.0], [20.0, np.nan], [30.0, np.nan]])
    poids = pd.DataFrame(1 / 3, index=cal.index, columns=etl.CAPTEURS)
    f = etl.fuser(cal, poids)
    assert f.iloc[0] == pytest.approx(20.0)   # moyenne des trois
    assert f.iloc[1] == pytest.approx(10.0)   # le seul présent, pas 10/3


def test_fuser_avec_un_seul_capteur_redonne_ce_capteur():
    """Contrôle de cohérence de l'étape : panne de deux capteurs sur trois."""
    cal = _cadre([[7.5, 9.5], [np.nan, np.nan], [np.nan, np.nan]])
    poids = pd.DataFrame([[0.47, 0.31, 0.22]] * 2, index=cal.index,
                         columns=etl.CAPTEURS)
    assert list(etl.fuser(cal, poids)) == [7.5, 9.5]


def test_fuser_sans_aucun_capteur_ne_renvoie_rien():
    """Aucune imputation : zéro capteur ne donne pas zéro µg/m³, mais NaN."""
    cal = _cadre([[np.nan], [np.nan], [np.nan]])
    poids = pd.DataFrame(1 / 3, index=cal.index, columns=etl.CAPTEURS)
    assert etl.fuser(cal, poids).isna().all()


def test_scores_compte_la_couverture_sur_les_heures_avec_reference():
    """Le dénominateur doit être les heures de référence, sinon les scénarios ne
    sont plus comparables entre eux."""
    idx = pd.date_range("2026-08-01", periods=4, freq="h", tz="UTC")
    reference = pd.Series([10.0, 12.0, np.nan, 14.0], index=idx)
    serie = pd.Series([11.0, np.nan, 50.0, 13.0], index=idx)
    r = etl.scores(serie, reference)
    assert r["n_heures"] == 2                      # heures communes
    assert r["couverture_pct"] == pytest.approx(66.67, abs=0.01)   # 2 sur 3
    assert r["mae"] == pytest.approx(1.0)
    assert r["biais"] == pytest.approx(0.0)        # +1 puis -1


def test_scores_serie_vide():
    idx = pd.date_range("2026-08-01", periods=2, freq="h", tz="UTC")
    r = etl.scores(pd.Series([np.nan, np.nan], index=idx),
                   pd.Series([1.0, 2.0], index=idx))
    assert r == {"n_heures": 0, "couverture_pct": 0.0, "mae": None,
                 "rmse": None, "biais": None}


def test_la_periode_de_test_ne_chevauche_pas_la_validation():
    """Jamais de découpage aléatoire, et jamais d'évaluation sur la validation."""
    assert etl.FIN_VALIDATION == pd.Timestamp("2026-07-31 23:00", tz="UTC")


# =====================================================================
# 2. les invariants des résultats produits
# =====================================================================
@pytest.fixture(scope="module")
def resultats():
    if not os.path.exists(SORTIE):
        pytest.skip("résultats absents — python etl_08_panne_fusion.py")
    return pd.read_csv(SORTIE)


@pytest.fixture(scope="module")
def heures_communes():
    if not os.path.exists(SORTIE_COMMUNE):
        pytest.skip("résultats absents — python etl_08_panne_fusion.py")
    return pd.read_csv(SORTIE_COMMUNE)


def test_tous_les_scenarios_sont_couverts(resultats):
    """3 capteurs seuls + fusion complète + 3 pannes simples + 3 doubles + 1 triple."""
    assert len(resultats) == 11
    assert resultats["coupes"].eq("main+park+solano").sum() == 1


def test_la_fusion_complete_couvre_mieux_que_chaque_capteur_seul(resultats):
    """C'est la promesse de l'étape : la fusion répond plus souvent."""
    fusion = resultats[resultats["scenario"] == "fusion complète"].iloc[0]
    seuls = resultats[resultats["scenario"].str.startswith("capteur seul")]
    assert (fusion["couverture_pct"] >= seuls["couverture_pct"]).all()


def test_une_panne_ne_fait_jamais_gagner_en_couverture(resultats):
    fusion = resultats[resultats["scenario"] == "fusion complète"].iloc[0]
    pannes = resultats[resultats["coupes"].notna() & resultats["coupes"].ne("")]
    assert (pannes["couverture_pct"] <= fusion["couverture_pct"] + 1e-9).all()


def test_la_panne_des_trois_ne_produit_aucune_valeur(resultats):
    """Aucune imputation, même au pire : zéro capteur, zéro heure."""
    r = resultats[resultats["coupes"] == "main+park+solano"].iloc[0]
    assert r["n_restants"] == 0 and r["n_heures"] == 0
    assert r["couverture_pct"] == 0.0
    assert pd.isna(r["mae"]) and pd.isna(r["rmse"])


def test_avec_un_capteur_restant_la_fusion_egale_ce_capteur(resultats):
    """Le contrôle de cohérence du script, figé ici."""
    court = {"main", "park", "solano"}
    seuls = {r["serie"]: r for _, r in
             resultats[resultats["scenario"].str.startswith("capteur seul")].iterrows()}
    doubles = resultats[resultats["coupes"].str.count(r"\+").eq(1)]
    assert len(doubles) == 3
    for _, r in doubles.iterrows():
        restant = (court - set(r["coupes"].split("+"))).pop()
        assert r["rmse"] == pytest.approx(seuls[restant]["rmse"])
        assert r["n_heures"] == seuls[restant]["n_heures"]


def test_la_comparaison_equitable_porte_sur_le_meme_nombre_dheures(heures_communes):
    """LE POINT MÉTHODOLOGIQUE DE L'ÉTAPE.

    Ma première version comparait des RMSE calculés sur des nombres d'heures
    différents : un capteur absent 23 % du temps n'était noté que sur ses heures
    de fonctionnement, souvent les plus faciles. La comparaison avantageait donc
    mécaniquement le capteur le moins disponible. Ce test interdit le retour en
    arrière.
    """
    assert heures_communes["n_heures"].nunique() == 1
    assert len(heures_communes) == 7       # fusion + 3 seuls + 3 fusions amputées


def test_perdre_le_capteur_principal_coute_en_precision(heures_communes):
    """Résultat à annoncer : les deux capteurs comptent, mais pas pour la même
    raison. Perdre `main` dégrade la précision ; perdre `park` dégrade la
    disponibilité."""
    d = heures_communes.set_index("serie")["rmse"]
    assert d["fusion sans main"] > d["fusion complète"]
    assert d["fusion sans park"] <= d["fusion complète"] * 1.02
    assert d["fusion sans solano"] <= d["fusion complète"] * 1.02
