# -*- coding: utf-8 -*-
"""
Les quatre agents et leur superviseur, assemblés avec LangGraph.

    Collecteur-Capteurs   disponibilité, trous, série à analyser
    Calibrateur-Croisé    cohérence entre capteurs voisins
    Prévisionniste-Pics   anomalies, qualité passée des modèles, prévision
    Recommandeur-Citoyen  bulletin lisible et écriture de l'alerte
    Superviseur           décide qui travaille ensuite, et borne les reprises

Les agents n'appellent QUE des fonctions de src/tools/ : aucun SQL, aucun modèle
chargé directement, aucun seuil recopié. Chaque décision est écrite dans
decisions_agents et relisible avec relire_run(run_id).

>>> from src.tools import connexion                                  # doctest: +SKIP
>>> from src.agents import executer, resume                          # doctest: +SKIP
>>> with connexion() as conn:                                        # doctest: +SKIP
...     print(resume(executer(conn, zone="los_angeles")))
"""

from .etat import (MAX_ESSAIS_COLLECTE, MAX_RETOURS_CALIBRATION, EtatAgents, cible,
                   etat_initial)
from .agents import calibrateur, collecteur, previsionniste, recommandeur
# Le nœud du superviseur s'appelle noeud_superviseur, et non superviseur : un nom
# identique à celui du module le masquerait pour « from . import superviseur ».
from .superviseur import (CALIBRATEUR, COLLECTEUR, FIN, PANNE, PREVISIONNISTE,
                          RECOMMANDEUR, decider, message_degradation, noeud_fin,
                          noeud_panne, noeud_superviseur)
from .graphe import construire_graphe, executer, resume

__all__ = [
    "EtatAgents", "etat_initial", "cible",
    "MAX_ESSAIS_COLLECTE", "MAX_RETOURS_CALIBRATION",
    "collecteur", "calibrateur", "previsionniste", "recommandeur",
    "noeud_superviseur", "decider", "message_degradation",
    "noeud_panne", "noeud_fin",
    "COLLECTEUR", "CALIBRATEUR", "PREVISIONNISTE", "RECOMMANDEUR", "PANNE", "FIN",
    "construire_graphe", "executer", "resume",
]
