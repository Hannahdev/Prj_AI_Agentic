# -*- coding: utf-8 -*-
"""
Tests de l'API (src/api/), avec le client de test de FastAPI.

CHOIX : la dépendance de connexion est remplacée par la connexion annulée de la
fixture `conn`. Les routes travaillent donc sur la vraie base, mais rien n'est
conservé — même POST /agents/run avec publier=true.
"""

import pytest
from fastapi.testclient import TestClient

from conftest import (CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE,
                      PERIODE_VIDE, ZONE)
from src.api.deps import obtenir_connexion
from src.api.main import app

PERIODE = {"debut": "2026-12-01T00:00:00Z", "fin": "2026-12-06T00:00:00Z"}


@pytest.fixture
def client(conn):
    """Client de test branché sur la connexion annulée à la fin du test."""
    app.dependency_overrides[obtenir_connexion] = lambda: conn
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


# =====================================================================
# /health
# =====================================================================
def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    corps = r.json()
    assert corps["statut"] == "ok"
    assert corps["n_capteurs"] == 8
    assert corps["postgis"].startswith("3.")
    assert corps["n_mesures"] > 100000


# =====================================================================
# /capteurs
# =====================================================================
def test_capteurs_repond_pour_la_ville_servie(client):
    """Sans filtre, l'API répond pour Los Angeles : c'est le périmètre servi."""
    r = client.get("/capteurs")
    assert r.status_code == 200
    capteurs = r.json()["capteurs"]
    assert capteurs, "Los Angeles doit porter des capteurs"
    assert {c["ville"] for c in capteurs} == {"Los Angeles"}


def test_capteurs_rend_le_catalogue_entier_sur_demande(client):
    """RIEN n'a été supprimé : le catalogue complet reste accessible.

    POURQUOI ce test : borner un défaut d'affichage ne doit pas devenir une
    perte de données. Les capteurs d'autres villes restent en base, restent
    collectés, et se lisent en les demandant.
    """
    r = client.get("/capteurs", params={"ville": "toutes"})
    assert r.status_code == 200
    assert r.json()["n"] == 8
    villes = {c["ville"] for c in r.json()["capteurs"]}
    assert len(villes) > 1, villes


def test_capteurs_porte_toujours_le_statut_de_calibration(client):
    """RÈGLE : impossible de lire une fiche sans savoir si elle est calibrée."""
    for capteur in client.get("/capteurs").json()["capteurs"]:
        assert isinstance(capteur["calibrable"], bool)
        assert capteur["fiabilite"] in ("fiable", "peu_fiable", "exclu")


def test_capteurs_marocains_non_calibrables_avec_seuil_local(client):
    capteurs = client.get("/capteurs", params={"ville": "Marrakech"}).json()["capteurs"]
    assert capteurs
    for c in capteurs:
        assert c["calibrable"] is False
        assert c["seuil_local"] is not None and c["seuil_local"] > 35


def test_capteurs_filtre_calibrable(client):
    for c in client.get("/capteurs", params={"calibrable": True}).json()["capteurs"]:
        assert c["calibrable"] is True


def test_capteurs_masquer_les_exclus(client):
    codes = [c["code"] for c in
             client.get("/capteurs", params={"inclure_exclus": False}).json()["capteurs"]]
    assert CAPTEUR_EXCLU not in codes


def test_fiche_capteur(client):
    r = client.get(f"/capteurs/{CAPTEUR_CALIBRE}")
    assert r.status_code == 200
    assert r.json()["type"] == "reference"


def test_fiche_capteur_inconnu(client):
    """ERREUR CLAIRE : 404, avec un corps normalisé et une piste d'action."""
    r = client.get("/capteurs/capteur_qui_nexiste_pas")
    assert r.status_code == 404
    detail = r.json()["detail"]
    assert detail["erreur"] == "capteur_inconnu"
    assert "inconnu" in detail["detail"]
    assert "/capteurs" in detail["aide"]


# =====================================================================
# /measurements
# =====================================================================
def test_measurements_cas_normal(client):
    r = client.get("/measurements", params={"code": CAPTEUR_CALIBRE, **PERIODE})
    assert r.status_code == 200
    corps = r.json()
    assert corps["statut"] == "ok"
    assert corps["n_points"] == 121
    assert corps["calibrable"] is True
    assert len(corps["points"]) == corps["n_points"]


def test_measurements_conserve_les_trous_en_null(client):
    """Les trous doivent arriver en `null` : ni supprimés, ni comblés."""
    r = client.get("/measurements",
                   params={"code": CAPTEUR_NON_CALIBRE,
                           "debut": "2026-11-01T00:00:00Z",
                           "fin": "2026-11-30T23:00:00Z"})
    corps = r.json()
    assert corps["n_points"] == 720
    assert corps["n_valides"] < corps["n_points"]
    assert any(p["valeur"] is None for p in corps["points"])
    assert corps["trous_pct"] > 0


def test_measurements_periode_vide(client):
    """ERREUR CLAIRE sans détourner les codes HTTP : une période sans mesure est une
    réponse valide à une question valide, donc 200 avec un statut et une explication."""
    r = client.get("/measurements",
                   params={"code": CAPTEUR_CALIBRE, "debut": PERIODE_VIDE[0],
                           "fin": PERIODE_VIDE[1]})
    assert r.status_code == 200
    corps = r.json()
    assert corps["statut"] == "periode_vide"
    assert corps["n_points"] == 0 and corps["points"] == []
    assert "Aucune mesure" in corps["message"]
    assert "/capteurs" in corps["message"]


def test_measurements_periode_inversee(client):
    """ERREUR CLAIRE : une période inversée est une faute du client, pas un vide."""
    r = client.get("/measurements", params={"code": CAPTEUR_CALIBRE,
                                            "debut": "2026-12-06T00:00:00Z",
                                            "fin": "2026-12-01T00:00:00Z"})
    assert r.status_code == 422
    assert r.json()["detail"]["erreur"] == "periode_invalide"


def test_measurements_capteur_inconnu(client):
    r = client.get("/measurements", params={"code": "inexistant"})
    assert r.status_code == 404


def test_measurements_capteur_exclu_reste_lisible(client):
    """Un capteur écarté n'alimente aucune alerte, mais ses mesures restent
    consultables : c'est ce qui permet d'expliquer pourquoi il a été écarté."""
    r = client.get("/measurements", params={"code": CAPTEUR_EXCLU,
                                            "debut": "2024-06-01T00:00:00Z",
                                            "fin": "2024-06-30T23:00:00Z"})
    assert r.status_code == 200
    assert r.json()["fiabilite"] == "exclu"


def test_measurements_source_invalide(client):
    r = client.get("/measurements", params={"code": CAPTEUR_CALIBRE, "source": "xxx"})
    assert r.status_code == 422


# =====================================================================
# /fusion
# =====================================================================
def test_fusion_cas_normal(client):
    r = client.get("/fusion", params={"zone": ZONE, **PERIODE})
    assert r.status_code == 200
    corps = r.json()
    assert corps["statut"] == "ok" and corps["n_points"] == 121
    assert corps["calibrable"] is True


@pytest.mark.parametrize("methode",
                         ["moyenne_simple", "poids_fixes", "poids_adaptatifs"])
def test_fusion_poids_presents_et_sommes_a_un(client, methode):
    """Les trois méthodes exposent des poids horaires qui somment à 1.

    POURQUOI: les poids sont renormalisés sur les capteurs réellement présents.
    Une somme différente de 1 voudrait dire qu'un capteur absent compte encore,
    ou qu'un présent est sous-pondéré : la valeur fusionnée serait biaisée.
    """
    corps = client.get("/fusion", params={"zone": ZONE, "methode": methode,
                                          **PERIODE}).json()
    utiles = [p for p in corps["points"] if p["poids"]]
    assert utiles, f"aucun poids exposé pour {methode}"
    for p in utiles:
        assert abs(sum(p["poids"].values()) - 1.0) < 1e-3
        assert len(p["poids"]) == p["n_capteurs"]
        assert all(0.0 < v <= 1.0 for v in p["poids"].values())


def test_fusion_poids_adaptatifs_varient_dans_le_temps(client):
    """Les poids adaptatifs doivent bouger, les poids fixes non.

    POURQUOI: c'est tout l'intérêt de la méthode adaptative, et c'est ce que le
    tableau de bord trace. Si les deux séries étaient identiques, l'export des
    poids serait en réalité un export des poids de validation recopiés.
    """
    def signatures(methode):
        corps = client.get("/fusion", params={"zone": ZONE, "methode": methode,
                                              **PERIODE}).json()
        return {tuple(sorted(p["poids"].items())) for p in corps["points"] if p["poids"]}

    # Les poids fixes ne prennent qu'un jeu de valeurs par combinaison de capteurs
    # présents : avec 3 capteurs, au plus 7 sous-ensembles non vides.
    assert len(signatures("poids_fixes")) <= 7
    assert len(signatures("poids_adaptatifs")) > 10


def test_fusion_heure_sans_capteur(client):
    corps = client.get("/fusion", params={"zone": ZONE, **PERIODE}).json()
    for p in corps["points"]:
        if p["n_capteurs"] == 0:
            assert p["valeur"] is None and p["poids"] == {}


def test_fusion_zone_inconnue(client):
    corps = client.get("/fusion", params={"zone": "zone_inexistante"}).json()
    assert corps["statut"] == "periode_vide" and corps["n_points"] == 0


def test_fusion_methode_invalide(client):
    assert client.get("/fusion", params={"methode": "au_hasard"}).status_code == 422


# =====================================================================
# /forecast
# =====================================================================
def test_forecast_cas_normal(client):
    r = client.get("/forecast", params={"zone": ZONE})
    assert r.status_code == 200
    corps = r.json()
    assert corps["statut"] == "ok" and corps["n"] == 3
    assert sorted(p["horizon_h"] for p in corps["previsions"]) == [1, 2, 3]


def test_forecast_persistance_a_1h(client):
    """Le résultat du projet doit remonter jusqu'à l'API."""
    corps = client.get("/forecast", params={"zone": ZONE, "horizons": [1]}).json()
    assert corps["previsions"][0]["modele"] == "Persistance"


def test_forecast_modele_appris_a_2_et_3h(client):
    corps = client.get("/forecast", params={"zone": ZONE, "horizons": [2, 3]}).json()
    assert all(p["modele"] != "Persistance" for p in corps["previsions"])


def test_forecast_horizon_non_entraine(client):
    r = client.get("/forecast", params={"zone": ZONE, "horizons": [6]})
    assert r.status_code == 422
    assert r.json()["detail"]["erreur"] == "contrat_donnees"


def test_forecast_seuil_numerique_declenche_les_pics(client):
    corps = client.get("/forecast", params={"zone": ZONE, "seuil": "1.0"}).json()
    assert all(p["pic_annonce"] for p in corps["previsions"])
    haut = client.get("/forecast", params={"zone": ZONE, "seuil": "10000"}).json()
    assert not any(p["pic_annonce"] for p in haut["previsions"])


def test_forecast_seuil_invalide(client):
    r = client.get("/forecast", params={"zone": ZONE, "seuil": "tres_haut"})
    assert r.status_code == 422


def test_forecast_zone_sans_donnees(client):
    corps = client.get("/forecast", params={"zone": "zone_inexistante"}).json()
    assert corps["statut"] == "periode_vide"
    assert "zones calibrées" in corps["message"]


def test_forecast_quality(client):
    corps = client.get("/forecast/quality", params={"zone": ZONE}).json()
    par_horizon = {q["horizon_h"]: q for q in corps["qualite"]}
    assert par_horizon[1]["verdict"] == "persistance_meilleure"
    assert par_horizon[1]["gain_rmse_pct"] < 0
    assert par_horizon[2]["verdict"] == "modele_utile"


def test_forecast_thresholds(client):
    corps = client.get("/forecast/thresholds").json()
    assert corps["absolu"] == 35.0
    assert 15 < corps["relatif"] < 25


# =====================================================================
# /anomalies
# =====================================================================
def test_anomalies_zone_seuil_absolu(client):
    corps = client.get("/anomalies", params={"zone": ZONE, **PERIODE}).json()
    assert corps["seuil_origine"] == "absolu_35"
    assert corps["donnees_non_calibrees"] is False


def test_anomalies_capteur_marocain_seuil_du_site(client):
    """RÈGLE CENTRALE, visible dans la réponse HTTP."""
    corps = client.get("/anomalies", params={"code": CAPTEUR_NON_CALIBRE}).json()
    assert corps["seuil_origine"] == "p99_site"
    assert corps["donnees_non_calibrees"] is True
    assert corps["seuil"] > 35
    assert 0.5 <= corps["taux_pct"] <= 2.0


def test_anomalies_capteur_exclu_renvoie_409(client):
    """ERREUR CLAIRE : un capteur écarté ne doit pas renvoyer une liste vide, qui se
    lirait « aucune anomalie »."""
    r = client.get("/anomalies", params={"code": CAPTEUR_EXCLU})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["erreur"] == "capteur_exclu"
    assert "/measurements" in detail["aide"]


def test_anomalies_refuse_deux_cibles_et_se_rabat_sur_la_zone(client):
    """Deux cibles : refus. Aucune cible : la zone servie, pas une erreur."""
    assert client.get("/anomalies", params={"code": CAPTEUR_CALIBRE,
                                            "zone": ZONE}).status_code == 422
    r = client.get("/anomalies")
    assert r.status_code == 200
    assert ZONE in r.json()["cible"]


def test_anomalies_serie_complete(client):
    partielle = client.get("/anomalies", params={"zone": ZONE, **PERIODE}).json()
    complete = client.get("/anomalies", params={"zone": ZONE, **PERIODE,
                                                "seulement_anomalies": False}).json()
    assert len(complete["anomalies"]) > len(partielle["anomalies"])
    assert complete["n_anomalies"] == partielle["n_anomalies"]


def test_anomalies_periode_vide(client):
    corps = client.get("/anomalies", params={"zone": ZONE, "debut": PERIODE_VIDE[0],
                                             "fin": PERIODE_VIDE[1]}).json()
    assert corps["statut"] == "periode_vide" and corps["n_anomalies"] == 0


def test_anomalies_capteur_inconnu(client):
    assert client.get("/anomalies", params={"code": "inexistant"}).status_code == 404


# =====================================================================
# /alerts
# =====================================================================
def test_alerts_cas_normal(client):
    corps = client.get("/alerts", params={"limite": 20}).json()
    assert corps["n"] <= 20
    for a in corps["alertes"]:
        assert a["type"] in ("sanitaire", "anomalie_locale", "pic_prevu",
                             "panne_capteur")
        assert isinstance(a["donnees_non_calibrees"], bool)


def test_alerts_marocaines_toujours_marquees_et_sans_consigne(client):
    """CONTRAT, de bout en bout : jamais de type 'sanitaire', jamais le niveau
    'alerte', et la mention « non calibré » dans le message."""
    for ville in ("Marrakech", "Benguerir"):
        corps = client.get("/alerts", params={"ville": ville, "limite": 500}).json()
        for a in corps["alertes"]:
            assert a["donnees_non_calibrees"] is True
            assert a["type"] == "anomalie_locale"
            assert a["niveau"] != "alerte"
            assert "NON CALIBRÉ" in a["message"].upper()


def test_alerts_sanitaires_jamais_non_calibrees(client):
    corps = client.get("/alerts", params={"type": "sanitaire", "limite": 500}).json()
    assert corps["n"] > 0
    assert all(a["donnees_non_calibrees"] is False for a in corps["alertes"])


def test_alerts_filtre_sans_resultat(client):
    corps = client.get("/alerts", params={"ville": "Atlantide"}).json()
    assert corps["n"] == 0 and corps["alertes"] == []


def test_alerts_limite_hors_bornes(client):
    assert client.get("/alerts", params={"limite": 0}).status_code == 422
    assert client.get("/alerts", params={"limite": 5000}).status_code == 422


# =====================================================================
# /agents/run
# =====================================================================
def test_agents_run_cas_normal(client):
    r = client.post("/agents/run", json={"zone": ZONE})
    assert r.status_code == 200
    corps = r.json()
    assert corps["statut_final"] == "termine"
    assert corps["coherence"]["statut"] == "valide"
    assert corps["essais_collecte"] == 1
    assert len(corps["previsions"]) == 3
    assert corps["bulletin"]["type_alerte"] == "sanitaire"
    assert corps["bulletin"]["conseils"], "une zone calibrée reçoit des conseils"
    assert corps["bulletin"]["source"], "le référentiel et sa version doivent être cités"
    assert corps["alertes_ecrites"] == 0, "publier vaut faux par défaut"


def test_agents_run_capteur_marocain_aucun_conseil_sanitaire(client):
    """LE TEST LE PLUS IMPORTANT DE CE FICHIER : le contrat doit tenir aussi dans la
    réponse HTTP, pas seulement en Python."""
    r = client.post("/agents/run", json={"code_capteur": CAPTEUR_NON_CALIBRE})
    assert r.status_code == 200
    bulletin = r.json()["bulletin"]
    assert bulletin["non_calibre"] is True
    assert bulletin["type_alerte"] == "anomalie_locale"
    assert bulletin["conseils"] == [], "aucune consigne sanitaire sans référence"
    assert bulletin["niveau_libelle"] is None
    assert bulletin["indice_aqi"] is None
    assert bulletin["masque"] is None and bulletin["fenetres"] is None
    assert "NON CALIBRÉ" in bulletin["message"].upper()


def test_agents_run_panne(client):
    corps = client.post("/agents/run",
                        json={"zone": ZONE, "ts": "1990-06-01T00:00:00Z"}).json()
    assert corps["statut_final"] == "panne"
    assert corps["essais_collecte"] == 3
    assert corps["bulletin"] is None


def test_agents_run_publie_si_demande(client):
    corps = client.post("/agents/run",
                        json={"zone": ZONE, "seuil_pic": 1.0,
                              "publier": True}).json()
    assert corps["alertes_ecrites"] >= 1
    assert all(p["pic_annonce"] for p in corps["previsions"])


def test_agents_run_capteur_marocain_sans_prevision(client):
    corps = client.post("/agents/run",
                        json={"code_capteur": CAPTEUR_NON_CALIBRE}).json()
    assert corps["previsions"] == []
    assert corps["coherence"]["statut"] == "indecidable"
    assert corps["degradation"] is not None


def test_agents_run_sans_cible_part_sur_la_zone_servie(client):
    """Corps vide : le cycle tourne sur Los Angeles, la zone de l'application."""
    r = client.post("/agents/run", json={})
    assert r.status_code == 200
    assert r.json()["cible"] == f"zone {ZONE}"


def test_agents_run_deux_cibles(client):
    r = client.post("/agents/run", json={"zone": ZONE,
                                         "code_capteur": CAPTEUR_NON_CALIBRE})
    assert r.status_code == 422


def test_agents_run_horizon_invalide(client):
    r = client.post("/agents/run", json={"zone": ZONE, "horizons": [1, 12]})
    assert r.status_code == 422


def test_agents_run_capteur_inconnu(client):
    r = client.post("/agents/run", json={"code_capteur": "inexistant"})
    assert r.status_code == 404


def test_agents_run_capteur_exclu(client):
    """Le capteur écarté est muet : le parcours finit en panne, sans alerte
    de pollution."""
    corps = client.post("/agents/run",
                        json={"code_capteur": CAPTEUR_EXCLU,
                              "ts": "1990-06-01T00:00:00Z"}).json()
    assert corps["statut_final"] == "panne"


# =====================================================================
# /agents/log
# =====================================================================
def test_agents_log(client):
    run_id = client.post("/agents/run", json={"zone": ZONE}).json()["run_id"]
    r = client.get(f"/agents/log/{run_id}")
    assert r.status_code == 200
    corps = r.json()
    assert corps["n"] >= 9
    agents = {d["agent"] for d in corps["decisions"]}
    assert agents == {"Superviseur", "Collecteur-Capteurs", "Calibrateur-Croisé",
                      "Prévisionniste-Pics", "Recommandeur-Citoyen"}
    assert corps["decisions"][0]["parent_id"] is None
    assert all(d["justification"] for d in corps["decisions"])


def test_agents_log_chainage(client):
    run_id = client.post("/agents/run", json={"zone": ZONE}).json()["run_id"]
    decisions = client.get(f"/agents/log/{run_id}").json()["decisions"]
    ids = {d["id"] for d in decisions}
    for d in decisions[1:]:
        assert d["parent_id"] in ids


def test_agents_log_run_inconnu(client):
    r = client.get("/agents/log/00000000-0000-0000-0000-000000000000")
    assert r.status_code == 404
    assert r.json()["detail"]["erreur"] == "run_inconnu"


def test_agents_runs(client):
    client.post("/agents/run", json={"zone": ZONE})
    corps = client.get("/agents/runs", params={"limite": 5}).json()
    assert corps["n"] >= 1
    assert all(r["etapes"] > 0 for r in corps["runs"])


# =====================================================================
# documentation automatique
# =====================================================================
def test_openapi_est_valide(client):
    r = client.get("/openapi.json")
    assert r.status_code == 200
    schema = r.json()
    for chemin in ("/health", "/capteurs", "/measurements", "/fusion", "/forecast",
                   "/anomalies", "/alerts", "/agents/run", "/agents/log/{run_id}"):
        assert chemin in schema["paths"], chemin


def test_docs_accessible(client):
    r = client.get("/docs")
    assert r.status_code == 200
    assert "swagger" in r.text.lower()


def test_documentation_explique_la_regle_de_calibration(client):
    """La règle la plus importante du projet doit être lisible dans /docs, pas
    seulement dans le code."""
    description = client.get("/openapi.json").json()["info"]["description"]
    assert "non calibr" in description.lower()
    assert "imputation" in description.lower()


# =====================================================================
# /flux — pilotage du flux simulé
# =====================================================================
# ATTENTION : ces routes n'utilisent PAS la connexion de la fixture. La simulation
# tourne dans un fil d'exécution à part avec sa propre connexion, et elle valide
# ses écritures pas à pas — c'est voulu, sinon un arrêt perdrait toute la trace.
# Les tests restent donc volontairement courts (1 à 2 pas) et ne publient aucune
# alerte (publier reste à faux). Les lignes écrites dans decisions_agents sont la
# trace normale d'une démonstration, comme en production.

def _attendre_fin(client, limite_s=90):
    """Attend la fin de la simulation, ou échoue avec son état."""
    import time
    debut = time.time()
    while time.time() - debut < limite_s:
        etat = client.get("/flux/state").json()
        if not etat["en_cours"]:
            return etat
        time.sleep(1.0)
    client.post("/flux/stop")
    raise AssertionError(f"simulation toujours en cours après {limite_s} s")


def _effacer_run(run_id):
    """Supprime la trace d'une simulation de test dans la mémoire des agents.

    POURQUOI c'est nécessaire ici alors que les autres tests n'en ont pas besoin :
    la simulation valide ses écritures pas à pas, dans sa propre connexion, pour
    qu'un arrêt ne perde pas la trace. La transaction annulée de la fixture `conn`
    ne la couvre donc pas. Sans ce nettoyage, chaque exécution de la suite
    ajoutait une centaine de lignes à decisions_agents — mesuré : 27 lignes
    devenues 823.
    """
    if not run_id:
        return
    import psycopg2

    from src.tools import db as outil_db
    c = psycopg2.connect(**outil_db.DSN)
    try:
        with c, c.cursor() as cur:
            cur.execute("DELETE FROM decisions_agents WHERE run_id = %s", (run_id,))
    finally:
        c.close()


@pytest.fixture
def flux_propre(client):
    """Aucune simulation ne tourne avant ni après le test, et rien ne reste en base."""
    client.post("/flux/stop")
    _attendre_fin(client)
    yield client
    etat = client.post("/flux/stop").json()
    _attendre_fin(client)
    _effacer_run(etat.get("run_id"))


def test_flux_state_sans_simulation(flux_propre):
    """La route répond 200 même si rien n'a jamais tourné : c'est un état, pas une
    ressource qui pourrait manquer."""
    r = flux_propre.get("/flux/state")
    assert r.status_code == 200
    corps = r.json()
    assert corps["en_cours"] is False
    assert corps["statut"] in ("inactif", "arrete", "termine", "erreur")


def test_flux_demarre_et_termine(flux_propre):
    r = flux_propre.post("/flux/start", json={
        "zone": ZONE, "debut": "2026-11-20T00:00:00Z", "pas_max": 2})
    assert r.status_code == 200
    assert r.json()["statut"] == "en_cours"

    etat = _attendre_fin(flux_propre)
    assert etat["statut"] == "termine"
    assert etat["n_pas"] == 2
    assert len(etat["pas"]) == 2
    assert etat["run_id"], "tous les pas doivent partager un run_id relisible"

    pas = etat["pas"]
    assert [p["indice"] for p in pas] == [0, 1]
    # Le deuxième pas vérifie la prévision à 1 h émise au premier.
    assert pas[0]["verifications"] == []
    assert any(v["horizon_h"] == 1 for v in pas[1]["verifications"])
    for v in pas[1]["verifications"]:
        assert v["ts_emission"] < pas[1]["ts"], "le futur ne doit pas être visible"


def test_flux_zone_calibree_porte_un_niveau(flux_propre):
    """RÉGRESSION : le bulletin brut range le libellé sous `niveau_referentiel`.
    Le lire au premier niveau renvoyait None même sur une zone calibrée."""
    flux_propre.post("/flux/start", json={
        "zone": ZONE, "debut": "2026-11-20T00:00:00Z", "pas_max": 1})
    etat = _attendre_fin(flux_propre)
    p = etat["pas"][0]
    assert p["bulletin_type"] == "sanitaire"
    assert p["bulletin_non_calibre"] is False
    assert p["bulletin_niveau_libelle"], "une zone calibrée a forcément un niveau"
    assert p["bulletin_aqi"] is not None
    assert p["bulletin_conseils"], "une zone calibrée doit porter des conseils"


def test_flux_capteur_non_calibre_respecte_le_contrat(flux_propre):
    """Le contrat tient aussi dans le flux simulé : aucun niveau, aucun conseil."""
    flux_propre.post("/flux/start", json={
        "code": CAPTEUR_NON_CALIBRE, "debut": "2026-12-01T00:00:00Z", "pas_max": 1})
    etat = _attendre_fin(flux_propre)
    p = etat["pas"][0]
    assert p["bulletin_type"] == "anomalie_locale"
    assert p["bulletin_non_calibre"] is True
    assert p["bulletin_niveau_libelle"] is None
    assert p["bulletin_aqi"] is None
    assert p["bulletin_conseils"] == []
    assert p["seuil_origine"] == "p99_site"
    assert "NON CALIBR" in (p["bulletin_message"] or "").upper()


def test_flux_double_demarrage_refuse(flux_propre):
    """Une seule simulation à la fois : deux rejeux fausseraient les durées par pas."""
    flux_propre.post("/flux/start", json={"zone": ZONE, "pas_max": 2,
                                          "debut": "2026-11-20T00:00:00Z"})
    r = flux_propre.post("/flux/start", json={"zone": ZONE, "pas_max": 2})
    assert r.status_code == 409
    assert r.json()["detail"]["erreur"] == "simulation_en_cours"
    assert r.json()["detail"]["aide"]
    flux_propre.post("/flux/stop")
    _attendre_fin(flux_propre)


def test_flux_arret_sans_simulation_nest_pas_une_erreur(flux_propre):
    """Un bouton doit pouvoir être cliqué deux fois sans conséquence."""
    r = flux_propre.post("/flux/stop")
    assert r.status_code == 200
    assert r.json()["en_cours"] is False


def test_flux_depuis_ne_renvoie_que_les_nouveaux_pas(flux_propre):
    flux_propre.post("/flux/start", json={
        "zone": ZONE, "debut": "2026-11-20T00:00:00Z", "pas_max": 2})
    etat = _attendre_fin(flux_propre)
    assert etat["n_pas"] == 2
    partiel = flux_propre.get("/flux/state", params={"depuis": 1}).json()
    assert partiel["n_pas"] == 2, "le total ne change pas"
    assert [p["indice"] for p in partiel["pas"]] == [1]


def test_flux_cible_obligatoire_et_unique(flux_propre):
    assert flux_propre.post("/flux/start", json={"pas_max": 1}).status_code == 422
    r = flux_propre.post("/flux/start", json={"zone": ZONE,
                                              "code": CAPTEUR_NON_CALIBRE})
    assert r.status_code == 422


def test_flux_horizon_non_entraine_refuse(flux_propre):
    r = flux_propre.post("/flux/start", json={"zone": ZONE, "horizons": [1, 6]})
    assert r.status_code == 422
    assert "6" in r.text


def test_flux_pas_max_borne(flux_propre):
    """POURQUOI une borne dure : un rejeu complet ferait 13 656 cycles d'agents."""
    assert flux_propre.post("/flux/start",
                            json={"zone": ZONE, "pas_max": 501}).status_code == 422
    assert flux_propre.post("/flux/start",
                            json={"zone": ZONE, "pas_max": 0}).status_code == 422
