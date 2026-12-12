# -*- coding: utf-8 -*-
"""
Boîte à outils des agents — pont entre la base PostgreSQL/PostGIS et LangGraph.

Un outil = une fonction, avec des entrées et une sortie explicites (dict ou DataFrame).
Aucun agent n'écrit de SQL ni ne charge un modèle lui-même.

    Lecture          lire_mesures, lire_fusion, decrire_capteur, capteurs_actifs
    Collecte         verifier_disponibilite, detecter_trous, collecter_mesures,
                     rejouer_flux
    Calibration      calibrer_capteur, fuser_zone
    Cohérence        controler_coherence
    Anomalies        detecter_anomalies
    Prévision        prevoir, seuils_pic
    Fiabilité        evaluer_previsions, mettre_a_jour_fiabilite, resume_fiabilite
    Recommandation   recommander, emettre_recommandation, niveau_pour, nowcast,
                     reformuler_message, charger_regles
    Alertes          emettre_alerte, lire_alertes, seuil_sanitaire
    Mémoire          nouveau_run, journaliser_decision, relire_run, derniers_runs

Trois règles traversent tous les outils, reprises de db/CONTRAT_DONNEES.md :

1. Aucune imputation. Une heure sans mesure reste NaN, partout, y compris dans les
   variables des modèles (min_periods complet). Un trou doit rester visible.
2. Calibré ou non calibré décide de tout. Les capteurs marocains n'ont aucune station
   de référence : ils sont comparés à leur propre p99, et ne peuvent produire que des
   alertes 'anomalie_locale' portant la mention « non calibré ».
3. En cas de doute, lever une exception plutôt que renvoyer une valeur approximative.
   Un agent doit s'arrêter et expliquer, pas produire une sortie trompeuse.

>>> from src.tools import connexion, detecter_anomalies     # doctest: +SKIP
>>> with connexion() as conn:                               # doctest: +SKIP
...     a = detecter_anomalies(conn, code="marrakech_mima")
"""

from .db import (DSN, SEUIL_SANITAIRE, ZONE_LA, CapteurExclu, CapteurInconnu,
                 ErreurContrat, connexion)
from .mesures import capteurs_actifs, decrire_capteur, lire_fusion, lire_mesures
from .collecte import (collecter_mesures, detecter_trous, rejouer_flux,
                       verifier_disponibilite)
from .calibration import calibrer_capteur, fuser_zone
from .coherence import controler_coherence
from .anomalies import detecter_anomalies
from .prevision import prevoir, seuils_pic
from .fiabilite import (evaluer_previsions, mettre_a_jour_fiabilite, nombre_capteurs,
                        resume_fiabilite)
from .recommandation import (charger_regles, emettre_recommandation, niveau_pour,
                             nowcast, recommander, referentiels_disponibles,
                             reformuler_message)
from .alertes import emettre_alerte, lire_alertes, seuil_sanitaire
from .memoire import derniers_runs, journaliser_decision, nouveau_run, relire_run

__all__ = [
    "DSN", "SEUIL_SANITAIRE", "ZONE_LA",
    "ErreurContrat", "CapteurInconnu", "CapteurExclu", "connexion",
    "lire_mesures", "lire_fusion", "decrire_capteur", "capteurs_actifs",
    "verifier_disponibilite", "detecter_trous", "collecter_mesures", "rejouer_flux",
    "calibrer_capteur", "fuser_zone",
    "controler_coherence",
    "detecter_anomalies",
    "prevoir", "seuils_pic",
    "evaluer_previsions", "mettre_a_jour_fiabilite", "resume_fiabilite",
    "nombre_capteurs",
    "recommander", "emettre_recommandation", "niveau_pour", "nowcast",
    "reformuler_message", "charger_regles", "referentiels_disponibles",
    "emettre_alerte", "lire_alertes", "seuil_sanitaire",
    "nouveau_run", "journaliser_decision", "relire_run", "derniers_runs",
]
