# -*- coding: utf-8 -*-
"""
Tests du flux simulé (étape 11) : src/flux/simulateur.py.

Chaque test rejoue un très petit nombre de pas : un cycle complet des quatre
agents coûte environ 6 secondes, donc un rejeu de 24 heures dépasserait deux
minutes. Les propriétés vérifiées ne dépendent pas de la longueur du rejeu.
"""

import pandas as pd
import pytest

from conftest import (CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE, PERIODE_PLEINE,
                      PERIODE_VIDE, ZONE)
from src.agents.graphe import construire_graphe
from src.flux import resumer, simuler, texte_resume
from src.tools.db import ErreurContrat


@pytest.fixture(scope="module")
def graphe_partage(base_disponible):
    """Une connexion et un graphe partagés par le module.

    PRÉCAUTION : la transaction est ANNULÉE à la fin. Le flux simulé journalise
    chaque décision dans decisions_agents, même en mode à blanc ; sans annulation,
    les tests laisseraient des centaines de lignes dans la mémoire des agents.

    POURQUOI partager : compiler le graphe coûte plus cher que l'exécuter, et un
    cycle complet des quatre agents prend environ 6 secondes.
    """
    import psycopg2

    from src.tools import db as outil_db
    c = psycopg2.connect(**outil_db.DSN)
    c.autocommit = False
    try:
        yield c, construire_graphe(c)
    finally:
        c.rollback()
        c.close()


# ------------------------------------------------------------------
# Cas normal
# ------------------------------------------------------------------
def test_rejeu_normal_avance_heure_par_heure(graphe_partage):
    conn, graphe = graphe_partage
    pas = list(simuler(conn, zone=ZONE, debut=PERIODE_PLEINE[0], pas_max=3,
                       graphe=graphe))
    assert len(pas) == 3
    assert [p["indice"] for p in pas] == [0, 1, 2]

    # Le rejeu avance d'une heure par pas, sans sauter et sans revenir.
    ecarts = [(pas[i + 1]["ts"] - pas[i]["ts"]) for i in range(2)]
    assert all(e == pd.Timedelta(hours=1) for e in ecarts)

    # Tous les pas partagent le même run_id : la simulation est relisible d'un bloc.
    assert len({p["run_id"] for p in pas}) == 1
    assert all(p["statut_final"] in ("termine", "incomplet") for p in pas)


def test_rejeu_ne_publie_rien_par_defaut(graphe_partage):
    """POURQUOI: rejouer le passé en publiant écrirait des alertes datées d'hier
    comme si elles venaient d'être émises. Le défaut doit être le mode à blanc."""
    conn, graphe = graphe_partage
    pas = list(simuler(conn, zone=ZONE, debut=PERIODE_PLEINE[0], pas_max=2,
                       graphe=graphe))
    assert all(p["n_alertes"] == 0 for p in pas)


def test_les_previsions_sont_confrontees_aux_mesures_reelles(graphe_partage):
    """Le cœur de l'étape : une prévision émise au pas t est vérifiée au pas t+h.

    POURQUOI: c'est la seule évaluation que la simulation apporte en plus de
    l'exécution ponctuelle. Une prévision vérifiée doit l'être contre la mesure
    réelle de l'heure visée, pas contre une autre heure.
    """
    conn, graphe = graphe_partage
    pas = list(simuler(conn, zone=ZONE, debut=PERIODE_PLEINE[0], pas_max=4,
                       graphe=graphe))

    # Rien à vérifier au premier pas : aucune échéance n'est encore tombée.
    assert pas[0]["verifications"] == []
    assert any(p["verifications"] for p in pas[1:])

    reels = {p["ts"]: p["valeur_reelle"] for p in pas}
    for p in pas:
        for v in p["verifications"]:
            # L'heure d'émission précède bien l'heure visée de l'horizon annoncé.
            assert p["ts"] - v["ts_emission"] == pd.Timedelta(hours=v["horizon_h"])
            # La valeur réelle est celle du pas courant, pas une autre.
            assert v["valeur_reelle"] == reels[p["ts"]]
            if v["erreur"] is not None:
                assert v["erreur"] == pytest.approx(
                    abs(v["valeur_prevue"] - v["valeur_reelle"]), abs=1e-3)


def test_une_prevision_ne_voit_jamais_le_futur(graphe_partage):
    """Garde-fou méthodologique : l'horodatage d'émission est toujours antérieur."""
    conn, graphe = graphe_partage
    for p in simuler(conn, zone=ZONE, debut=PERIODE_PLEINE[0], pas_max=3,
                     graphe=graphe):
        for v in p["verifications"]:
            assert v["ts_emission"] < p["ts"]


# ------------------------------------------------------------------
# Capteur marocain non calibré
# ------------------------------------------------------------------
def test_rejeu_capteur_non_calibre_sans_consigne_sanitaire(graphe_partage):
    """Le contrat tient aussi dans le flux simulé, à chaque pas."""
    conn, graphe = graphe_partage
    pas = list(simuler(conn, code=CAPTEUR_NON_CALIBRE, pas_max=2, graphe=graphe))
    assert pas
    for p in pas:
        bulletin = p["bulletin"] or {}
        assert bulletin.get("type_alerte") != "sanitaire"
        assert not bulletin.get("conseils")
        assert bulletin.get("niveau_libelle") is None
        if p["seuil_origine"]:
            assert p["seuil_origine"] == "p99_site"


# ------------------------------------------------------------------
# Trous et pannes
# ------------------------------------------------------------------
def test_les_trous_sont_rejoues_tels_quels(graphe_partage):
    """Aucune imputation : une heure sans mesure reste None dans le rejeu."""
    conn, graphe = graphe_partage
    pas = list(simuler(conn, code=CAPTEUR_NON_CALIBRE, pas_max=3, graphe=graphe))
    assert all(p["valeur_reelle"] is None or isinstance(p["valeur_reelle"], float)
               for p in pas)


def test_periode_vide_ne_produit_aucun_pas(graphe_partage):
    conn, graphe = graphe_partage
    pas = list(simuler(conn, zone=ZONE, debut=PERIODE_VIDE[0], fin=PERIODE_VIDE[1],
                       graphe=graphe))
    assert pas == []
    res = resumer(pas)
    assert res["n_pas"] == 0 and res["periode"] is None
    assert "période demandée est vide" in texte_resume(res)


def test_capteur_exclu_rejoue_en_panne_sans_bulletin(graphe_partage):
    """Un capteur 'exclu' est rejouable, mais ne produit ni anomalie ni bulletin.

    CHOIX ASSUMÉ : le flux simulé ne refuse pas ce capteur, contrairement à la
    route /anomalies de l'API qui renvoie 409. Le rejeu sert justement à montrer
    ce que les agents font d'un capteur inexploitable : le superviseur tente
    3 collectes, conclut à la panne, et le motif cite l'exclusion. Refuser
    d'entrée priverait la démonstration de ce scénario, alors que le contrat est
    respecté — aucune anomalie, aucune alerte, aucun conseil.
    """
    conn, graphe = graphe_partage
    pas = list(simuler(conn, code=CAPTEUR_EXCLU, pas_max=1, graphe=graphe))
    assert len(pas) == 1
    p = pas[0]
    assert p["statut_final"] == "panne"
    assert "écarté" in p["motif_final"] and "87" in p["motif_final"]
    assert p["n_anomalies"] is None and p["seuil_origine"] is None
    assert not (p["bulletin"] or {}).get("message")
    assert p["n_alertes"] == 0


# ------------------------------------------------------------------
# Garde-fous d'appel
# ------------------------------------------------------------------
def test_cible_obligatoire_et_unique(graphe_partage):
    conn, graphe = graphe_partage
    with pytest.raises(ErreurContrat):
        list(simuler(conn, graphe=graphe))
    with pytest.raises(ErreurContrat):
        list(simuler(conn, zone=ZONE, code=CAPTEUR_NON_CALIBRE, graphe=graphe))


def test_pas_max_borne_le_rejeu(graphe_partage):
    """POURQUOI: un rejeu complet de Los Angeles ferait 13 656 cycles d'agents."""
    conn, graphe = graphe_partage
    with pytest.raises(ErreurContrat):
        list(simuler(conn, zone=ZONE, pas_max=0, graphe=graphe))
    assert len(list(simuler(conn, zone=ZONE, debut=PERIODE_PLEINE[0], pas_max=1,
                            graphe=graphe))) == 1


# ------------------------------------------------------------------
# Compte rendu
# ------------------------------------------------------------------
def test_resume_chiffre_le_rejeu(graphe_partage):
    conn, graphe = graphe_partage
    pas = list(simuler(conn, zone=ZONE, debut=PERIODE_PLEINE[0], pas_max=4,
                       graphe=graphe))
    res = resumer(pas)

    assert res["n_pas"] == 4
    assert res["periode"] == (pas[0]["ts"], pas[-1]["ts"])
    assert sum(res["statuts"].values()) == 4
    assert res["n_alertes"] == 0
    assert res["duree_totale_s"] > 0

    # Les MAE ne portent que sur des prévisions réellement arrivées à échéance.
    for horizon, stats in res["previsions"].items():
        assert horizon in (1, 2, 3)
        assert stats["n"] > 0 and stats["mae"] >= 0

    texte = texte_resume(res)
    assert "Simulation" in texte and f"{res['n_pas']} pas" in texte
