# -*- coding: utf-8 -*-
"""Tests du contrôle de cohérence entre capteurs (src/tools/coherence.py).

C'est cette sortie qui déclenche la boucle de re-vérification du Superviseur : le
statut et la raison doivent donc être fiables et exploitables tels quels.
"""

import pytest

from conftest import (CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE,
                      PERIODE_VIDE)
from src.tools import CapteurInconnu, ErreurContrat, controler_coherence

STATUTS = ("valide", "incoherent", "indecidable")
# Trois capteurs co-localisés à Los Angeles, donc comparables entre eux.
CAPTEUR_LA = "pm25_air_main"
VOISINS_LA = ["pm25_ref", "pm25_air_park", "pm25_air_solano"]


def test_coherence_cas_normal_capteurs_colocalises(conn):
    """Les capteurs de Los Angeles sont à moins de 1,2 km les uns des autres et
    mesurent le même air : ils doivent être déclarés cohérents."""
    r = controler_coherence(conn, CAPTEUR_LA)
    assert r["statut"] == "valide"
    assert r["motifs"] == []
    assert r["heures_communes"] > 1000
    assert r["raison"].startswith("Capteur")
    assert list(r["detail"].columns) == ["voisin", "heures_communes", "ecart_median",
                                         "ratio_median", "correlation"]


def test_coherence_sortie_toujours_complete(conn):
    """Quel que soit le statut, l'agent doit trouver les mêmes clés."""
    r = controler_coherence(conn, CAPTEUR_LA)
    for clef in ("code", "statut", "raison", "motifs", "voisins", "heures_communes",
                 "ecart_median", "ratio_median", "correlation", "detail"):
        assert clef in r
    assert r["statut"] in STATUTS
    assert r["raison"], "la raison doit toujours être renseignée"


def test_coherence_incoherent_avec_un_seuil_impossible(conn):
    """Avec une tolérance d'écart quasi nulle, le même capteur doit basculer en
    'incoherent', et la raison doit nommer la règle enfreinte et la valeur observée."""
    r = controler_coherence(conn, CAPTEUR_LA, ecart_max=0.001, ratio_max=1.0001)
    assert r["statut"] == "incoherent"
    assert r["motifs"], "aucun motif alors que le statut est incohérent"
    assert "µg/m³" in r["raison"] or "rapport" in r["raison"]


def test_coherence_motif_correlation(conn):
    """En exigeant une corrélation irréaliste, le motif correspondant doit apparaître."""
    r = controler_coherence(conn, CAPTEUR_LA, correlation_min=0.999)
    assert r["statut"] == "incoherent"
    assert any("corrélation" in m for m in r["motifs"])


def test_coherence_indecidable_sans_voisin(conn):
    """Marrakech n'a aucun autre capteur à proximité : on ne peut pas conclure.
    POURQUOI pas 'valide' : valider par défaut déclarerait sain un capteur qu'on
    n'a pas pu vérifier."""
    r = controler_coherence(conn, CAPTEUR_NON_CALIBRE)
    assert r["statut"] == "indecidable"
    assert "Aucun capteur voisin" in r["raison"]
    assert r["voisins"] == []


def test_coherence_indecidable_rayon_trop_court(conn):
    r = controler_coherence(conn, CAPTEUR_LA, rayon_km=0.001)
    assert r["statut"] == "indecidable"


def test_coherence_indecidable_periode_vide(conn):
    r = controler_coherence(conn, CAPTEUR_LA, *PERIODE_VIDE)
    assert r["statut"] == "indecidable"
    assert r["heures_communes"] == 0


def test_coherence_indecidable_trop_peu_d_heures_communes(conn):
    r = controler_coherence(conn, CAPTEUR_LA, debut="2026-12-01", fin="2026-12-01 05:00",
                            heures_min=1000)
    assert r["statut"] == "indecidable"
    assert "Trop peu d'heures communes" in r["raison"]


def test_coherence_capteur_exclu_nest_pas_pris_comme_voisin(conn):
    """Un capteur écarté ne doit pas servir de référence de comparaison."""
    r = controler_coherence(conn, "benguerir_arc")
    assert CAPTEUR_EXCLU not in r["voisins"]


def test_coherence_capteur_exclu_peut_etre_controle(conn):
    """En revanche, contrôler un capteur exclu reste permis : c'est un diagnostic
    technique, pas une alerte."""
    r = controler_coherence(conn, CAPTEUR_EXCLU)
    assert r["statut"] in STATUTS


def test_coherence_voisins_explicites(conn):
    r = controler_coherence(conn, CAPTEUR_LA, voisins=VOISINS_LA)
    assert set(r["voisins"]).issubset(set(VOISINS_LA))
    assert r["statut"] in STATUTS


def test_coherence_un_capteur_nest_pas_son_propre_voisin(conn):
    r = controler_coherence(conn, CAPTEUR_LA, voisins=[CAPTEUR_LA] + VOISINS_LA)
    assert CAPTEUR_LA not in r["voisins"]


def test_coherence_voisin_inexistant(conn):
    with pytest.raises(CapteurInconnu):
        controler_coherence(conn, CAPTEUR_LA, voisins=["capteur_qui_nexiste_pas"])


def test_coherence_capteur_inconnu(conn):
    with pytest.raises(CapteurInconnu):
        controler_coherence(conn, "capteur_qui_nexiste_pas")


def test_coherence_seuil_absurde(conn):
    with pytest.raises(ErreurContrat):
        controler_coherence(conn, CAPTEUR_CALIBRE, ecart_max=0)
    with pytest.raises(ErreurContrat):
        controler_coherence(conn, CAPTEUR_CALIBRE, heures_min=-5)
