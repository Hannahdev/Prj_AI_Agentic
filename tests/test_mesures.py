# -*- coding: utf-8 -*-
"""Tests de l'outil de lecture des mesures (src/tools/mesures.py)."""

import pandas as pd
import pytest

from conftest import (CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE,
                      PERIODE_PLEINE, PERIODE_VIDE, ZONE)
from src.tools import (CapteurInconnu, capteurs_actifs, decrire_capteur, lire_fusion,
                       lire_mesures)


# --------------------------------------------------------------- decrire_capteur
def test_decrire_capteur_cas_normal(conn):
    fiche = decrire_capteur(conn, CAPTEUR_CALIBRE)
    assert fiche["calibrable"] is True
    assert fiche["type"] == "reference"
    assert fiche["ville"] == "Los Angeles"
    assert fiche["fiabilite"] in ("fiable", "peu_fiable", "exclu")


def test_decrire_capteur_non_calibre_a_un_seuil_local(conn):
    """Un capteur non calibré doit disposer de son propre seuil : c'est lui qui
    remplace le seuil absolu de 35 µg/m³."""
    fiche = decrire_capteur(conn, CAPTEUR_NON_CALIBRE)
    assert fiche["calibrable"] is False
    assert fiche["seuil_local"] is not None
    assert fiche["seuil_local"] > 35.0


def test_decrire_capteur_exclu_est_bien_marque(conn):
    fiche = decrire_capteur(conn, CAPTEUR_EXCLU)
    assert fiche["fiabilite"] == "exclu"
    assert fiche["trous_pct"] >= 80.0


def test_decrire_capteur_inconnu(conn):
    with pytest.raises(CapteurInconnu):
        decrire_capteur(conn, "capteur_qui_nexiste_pas")


# --------------------------------------------------------------- capteurs_actifs
def test_capteurs_actifs_exclut_le_capteur_exclu(conn):
    codes = [c["code"] for c in capteurs_actifs(conn)]
    assert CAPTEUR_EXCLU not in codes
    assert CAPTEUR_CALIBRE in codes and CAPTEUR_NON_CALIBRE in codes


def test_capteurs_actifs_filtre_calibrable(conn):
    for c in capteurs_actifs(conn, calibrable=True):
        assert c["calibrable"] is True
    for c in capteurs_actifs(conn, calibrable=False):
        assert c["calibrable"] is False


def test_capteurs_actifs_ville_inconnue_renvoie_liste_vide(conn):
    assert capteurs_actifs(conn, ville="Atlantide") == []


# ------------------------------------------------------------------ lire_mesures
def test_lire_mesures_cas_normal(conn):
    df = lire_mesures(conn, CAPTEUR_CALIBRE, *PERIODE_PLEINE)
    assert not df.empty
    assert list(df.columns) == ["valeur", "hors_bornes", "pic_isole"]
    assert isinstance(df.index, pd.DatetimeIndex) and str(df.index.tz) == "UTC"
    assert df.index.is_monotonic_increasing


def test_lire_mesures_conserve_les_trous_sans_imputer(conn):
    """RÈGLE DU PROJET : un trou reste un trou. La série doit contenir des NaN et
    compter autant de lignes que d'heures de la période, sans valeur inventée."""
    df = lire_mesures(conn, CAPTEUR_NON_CALIBRE, "2026-11-01", "2026-11-30 23:00")
    assert df["valeur"].isna().any(), "aucun trou : la série a-t-elle été comblée ?"
    # Grille horaire complète : 30 jours = 720 heures.
    assert len(df) == 720


def test_lire_mesures_periode_vide(conn):
    df = lire_mesures(conn, CAPTEUR_CALIBRE, *PERIODE_VIDE)
    assert df.empty
    # Les colonnes doivent exister malgré tout : un agent peut écrire df['valeur'].
    assert list(df.columns) == ["valeur", "hors_bornes", "pic_isole"]
    assert df["valeur"].sum() == 0


def test_lire_mesures_capteur_exclu_reste_lisible(conn):
    """Un capteur 'exclu' ne produit pas d'anomalie, mais ses mesures restent
    consultables : c'est ce qui permet d'expliquer dans le rapport pourquoi il a
    été écarté."""
    df = lire_mesures(conn, CAPTEUR_EXCLU, "2024-06-01", "2024-06-30 23:00")
    assert len(df) == 720


def test_lire_mesures_source_brute(conn):
    df = lire_mesures(conn, CAPTEUR_CALIBRE, *PERIODE_PLEINE, source="brutes")
    assert list(df.columns) == ["valeur"]


def test_lire_mesures_source_invalide(conn):
    with pytest.raises(ValueError):
        lire_mesures(conn, CAPTEUR_CALIBRE, source="n_importe_quoi")


def test_lire_mesures_capteur_inconnu(conn):
    with pytest.raises(CapteurInconnu):
        lire_mesures(conn, "capteur_qui_nexiste_pas")


# ------------------------------------------------------------------- lire_fusion
def test_lire_fusion_cas_normal(conn):
    df = lire_fusion(conn, ZONE, "poids_adaptatifs", *PERIODE_PLEINE)
    assert not df.empty
    assert list(df.columns) == ["valeur", "n_capteurs", "poids"]
    assert isinstance(df["poids"].iloc[0], dict)


def test_lire_fusion_zone_inconnue_renvoie_vide(conn):
    df = lire_fusion(conn, "zone_inexistante")
    assert df.empty and list(df.columns) == ["valeur", "n_capteurs", "poids"]
