# -*- coding: utf-8 -*-
"""
Réglages communs aux tests de src/tools/.

CHOIX ASSUMÉ : ce sont des tests d'intégration, exécutés contre la vraie base
PostgreSQL/PostGIS chargée par db/load_data.py. Des objets simulés ne diraient rien
de ce qui compte ici — les contraintes du schéma, les types ENUM, le contrat
calibré / non calibré. C'est précisément ce que l'on veut vérifier.

PRÉCAUTION : chaque test reçoit une connexion dont la transaction est ANNULÉE à la
fin. Les tests peuvent donc écrire des alertes et des décisions sans jamais modifier
les données du projet.

Prérequis :
    docker compose up -d
    python db/load_data.py
    python -m pytest
"""

import os
import sys

import pytest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RACINE not in sys.path:
    sys.path.insert(0, RACINE)
# Les outils chargent les modèles par chemin relatif (models/...), donc on se place
# à la racine du projet, quel que soit le dossier d'où pytest est lancé.
os.chdir(RACINE)

from src.tools import db as outil_db  # noqa: E402  (après l'ajustement de sys.path)

# Capteurs de référence pour les tests, tels que la base les contient.
CAPTEUR_CALIBRE = "pm25_ref"            # Los Angeles, référence AirNow
CAPTEUR_NON_CALIBRE = "marrakech_mima"  # Maroc, bas coût, aucune référence
CAPTEUR_EXCLU = "benguerir_um6p1"       # 87,4 % de trous -> fiabilité 'exclu'
ZONE = "los_angeles"

# Période vide : bien avant la première collecte du projet.
PERIODE_VIDE = ("1990-01-01", "1990-01-31")
# Période courte mais réellement couverte.
PERIODE_PLEINE = ("2026-12-01", "2026-12-06")


@pytest.fixture(scope="session")
def base_disponible():
    """Vérifie une fois que la base répond et qu'elle a été chargée."""
    try:
        with outil_db.connexion(lecture_seule=True) as conn:
            n = outil_db._une_ligne(conn, "SELECT count(*) AS n FROM capteurs")["n"]
    except Exception as e:  # pragma: no cover - dépend de l'environnement
        pytest.skip(f"Base indisponible ({e}). Lancer : docker compose up -d")
    if n == 0:  # pragma: no cover
        pytest.skip("Base vide. Lancer : python db/load_data.py")
    return True


@pytest.fixture
def conn(base_disponible):
    """Connexion dont tout est annulé à la fin du test."""
    import psycopg2
    c = psycopg2.connect(**outil_db.DSN)
    c.autocommit = False
    try:
        yield c
    finally:
        c.rollback()
        c.close()
