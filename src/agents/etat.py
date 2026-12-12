# -*- coding: utf-8 -*-
"""
État partagé du graphe d'agents.

BUT : un seul objet circule entre les agents. Chacun y lit ce dont il a besoin et
n'y écrit que ses propres champs, ce qui rend le parcours rejouable et lisible.

POURQUOI un TypedDict et non une classe : LangGraph fusionne les dictionnaires
renvoyés par chaque nœud avec l'état courant. Un agent ne renvoie donc que les clés
qu'il modifie, et ne peut pas écraser par inadvertance le travail d'un autre.

POURQUOI des compteurs d'essais DANS l'état : ce sont eux qui bornent les boucles du
superviseur. Un compteur gardé ailleurs (variable globale, attribut d'objet) rendrait
deux exécutions dépendantes l'une de l'autre, et une boucle infinie possible.
"""

import operator
from typing import Annotated, Any, TypedDict

# Bornes des boucles de reprise, fixées par le cahier des charges de l'étape 9.
MAX_ESSAIS_COLLECTE = 3     # au-delà : alerte de panne
MAX_RETOURS_CALIBRATION = 1  # au-delà : on poursuit en signalant la dégradation


class EtatAgents(TypedDict, total=False):
    """État partagé entre le superviseur et les quatre agents.

    ENTRÉES (fournies au lancement)
      zone            str  — zone fusionnée à traiter, ex. 'los_angeles'.
      code_capteur    str  — capteur à traiter. Fournir zone OU code_capteur.
      ts              str  — heure de fin d'analyse ; dernière heure connue si absent.
      public          str  — 'population_generale' ou 'personnes_sensibles'.
      referentiel     str  — 'epa' ou 'oms'.
      seuil_pic       any  — 'relatif', 'absolu' ou un nombre, pour la prévision.
      horizons        tuple— horizons de prévision demandés.
      publier         bool — si faux, les agents ne modifient pas la table alertes.

    MÉMOIRE (traçabilité)
      run_id          str  — identifiant du passage, écrit dans decisions_agents.
      parent_id       int  — id de la dernière décision, pour le chaînage.
      journal         list — lignes de trace lisibles, ajoutées par chaque agent.

    DONNÉES (Collecteur)
      donnees         dict — statut, raison, n_heures, n_valides, derniere_valeur, ts.
      serie           any  — la série pandas elle-même, pour éviter de relire la base.
      disponibilite   dict — sortie de verifier_disponibilite().
      trous           dict — sortie de detecter_trous(), sans le DataFrame.
      essais_collecte int  — nombre de collectes tentées.

    COHÉRENCE (Calibrateur-Croisé)
      coherence       dict — statut ('valide' | 'incoherent' | 'indecidable'), raison.
      essais_calibration int — nombre de retours au Calibrateur.
      degradation     str  — renseigné quand on poursuit malgré un défaut.

    PRÉVISIONS ET ANOMALIES (Prévisionniste-Pics)
      anomalies       dict — n_anomalies, taux, seuil, seuil_origine, dernieres.
      previsions      list — un dict par horizon : horizon_h, valeur_prevue, modele…
      qualite_prevision list — sortie d'evaluer_previsions(), pour la mémoire.

    SORTIE (Recommandeur-Citoyen)
      bulletin        dict — sortie de recommander().
      alertes         list — alertes réellement écrites, ajoutées au fil du parcours.

    FIN DE PARCOURS (Superviseur)
      statut_final    str  — 'termine' | 'panne' | 'incomplet'.
      motif_final     str  — phrase expliquant la fin du parcours.
      decisions       list — résumés des décisions du superviseur.
      prochaine_etape str  — nœud choisi par le superviseur, lu par le routage.

    AVANCEMENT (drapeaux posés par les agents, lus par le superviseur)
      collecte_faite, coherence_faite, prevision_faite, bulletin_fait : bool.
      POURQUOI des drapeaux et non la présence des résultats : une étape peut
      réussir en ne produisant RIEN. Un capteur marocain n'a aucune prévision
      possible, donc `previsions` vaut []. Tester « previsions is None » confondait
      « pas encore fait » et « fait, sans résultat », et faisait boucler le graphe.
    """

    zone: str
    code_capteur: str
    ts: str
    public: str
    referentiel: str
    seuil_pic: Any
    horizons: tuple
    publier: bool

    run_id: str
    parent_id: int
    journal: Annotated[list, operator.add]

    donnees: dict
    serie: Any
    disponibilite: dict
    trous: dict
    essais_collecte: int

    coherence: dict
    essais_calibration: int
    degradation: str

    anomalies: dict
    previsions: list
    qualite_prevision: list

    bulletin: dict
    alertes: Annotated[list, operator.add]

    collecte_faite: bool
    coherence_faite: bool
    prevision_faite: bool
    bulletin_fait: bool

    statut_final: str
    motif_final: str
    decisions: Annotated[list, operator.add]
    prochaine_etape: str


def etat_initial(zone=None, code_capteur=None, ts=None, public="population_generale",
                 referentiel="epa", seuil_pic="relatif", horizons=(1, 2, 3),
                 publier=True, run_id=None):
    """Construit un état de départ complet et cohérent.

    Entrée  : zone (str) OU code_capteur (str) — exactement l'un des deux ;
              ts, public, referentiel, seuil_pic, horizons, publier — voir EtatAgents ;
              run_id (str, optionnel) — réutiliser un identifiant de passage existant.
    Sortie  : dict conforme à EtatAgents, compteurs à zéro et listes vides.
    Erreur  : ValueError si ni zone ni code_capteur, ou les deux.

    POURQUOI initialiser explicitement tous les compteurs et listes : le superviseur
    les lit dès son premier passage. Une clé absente l'obligerait à multiplier les
    valeurs par défaut, et un oubli deviendrait une boucle sans borne.
    """
    if (zone is None) == (code_capteur is None):
        raise ValueError("Fournir soit zone, soit code_capteur, mais pas les deux.")

    from src.tools import nouveau_run
    return {
        "zone": zone, "code_capteur": code_capteur, "ts": ts,
        "public": public, "referentiel": referentiel,
        "seuil_pic": seuil_pic, "horizons": tuple(horizons), "publier": bool(publier),
        "run_id": run_id or nouveau_run(), "parent_id": None,
        "journal": [], "decisions": [], "alertes": [],
        "donnees": None, "serie": None, "disponibilite": None, "trous": None,
        "essais_collecte": 0,
        "coherence": None, "essais_calibration": 0, "degradation": None,
        "anomalies": None, "previsions": None, "qualite_prevision": None,
        "bulletin": None,
        "collecte_faite": False, "coherence_faite": False,
        "prevision_faite": False, "bulletin_fait": False,
        "statut_final": None, "motif_final": None,
    }


def cible(etat):
    """Décrit la cible du parcours sous forme lisible, pour les traces et messages."""
    return etat.get("code_capteur") or f"zone {etat.get('zone')}"
