# -*- coding: utf-8 -*-
"""Tests de la détection d'anomalies (src/tools/anomalies.py).

Le point le plus important de ce fichier : vérifier que le RÉGIME DE SEUIL dépend
bien du capteur. C'est ce qui a fait tomber les alertes marocaines de 3 475 à 373.
"""

import pytest

from conftest import (CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE,
                      PERIODE_VIDE, ZONE)
from src.tools import (CapteurExclu, CapteurInconnu, ErreurContrat,
                       decrire_capteur, detecter_anomalies)

COLONNES = ["valeur", "seuil", "seuil_origine", "depasse_seuil",
            "score", "anomalie_iforest", "anomalie"]

# Un mois réellement couvert sur les deux sites.
MOIS = ("2026-06-01", "2026-06-30 23:00")


def test_detecter_anomalies_cas_normal_capteur_calibre(conn):
    df = detecter_anomalies(conn, code=CAPTEUR_CALIBRE, debut=MOIS[0], fin=MOIS[1])
    assert list(df.columns) == COLONNES
    assert not df.empty
    assert (df["seuil_origine"] == "absolu_35").all()
    assert (df["seuil"] == 35.0).all()


def test_detecter_anomalies_capteur_non_calibre_utilise_le_seuil_du_site(conn):
    """RÈGLE CENTRALE : un capteur sans référence est comparé à son propre p99,
    jamais au seuil absolu de 35 µg/m³ hérité de Los Angeles."""
    fiche = decrire_capteur(conn, CAPTEUR_NON_CALIBRE)
    df = detecter_anomalies(conn, code=CAPTEUR_NON_CALIBRE, debut=MOIS[0], fin=MOIS[1])
    assert (df["seuil_origine"] == "p99_site").all()
    # Un seul seuil pour tout le capteur, égal à son p99 enregistré en base.
    assert df["seuil"].nunique() == 1
    assert df["seuil"].iloc[0] == pytest.approx(fiche["seuil_local"])
    assert df["seuil"].iloc[0] > 35.0, "le seuil du site doit être plus haut que 35"


def test_detecter_anomalies_iforest_ne_decide_pas_hors_los_angeles(conn):
    """Le détecteur entraîné sur Los Angeles est reporté mais ne déclenche rien au
    Maroc : la conclusion doit être exactement le dépassement du seuil du site."""
    df = detecter_anomalies(conn, code=CAPTEUR_NON_CALIBRE, debut=MOIS[0], fin=MOIS[1])
    assert (df["anomalie"] == df["depasse_seuil"]).all()
    # Le drapeau du modèle reste présent comme information.
    assert "anomalie_iforest" in df.columns


def test_detecter_anomalies_iforest_decide_sur_zone_calibree(conn):
    """Sur la zone calibrée, la conclusion est « modèle OU seuil »."""
    df = detecter_anomalies(conn, zone=ZONE, debut=MOIS[0], fin=MOIS[1])
    attendu = df["anomalie_iforest"] | df["depasse_seuil"]
    attendu[df["valeur"].isna()] = False
    assert (df["anomalie"] == attendu).all()


def test_detecter_anomalies_taux_raisonnable_sur_un_site_non_calibre(conn):
    """Sur l'ensemble de l'historique, le seuil p99 doit signaler environ 1 % des
    heures mesurées. C'était 11 à 18 % avec le seuil absolu : c'est tout l'objet
    du changement de régime."""
    df = detecter_anomalies(conn, code=CAPTEUR_NON_CALIBRE)
    mesurees = df["valeur"].notna().sum()
    taux = 100.0 * df["anomalie"].sum() / mesurees
    assert 0.5 <= taux <= 2.0, f"taux d'anomalies inattendu : {taux:.2f} %"


def test_detecter_anomalies_un_trou_nest_pas_une_anomalie(conn):
    df = detecter_anomalies(conn, code=CAPTEUR_NON_CALIBRE, debut="2026-11-01",
                            fin="2026-11-30 23:00")
    trous = df["valeur"].isna()
    assert trous.any(), "période sans trou : le test ne vérifie rien"
    assert not df.loc[trous, "anomalie"].any()


def test_detecter_anomalies_periode_vide(conn):
    df = detecter_anomalies(conn, code=CAPTEUR_CALIBRE, debut=PERIODE_VIDE[0],
                            fin=PERIODE_VIDE[1])
    assert df.empty and list(df.columns) == COLONNES
    assert df["anomalie"].sum() == 0


def test_detecter_anomalies_capteur_exclu(conn):
    """GARDE-FOU : un capteur 'exclu' doit provoquer une erreur explicite, et non
    un résultat vide — un résultat vide se lirait « aucune anomalie », ce qui est
    faux et trompeur."""
    with pytest.raises(CapteurExclu) as err:
        detecter_anomalies(conn, code=CAPTEUR_EXCLU)
    message = str(err.value)
    assert "exclu" in message
    assert "capteurs_actifs" in message, "le message doit indiquer quoi faire à la place"


def test_detecter_anomalies_exige_code_ou_zone(conn):
    with pytest.raises(ErreurContrat):
        detecter_anomalies(conn)
    with pytest.raises(ErreurContrat):
        detecter_anomalies(conn, code=CAPTEUR_CALIBRE, zone=ZONE)


def test_detecter_anomalies_capteur_inconnu(conn):
    with pytest.raises(CapteurInconnu):
        detecter_anomalies(conn, code="capteur_qui_nexiste_pas")
