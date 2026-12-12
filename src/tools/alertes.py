# -*- coding: utf-8 -*-
"""
Outil « émission d'alerte ».

C'est l'outil le plus sensible du projet : c'est lui qui transforme une mesure en
message adressé à une personne. Il applique donc le contrat de données de façon
stricte (db/CONTRAT_DONNEES.md, section 2) :

  sanitaire        -> données CALIBRÉES uniquement. Affirme un niveau de pollution
                      en valeur absolue, peut justifier une consigne.
  anomalie_locale  -> capteurs NON calibrés. Dit « inhabituel pour ce site », jamais
                      « l'air est mauvais ». Niveau plafonné à 'vigilance', mention
                      « NON CALIBRÉ » ajoutée au message.
  pic_prevu        -> zone calibrée, issu de la prévision.
  panne_capteur    -> supervision technique, les deux familles.

Deux garde-fous se superposent volontairement : la vérification faite ici, qui produit
un message d'erreur utile à l'agent, et la contrainte chk_sanitaire_calibree en base,
qui rend l'erreur impossible même si ce code était contourné.
"""

import pandas as pd

from .db import CapteurExclu, ErreurContrat, SEUIL_SANITAIRE
from .mesures import decrire_capteur

TYPES = ("sanitaire", "anomalie_locale", "pic_prevu", "panne_capteur")
NIVEAUX = ("info", "vigilance", "alerte")

MENTION_NON_CALIBRE = (
    "Capteur bas coût NON CALIBRÉ : niveau indicatif, non confirmé par une "
    "station de référence.")


def emettre_alerte(conn, type, message, niveau=None, code=None, zone=None, ville=None,
                   valeur=None, seuil=None, horizon_h=None, recommandation=None,
                   anomalie_id=None, prevision_id=None, ts_emission=None):
    """Enregistre une alerte dans la table alertes, après vérification du contrat.

    Entrée  : conn — connexion.
              type (str) — 'sanitaire' | 'anomalie_locale' | 'pic_prevu' | 'panne_capteur'.
              message (str) — texte destiné au citoyen, non vide.
              niveau (str, optionnel) — 'info' | 'vigilance' | 'alerte'. Déduit de la
                     valeur si absent ; plafonné à 'vigilance' sur données non calibrées.
              code (str, optionnel) — capteur concerné.
              zone (str, optionnel) — zone concernée. Fournir code, zone, ou les deux.
              ville (str, optionnel) — déduite du capteur si absente.
              valeur, seuil (float, optionnels) — mesure et seuil appliqué.
              horizon_h (int, optionnel) — pour une alerte 'pic_prevu'.
              recommandation (str, optionnel) — conseil ; un texte prudent est
                     fourni par défaut pour les données non calibrées.
              anomalie_id, prevision_id (int, optionnels) — origine, pour la traçabilité.
              ts_emission (optionnel) — horodatage ; now() si absent.
    Sortie  : dict de l'alerte enregistrée (id, type, niveau, message, horizon_h,
              donnees_non_calibrees, ...) et la clé 'deja_presente'. Si une alerte
              identique existait déjà, aucune ligne n'est ajoutée mais la ligne en
              place est renvoyée, avec LES MÊMES CLÉS : l'appelant n'a donc jamais
              à distinguer les deux cas avant de lire un champ.
    Erreur  : ErreurContrat si type ou niveau est inconnu, si le message est vide,
              si ni code ni zone n'est fourni, ou si une alerte 'sanitaire' est
              demandée sur un capteur non calibré ;
              CapteurExclu si le capteur est de fiabilité 'exclu' ;
              CapteurInconnu si le code est inconnu.

    POURQUOI refuser plutôt qu'adapter : une alerte sanitaire sur un capteur non
    calibré affirmerait un niveau de pollution que rien ne permet de confirmer.
    L'agent doit alors choisir explicitement 'anomalie_locale'.

    >>> with connexion() as conn:                                    # doctest: +SKIP
    ...     emettre_alerte(conn, type="anomalie_locale", code="marrakech_mima",
    ...                    message="Valeur inhabituelle pour ce site.", valeur=120.0)
    """
    if type not in TYPES:
        raise ErreurContrat(f"type doit valoir l'un de {TYPES}, reçu « {type} ».")
    if niveau is not None and niveau not in NIVEAUX:
        raise ErreurContrat(f"niveau doit valoir l'un de {NIVEAUX}, reçu « {niveau} ».")
    if not message or not str(message).strip():
        raise ErreurContrat("message est obligatoire : une alerte sans texte est inutilisable.")
    if code is None and zone is None:
        raise ErreurContrat("Fournir au moins code (un capteur) ou zone.")

    fiche = None
    non_calibrees = False
    if code is not None:
        fiche = decrire_capteur(conn, code)
        if fiche["fiabilite"] == "exclu":
            raise CapteurExclu(
                f"Capteur « {code} » de fiabilité 'exclu' ({fiche['trous_pct']} % de "
                f"trous) : aucune alerte ne doit en être tirée.")
        non_calibrees = not fiche["calibrable"]
        ville = ville or fiche["ville"]

    if type == "sanitaire" and non_calibrees:
        raise ErreurContrat(
            f"Alerte 'sanitaire' refusée sur « {code} » : capteur non calibré, le niveau "
            f"absolu ne peut pas être affirmé. Utiliser type='anomalie_locale' avec le "
            f"seuil du site (seuil_local = {fiche['seuil_local']}).")

    message = str(message).strip()
    if non_calibrees and "NON CALIBRÉ" not in message.upper():
        # Mention ajoutée systématiquement : le lecteur du message doit savoir que
        # la valeur n'est pas confirmée, même si l'agent a oublié de le dire.
        message = f"{message} {MENTION_NON_CALIBRE}"

    niveau = _resoudre_niveau(niveau, valeur, non_calibrees, type)
    if recommandation is None:
        recommandation = _recommandation_par_defaut(type, niveau, non_calibrees)

    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO alertes (ts_emission, zone, ville, capteur_id, niveau, type,
                                 message, recommandation, valeur, seuil, horizon_h,
                                 anomalie_id, prevision_id, donnees_non_calibrees)
            SELECT coalesce(%(ts)s::timestamptz, now()), %(zone)s, %(ville)s,
                   c.id, %(niveau)s::niveau_alerte, %(type)s::type_alerte,
                   %(message)s, %(reco)s, %(valeur)s, %(seuil)s, %(horizon)s,
                   %(anomalie_id)s, %(prevision_id)s, %(nc)s
              FROM (SELECT id FROM capteurs WHERE code = %(code)s
                    UNION ALL SELECT NULL WHERE %(code)s::text IS NULL) c
            ON CONFLICT DO NOTHING
            RETURNING id, ts_emission, zone, ville, capteur_id, niveau::text,
                      type::text, message, recommandation, valeur, seuil, horizon_h,
                      donnees_non_calibrees
        """, {"ts": ts_emission, "zone": zone, "ville": ville, "code": code,
              "niveau": niveau, "type": type, "message": message, "reco": recommandation,
              "valeur": valeur, "seuil": seuil, "horizon": horizon_h,
              "anomalie_id": anomalie_id, "prevision_id": prevision_id,
              "nc": non_calibrees})
        ligne = cur.fetchone()
        noms = [d[0] for d in cur.description]
        if ligne is None:
            # ON CONFLICT DO NOTHING : une alerte identique existait déjà. On relit
            # la ligne en place pour renvoyer TOUJOURS les mêmes clés : sinon chaque
            # appelant devrait distinguer les deux cas avant de lire un champ.
            cur.execute("""
                SELECT id, ts_emission, zone, ville, capteur_id, niveau::text,
                       type::text, message, recommandation, valeur, seuil, horizon_h,
                       donnees_non_calibrees
                  FROM alertes
                 WHERE type = %(type)s::type_alerte
                   AND ts_emission = coalesce(%(ts)s::timestamptz, ts_emission)
                   AND anomalie_id IS NOT DISTINCT FROM %(anomalie_id)s
                   AND prevision_id IS NOT DISTINCT FROM %(prevision_id)s
                 ORDER BY id LIMIT 1
            """, {"type": type, "ts": ts_emission, "anomalie_id": anomalie_id,
                  "prevision_id": prevision_id})
            existante = cur.fetchone()
            if existante is None:
                return {"deja_presente": True, "type": type, "niveau": niveau,
                        "message": message,
                        "donnees_non_calibrees": non_calibrees}
            res = dict(zip(noms, existante))
            res["deja_presente"] = True
            return res
    res = dict(zip(noms, ligne))
    res["deja_presente"] = False
    return res


def lire_alertes(conn, zone=None, ville=None, type=None, depuis=None, limite=100):
    """Relit les alertes enregistrées, pour le dashboard ou pour un agent.

    Entrée  : conn — connexion.
              zone, ville, type (str, optionnels) — filtres.
              depuis (optionnel) — ne garder que les alertes émises après cette date.
              limite (int) — nombre maximum de lignes, les plus récentes d'abord.
    Sortie  : DataFrame (colonnes id, ts_emission, zone, ville, capteur, niveau, type,
              message, recommandation, valeur, seuil, horizon_h, statut,
              donnees_non_calibrees). Vide si aucun résultat.
    """
    from .db import _lignes
    lignes = _lignes(conn, """
        SELECT a.id, a.ts_emission, a.zone, a.ville, c.code AS capteur,
               a.niveau::text AS niveau, a.type::text AS type, a.message,
               a.recommandation, a.valeur, a.seuil, a.horizon_h, a.statut,
               a.donnees_non_calibrees
          FROM alertes a LEFT JOIN capteurs c ON c.id = a.capteur_id
         WHERE (%(zone)s::text IS NULL OR a.zone = %(zone)s)
           AND (%(ville)s::text IS NULL OR a.ville = %(ville)s)
           AND (%(type)s::text IS NULL OR a.type::text = %(type)s)
           AND (%(depuis)s::timestamptz IS NULL OR a.ts_emission >= %(depuis)s)
         ORDER BY a.ts_emission DESC, a.id DESC
         LIMIT %(limite)s
    """, {"zone": zone, "ville": ville, "type": type, "depuis": depuis, "limite": limite})
    colonnes = ["id", "ts_emission", "zone", "ville", "capteur", "niveau", "type",
                "message", "recommandation", "valeur", "seuil", "horizon_h", "statut",
                "donnees_non_calibrees"]
    return pd.DataFrame(lignes, columns=colonnes)


def _resoudre_niveau(niveau, valeur, non_calibrees, type):
    """Choisit le niveau d'alerte et le plafonne si besoin (usage interne)."""
    if niveau is None:
        if type == "panne_capteur":
            niveau = "info"
        elif valeur is not None and float(valeur) >= 55:
            niveau = "alerte"
        else:
            niveau = "vigilance"
    if non_calibrees and niveau == "alerte":
        # Plafond volontaire : sans référence, le niveau absolu n'est pas garanti,
        # donc jamais d'alerte de rang maximal sur ces capteurs.
        niveau = "vigilance"
    return niveau


def _recommandation_par_defaut(type, niveau, non_calibrees):
    """Texte de conseil par défaut, prudent sur les données non calibrées (usage interne)."""
    if non_calibrees:
        return ("Épisode probable de poussière ou de pollution locale. Faute de station "
                "de référence, la valeur ne peut pas être confirmée : à recouper avant "
                "toute consigne sanitaire.")
    if type == "pic_prevu":
        return ("Pic annoncé par le modèle de prévision : éviter les efforts intenses "
                "en extérieur.")
    if type == "panne_capteur":
        return "Vérifier le capteur : silence prolongé ou mesures invraisemblables."
    if niveau == "alerte":
        return ("Limiter les activités en extérieur, surtout pour les personnes "
                "sensibles.")
    return ("Situation à surveiller ; les personnes sensibles peuvent réduire les "
            "efforts en extérieur.")


def seuil_sanitaire():
    """Renvoie le seuil sanitaire absolu du projet, en µg/m³ (35,0).

    POURQUOI une fonction : pour que les agents ne recopient pas la constante, et pour
    rappeler qu'elle ne s'applique QU'aux capteurs calibrés.
    """
    return SEUIL_SANITAIRE
