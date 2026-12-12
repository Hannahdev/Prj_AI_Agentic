# -*- coding: utf-8 -*-
"""
Les quatre agents : Collecteur, Calibrateur-Croisé, Prévisionniste-Pics,
Recommandeur-Citoyen.

RÈGLE ABSOLUE : un agent n'appelle QUE des fonctions de src/tools/. Aucun SQL, aucun
chargement de modèle, aucune règle de seuil recopiée ici. C'est ce qui garantit que
le contrat de données de db/CONTRAT_DONNEES.md s'applique partout de la même façon,
et que les agents restent testables.

Chaque agent écrit une ligne dans decisions_agents avant de rendre la main, avec son
entrée, sa sortie et sa justification. Le chaînage par parent_id permet de
reconstituer tout le parcours avec relire_run().
"""

import time

from src.tools import (CapteurExclu, ErreurContrat, controler_coherence,
                       detecter_anomalies, detecter_trous, emettre_alerte,
                       emettre_recommandation, evaluer_previsions,
                       journaliser_decision, lire_fusion, lire_mesures, prevoir,
                       verifier_disponibilite)

from .etat import cible


def _tracer(conn, etat, agent, action, outil, entree, sortie, justification,
            statut="succes", duree_ms=None):
    """Écrit une décision dans la mémoire et renvoie son id (usage interne)."""
    return journaliser_decision(
        conn, etat["run_id"], agent, action, outil=outil, entree=entree,
        sortie=sortie, justification=justification, statut=statut,
        duree_ms=duree_ms, zone=etat.get("zone"),
        ville=(etat.get("bulletin") or {}).get("lieu"),
        parent_id=etat.get("parent_id"))


# =====================================================================
# 1. Collecteur-Capteurs
# =====================================================================
def collecteur(conn, etat):
    """Vérifie la disponibilité, mesure les trous et charge la série à analyser.

    Entrée  : conn — connexion ; etat (EtatAgents).
    Sortie  : dict partiel d'état — donnees, serie, disponibilite, trous,
              essais_collecte incrémenté, journal, parent_id.

    MÉTHODE : la série est lue en base (les mesures sont déjà collectées et nettoyées
    par les scripts ETL). L'agent ne rappelle pas l'API OpenAQ à chaque cycle : ce
    serait inutile et consommerait le quota. L'outil collecter_mesures() reste
    disponible pour une collecte réelle, avec son plafond d'essais.

    POURQUOI compter les essais ici : c'est ce compteur que le superviseur consulte
    pour décider d'une nouvelle collecte ou d'une alerte de panne.
    """
    debut = time.monotonic()
    essai = etat.get("essais_collecte", 0) + 1
    code, zone = etat.get("code_capteur"), etat.get("zone")

    disponibilite, trous = None, None
    if code:
        disponibilite = verifier_disponibilite(conn, code, maintenant=etat.get("ts"))
        brut = detecter_trous(conn, code, fin=etat.get("ts"))
        # On retire le DataFrame de l'état : seul le résumé est utile aux décisions.
        trous = {k: v for k, v in brut.items() if k != "blocs"}
        trous["plus_long_bloc_h"] = (int(brut["blocs"]["duree_h"].iloc[0])
                                     if brut["n_blocs"] else 0)
        serie = lire_mesures(conn, code, fin=etat.get("ts"))["valeur"]
    else:
        serie = lire_fusion(conn, zone, fin=etat.get("ts"))["valeur"]

    valides = serie.dropna()
    if valides.empty:
        donnees = {"statut": "absentes", "n_heures": int(len(serie)), "n_valides": 0,
                   "derniere_valeur": None, "ts": None,
                   "raison": (f"Aucune mesure valide pour {cible(etat)} "
                              f"(essai {essai}).")}
    else:
        donnees = {"statut": "presentes", "n_heures": int(len(serie)),
                   "n_valides": int(len(valides)),
                   "derniere_valeur": float(valides.iloc[-1]),
                   "ts": str(valides.index[-1]),
                   "raison": (f"{len(valides)} heures valides, dernière mesure "
                              f"le {valides.index[-1]:%d/%m/%Y à %Hh} UTC.")}

    justification = donnees["raison"]
    if disponibilite:
        justification = f"{justification} Disponibilité : {disponibilite['raison']}"

    parent = _tracer(
        conn, etat, "Collecteur-Capteurs", f"Collecte des données (essai {essai})",
        "lire_mesures / verifier_disponibilite / detecter_trous",
        {"cible": cible(etat), "ts": etat.get("ts"), "essai": essai},
        {"statut": donnees["statut"], "n_valides": donnees["n_valides"],
         "trous_pct": (trous or {}).get("trous_pct")},
        justification,
        statut="succes" if donnees["statut"] == "presentes" else "echec",
        duree_ms=int((time.monotonic() - debut) * 1000))

    return {"donnees": donnees, "serie": serie, "disponibilite": disponibilite,
            "trous": trous, "essais_collecte": essai, "parent_id": parent,
            "collecte_faite": True,
            "journal": [f"Collecteur (essai {essai}) : {justification}"]}


# =====================================================================
# 2. Calibrateur-Croisé
# =====================================================================
def calibrateur(conn, etat):
    """Contrôle la cohérence du capteur avec ses voisins.

    Entrée  : conn — connexion ; etat (EtatAgents).
    Sortie  : dict partiel — coherence, essais_calibration incrémenté, journal,
              parent_id.

    MÉTHODE : controler_coherence() compare le capteur à ses voisins proches (écart
    médian, rapport médian, corrélation horaire) et renvoie 'valide', 'incoherent'
    ou 'indecidable', avec la raison.

    POURQUOI une zone fusionnée est déclarée cohérente d'office : la fusion est déjà
    une mise en commun de plusieurs capteurs calibrés contre une référence. Il n'y a
    pas de voisin extérieur auquel la comparer.

    POURQUOI 'indecidable' n'est pas un échec : à Marrakech, aucun capteur voisin
    n'existe dans 50 km. Aucune reprise ne créera de voisin ; insister serait inutile.
    Le superviseur poursuit donc en signalant la réserve.
    """
    debut = time.monotonic()
    essai = etat.get("essais_calibration", 0) + 1
    code = etat.get("code_capteur")

    if not code:
        coherence = {"statut": "valide", "code": None, "motifs": [],
                     "raison": ("Série fusionnée : déjà une mise en commun de "
                                "plusieurs capteurs calibrés contre la référence, "
                                "aucun voisin extérieur à comparer.")}
    else:
        coherence = controler_coherence(conn, code, fin=etat.get("ts"))
        # Le DataFrame de détail n'a pas sa place dans l'état partagé.
        coherence = {k: v for k, v in coherence.items() if k != "detail"}

    parent = _tracer(
        conn, etat, "Calibrateur-Croisé", f"Contrôle de cohérence (passage {essai})",
        "controler_coherence",
        {"cible": cible(etat), "passage": essai},
        {"statut": coherence["statut"], "motifs": coherence.get("motifs", []),
         "heures_communes": coherence.get("heures_communes"),
         "voisins": coherence.get("voisins")},
        coherence["raison"],
        statut="succes" if coherence["statut"] == "valide" else "ignore",
        duree_ms=int((time.monotonic() - debut) * 1000))

    return {"coherence": coherence, "essais_calibration": essai, "parent_id": parent,
            "coherence_faite": True,
            "journal": [f"Calibrateur (passage {essai}) : {coherence['statut']} — "
                        f"{coherence['raison']}"]}


# =====================================================================
# 3. Prévisionniste-Pics
# =====================================================================
def previsionniste(conn, etat):
    """Détecte les anomalies, évalue la qualité passée des modèles, puis prévoit.

    Entrée  : conn — connexion ; etat (EtatAgents).
    Sortie  : dict partiel — anomalies, previsions, qualite_prevision, alertes
              (si un pic est annoncé), journal, parent_id.

    MÉTHODE en trois temps :
      1. detecter_anomalies() applique le régime de seuil propre à la cible — seuil
         absolu de 35 µg/m³ si les données sont calibrées, p99 du site sinon.
      2. evaluer_previsions() compare les prévisions PASSÉES aux mesures réelles et
         à la persistance. Le verdict est écrit en mémoire : c'est la boucle de
         retour qui permet de savoir si les modèles servent encore à quelque chose.
      3. prevoir() produit les horizons demandés, et une alerte 'pic_prevu' est émise
         pour chaque pic annoncé.

    POURQUOI aucune prévision hors d'une zone calibrée : les modèles ont été entraînés
    sur la série fusionnée de Los Angeles. Les appliquer à un capteur marocain non
    calibré donnerait un chiffre sans garantie. L'agent le dit et passe la main.
    """
    debut = time.monotonic()
    code, zone = etat.get("code_capteur"), etat.get("zone")

    # --- 1. anomalies
    try:
        if code:
            table = detecter_anomalies(conn, code=code, fin=etat.get("ts"))
        else:
            table = detecter_anomalies(conn, zone=zone, fin=etat.get("ts"))
        mesurees = int(table["valeur"].notna().sum())
        retenues = table[table["anomalie"]]
        anomalies = {
            "n_anomalies": int(len(retenues)), "n_heures_mesurees": mesurees,
            "taux_pct": round(100.0 * len(retenues) / mesurees, 2) if mesurees else 0.0,
            "seuil": float(table["seuil"].iloc[0]) if not table.empty else None,
            "seuil_origine": (table["seuil_origine"].iloc[0] if not table.empty
                              else None),
            "derniere": (str(retenues.index[-1]) if len(retenues) else None),
        }
    except CapteurExclu as e:
        anomalies = {"n_anomalies": 0, "n_heures_mesurees": 0, "taux_pct": 0.0,
                     "seuil": None, "seuil_origine": None, "derniere": None,
                     "refus": str(e)}

    # --- 2. qualité des prévisions passées
    qualite = []
    if zone:
        table_qualite = evaluer_previsions(conn, zone=zone)
        qualite = table_qualite.to_dict("records")

    # --- 3. prévisions
    previsions, alertes = [], []
    if zone:
        table_prev = prevoir(conn, zone=zone, horizons=etat.get("horizons", (1, 2, 3)),
                             ts=etat.get("ts") or _derniere_heure(etat),
                             seuil=etat.get("seuil_pic", "relatif"))
        for ts_emission, ligne in table_prev.iterrows():
            prevision = {"ts_emission": str(ts_emission),
                         "horizon_h": int(ligne["horizon_h"]),
                         "ts_cible": str(ligne["ts_cible"]),
                         "valeur_prevue": (None if ligne["valeur_prevue"] != ligne["valeur_prevue"]
                                           else round(float(ligne["valeur_prevue"]), 2)),
                         "modele": ligne["modele"],
                         "seuil_pic": round(float(ligne["seuil_pic"]), 2),
                         "pic_annonce": bool(ligne["pic_annonce"])}
            previsions.append(prevision)

            if prevision["pic_annonce"] and etat.get("publier", True):
                alerte = emettre_alerte(
                    conn, type="pic_prevu", zone=zone,
                    message=(f"Pic de PM2.5 prévu dans {prevision['horizon_h']} h : "
                             f"{prevision['valeur_prevue']} µg/m³ attendus "
                             f"(seuil {prevision['seuil_pic']} µg/m³)."),
                    valeur=prevision["valeur_prevue"], seuil=prevision["seuil_pic"],
                    horizon_h=prevision["horizon_h"], ts_emission=ts_emission)
                alertes.append(alerte)
    else:
        previsions = []

    justification = _justifier_prevision(anomalies, previsions, qualite, zone)
    parent = _tracer(
        conn, etat, "Prévisionniste-Pics", "Anomalies, qualité passée et prévision",
        "detecter_anomalies / evaluer_previsions / prevoir",
        {"cible": cible(etat), "horizons": list(etat.get("horizons", (1, 2, 3))),
         "seuil_pic": str(etat.get("seuil_pic"))},
        {"anomalies": anomalies["n_anomalies"], "taux_pct": anomalies["taux_pct"],
         "seuil_origine": anomalies["seuil_origine"],
         "pics_annonces": sum(1 for p in previsions if p["pic_annonce"]),
         "verdicts": [q["verdict"] for q in qualite]},
        justification, duree_ms=int((time.monotonic() - debut) * 1000))

    sortie = {"anomalies": anomalies, "previsions": previsions,
              "qualite_prevision": qualite, "parent_id": parent,
              "prevision_faite": True,
              "journal": [f"Prévisionniste : {justification}"]}
    if alertes:
        sortie["alertes"] = alertes
    return sortie


def _derniere_heure(etat):
    """Heure de la dernière mesure valide, telle que le Collecteur l'a notée (interne)."""
    return (etat.get("donnees") or {}).get("ts")


def _justifier_prevision(anomalies, previsions, qualite, zone):
    """Rédige la justification du Prévisionniste (usage interne)."""
    morceaux = []
    if anomalies.get("refus"):
        morceaux.append(f"Anomalies non évaluées : {anomalies['refus']}")
    else:
        morceaux.append(
            f"{anomalies['n_anomalies']} anomalie(s) sur "
            f"{anomalies['n_heures_mesurees']} h mesurées "
            f"({anomalies['taux_pct']} %), seuil {anomalies['seuil_origine']}.")
    if not zone:
        morceaux.append("Aucune prévision : les modèles n'ont été entraînés que sur "
                        "la zone calibrée de Los Angeles.")
    else:
        pics = sum(1 for p in previsions if p["pic_annonce"])
        morceaux.append(f"{len(previsions)} prévision(s), {pics} pic(s) annoncé(s).")
        for q in qualite:
            if q["verdict"] == "persistance_meilleure":
                morceaux.append(
                    f"À {q['horizon_h']} h, la persistance reste meilleure "
                    f"(RMSE {q['rmse']} contre {q['rmse_persistance']}) : "
                    f"c'est elle qui est utilisée.")
    return " ".join(morceaux)


# =====================================================================
# 4. Recommandeur-Citoyen
# =====================================================================
def recommandeur(conn, etat):
    """Produit le bulletin citoyen et l'enregistre si son niveau le justifie.

    Entrée  : conn — connexion ; etat (EtatAgents).
    Sortie  : dict partiel — bulletin, alertes (si publication), journal, parent_id.

    MÉTHODE : emettre_recommandation() choisit lui-même le type d'alerte d'après
    capteurs.calibrable. L'agent ne le force jamais, et ne peut donc pas produire une
    alerte sanitaire sur des données non calibrées.

    POURQUOI la dégradation est ajoutée au message : si le Calibrateur a signalé une
    incohérence et que le superviseur a choisi de poursuivre, le lecteur du bulletin
    doit le savoir. Taire la réserve serait pire que ne rien publier.
    """
    debut = time.monotonic()
    code, zone = etat.get("code_capteur"), etat.get("zone")

    prevision = None
    for p in (etat.get("previsions") or []):
        if p["horizon_h"] == 1 and p["valeur_prevue"] is not None:
            prevision = {"horizon_h": p["horizon_h"], "valeur_prevue": p["valeur_prevue"]}
            break

    try:
        resultat = emettre_recommandation(
            conn, code=code, zone=zone, ts=etat.get("ts"),
            referentiel=etat.get("referentiel", "epa"),
            public=etat.get("public", "population_generale"),
            prevision=prevision,
            niveaux_a_publier=(("vigilance", "alerte") if etat.get("publier", True)
                               else ()))
    except ErreurContrat as e:
        parent = _tracer(
            conn, etat, "Recommandeur-Citoyen", "Bulletin refusé",
            "emettre_recommandation", {"cible": cible(etat)}, {"erreur": str(e)},
            f"Le contrat de données interdit ce bulletin : {e}", statut="echec",
            duree_ms=int((time.monotonic() - debut) * 1000))
        # Le drapeau est posé MÊME en cas de refus : sans cela, le superviseur
        # renverrait indéfiniment vers le Recommandeur.
        return {"bulletin": None, "parent_id": parent, "bulletin_fait": True,
                "journal": [f"Recommandeur : refus — {e}"]}

    bulletin = resultat["bulletin"]
    if etat.get("degradation"):
        bulletin["message"] = f"{bulletin['message']} {etat['degradation']}"
        bulletin["message_modele"] = f"{bulletin['message_modele']} {etat['degradation']}"

    niveau = (bulletin.get("niveau_referentiel") or {}).get("libelle") or "sans niveau"
    justification = (f"Bulletin « {niveau} » ({bulletin['type_alerte']}), "
                     f"{len(bulletin['conseils'])} conseil(s). {resultat['raison']}")
    if bulletin["non_calibre"]:
        justification += (" Capteur non calibré : aucun conseil sanitaire, mention "
                          "« non calibré » obligatoire dans le message.")

    parent = _tracer(
        conn, etat, "Recommandeur-Citoyen", "Production du bulletin citoyen",
        "emettre_recommandation",
        {"cible": cible(etat), "public": etat.get("public"),
         "referentiel": etat.get("referentiel")},
        {"type_alerte": bulletin["type_alerte"], "niveau": bulletin["niveau_alerte"],
         "non_calibre": bulletin["non_calibre"], "publiee": resultat["publiee"],
         "message": bulletin["message"]},
        justification, duree_ms=int((time.monotonic() - debut) * 1000))

    sortie = {"bulletin": bulletin, "parent_id": parent, "bulletin_fait": True,
              "journal": [f"Recommandeur : {justification}"]}
    if resultat["alerte"]:
        sortie["alertes"] = [resultat["alerte"]]
    return sortie
