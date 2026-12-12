# -*- coding: utf-8 -*-
"""Tests des outils de calibration et de fusion (src/tools/calibration.py)."""

import pytest

from conftest import (CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE,
                      PERIODE_PLEINE, PERIODE_VIDE, ZONE)
from src.tools import CapteurInconnu, ErreurContrat, calibrer_capteur, fuser_zone

CAPTEUR_AVEC_MODELE = "pm25_air_main"   # capteur bas coût calibré contre la référence


# -------------------------------------------------------------- calibrer_capteur
def test_calibrer_capteur_cas_normal(conn):
    df = calibrer_capteur(conn, CAPTEUR_AVEC_MODELE, *PERIODE_PLEINE)
    assert list(df.columns) == ["brut", "calibre"]
    assert not df.empty
    valides = df.dropna()
    assert not valides.empty, "aucune heure calibrée sur une période couverte"
    assert (valides["calibre"] >= 0).all(), "une concentration négative n'a pas de sens"


def test_calibrer_capteur_ne_comble_pas_les_trous(conn):
    """Là où la mesure brute manque, la valeur calibrée doit rester NaN."""
    df = calibrer_capteur(conn, CAPTEUR_AVEC_MODELE, "2026-11-01", "2026-11-30 23:00")
    trous = df["brut"].isna()
    assert trous.any(), "période sans trou : le test ne vérifie rien"
    assert df.loc[trous, "calibre"].isna().all()


def test_calibrer_capteur_refuse_un_capteur_non_calibrable(conn):
    """GARDE-FOU : sans station de référence, aucune correction ne peut être
    justifiée. L'outil doit refuser, et non renvoyer une valeur rassurante."""
    with pytest.raises(ErreurContrat) as err:
        calibrer_capteur(conn, CAPTEUR_NON_CALIBRE, *PERIODE_PLEINE)
    message = str(err.value)
    assert "non calibrable" in message
    # Le message doit indiquer la solution de remplacement.
    assert "seuil" in message.lower()


def test_calibrer_capteur_exclu(conn):
    """benguerir_um6p1 est à la fois non calibrable et exclu : le refus porte sur
    le motif le plus fondamental, l'absence de référence."""
    with pytest.raises(ErreurContrat):
        calibrer_capteur(conn, CAPTEUR_EXCLU, *PERIODE_PLEINE)


def test_calibrer_capteur_periode_vide(conn):
    df = calibrer_capteur(conn, CAPTEUR_AVEC_MODELE, *PERIODE_VIDE)
    assert df.empty and list(df.columns) == ["brut", "calibre"]


def test_calibrer_capteur_sans_modele(conn):
    """La station de référence elle-même est calibrable, mais n'a pas de modèle de
    correction : il n'y a rien à corriger. L'outil doit le dire clairement."""
    with pytest.raises(ErreurContrat) as err:
        calibrer_capteur(conn, CAPTEUR_CALIBRE, *PERIODE_PLEINE)
    assert "Aucun modèle de calibration" in str(err.value)


def test_calibrer_capteur_inconnu(conn):
    with pytest.raises(CapteurInconnu):
        calibrer_capteur(conn, "capteur_qui_nexiste_pas")


# -------------------------------------------------------------------- fuser_zone
def test_fuser_zone_cas_normal(conn):
    df = fuser_zone(conn, ZONE, "poids_fixes", *PERIODE_PLEINE)
    assert list(df.columns) == ["valeur", "n_capteurs", "poids"]
    assert not df.empty
    assert (df["n_capteurs"] >= 0).all()


def test_fuser_zone_renormalise_les_poids(conn):
    """À chaque heure où au moins un capteur mesure, les poids appliqués doivent
    sommer à 1 : la fusion ne doit pas sous-pondérer une heure incomplète."""
    df = fuser_zone(conn, ZONE, "poids_fixes", *PERIODE_PLEINE)
    heures_utiles = df[df["n_capteurs"] > 0]
    assert not heures_utiles.empty
    for poids in heures_utiles["poids"]:
        assert abs(sum(poids.values()) - 1.0) < 1e-3


def test_fuser_zone_ne_comble_pas_les_heures_sans_capteur(conn):
    df = fuser_zone(conn, ZONE, "poids_fixes", *PERIODE_PLEINE)
    aucun = df["n_capteurs"] == 0
    if aucun.any():
        assert df.loc[aucun, "valeur"].isna().all()
        assert all(p == {} for p in df.loc[aucun, "poids"])


def test_fuser_zone_moyenne_simple(conn):
    df = fuser_zone(conn, ZONE, "moyenne_simple", *PERIODE_PLEINE)
    heures_utiles = df[df["n_capteurs"] > 0]
    assert not heures_utiles.empty
    # Poids égaux : chaque capteur présent pèse 1 / n.
    for poids in heures_utiles["poids"]:
        assert len(set(round(v, 4) for v in poids.values())) == 1


def test_fuser_zone_periode_vide(conn):
    df = fuser_zone(conn, ZONE, "poids_fixes", *PERIODE_VIDE)
    assert df.empty and list(df.columns) == ["valeur", "n_capteurs", "poids"]


def test_fuser_zone_methode_adaptative_renvoie_vers_lire_fusion(conn):
    """Les poids adaptatifs sont calculés hors ligne contre la référence : l'outil
    doit expliquer où trouver la série, pas tenter de la recalculer."""
    with pytest.raises(ErreurContrat) as err:
        fuser_zone(conn, ZONE, "poids_adaptatifs")
    assert "lire_fusion" in str(err.value)
