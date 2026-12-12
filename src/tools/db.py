# -*- coding: utf-8 -*-
"""
Accès à la base : connexion, exceptions et petits utilitaires partagés.

BUT : donner à tous les outils une seule façon de parler à PostgreSQL, pour que les
agents n'aient jamais à construire une chaîne de connexion ni à écrire du SQL.

POURQUOI un module séparé : les paramètres de connexion sont les mêmes que
docker-compose.yml. Les centraliser ici évite qu'ils soient recopiés dans chaque outil.
"""

import os
from contextlib import contextmanager

try:
    import psycopg2
    import psycopg2.extras
except ImportError:  # pragma: no cover - dépend de l'environnement
    raise ImportError("psycopg2 est requis :  pip install psycopg2-binary")

try:
    from dotenv import load_dotenv
    load_dotenv(".env")
except ImportError:  # pragma: no cover
    pass


def _mot_de_passe():
    """Lit le mot de passe de la base, sans valeur de repli.

    Erreur : RuntimeError avec la marche à suivre.

    POURQUOI aucun repli : un mot de passe écrit dans le code est versionné, donc
    publié. L'ancien repli de développement figurait dans quatre fichiers du dépôt.
    Mieux vaut un échec immédiat et explicite qu'une valeur par défaut que personne
    ne pense à changer.
    """
    valeur = os.environ.get("POSTGRES_PASSWORD")
    if not valeur:
        raise RuntimeError(
            "POSTGRES_PASSWORD n'est pas défini. Copier .env.example vers .env et "
            "y mettre un mot de passe, puis relancer. En conteneur, la variable "
            "est fournie par docker-compose.yml.")
    return valeur


# Mêmes valeurs par défaut que docker-compose.yml.
DSN = dict(
    host=os.environ.get("POSTGRES_HOST", "localhost"),
    port=int(os.environ.get("POSTGRES_PORT", 5432)),
    dbname=os.environ.get("POSTGRES_DB", "airquality"),
    user=os.environ.get("POSTGRES_USER", "airq"),
    password=_mot_de_passe(),
)

# Zones connues du projet.
ZONE_LA = "los_angeles"

# Seuil sanitaire absolu, en µg/m³. Réservé aux capteurs calibrés
# (voir db/CONTRAT_DONNEES.md, section 1).
SEUIL_SANITAIRE = 35.0


class ErreurContrat(Exception):
    """Le contrat de données de db/CONTRAT_DONNEES.md serait violé.

    Lever une exception plutôt que renvoyer un résultat approximatif est volontaire :
    un agent doit s'arrêter et expliquer, pas produire une sortie trompeuse.
    """


class CapteurInconnu(ErreurContrat):
    """Le code de capteur demandé n'existe pas dans la table capteurs."""


class CapteurExclu(ErreurContrat):
    """Le capteur est de fiabilité 'exclu' : il ne doit alimenter ni anomalie ni alerte.

    POURQUOI une exception et non un résultat vide : un résultat vide se lit
    « aucune anomalie », ce qui est faux. Ici l'information est « capteur inutilisable ».
    Pour parcourir les capteurs utilisables, passer par capteurs_actifs().
    """


@contextmanager
def connexion(dsn=None, lecture_seule=False):
    """Ouvre une connexion PostgreSQL et la referme proprement.

    Entrée  : dsn (dict, optionnel) — surcharge les paramètres par défaut.
              lecture_seule (bool) — si vrai, rien ne sera écrit (annulation à la sortie).
    Sortie  : objet connexion psycopg2, utilisable comme gestionnaire de contexte.

    MÉTHODE : validation à la sortie si tout s'est bien passé, annulation en cas
    d'exception. Les outils d'écriture restent ainsi atomiques.

    >>> with connexion() as conn:          # doctest: +SKIP
    ...     df = lire_mesures(conn, "pm25_ref")
    """
    conn = psycopg2.connect(**(dsn or DSN))
    conn.autocommit = False
    try:
        yield conn
        if lecture_seule:
            conn.rollback()
        else:
            conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _lignes(conn, sql, params=None):
    """Exécute une requête et renvoie une liste de dictionnaires (usage interne)."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params or {})
        return [dict(r) for r in cur.fetchall()]


def _une_ligne(conn, sql, params=None):
    """Exécute une requête et renvoie le premier dictionnaire, ou None (usage interne)."""
    res = _lignes(conn, sql, params)
    return res[0] if res else None
