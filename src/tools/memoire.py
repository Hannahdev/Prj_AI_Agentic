# -*- coding: utf-8 -*-
"""
Outil « mémoire des agents » : écriture et relecture de decisions_agents.

BUT : garder la trace de ce que chaque agent a décidé, avec quoi, et pourquoi. C'est
ce qui rendra le pipeline explicable à la soutenance, au lieu d'une boîte noire.

RÈGLE DE TRAVAIL : toute fonction de src/tools/ appelée par un agent doit donner lieu
à une ligne ici (db/CONTRAT_DONNEES.md, section 4). Le chaînage par parent_id permet
de reconstituer l'arbre des décisions d'un passage complet du graphe.
"""

import json
import uuid

import pandas as pd

try:
    from psycopg2.extras import Json
except ImportError:  # pragma: no cover
    raise ImportError("psycopg2 est requis :  pip install psycopg2-binary")

from .db import ErreurContrat, _lignes

STATUTS = ("succes", "echec", "ignore")


def _json(valeur):
    """Emballe un dictionnaire pour une colonne JSONB, dates comprises.

    POURQUOI un encodeur personnalisé : les entrées d'un agent contiennent souvent un
    horodatage (`ts`) ou un nombre numpy venant de pandas. json.dumps les refuse, et
    la mémoire échouait alors au moment précis où elle était la plus utile — sur un
    appel daté. Tout ce qui n'est pas du JSON standard est converti en texte, ce qui
    reste lisible et interrogeable.
    """
    if valeur is None:
        return None
    return Json(valeur, dumps=lambda o: json.dumps(o, default=str,
                                                   ensure_ascii=False))


def nouveau_run():
    """Crée l'identifiant d'un passage complet du graphe d'agents.

    Sortie : str, UUID v4, à passer ensuite à chaque appel de journaliser_decision().

    POURQUOI : c'est le fil qui relie entre elles les décisions d'une même exécution,
    et qui permet de rejouer un run avec relire_run().
    """
    return str(uuid.uuid4())


def journaliser_decision(conn, run_id, agent, action, outil=None, entree=None,
                         sortie=None, justification=None, statut="succes",
                         duree_ms=None, zone=None, ville=None, parent_id=None):
    """Écrit une décision d'agent dans la mémoire.

    Entrée  : conn — connexion.
              run_id (str) — UUID du passage, issu de nouveau_run().
              agent (str) — ex. 'Superviseur', 'Collecteur-Capteurs',
                     'Calibrateur-Croisé', 'Prévisionniste-Pics', 'Recommandeur-Citoyen'.
              action (str) — ce que l'agent a décidé de faire.
              outil (str, optionnel) — outil appelé, ex. 'detecter_anomalies'.
              entree (dict, optionnel) — contexte reçu, stocké en JSONB.
              sortie (dict, optionnel) — résultat produit, stocké en JSONB.
              justification (str, optionnel) — pourquoi cette décision.
              statut (str) — 'succes' | 'echec' | 'ignore'.
              duree_ms (int, optionnel) — durée de l'appel.
              zone, ville (str, optionnels) — périmètre concerné.
              parent_id (int, optionnel) — id de la décision qui a entraîné celle-ci.
    Sortie  : int, id de la ligne écrite.
    Erreur  : ErreurContrat si run_id, agent ou action manque, ou si statut est inconnu.

    MÉTHODE : entree et sortie passent par psycopg2.extras.Json, donc tout dictionnaire
    sérialisable est accepté et reste interrogeable en SQL (index GIN sur entree).

    >>> with connexion() as conn:                                     # doctest: +SKIP
    ...     run = nouveau_run()
    ...     journaliser_decision(conn, run, "Prévisionniste-Pics",
    ...                          "Détection d'anomalies", outil="detecter_anomalies",
    ...                          entree={"capteur": "marrakech_mima"},
    ...                          sortie={"anomalies": 3})
    """
    if not run_id or not agent or not action:
        raise ErreurContrat("run_id, agent et action sont obligatoires.")
    if statut not in STATUTS:
        raise ErreurContrat(f"statut doit valoir l'un de {STATUTS}, reçu « {statut} ».")

    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO decisions_agents (run_id, parent_id, agent, action, outil,
                                          entree, sortie, justification, statut,
                                          duree_ms, zone, ville)
            VALUES (%(run)s, %(parent)s, %(agent)s, %(action)s, %(outil)s,
                    %(entree)s, %(sortie)s, %(just)s, %(statut)s::statut_execution,
                    %(duree)s, %(zone)s, %(ville)s)
            RETURNING id
        """, {"run": run_id, "parent": parent_id, "agent": agent, "action": action,
              "outil": outil,
              "entree": _json(entree), "sortie": _json(sortie),
              "just": justification, "statut": statut, "duree": duree_ms,
              "zone": zone, "ville": ville})
        return cur.fetchone()[0]


def relire_run(conn, run_id):
    """Relit toutes les décisions d'un passage, dans l'ordre.

    Entrée  : conn — connexion ; run_id (str) — UUID du passage.
    Sortie  : DataFrame (colonnes id, parent_id, ts, agent, action, outil, entree,
              sortie, justification, statut, duree_ms, zone, ville), trié par id.
              Vide si le run n'existe pas.

    POURQUOI : c'est la fonction de démonstration. Elle permet de montrer la chaîne
    complète des décisions d'une exécution, ce que demande le sujet sur la traçabilité.
    """
    lignes = _lignes(conn, """
        SELECT id, parent_id, ts, agent, action, outil, entree, sortie,
               justification, statut::text AS statut, duree_ms, zone, ville
          FROM decisions_agents
         WHERE run_id = %(run)s
         ORDER BY id
    """, {"run": run_id})
    colonnes = ["id", "parent_id", "ts", "agent", "action", "outil", "entree", "sortie",
                "justification", "statut", "duree_ms", "zone", "ville"]
    return pd.DataFrame(lignes, columns=colonnes)


def derniers_runs(conn, limite=10):
    """Liste les derniers passages enregistrés, pour savoir quoi relire.

    Entrée  : conn — connexion ; limite (int) — nombre de passages.
    Sortie  : DataFrame (run_id, debut, fin, etapes, echecs), le plus récent d'abord.
              Vide si la mémoire est vide.
    """
    lignes = _lignes(conn, """
        SELECT run_id::text AS run_id, min(ts) AS debut, max(ts) AS fin,
               count(*) AS etapes,
               count(*) FILTER (WHERE statut = 'echec') AS echecs
          FROM decisions_agents
         GROUP BY run_id
         ORDER BY max(ts) DESC
         LIMIT %(limite)s
    """, {"limite": limite})
    return pd.DataFrame(lignes, columns=["run_id", "debut", "fin", "etapes", "echecs"])
