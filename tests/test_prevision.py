# -*- coding: utf-8 -*-
"""Tests de la prévision (src/tools/prevision.py).

Le test le plus important : vérifier qu'à 1 heure l'outil renvoie bien la
PERSISTANCE, puisque c'est elle qui bat les modèles appris à cet horizon.
"""

import pandas as pd
import pytest

from conftest import PERIODE_VIDE, ZONE
from src.tools import ErreurContrat, lire_fusion, prevoir, seuils_pic

COLONNES = ["horizon_h", "ts_cible", "valeur_prevue", "modele", "seuil_pic", "pic_annonce"]
INSTANT = "2026-12-06 20:00+00"
PERIODE = ("2026-12-01", "2026-12-06 22:00")


def test_prevoir_cas_normal(conn):
    df = prevoir(conn, ZONE, ts=INSTANT)
    assert list(df.columns) == COLONNES
    assert sorted(df["horizon_h"]) == [1, 2, 3]
    assert df["valeur_prevue"].notna().all()
    assert (df["valeur_prevue"] >= 0).all()


def test_prevoir_horizon_1h_utilise_la_persistance(conn):
    """RÉSULTAT ASSUMÉ : à 1 h, la persistance est meilleure que les modèles appris
    (RMSE 1,128 contre 1,176). L'outil doit donc renvoyer la valeur courante, et le
    dire dans la colonne modele."""
    df = prevoir(conn, ZONE, horizons=(1,), ts=INSTANT)
    assert df["modele"].iloc[0] == "Persistance"
    observe = lire_fusion(conn, ZONE, "poids_adaptatifs", INSTANT, INSTANT)["valeur"].iloc[0]
    assert df["valeur_prevue"].iloc[0] == pytest.approx(observe)


def test_prevoir_horizons_2_et_3_utilisent_un_modele_appris(conn):
    df = prevoir(conn, ZONE, horizons=(2, 3), ts=INSTANT)
    assert "Persistance" not in set(df["modele"])
    assert df["modele"].notna().all()


def test_prevoir_ts_cible_coherent(conn):
    df = prevoir(conn, ZONE, ts=INSTANT)
    for ts_emission, ligne in df.iterrows():
        attendu = ts_emission + pd.Timedelta(hours=int(ligne["horizon_h"]))
        assert ligne["ts_cible"] == attendu


def test_prevoir_sur_une_periode(conn):
    df = prevoir(conn, ZONE, debut=PERIODE[0], fin=PERIODE[1])
    assert not df.empty
    # Une ligne par couple (heure, horizon).
    assert len(df) == len(df.index.unique()) * 3


def test_prevoir_ne_comble_pas_les_trous(conn):
    """Aucune prévision ne doit être produite là où l'historique nécessaire manque."""
    df = prevoir(conn, ZONE, horizons=(2,), debut=PERIODE[0], fin=PERIODE[1])
    serie = lire_fusion(conn, ZONE, "poids_adaptatifs", PERIODE[0], PERIODE[1])["valeur"]
    trous = serie.isna()
    if trous.any():
        assert df.loc[df.index.isin(serie.index[trous]), "valeur_prevue"].isna().all()


def test_prevoir_periode_vide(conn):
    df = prevoir(conn, ZONE, debut=PERIODE_VIDE[0], fin=PERIODE_VIDE[1])
    assert df.empty and list(df.columns) == COLONNES


def test_prevoir_zone_inconnue_renvoie_vide(conn):
    df = prevoir(conn, "zone_inexistante", debut=PERIODE[0], fin=PERIODE[1])
    assert df.empty


def test_prevoir_horizon_non_entraine(conn):
    with pytest.raises(ErreurContrat) as err:
        prevoir(conn, ZONE, horizons=(6,), ts=INSTANT)
    assert "Horizons non disponibles" in str(err.value)


def test_prevoir_seuil_invalide(conn):
    with pytest.raises(ErreurContrat):
        prevoir(conn, ZONE, ts=INSTANT, seuil="tres_haut")


def test_prevoir_seuils_disponibles(conn):
    s = seuils_pic()
    assert s["absolu"] == 35.0
    # Seuil relatif = p90 de la période d'entraînement, nettement plus bas.
    assert 15.0 < s["relatif"] < 25.0


def test_prevoir_pic_annonce_suit_le_seuil(conn):
    """Avec un seuil très bas, tout devient un pic ; avec un seuil très haut, rien.
    C'est la vérification que le drapeau dépend bien du seuil retenu."""
    bas = prevoir(conn, ZONE, horizons=(1,), ts=INSTANT, seuil=0.0)
    haut = prevoir(conn, ZONE, horizons=(1,), ts=INSTANT, seuil=10000.0)
    assert bool(bas["pic_annonce"].iloc[0]) is True
    assert bool(haut["pic_annonce"].iloc[0]) is False
