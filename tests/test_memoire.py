# -*- coding: utf-8 -*-
"""Tests de la mémoire des agents (src/tools/memoire.py)."""

import pytest

from conftest import ZONE
from src.tools import (ErreurContrat, derniers_runs, journaliser_decision,
                       nouveau_run, relire_run)


def test_nouveau_run_est_unique():
    a, b = nouveau_run(), nouveau_run()
    assert a != b
    assert len(a) == 36, "un UUID textuel fait 36 caractères"


def test_journaliser_decision_cas_normal(conn):
    run = nouveau_run()
    id_ligne = journaliser_decision(
        conn, run, "Prévisionniste-Pics", "Détection d'anomalies",
        outil="detecter_anomalies",
        entree={"capteur": "marrakech_mima", "periode": "2026-06"},
        sortie={"anomalies": 3, "seuil_origine": "p99_site"},
        justification="Seuil du site utilisé : capteur non calibré.",
        duree_ms=142, zone=ZONE, ville="Marrakech")
    assert isinstance(id_ligne, int)

    trace = relire_run(conn, run)
    assert len(trace) == 1
    ligne = trace.iloc[0]
    assert ligne["agent"] == "Prévisionniste-Pics"
    assert ligne["statut"] == "succes"
    # Les JSONB doivent revenir sous forme de dictionnaires exploitables.
    assert ligne["entree"]["capteur"] == "marrakech_mima"
    assert ligne["sortie"]["anomalies"] == 3


def test_journaliser_un_echec(conn):
    """Un échec doit pouvoir être tracé : c'est même le cas le plus utile pour
    expliquer le comportement d'un agent."""
    run = nouveau_run()
    journaliser_decision(conn, run, "Calibrateur-Croisé", "Calibration refusée",
                         outil="calibrer_capteur", statut="echec",
                         justification="Capteur non calibrable : aucune référence.")
    trace = relire_run(conn, run)
    assert trace.iloc[0]["statut"] == "echec"


def test_chainage_par_parent_id(conn):
    """Le chaînage est ce qui permet de reconstituer l'arbre des décisions."""
    run = nouveau_run()
    parent = journaliser_decision(conn, run, "Superviseur", "Lancer le cycle")
    enfant = journaliser_decision(conn, run, "Collecteur-Capteurs", "Lire les mesures",
                                  parent_id=parent)
    trace = relire_run(conn, run)
    assert len(trace) == 2
    assert trace.set_index("id").loc[enfant, "parent_id"] == parent


def test_relire_run_respecte_l_ordre(conn):
    run = nouveau_run()
    for i in range(3):
        journaliser_decision(conn, run, "Superviseur", f"étape {i}")
    trace = relire_run(conn, run)
    assert list(trace["action"]) == ["étape 0", "étape 1", "étape 2"]


def test_relire_run_inexistant_est_vide(conn):
    """Cas « données vides » : un run inconnu renvoie un DataFrame vide mais
    complet, pas une erreur."""
    trace = relire_run(conn, "00000000-0000-0000-0000-000000000000")
    assert trace.empty
    assert "agent" in trace.columns and "justification" in trace.columns


def test_journaliser_sans_run_id(conn):
    with pytest.raises(ErreurContrat):
        journaliser_decision(conn, "", "Superviseur", "action")


def test_journaliser_sans_action(conn):
    with pytest.raises(ErreurContrat):
        journaliser_decision(conn, nouveau_run(), "Superviseur", "")


def test_journaliser_statut_inconnu(conn):
    with pytest.raises(ErreurContrat):
        journaliser_decision(conn, nouveau_run(), "Superviseur", "action",
                             statut="peut_etre")


def test_derniers_runs(conn):
    run = nouveau_run()
    journaliser_decision(conn, run, "Superviseur", "action", statut="echec")
    runs = derniers_runs(conn, limite=20)
    assert not runs.empty
    assert set(runs.columns) == {"run_id", "debut", "fin", "etapes", "echecs"}
    ligne = runs[runs["run_id"] == run]
    assert len(ligne) == 1
    assert int(ligne["etapes"].iloc[0]) == 1
    assert int(ligne["echecs"].iloc[0]) == 1
