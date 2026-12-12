# -*- coding: utf-8 -*-
"""
Tests des quatre agents et du superviseur (src/agents/).

Deux niveaux :
  - les décisions du superviseur sont testées sur des états FABRIQUÉS, sans base :
    decider() est une fonction pure, donc chaque branche est vérifiable isolément ;
  - les quatre scénarios demandés sont joués en entier contre la vraie base, dans
    une transaction annulée.
"""

import pytest

from conftest import CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE, ZONE
from src.agents import (CALIBRATEUR, COLLECTEUR, FIN, MAX_ESSAIS_COLLECTE,
                        MAX_RETOURS_CALIBRATION, PANNE, PREVISIONNISTE, RECOMMANDEUR,
                        construire_graphe, decider, etat_initial, executer,
                        message_degradation, resume)
from src.tools import lire_alertes, relire_run

PERIODE_SANS_DONNEES = "1990-06-01"


@pytest.fixture
def graphe(conn):
    """Graphe compilé une fois par test, sur la connexion annulée à la fin."""
    return construire_graphe(conn)


# =====================================================================
# état initial
# =====================================================================
def test_etat_initial_complet():
    etat = etat_initial(zone=ZONE)
    assert etat["essais_collecte"] == 0 and etat["essais_calibration"] == 0
    assert etat["journal"] == [] and etat["alertes"] == []
    assert etat["run_id"] and len(etat["run_id"]) == 36
    for clef in ("donnees", "coherence", "previsions", "bulletin", "statut_final"):
        assert etat[clef] is None


def test_etat_initial_exige_une_seule_cible():
    with pytest.raises(ValueError):
        etat_initial()
    with pytest.raises(ValueError):
        etat_initial(zone=ZONE, code_capteur=CAPTEUR_NON_CALIBRE)


# =====================================================================
# décisions du superviseur, sans base
# =====================================================================
def test_decision_premiere_collecte():
    etape, motif = decider(etat_initial(zone=ZONE))
    assert etape == COLLECTEUR
    assert "1/3" in motif


def test_decision_relance_la_collecte_tant_que_le_quota_le_permet():
    etat = etat_initial(zone=ZONE)
    for essai in range(1, MAX_ESSAIS_COLLECTE):
        etat.update({"collecte_faite": True, "donnees": {"statut": "absentes"},
                     "essais_collecte": essai})
        etape, _ = decider(etat)
        assert etape == COLLECTEUR, f"essai {essai}"


def test_decision_panne_au_dela_du_quota():
    """GARDE-FOU : sans cette borne, un capteur muet ferait boucler le graphe."""
    etat = etat_initial(zone=ZONE)
    etat.update({"collecte_faite": True, "donnees": {"statut": "absentes"},
                 "essais_collecte": MAX_ESSAIS_COLLECTE})
    etape, motif = decider(etat)
    assert etape == PANNE
    assert str(MAX_ESSAIS_COLLECTE) in motif


def test_decision_coherence_apres_collecte():
    etat = etat_initial(zone=ZONE)
    etat.update({"collecte_faite": True, "donnees": {"statut": "presentes"},
                 "essais_collecte": 1})
    assert decider(etat)[0] == CALIBRATEUR


def test_decision_retour_au_calibrateur_une_fois():
    """Données incohérentes : UN retour au Calibrateur, puis on poursuit."""
    etat = etat_initial(zone=ZONE)
    etat.update({"collecte_faite": True, "donnees": {"statut": "presentes"},
                 "essais_collecte": 1, "coherence_faite": True,
                 "coherence": {"statut": "incoherent", "raison": "écart trop grand",
                               "motifs": ["écart médian de +40 µg/m³"]},
                 "essais_calibration": 1})
    etape, motif = decider(etat)
    assert etape == CALIBRATEUR
    assert "retour 1/1" in motif

    # Après le retour, on ne boucle pas : on poursuit en signalant la dégradation.
    etat["essais_calibration"] = MAX_RETOURS_CALIBRATION + 1
    etape, motif = decider(etat)
    assert etape == PREVISIONNISTE
    assert "poursuit en signalant la dégradation" in motif


def test_decision_indecidable_ne_declenche_pas_de_reprise():
    """POURQUOI : aucune reprise ne créera de capteur voisin à comparer."""
    etat = etat_initial(code_capteur=CAPTEUR_NON_CALIBRE)
    etat.update({"collecte_faite": True, "donnees": {"statut": "presentes"},
                 "essais_collecte": 1, "coherence_faite": True,
                 "coherence": {"statut": "indecidable", "raison": "aucun voisin",
                               "motifs": []},
                 "essais_calibration": 1})
    etape, motif = decider(etat)
    assert etape == PREVISIONNISTE
    assert "indécidable" in motif.lower()


def test_decision_enchainement_normal():
    etat = etat_initial(zone=ZONE)
    etat.update({"collecte_faite": True, "donnees": {"statut": "presentes"},
                 "essais_collecte": 1, "coherence_faite": True,
                 "coherence": {"statut": "valide", "raison": "ok", "motifs": []},
                 "essais_calibration": 1})
    assert decider(etat)[0] == PREVISIONNISTE
    etat.update({"prevision_faite": True, "previsions": [{"horizon_h": 1}]})
    assert decider(etat)[0] == RECOMMANDEUR
    etat.update({"bulletin_fait": True, "bulletin": {"type_alerte": "sanitaire"}})
    assert decider(etat)[0] == FIN


def test_decision_une_etape_faite_sans_resultat_nest_pas_refaite():
    """RÉGRESSION : un capteur marocain n'a AUCUNE prévision possible, donc
    `previsions` vaut []. Tester la présence du résultat au lieu du drapeau
    d'avancement confondait « pas encore fait » et « fait, sans résultat », et
    faisait boucler le graphe jusqu'à la limite de récursion."""
    etat = etat_initial(code_capteur=CAPTEUR_NON_CALIBRE)
    etat.update({"collecte_faite": True, "donnees": {"statut": "presentes"},
                 "essais_collecte": 1, "coherence_faite": True,
                 "coherence": {"statut": "indecidable", "raison": "r", "motifs": []},
                 "essais_calibration": 1,
                 "prevision_faite": True, "previsions": []})
    assert decider(etat)[0] == RECOMMANDEUR


def test_decision_bulletin_refuse_ne_boucle_pas():
    """RÉGRESSION : si le contrat refuse le bulletin, le Recommandeur rend un
    bulletin nul. Le superviseur doit clore le parcours, pas le relancer."""
    etat = etat_initial(zone=ZONE)
    etat.update({"collecte_faite": True, "donnees": {"statut": "presentes"},
                 "essais_collecte": 1, "coherence_faite": True,
                 "coherence": {"statut": "valide", "raison": "ok", "motifs": []},
                 "essais_calibration": 1, "prevision_faite": True, "previsions": [],
                 "bulletin_fait": True, "bulletin": None})
    assert decider(etat)[0] == FIN


def test_decision_incoherence_confirmee_ne_boucle_pas():
    """RÉGRESSION : une fois le quota de retours épuisé, la branche « incohérence
    confirmée » renvoyait vers le Prévisionniste sans regarder s'il avait déjà
    travaillé — boucle sans fin. Le parcours doit progresser jusqu'à la clôture."""
    etat = etat_initial(zone=ZONE)
    etat.update({"collecte_faite": True, "donnees": {"statut": "presentes"},
                 "essais_collecte": 1, "coherence_faite": True,
                 "coherence": {"statut": "incoherent", "raison": "r", "motifs": ["m"]},
                 "essais_calibration": MAX_RETOURS_CALIBRATION + 1})
    assert decider(etat)[0] == PREVISIONNISTE
    etat.update({"prevision_faite": True, "previsions": []})
    assert decider(etat)[0] == RECOMMANDEUR
    etat.update({"bulletin_fait": True, "bulletin": {"type_alerte": "sanitaire"}})
    assert decider(etat)[0] == FIN


def test_message_degradation():
    assert message_degradation({"coherence": {"statut": "valide"}}) is None
    incoherent = message_degradation(
        {"coherence": {"statut": "incoherent", "motifs": ["écart médian de +40 µg/m³"],
                       "raison": "r"}})
    assert "dégradée" in incoherent and "+40" in incoherent
    assert "n'a pu être vérifiée" in message_degradation(
        {"coherence": {"statut": "indecidable", "motifs": []}})


# =====================================================================
# scénario 1 : cas normal
# =====================================================================
def test_scenario_cas_normal(conn, graphe):
    r = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    assert r["statut_final"] == "termine"
    assert r["donnees"]["statut"] == "presentes"
    assert r["coherence"]["statut"] == "valide"
    assert r["essais_collecte"] == 1, "une seule collecte doit suffire"
    assert r["essais_calibration"] == 1, "aucun retour au Calibrateur attendu"
    assert len(r["previsions"]) == 3
    assert r["bulletin"]["type_alerte"] == "sanitaire"
    assert r["bulletin"]["conseils"], "une zone calibrée doit recevoir des conseils"
    assert r.get("degradation") is None


def test_cas_normal_les_quatre_agents_ont_travaille(conn, graphe):
    r = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    trace = relire_run(conn, r["run_id"])
    agents = set(trace["agent"])
    assert agents == {"Superviseur", "Collecteur-Capteurs", "Calibrateur-Croisé",
                      "Prévisionniste-Pics", "Recommandeur-Citoyen"}


def test_cas_normal_horizon_1h_utilise_la_persistance(conn, graphe):
    """Le résultat de l'étape 3 doit remonter jusqu'à l'agent."""
    r = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    h1 = [p for p in r["previsions"] if p["horizon_h"] == 1][0]
    assert h1["modele"] == "Persistance"


def test_cas_normal_compare_les_previsions_passees(conn, graphe):
    """« Comparer les prévisions passées aux mesures réelles » : le verdict doit être
    calculé et consigné en mémoire."""
    r = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    verdicts = {q["horizon_h"]: q["verdict"] for q in r["qualite_prevision"]}
    assert verdicts[1] == "persistance_meilleure"
    assert verdicts[2] == "modele_utile"
    trace = relire_run(conn, r["run_id"])
    ligne = trace[trace["agent"] == "Prévisionniste-Pics"].iloc[0]
    assert "persistance_meilleure" in ligne["sortie"]["verdicts"]
    assert "persistance reste meilleure" in ligne["justification"]


def test_resume_est_lisible(conn, graphe):
    texte = resume(executer(conn, zone=ZONE, graphe=graphe, publier=False))
    assert "Anomalies" in texte and "Prévision +1 h" in texte


# =====================================================================
# scénario 2 : panne d'un capteur
# =====================================================================
def test_scenario_panne(conn, graphe):
    """Trois essais de collecte, puis alerte de panne, et le parcours s'arrête."""
    r = executer(conn, zone=ZONE, ts=PERIODE_SANS_DONNEES, graphe=graphe)
    assert r["statut_final"] == "panne"
    assert r["essais_collecte"] == MAX_ESSAIS_COLLECTE
    assert r["coherence"] is None, "aucune cohérence ne doit être évaluée sans données"
    assert r["previsions"] is None and r["bulletin"] is None
    assert len(r["alertes"]) == 1
    assert r["alertes"][0]["type"] == "panne_capteur"
    assert r["alertes"][0]["niveau"] == "info", "une panne n'est pas une pollution"


def test_panne_ne_boucle_pas(conn, graphe):
    """Le nombre de collectes est exactement le quota, jamais davantage."""
    r = executer(conn, zone=ZONE, ts=PERIODE_SANS_DONNEES, graphe=graphe)
    trace = relire_run(conn, r["run_id"])
    collectes = trace[trace["agent"] == "Collecteur-Capteurs"]
    assert len(collectes) == MAX_ESSAIS_COLLECTE
    assert (collectes["statut"] == "echec").all()


def test_panne_capteur_exclu(conn, graphe):
    """Un capteur écarté et muet depuis mars 2025 finit en panne, et le message
    reprend la raison donnée par verifier_disponibilite()."""
    r = executer(conn, code_capteur=CAPTEUR_EXCLU, ts=PERIODE_SANS_DONNEES,
                 graphe=graphe, publier=False)
    assert r["statut_final"] == "panne"
    assert "trous" in r["motif_final"] or "Aucune mesure" in r["motif_final"]


def test_panne_mode_a_blanc_necrit_rien(conn, graphe):
    avant = len(lire_alertes(conn, limite=1000))
    r = executer(conn, zone=ZONE, ts=PERIODE_SANS_DONNEES, graphe=graphe,
                 publier=False)
    assert r["statut_final"] == "panne"
    assert r.get("alertes") == []
    assert len(lire_alertes(conn, limite=1000)) == avant


# =====================================================================
# scénario 3 : pic prévu
# =====================================================================
def test_scenario_pic_prevu(conn, graphe):
    """Avec un seuil de pic volontairement bas, chaque horizon doit annoncer un pic
    et donner lieu à une alerte 'pic_prevu'."""
    r = executer(conn, zone=ZONE, seuil_pic=1.0, graphe=graphe)
    assert r["statut_final"] == "termine"
    assert all(p["pic_annonce"] for p in r["previsions"])
    pics = [a for a in r["alertes"] if a["type"] == "pic_prevu"]
    assert len(pics) == 3
    assert all(a["donnees_non_calibrees"] is False for a in pics)
    assert all(a["horizon_h"] in (1, 2, 3) for a in pics)


def test_aucun_pic_avec_un_seuil_haut(conn, graphe):
    r = executer(conn, zone=ZONE, seuil_pic=10000.0, graphe=graphe)
    assert not any(p["pic_annonce"] for p in r["previsions"])
    assert [a for a in r["alertes"] if a["type"] == "pic_prevu"] == []


# =====================================================================
# scénario 4 : capteur marocain non calibré
# =====================================================================
def test_scenario_capteur_marocain(conn, graphe):
    """RÈGLE DU CONTRAT, de bout en bout : aucun conseil sanitaire, aucun niveau de
    référentiel, mention « non calibré », et jamais le niveau 'alerte'."""
    r = executer(conn, code_capteur=CAPTEUR_NON_CALIBRE, graphe=graphe)
    assert r["statut_final"] == "termine"
    bulletin = r["bulletin"]
    assert bulletin["type_alerte"] == "anomalie_locale"
    assert bulletin["non_calibre"] is True
    assert bulletin["conseils"] == []
    assert bulletin["niveau_referentiel"] is None
    assert "NON CALIBRÉ" in bulletin["message"].upper()
    for alerte in r["alertes"]:
        assert alerte["donnees_non_calibrees"] is True
        assert alerte["niveau"] != "alerte"


def test_capteur_marocain_aucune_prevision(conn, graphe):
    """Les modèles n'ont été entraînés que sur Los Angeles : l'agent doit le dire
    plutôt que produire un chiffre sans garantie."""
    r = executer(conn, code_capteur=CAPTEUR_NON_CALIBRE, graphe=graphe, publier=False)
    assert r["previsions"] == []
    trace = relire_run(conn, r["run_id"])
    ligne = trace[trace["agent"] == "Prévisionniste-Pics"].iloc[0]
    assert "n'ont été entraînés que sur la zone calibrée" in ligne["justification"]


def test_capteur_marocain_seuil_du_site(conn, graphe):
    r = executer(conn, code_capteur=CAPTEUR_NON_CALIBRE, graphe=graphe, publier=False)
    assert r["anomalies"]["seuil_origine"] == "p99_site"
    assert 0.5 <= r["anomalies"]["taux_pct"] <= 2.0


def test_capteur_marocain_coherence_indecidable_signalee(conn, graphe):
    """Marrakech n'a aucun voisin : la réserve doit apparaître dans le bulletin lu
    par le citoyen, pas seulement dans la trace technique."""
    r = executer(conn, code_capteur=CAPTEUR_NON_CALIBRE, graphe=graphe, publier=False)
    assert r["coherence"]["statut"] == "indecidable"
    assert r["degradation"] is not None
    assert "n'a pu être vérifiée" in r["bulletin"]["message"]


def test_capteur_marocain_peu_fiable_mentionne(conn, graphe):
    r = executer(conn, code_capteur="benguerir_um6p2", graphe=graphe, publier=False)
    assert r["bulletin"]["fiabilite"] == "peu_fiable"
    assert "prudence" in r["bulletin"]["message"].lower()


# =====================================================================
# scénario 5 : données incohérentes (incohérence forcée)
# =====================================================================
def test_scenario_incoherence_retour_puis_poursuite(conn, monkeypatch):
    """L'incohérence est forcée, car les capteurs réels sont cohérents entre eux.
    On vérifie le comportement complet : UN retour au Calibrateur, puis poursuite
    avec la dégradation signalée au citoyen."""
    import src.agents.agents as module

    appels = {"n": 0}

    def faux_controle(conn_, code, *a, **kw):
        appels["n"] += 1
        return {"statut": "incoherent", "code": code,
                "motifs": ["écart médian de +40,0 µg/m³ au-dessus des voisins"],
                "raison": "incohérence simulée pour le test",
                "voisins": ["voisin_a"], "heures_communes": 500,
                "ecart_median": 40.0, "ratio_median": 4.0, "correlation": 0.1,
                "detail": None}

    monkeypatch.setattr(module, "controler_coherence", faux_controle)
    r = executer(conn, code_capteur="benguerir_arc", publier=False)

    assert appels["n"] == MAX_RETOURS_CALIBRATION + 1, "un seul retour attendu"
    assert r["essais_calibration"] == MAX_RETOURS_CALIBRATION + 1
    assert r["statut_final"] == "termine", "on poursuit, on ne s'arrête pas"
    assert r["coherence"]["statut"] == "incoherent"
    assert r["degradation"] is not None
    assert "désaccord avec ses voisins" in r["bulletin"]["message"]
    assert "+40,0" in r["bulletin"]["message"]
    assert "dégradée" in r["motif_final"]


def test_incoherence_tracee_en_memoire(conn, monkeypatch):
    import src.agents.agents as module
    monkeypatch.setattr(module, "controler_coherence", lambda c, code, *a, **kw: {
        "statut": "incoherent", "code": code, "motifs": ["motif simulé"],
        "raison": "incohérence simulée", "voisins": [], "heures_communes": 100,
        "ecart_median": 50.0, "ratio_median": None, "correlation": None,
        "detail": None})
    r = executer(conn, code_capteur="benguerir_arc", publier=False)
    trace = relire_run(conn, r["run_id"])
    calibrations = trace[trace["agent"] == "Calibrateur-Croisé"]
    assert len(calibrations) == MAX_RETOURS_CALIBRATION + 1
    assert all(s == "ignore" for s in calibrations["statut"])
    orientations = trace[trace["action"].str.contains("Orientation")]
    assert any("dégradation" in j for j in orientations["justification"])


# =====================================================================
# mémoire : chaînage et relecture
# =====================================================================
def test_memoire_chainee_et_relisible(conn, graphe):
    r = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    trace = relire_run(conn, r["run_id"])
    assert len(trace) >= 9, "chaque agent et chaque orientation doivent être tracés"
    # Première ligne sans parent, toutes les autres rattachées à une ligne existante.
    import pandas as pd
    assert pd.isna(trace["parent_id"].iloc[0])
    ids = set(trace["id"])
    for parent in trace["parent_id"].dropna():
        assert int(parent) in ids
    assert trace["justification"].notna().all()


def test_memoire_contient_les_entrees_et_sorties(conn, graphe):
    r = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    trace = relire_run(conn, r["run_id"])
    collecte = trace[trace["agent"] == "Collecteur-Capteurs"].iloc[0]
    assert collecte["entree"]["cible"] == f"zone {ZONE}"
    assert collecte["sortie"]["statut"] == "presentes"


def test_journal_lisible(conn, graphe):
    r = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    assert len(r["journal"]) >= 9
    assert any(l.startswith("Superviseur ->") for l in r["journal"])
    assert any(l.startswith("Collecteur") for l in r["journal"])


def test_deux_passages_ont_des_identifiants_distincts(conn, graphe):
    a = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    b = executer(conn, zone=ZONE, graphe=graphe, publier=False)
    assert a["run_id"] != b["run_id"]
    assert len(relire_run(conn, a["run_id"])) == len(relire_run(conn, b["run_id"]))
