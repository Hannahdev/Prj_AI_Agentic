# -*- coding: utf-8 -*-
"""
Construction et exécution du graphe LangGraph.

FORME DU GRAPHE : une étoile autour du superviseur.

                    ┌──────────────┐
          ┌────────►│ Superviseur  │◄────────┐
          │         └──────┬───────┘         │
          │                │ route           │
    ┌─────┴─────┐   ┌──────▼──────┐   ┌──────┴──────┐
    │ Collecteur│   │ Calibrateur │   │Prévisionniste│ ...
    └───────────┘   └─────────────┘   └─────────────┘

Chaque agent rend la main au superviseur, qui décide de la suite. C'est ce qui permet
les reprises bornées — nouvelle collecte, retour au Calibrateur — sans qu'un agent
ait à connaître les autres.

POURQUOI la connexion est capturée par fermeture et non placée dans l'état : une
connexion PostgreSQL n'est pas sérialisable, et l'état d'un graphe LangGraph doit
pouvoir l'être. Les nœuds reçoivent donc la connexion par le constructeur.
"""

from langgraph.graph import END, START, StateGraph

from .agents import calibrateur, collecteur, previsionniste, recommandeur
from .superviseur import (CALIBRATEUR, COLLECTEUR, FIN, PANNE, PREVISIONNISTE,
                          RECOMMANDEUR, noeud_fin, noeud_panne, noeud_superviseur)
from .etat import EtatAgents, etat_initial

# Limite de sécurité du moteur : le parcours le plus long reste bien en dessous
# (3 collectes + 2 calibrations + prévision + bulletin + supervisions).
LIMITE_PAS = 40


def construire_graphe(conn):
    """Assemble le graphe des quatre agents et de leur superviseur.

    Entrée  : conn — connexion PostgreSQL ouverte, partagée par tous les nœuds.
    Sortie  : graphe LangGraph compilé, prêt pour .invoke(etat).

    MÉTHODE : les nœuds sont des fermetures sur `conn`. Le routage part du seul nœud
    superviseur, via add_conditional_edges, et chaque agent revient vers lui.
    """
    graphe = StateGraph(EtatAgents)

    graphe.add_node("superviseur", lambda etat: noeud_superviseur(conn, etat))
    graphe.add_node(COLLECTEUR, lambda etat: collecteur(conn, etat))
    graphe.add_node(CALIBRATEUR, lambda etat: calibrateur(conn, etat))
    graphe.add_node(PREVISIONNISTE, lambda etat: previsionniste(conn, etat))
    graphe.add_node(RECOMMANDEUR, lambda etat: recommandeur(conn, etat))
    graphe.add_node(PANNE, lambda etat: noeud_panne(conn, etat))
    graphe.add_node(FIN, lambda etat: noeud_fin(conn, etat))

    graphe.add_edge(START, "superviseur")
    graphe.add_conditional_edges(
        "superviseur",
        lambda etat: etat["prochaine_etape"],
        {COLLECTEUR: COLLECTEUR, CALIBRATEUR: CALIBRATEUR,
         PREVISIONNISTE: PREVISIONNISTE, RECOMMANDEUR: RECOMMANDEUR,
         PANNE: PANNE, FIN: FIN})

    # Chaque agent repasse par le superviseur ; les deux nœuds de clôture terminent.
    for agent in (COLLECTEUR, CALIBRATEUR, PREVISIONNISTE, RECOMMANDEUR):
        graphe.add_edge(agent, "superviseur")
    graphe.add_edge(PANNE, END)
    graphe.add_edge(FIN, END)

    return graphe.compile()


def executer(conn, zone=None, code_capteur=None, ts=None,
             public="population_generale", referentiel="epa", seuil_pic="relatif",
             horizons=(1, 2, 3), publier=True, run_id=None, graphe=None):
    """Lance un cycle complet des agents sur une zone ou un capteur.

    Entrée  : conn — connexion ; zone (str) OU code_capteur (str) ;
              ts (optionnel) — heure de fin d'analyse ;
              public, referentiel, seuil_pic, horizons — voir EtatAgents ;
              publier (bool) — à False, aucune alerte n'est écrite (mode à blanc) ;
              run_id (optionnel) — réutiliser un identifiant de passage ;
              graphe (optionnel) — graphe déjà compilé, pour éviter de le reconstruire.
    Sortie  : dict — l'état final complet : statut_final, motif_final, journal,
              decisions, donnees, coherence, anomalies, previsions, bulletin, alertes.
    Erreur  : ValueError si ni zone ni code_capteur, ou les deux.

    POURQUOI renvoyer tout l'état : c'est lui qui sert de compte rendu au dashboard
    comme aux tests. La même information est en base, dans decisions_agents, pour
    être relue plus tard avec relire_run(run_id).

    >>> from src.tools import connexion                                # doctest: +SKIP
    >>> with connexion() as conn:                                      # doctest: +SKIP
    ...     resultat = executer(conn, zone="los_angeles")
    ...     print(resultat["statut_final"], resultat["motif_final"])
    """
    graphe = graphe or construire_graphe(conn)
    depart = etat_initial(zone=zone, code_capteur=code_capteur, ts=ts, public=public,
                          referentiel=referentiel, seuil_pic=seuil_pic,
                          horizons=horizons, publier=publier, run_id=run_id)
    return graphe.invoke(depart, {"recursion_limit": LIMITE_PAS})


def resume(resultat):
    """Résumé court et lisible d'un cycle, pour l'affichage ou un rapport.

    Entrée  : resultat (dict) — l'état final renvoyé par executer().
    Sortie  : str sur plusieurs lignes.
    """
    bulletin = resultat.get("bulletin") or {}
    lignes = [
        f"Passage {resultat.get('run_id', '?')[:8]} — "
        f"{resultat.get('statut_final')}",
        f"  {resultat.get('motif_final')}",
    ]
    if resultat.get("coherence"):
        lignes.append(f"  Cohérence : {resultat['coherence']['statut']}")
    if resultat.get("anomalies"):
        a = resultat["anomalies"]
        lignes.append(f"  Anomalies : {a.get('n_anomalies')} "
                      f"({a.get('taux_pct')} %), seuil {a.get('seuil_origine')}")
    for p in (resultat.get("previsions") or []):
        marque = "  <-- pic annoncé" if p["pic_annonce"] else ""
        lignes.append(f"  Prévision +{p['horizon_h']} h : {p['valeur_prevue']} µg/m³ "
                      f"({p['modele']}){marque}")
    if bulletin.get("message"):
        lignes.append(f"  Bulletin ({bulletin.get('type_alerte')}) : "
                      f"{bulletin['message']}")
    lignes.append(f"  Alertes écrites : {len(resultat.get('alertes') or [])}")
    return "\n".join(lignes)
