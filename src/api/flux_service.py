# -*- coding: utf-8 -*-
"""
Pilotage du flux simulé depuis l'API : démarrer, suivre, arrêter.

POURQUOI un service séparé des routes : une simulation dure plusieurs minutes,
bien plus qu'une requête HTTP. Elle tourne donc dans un fil d'exécution à part,
avec sa propre connexion à la base, et les routes ne font que lire son état.

POURQUOI une seule simulation à la fois : c'est une démonstration, pas un service
de calcul. Deux rejeux simultanés se disputeraient le processeur et rendraient les
durées par pas illisibles. Un deuxième démarrage reçoit 409.

POURQUOI l'état est gardé en mémoire et non en base : c'est un état d'affichage,
qui disparaît avec le serveur. Les décisions des agents, elles, sont bien
enregistrées dans decisions_agents par le simulateur lui-même, et restent
relisibles avec GET /agents/log/{run_id} une fois la simulation terminée.
"""

from __future__ import annotations

import threading
import traceback

import psycopg2

from src.agents.graphe import construire_graphe
from src.flux import simuler
from src.tools.db import DSN, CapteurExclu, CapteurInconnu, ErreurContrat

# Nombre de pas conservés en mémoire. Un rejeu borné à 200 pas tient largement.
PAS_CONSERVES = 500


class Simulation:
    """Une simulation en cours, et son état observable."""

    def __init__(self):
        self._verrou = threading.Lock()
        self._fil: threading.Thread | None = None
        self._arret = threading.Event()
        self.statut = "inactif"      # inactif | en_cours | arrete | termine | erreur
        self.parametres: dict | None = None
        self.pas: list[dict] = []
        self.erreur: str | None = None
        self.run_id: str | None = None

    # ---------------------------------------------------------------
    def en_cours(self) -> bool:
        return self._fil is not None and self._fil.is_alive()

    def etat(self, depuis: int = 0) -> dict:
        """État courant, avec les pas d'indice >= depuis.

        `depuis` évite au tableau de bord de retélécharger tout l'historique à
        chaque rafraîchissement.
        """
        with self._verrou:
            pas = [p for p in self.pas if p["indice"] >= depuis]
            return {
                "statut": self.statut,
                "en_cours": self.en_cours(),
                "run_id": self.run_id,
                "parametres": self.parametres,
                "n_pas": len(self.pas),
                "erreur": self.erreur,
                "pas": pas,
            }

    # ---------------------------------------------------------------
    def demarrer(self, **parametres) -> dict:
        """Lance une simulation en arrière-plan.

        Erreur : ErreurContrat si une simulation tourne déjà.
        """
        with self._verrou:
            if self.en_cours():
                raise ErreurContrat(
                    "Une simulation est déjà en cours. L'arrêter avant d'en lancer "
                    "une autre : POST /flux/stop.")
            self._arret.clear()
            self.statut = "en_cours"
            self.parametres = dict(parametres)
            self.pas = []
            self.erreur = None
            self.run_id = None

        self._fil = threading.Thread(target=self._boucle, kwargs=parametres,
                                     name="flux-simule", daemon=True)
        self._fil.start()
        return self.etat()

    def arreter(self) -> dict:
        """Demande l'arrêt. Le pas en cours se termine, puis le fil s'arrête.

        POURQUOI ne pas tuer le fil : un cycle d'agents interrompu au milieu
        laisserait une transaction ouverte et une trace incomplète dans
        decisions_agents. On attend la fin du pas, qui dure quelques secondes.
        """
        self._arret.set()
        with self._verrou:
            if self.statut == "en_cours":
                self.statut = "arret_demande"
        return self.etat()

    # ---------------------------------------------------------------
    def _boucle(self, **parametres):
        """Corps du fil d'exécution : sa propre connexion, son propre graphe."""
        conn = None
        try:
            conn = psycopg2.connect(**DSN)
            conn.autocommit = False
            graphe = construire_graphe(conn)

            for pas in simuler(conn, graphe=graphe, **parametres):
                with self._verrou:
                    self.run_id = pas["run_id"]
                    self.pas.append(_serialisable(pas))
                    if len(self.pas) > PAS_CONSERVES:
                        del self.pas[0]
                # La trace des agents est validée pas à pas : si la simulation est
                # arrêtée, ce qui a déjà tourné reste lisible en base.
                conn.commit()
                if self._arret.is_set():
                    with self._verrou:
                        self.statut = "arrete"
                    return
            with self._verrou:
                self.statut = "termine"
        except (ErreurContrat, CapteurInconnu, CapteurExclu) as e:
            if conn is not None:
                conn.rollback()
            with self._verrou:
                self.statut, self.erreur = "erreur", str(e)
        except Exception:
            if conn is not None:
                conn.rollback()
            with self._verrou:
                self.statut = "erreur"
                self.erreur = traceback.format_exc(limit=3)
        finally:
            if conn is not None:
                conn.close()


def _serialisable(pas: dict) -> dict:
    """Ne garde du pas que ce qui s'écrit en JSON, et allège le bulletin.

    POURQUOI: le bulletin complet contient la liste des conseils et la source du
    référentiel, utiles au tableau de bord ; le reste de l'état des agents ne sert
    pas à l'affichage et alourdirait chaque rafraîchissement.
    """
    bulletin = pas.get("bulletin") or {}
    # ATTENTION : le bulletin brut des agents range le libellé du référentiel sous
    # `niveau_referentiel`, pas au premier niveau. Lire `niveau_libelle`
    # directement renverrait toujours None, même sur un capteur calibré.
    niveau = bulletin.get("niveau_referentiel") or {}
    return {
        "indice": pas["indice"],
        "reste": pas["reste"],
        "ts": pas["ts"],
        "valeur_reelle": pas["valeur_reelle"],
        "statut_final": pas["statut_final"],
        "motif_final": pas["motif_final"],
        "coherence": pas["coherence"],
        "n_anomalies": pas["n_anomalies"],
        "taux_pct": pas.get("taux_pct"),
        "seuil_origine": pas["seuil_origine"],
        "previsions": pas["previsions"],
        "verifications": pas["verifications"],
        "n_alertes": pas["n_alertes"],
        "duree_s": pas["duree_s"],
        "run_id": pas["run_id"],
        "bulletin_type": bulletin.get("type_alerte"),
        "bulletin_niveau": bulletin.get("niveau_alerte"),
        "bulletin_message": bulletin.get("message"),
        "bulletin_non_calibre": bulletin.get("non_calibre"),
        "bulletin_niveau_libelle": niveau.get("libelle"),
        "bulletin_aqi": niveau.get("indice_aqi"),
        "bulletin_conseils": bulletin.get("conseils") or [],
    }


# Une seule instance pour tout le serveur : la simulation est un état global
# d'affichage, pas une ressource par client.
SIMULATION = Simulation()
