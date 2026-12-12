# -*- coding: utf-8 -*-
"""Tests des outils de collecte (src/tools/collecte.py).

Aucun test ne touche au réseau : collecter_mesures() reçoit une fausse session, ce
qui permet de vérifier le PLAFOND D'ESSAIS sans consommer le quota de l'API.
"""

import pandas as pd
import pytest

from conftest import (CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE,
                      PERIODE_VIDE, ZONE)
from src.tools import (CapteurInconnu, ErreurContrat, collecter_mesures,
                       detecter_trous, rejouer_flux, verifier_disponibilite)


# ------------------------------------------------------- verifier_disponibilite
def test_disponibilite_capteur_actif(conn):
    """Vu depuis sa dernière mesure, un capteur est actif."""
    d = verifier_disponibilite(conn, CAPTEUR_NON_CALIBRE)
    assert d["statut"] == "actif"
    assert d["silence_h"] == 0.0
    assert d["raison"]


def test_disponibilite_capteur_muet(conn):
    """Vu longtemps après, le même capteur est muet — et la raison le chiffre."""
    d = verifier_disponibilite(conn, CAPTEUR_NON_CALIBRE, maintenant="2027-06-01")
    assert d["statut"] == "muet"
    assert d["silence_h"] > 24
    assert "Aucune mesure depuis" in d["raison"]


def test_disponibilite_capteur_exclu(conn):
    d = verifier_disponibilite(conn, CAPTEUR_EXCLU)
    assert d["statut"] == "exclu"
    assert "trous" in d["raison"]


def test_disponibilite_seuil_de_silence_reglable(conn):
    d = verifier_disponibilite(conn, CAPTEUR_NON_CALIBRE,
                               maintenant="2026-12-11", silence_max_h=1)
    assert d["statut"] == "muet"


def test_disponibilite_capteur_inconnu(conn):
    with pytest.raises(CapteurInconnu):
        verifier_disponibilite(conn, "capteur_qui_nexiste_pas")


# --------------------------------------------------------------- detecter_trous
def test_detecter_trous_cas_normal(conn):
    r = detecter_trous(conn, CAPTEUR_NON_CALIBRE)
    assert r["heures_attendues"] > 0
    assert r["heures_valides"] + r["heures_manquantes"] == r["heures_attendues"]
    assert 0 <= r["trous_pct"] <= 100
    assert list(r["blocs"].columns) == ["debut", "fin", "duree_h"]


def test_detecter_trous_blocs_tries_du_plus_long(conn):
    r = detecter_trous(conn, "benguerir_um6p2", bloc_min_h=24)
    assert r["n_blocs"] > 0
    durees = list(r["blocs"]["duree_h"])
    assert durees == sorted(durees, reverse=True)
    assert r["blocs"]["duree_h"].iloc[0] >= 24


def test_detecter_trous_filtre_bloc_min(conn):
    """Un seuil de bloc plus élevé ne peut pas révéler plus de blocs."""
    petit = detecter_trous(conn, "benguerir_um6p2", bloc_min_h=1)
    grand = detecter_trous(conn, "benguerir_um6p2", bloc_min_h=100)
    assert grand["n_blocs"] <= petit["n_blocs"]
    # Le pourcentage global ne dépend pas du filtre d'affichage.
    assert grand["trous_pct"] == petit["trous_pct"]


def test_detecter_trous_periode_vide(conn):
    r = detecter_trous(conn, CAPTEUR_CALIBRE, *PERIODE_VIDE)
    assert r["heures_attendues"] == 0
    assert r["n_blocs"] == 0
    assert r["blocs"].empty


def test_detecter_trous_capteur_exclu(conn):
    """Un capteur exclu reste analysable : c'est même tout l'intérêt, puisque c'est
    son taux de trous qui justifie son exclusion."""
    r = detecter_trous(conn, CAPTEUR_EXCLU)
    assert r["trous_pct"] >= 80.0


# ------------------------------------------------------------ collecter_mesures
class SessionFactice:
    """Fausse session HTTP : renvoie des réponses décidées à l'avance."""

    def __init__(self, reponses):
        self.reponses = list(reponses)
        self.appels = 0

    def get(self, url, headers=None, params=None, timeout=None):
        self.appels += 1
        element = self.reponses.pop(0) if self.reponses else self.reponses
        if isinstance(element, Exception):
            raise element
        return element


class ReponseFactice:
    def __init__(self, status_code=200, charge=None):
        self.status_code = status_code
        self._charge = charge or {}

    def json(self):
        return self._charge


def _charge(valeurs):
    return {"results": [
        {"period": {"datetimeFrom": {"utc": ts}}, "value": v} for ts, v in valeurs]}


def test_collecter_mesures_cas_normal(conn, monkeypatch):
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    session = SessionFactice([ReponseFactice(200, _charge([
        ("2026-12-01T00:00:00Z", 10.5), ("2026-12-01T01:00:00Z", 12.0)]))])
    r = collecter_mesures(sensor_id=25196, debut="2026-12-01", fin="2026-12-02",
                          essais=3, pause=0, session=session)
    assert r["statut"] == "succes"
    assert r["n_mesures"] == 2
    assert r["tentatives"] == 1
    assert isinstance(r["mesures"].index, pd.DatetimeIndex)
    assert r["mesures"]["valeur"].iloc[0] == 10.5


def test_collecter_mesures_reponse_vide(conn, monkeypatch):
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    session = SessionFactice([ReponseFactice(200, {"results": []})])
    r = collecter_mesures(sensor_id=1, essais=2, pause=0, session=session)
    assert r["statut"] == "vide"
    assert r["n_mesures"] == 0
    assert r["mesures"].empty and list(r["mesures"].columns) == ["valeur"]


def test_collecter_mesures_plafond_d_essais_respecte(conn, monkeypatch):
    """GARDE-FOU : l'API autorise 60 requêtes par minute. L'outil doit s'arrêter
    exactement au nombre d'essais demandé, jamais boucler."""
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    session = SessionFactice([ReponseFactice(500) for _ in range(10)])
    r = collecter_mesures(sensor_id=1, essais=3, pause=0, session=session)
    assert r["statut"] == "echec"
    assert r["tentatives"] == 3
    assert session.appels == 3, "l'outil a dépassé le nombre d'essais autorisé"
    assert "Abandon après 3" in r["raison"]


def test_collecter_mesures_limite_429_consomme_un_essai(conn, monkeypatch):
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    session = SessionFactice([ReponseFactice(429), ReponseFactice(429)])
    r = collecter_mesures(sensor_id=1, essais=2, pause=0, session=session)
    assert r["statut"] == "echec"
    assert "429" in r["raison"]
    assert session.appels == 2


def test_collecter_mesures_reprise_apres_echec(conn, monkeypatch):
    """Une erreur passagère doit être retentée, puis réussir."""
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    session = SessionFactice([
        ReponseFactice(503),
        ReponseFactice(200, _charge([("2026-12-01T00:00:00Z", 8.0)]))])
    r = collecter_mesures(sensor_id=1, essais=3, pause=0, session=session)
    assert r["statut"] == "succes"
    assert r["tentatives"] == 2


def test_collecter_mesures_exception_reseau_nest_pas_propagee(conn, monkeypatch):
    """L'échec de collecte est un événement normal à tracer, pas un bogue : l'agent
    doit pouvoir enchaîner sur les autres capteurs."""
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    session = SessionFactice([TimeoutError("réseau coupé")])
    r = collecter_mesures(sensor_id=1, essais=1, pause=0, session=session)
    assert r["statut"] == "echec"
    assert "TimeoutError" in r["raison"]


def test_collecter_mesures_resout_le_sensor_id_depuis_le_code(conn, monkeypatch):
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    session = SessionFactice([ReponseFactice(200, {"results": []})])
    r = collecter_mesures(code=CAPTEUR_CALIBRE, conn=conn, essais=1, pause=0,
                          session=session)
    assert r["sensor_id"] == 25196   # capteur PM2.5 de la station AirNow


def test_collecter_mesures_code_sans_connexion(conn, monkeypatch):
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    with pytest.raises(ErreurContrat):
        collecter_mesures(code=CAPTEUR_CALIBRE, essais=1, pause=0,
                          session=SessionFactice([]))


def test_collecter_mesures_sans_cle_api(conn, monkeypatch):
    monkeypatch.delenv("OPENAQ_API_KEY", raising=False)
    with pytest.raises(ErreurContrat) as err:
        collecter_mesures(sensor_id=1, essais=1, pause=0, session=SessionFactice([]))
    assert "OPENAQ_API_KEY" in str(err.value)


def test_collecter_mesures_essais_invalide(conn, monkeypatch):
    monkeypatch.setenv("OPENAQ_API_KEY", "cle_de_test")
    with pytest.raises(ErreurContrat):
        collecter_mesures(sensor_id=1, essais=0, pause=0, session=SessionFactice([]))


# ----------------------------------------------------------------- rejouer_flux
def test_rejouer_flux_cas_normal(conn):
    pas = list(rejouer_flux(conn, zone=ZONE, debut="2026-12-01", fin="2026-12-01 05:00"))
    assert len(pas) == 6
    assert pas[0]["indice"] == 0 and pas[-1]["reste"] == 0
    assert pas[0]["ts"] < pas[-1]["ts"]


def test_rejouer_flux_fournit_l_historique(conn):
    """Chaque pas doit livrer tout le passé jusqu'à l'heure courante : les outils
    d'anomalie et de prévision ont besoin de 24 h d'historique."""
    pas = list(rejouer_flux(conn, zone=ZONE, debut="2026-12-01", fin="2026-12-01 05:00"))
    assert len(pas[0]["fenetre"]) == 1
    assert len(pas[-1]["fenetre"]) == 6
    assert pas[-1]["fenetre"].index[-1] == pas[-1]["ts"]


def test_rejouer_flux_conserve_les_trous(conn):
    """Un trou doit être rejoué comme un trou : valeur None, pas de valeur inventée."""
    pas = list(rejouer_flux(conn, code=CAPTEUR_NON_CALIBRE,
                            debut="2026-11-01", fin="2026-11-30 23:00"))
    assert any(p["valeur"] is None for p in pas), "aucun trou rejoué"
    for p in pas:
        assert p["valeur"] is None or isinstance(p["valeur"], float)


def test_rejouer_flux_pas_de_plusieurs_heures(conn):
    pas = list(rejouer_flux(conn, zone=ZONE, debut="2026-12-01", fin="2026-12-01 11:00",
                            pas_h=4))
    assert len(pas) == 3


def test_rejouer_flux_periode_vide(conn):
    assert list(rejouer_flux(conn, zone=ZONE, debut=PERIODE_VIDE[0],
                             fin=PERIODE_VIDE[1])) == []


def test_rejouer_flux_exige_code_ou_zone(conn):
    with pytest.raises(ErreurContrat):
        list(rejouer_flux(conn))
    with pytest.raises(ErreurContrat):
        list(rejouer_flux(conn, code=CAPTEUR_CALIBRE, zone=ZONE))


def test_rejouer_flux_pas_invalide(conn):
    with pytest.raises(ErreurContrat):
        list(rejouer_flux(conn, zone=ZONE, pas_h=0))
