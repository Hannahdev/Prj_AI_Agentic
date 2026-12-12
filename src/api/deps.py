# -*- coding: utf-8 -*-
"""
Dépendances communes aux routes : connexion et traduction des erreurs.

POURQUOI une connexion par requête : chaque requête HTTP est indépendante, et une
transaction qui traîne entre deux requêtes finirait par bloquer la base. La connexion
est ouverte au début de la requête et refermée à la fin, quoi qu'il arrive.

POURQUOI traduire les exceptions des outils en codes HTTP ici, et une seule fois :
les routes restent lisibles, et un même problème reçoit toujours le même code. Sans
cela, chaque route inventerait son propre message.
"""

from fastapi import HTTPException

from src.tools import CapteurExclu, CapteurInconnu, ErreurContrat
from src.tools.db import DSN, _une_ligne

import psycopg2

VERSION = "1.0.0"


def obtenir_connexion():
    """Dépendance FastAPI : fournit une connexion PostgreSQL le temps de la requête.

    Sortie : objet connexion psycopg2.
    Erreur : HTTP 503 si la base ne répond pas — c'est l'API qui est dégradée, pas
             la requête du client qui est fautive.

    MÉTHODE : la transaction est validée si la requête s'est bien passée, annulée
    sinon. Les routes de lecture n'écrivent rien ; seul /agents/run peut écrire.
    """
    try:
        conn = psycopg2.connect(**DSN)
    except psycopg2.Error as e:
        raise HTTPException(
            status_code=503,
            detail={"erreur": "base",
                    "detail": f"Base de données injoignable : {e}".strip(),
                    "aide": "Vérifier que le conteneur tourne : docker compose up -d"})
    conn.autocommit = False
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def traduire(exception):
    """Transforme une exception des outils en HTTPException au corps normalisé.

    Entrée : exception — l'exception levée par un outil de src/tools/.
    Sortie : HTTPException avec un corps conforme au modèle Erreur.

    CORRESPONDANCE, choisie pour que le code HTTP ait un sens :
      CapteurInconnu -> 404  la ressource demandée n'existe pas ;
      CapteurExclu   -> 409  la ressource existe mais son état interdit l'opération ;
      ErreurContrat  -> 422  la demande est recevable mais viole le contrat de données.
    """
    if isinstance(exception, CapteurInconnu):
        return HTTPException(status_code=404, detail={
            "erreur": "capteur_inconnu", "detail": str(exception),
            "aide": "Lister les capteurs disponibles avec GET /capteurs."})
    if isinstance(exception, CapteurExclu):
        return HTTPException(status_code=409, detail={
            "erreur": "capteur_exclu", "detail": str(exception),
            "aide": ("Ce capteur ne doit alimenter ni anomalie ni alerte. Ses mesures "
                     "restent lisibles avec GET /measurements.")})
    if isinstance(exception, ErreurContrat):
        return HTTPException(status_code=422, detail={
            "erreur": "contrat_donnees", "detail": str(exception),
            "aide": "Voir db/CONTRAT_DONNEES.md pour la règle enfreinte."})
    raise exception


def verifier_periode(debut, fin):
    """Refuse une période impossible avant d'interroger la base.

    Entrée : debut, fin — bornes reçues de la requête (datetime ou None).
    Erreur : HTTP 422 si debut est postérieur à fin.

    POURQUOI vérifier ici : une période inversée renverrait une série vide, que le
    client lirait comme « aucune donnée » alors que sa demande était fautive.
    """
    if debut is not None and fin is not None and debut > fin:
        raise HTTPException(status_code=422, detail={
            "erreur": "periode_invalide",
            "detail": f"La date de début ({debut}) est postérieure à la fin ({fin}).",
            "aide": "Inverser les bornes debut et fin."})


def message_periode_vide(cible, debut, fin):
    """Rédige l'explication renvoyée quand une période ne contient rien.

    POURQUOI un statut 200 et non une erreur : une période sans mesure est une
    réponse valide à une question valide. Le client reçoit donc une série vide,
    accompagnée de `statut = 'periode_vide'` et de cette phrase, plutôt qu'un code
    d'erreur qui lui ferait croire à un problème technique.
    """
    bornes = ""
    if debut is not None or fin is not None:
        bornes = (f" entre {debut or 'le début des données'} et "
                  f"{fin or 'la dernière heure connue'}")
    return (f"Aucune mesure pour {cible}{bornes}. La période demandée est en dehors "
            f"des données disponibles : voir date_premiere_mesure et "
            f"date_derniere_mesure dans GET /capteurs.")


def etat_base(conn):
    """Relève l'état de la base pour /health.

    Sortie : dict — postgis, n_capteurs, n_mesures, n_alertes.
    """
    return {
        "postgis": _une_ligne(conn, "SELECT postgis_version() AS v")["v"],
        "n_capteurs": _une_ligne(conn, "SELECT count(*) AS n FROM capteurs")["n"],
        "n_mesures": _une_ligne(
            conn, "SELECT count(*) AS n FROM mesures_nettoyees")["n"],
        "n_alertes": _une_ligne(conn, "SELECT count(*) AS n FROM alertes")["n"],
    }
