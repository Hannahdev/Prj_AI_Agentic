# -*- coding: utf-8 -*-
"""
Le Superviseur : il ne calcule rien, il décide qui travaille ensuite.

DÉCISIONS, telles que l'étape 9 les définit :

  données absentes      -> nouvelle collecte, 3 essais au maximum,
                           puis alerte de panne et fin du parcours ;
  données incohérentes  -> retour au Calibrateur, 1 fois,
                           puis poursuite EN SIGNALANT la dégradation ;
  données validées      -> Prévisionniste, puis Recommandeur.

POURQUOI borner les reprises : sans compteur, un capteur définitivement muet
provoquerait une boucle sans fin. Les bornes sont dans l'état partagé, donc visibles
dans la trace et vérifiables par un test.

POURQUOI poursuivre malgré une incohérence, au lieu de s'arrêter : s'arrêter
priverait le citoyen de toute information alors qu'une mesure existe. Mais publier
sans réserve serait trompeur. Le superviseur poursuit donc et impose au Recommandeur
d'ajouter la réserve au message.

Chaque décision est écrite dans decisions_agents : c'est la mémoire du graphe.
"""

from src.tools import emettre_alerte, journaliser_decision

from .etat import MAX_ESSAIS_COLLECTE, MAX_RETOURS_CALIBRATION, cible

# Noms des nœuds du graphe, utilisés aussi comme valeurs de routage.
COLLECTEUR = "collecteur"
CALIBRATEUR = "calibrateur"
PREVISIONNISTE = "previsionniste"
RECOMMANDEUR = "recommandeur"
PANNE = "panne"
FIN = "fin"


def decider(etat):
    """Choisit l'étape suivante, sans rien modifier de l'état.

    Entrée  : etat (EtatAgents).
    Sortie  : tuple (prochaine_etape (str), motif (str)).
              prochaine_etape ∈ {'collecteur', 'calibrateur', 'previsionniste',
                                 'recommandeur', 'panne', 'fin'}.

    POURQUOI une fonction pure, séparée du nœud qui écrit en mémoire : elle est
    testable sur des états fabriqués à la main, sans base de données. Toutes les
    branches de décision sont ainsi vérifiables une par une.
    """
    donnees = etat.get("donnees")
    essais = etat.get("essais_collecte", 0)

    # --- 1. données absentes
    if not etat.get("collecte_faite") or (donnees or {}).get("statut") != "presentes":
        if essais < MAX_ESSAIS_COLLECTE:
            return COLLECTEUR, (
                f"Données absentes ou non collectées : collecte "
                f"{essais + 1}/{MAX_ESSAIS_COLLECTE} pour {cible(etat)}.")
        return PANNE, (
            f"Aucune donnée après {essais} essai(s) sur {MAX_ESSAIS_COLLECTE} "
            f"autorisés : {cible(etat)} est considéré en panne.")

    # --- 2. cohérence : contrôle, puis éventuel retour unique au Calibrateur
    coherence = etat.get("coherence") or {}
    retours = etat.get("essais_calibration", 0)
    statut = coherence.get("statut")

    if not etat.get("coherence_faite"):
        return CALIBRATEUR, "Données présentes : contrôle de cohérence à effectuer."
    if statut == "incoherent" and retours < MAX_RETOURS_CALIBRATION + 1:
        return CALIBRATEUR, (
            f"Données incohérentes ({coherence['raison']}) : nouveau contrôle, "
            f"retour {retours}/{MAX_RETOURS_CALIBRATION}.")

    # --- 3. progression normale, qu'il y ait eu réserve ou non.
    # POURQUOI la réserve ne commande pas le routage : une fois le quota de retours
    # épuisé, le parcours doit CONTINUER sa progression. Une branche qui renverrait
    # vers le Prévisionniste au seul vu du statut, sans regarder s'il a déjà
    # travaillé, bouclerait sans fin.
    if not etat.get("prevision_faite"):
        if statut == "incoherent":
            return PREVISIONNISTE, (
                f"Incohérence confirmée après {retours - 1} retour(s) au "
                f"Calibrateur : on poursuit en signalant la dégradation.")
        if statut == "indecidable":
            return PREVISIONNISTE, (
                f"Cohérence indécidable ({coherence['raison']}) : aucune reprise ne "
                f"créerait de voisin à comparer, on poursuit avec cette réserve.")
        return PREVISIONNISTE, "Données validées : passage au Prévisionniste."
    if not etat.get("bulletin_fait"):
        return RECOMMANDEUR, "Prévisions disponibles : passage au Recommandeur."
    return FIN, "Parcours complet : bulletin produit."


def message_degradation(etat):
    """Réserve à ajouter au bulletin quand on poursuit malgré un défaut.

    Entrée  : etat (EtatAgents).
    Sortie  : str, ou None s'il n'y a aucune réserve à signaler.

    POURQUOI un texte et non un simple drapeau : c'est cette phrase que lira le
    citoyen. Elle doit dire ce qui est dégradé, sans jargon.
    """
    coherence = etat.get("coherence") or {}
    if coherence.get("statut") == "incoherent":
        motifs = " ; ".join(coherence.get("motifs", [])) or coherence.get("raison", "")
        return (f"Information dégradée : ce capteur est en désaccord avec ses voisins "
                f"({motifs}). La valeur est à considérer avec prudence.")
    if coherence.get("statut") == "indecidable":
        return ("Information dégradée : la cohérence de ce capteur n'a pu être "
                "vérifiée faute de capteur voisin comparable.")
    return None


def noeud_superviseur(conn, etat):
    """Nœud du graphe : prend la décision, l'écrit en mémoire, et la met dans l'état.

    Entrée  : conn — connexion ; etat (EtatAgents).
    Sortie  : dict partiel — prochaine_etape, decisions, journal, parent_id,
              et degradation quand une réserve doit être portée au bulletin.

    MÉTHODE : la décision vient de decider(), fonction pure. Ce nœud ne fait que la
    tracer, pour que le parcours soit reconstituable avec relire_run().
    """
    etape, motif = decider(etat)

    degradation = None
    if etape in (PREVISIONNISTE, RECOMMANDEUR):
        degradation = message_degradation(etat)

    parent = journaliser_decision(
        conn, etat["run_id"], "Superviseur", f"Orientation vers « {etape} »",
        outil="decider",
        entree={"cible": cible(etat),
                "donnees": (etat.get("donnees") or {}).get("statut"),
                "coherence": (etat.get("coherence") or {}).get("statut"),
                "essais_collecte": etat.get("essais_collecte", 0),
                "essais_calibration": etat.get("essais_calibration", 0)},
        sortie={"prochaine_etape": etape, "degradation": bool(degradation)},
        justification=motif, zone=etat.get("zone"),
        parent_id=etat.get("parent_id"))

    sortie = {"prochaine_etape": etape, "parent_id": parent,
              "decisions": [{"etape": etape, "motif": motif}],
              "journal": [f"Superviseur -> {etape} : {motif}"]}
    if degradation:
        sortie["degradation"] = degradation
    return sortie


def noeud_panne(conn, etat):
    """Émet une alerte de panne et clôt le parcours.

    Entrée  : conn — connexion ; etat (EtatAgents).
    Sortie  : dict partiel — statut_final 'panne', motif_final, alertes, journal.

    POURQUOI une alerte 'panne_capteur' et non un simple abandon : un capteur muet
    est une information en soi. Elle doit remonter au niveau 'info', sans jamais être
    confondue avec une alerte de pollution.
    """
    code = etat.get("code_capteur")
    essais = etat.get("essais_collecte", 0)
    disponibilite = etat.get("disponibilite") or {}
    detail = disponibilite.get("raison") or "Aucune mesure valide disponible."

    message = (f"Capteur {cible(etat)} sans données exploitables après {essais} "
               f"tentative(s) de collecte. {detail}")

    alertes = []
    if etat.get("publier", True):
        alerte = emettre_alerte(
            conn, type="panne_capteur", code=code, zone=etat.get("zone"),
            niveau="info", message=message,
            recommandation=("Vérifier le capteur : alimentation, connexion, ou arrêt "
                            "définitif de la station."))
        alertes.append(alerte)

    journaliser_decision(
        conn, etat["run_id"], "Superviseur", "Déclaration de panne",
        outil="emettre_alerte",
        entree={"cible": cible(etat), "essais_collecte": essais},
        sortie={"alerte": "panne_capteur", "publiee": bool(alertes)},
        justification=message, statut="echec", zone=etat.get("zone"),
        parent_id=etat.get("parent_id"))

    resultat = {"statut_final": "panne", "motif_final": message,
                "journal": [f"Panne : {message}"]}
    if alertes:
        resultat["alertes"] = alertes
    return resultat


def noeud_fin(conn, etat):
    """Clôt le parcours et résume ce qui a été produit.

    Le statut final vaut 'incomplet' si le bulletin a été refusé : le parcours est
    allé au bout de ses étapes, mais rien n'a été publié, et il faut le dire.
    """
    bulletin = etat.get("bulletin") or {}
    pics = sum(1 for p in (etat.get("previsions") or []) if p.get("pic_annonce"))
    motif = (f"Parcours terminé pour {cible(etat)} : "
             f"{(etat.get('anomalies') or {}).get('n_anomalies', 0)} anomalie(s), "
             f"{len(etat.get('previsions') or [])} prévision(s) dont {pics} pic(s), "
             f"{len(etat.get('alertes') or [])} alerte(s) écrite(s), "
             f"bulletin de type « {bulletin.get('type_alerte')} ».")
    if etat.get("degradation"):
        motif += " Information signalée comme dégradée."
    complet = etat.get("bulletin") is not None
    if not complet:
        motif = (f"Parcours interrompu au bulletin pour {cible(etat)} : le contrat de "
                 f"données a refusé la publication. Rien n'a été diffusé.")

    journaliser_decision(
        conn, etat["run_id"], "Superviseur", "Clôture du parcours", outil="decider",
        entree={"cible": cible(etat)},
        sortie={"anomalies": (etat.get("anomalies") or {}).get("n_anomalies"),
                "previsions": len(etat.get("previsions") or []),
                "alertes": len(etat.get("alertes") or []),
                "degradation": bool(etat.get("degradation"))},
        justification=motif, zone=etat.get("zone"),
        parent_id=etat.get("parent_id"))

    return {"statut_final": "termine" if complet else "incomplet",
            "motif_final": motif, "journal": [f"Fin : {motif}"]}
