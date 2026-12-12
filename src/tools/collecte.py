# -*- coding: utf-8 -*-
"""
Outils de collecte, pour l'agent Collecteur-Capteurs.

Quatre fonctions :
    verifier_disponibilite  — le capteur répond-il, et depuis quand est-il muet ?
    detecter_trous          — où sont les heures manquantes, et en quels blocs ?
    collecter_mesures       — appel OpenAQ avec un nombre d'essais LIMITÉ.
    rejouer_flux            — relecture de l'historique heure par heure, pour
                              simuler un flux temps réel sans toucher au réseau.

POURQUOI un nombre d'essais limité : l'API OpenAQ autorise 60 requêtes par minute et
2 000 par heure. Un agent qui réessaie sans limite épuiserait le quota et bloquerait
tout le projet. collecter_mesures() s'arrête donc après `essais` tentatives et le dit
dans sa sortie, au lieu de boucler.

POURQUOI un rejeu simulé : la démonstration doit être reproductible et ne pas dépendre
du réseau ni de l'état de l'API le jour de la soutenance. rejouer_flux() lit les
données déjà en base et les restitue comme si elles arrivaient maintenant.
"""

import os
import time

import pandas as pd

from .db import ErreurContrat, _lignes, _une_ligne
from .mesures import decrire_capteur, lire_mesures

BASE_URL = "https://api.openaq.org/v3"
PARAMETRE_PM25 = 2          # identifiant OpenAQ du PM2.5
PAUSE_ENTRE_APPELS = 1.1    # secondes : tient la limite de 60 requêtes/minute


def verifier_disponibilite(conn, code, maintenant=None, silence_max_h=24):
    """Dit si un capteur donne encore des mesures, et depuis combien de temps il se tait.

    Entrée  : conn — connexion.
              code (str) — code du capteur.
              maintenant (optionnel) — instant de référence ; dernière mesure connue
                   de la base si absent (utile pour rejouer un scénario passé).
              silence_max_h (int) — au-delà de ce silence, le capteur est 'muet'.
    Sortie  : dict
                code, statut ('actif' | 'muet' | 'exclu' | 'sans_donnees'),
                raison (str, toujours renseignée),
                derniere_mesure (datetime ou None), silence_h (float ou None),
                fiabilite, calibrable, trous_pct.
    Erreur  : CapteurInconnu si le code est inconnu.

    POURQUOI renvoyer un statut et une raison, et non un simple booléen : c'est la
    raison qui permet à l'agent d'expliquer sa décision dans decisions_agents.
    """
    fiche = decrire_capteur(conn, code)
    base = {"code": code, "fiabilite": fiche["fiabilite"],
            "calibrable": fiche["calibrable"], "trous_pct": fiche["trous_pct"]}

    derniere = _une_ligne(conn, """
        SELECT max(m.ts) AS ts
          FROM mesures_nettoyees m JOIN capteurs c ON c.id = m.capteur_id
         WHERE c.code = %(code)s AND m.valeur IS NOT NULL
    """, {"code": code})["ts"]

    if derniere is None:
        return dict(base, statut="sans_donnees", derniere_mesure=None, silence_h=None,
                    raison="Aucune mesure valide en base pour ce capteur.")

    reference = pd.Timestamp(maintenant) if maintenant is not None else pd.Timestamp(derniere)
    if reference.tz is None:
        reference = reference.tz_localize("UTC")
    silence_h = (reference - pd.Timestamp(derniere)).total_seconds() / 3600.0

    if fiche["fiabilite"] == "exclu":
        return dict(base, statut="exclu", derniere_mesure=derniere,
                    silence_h=round(silence_h, 1),
                    raison=(f"Capteur écarté : {fiche['trous_pct']} % de trous. "
                            f"Ses mesures restent lisibles, mais il ne doit alimenter "
                            f"ni anomalie ni alerte."))
    if silence_h > silence_max_h:
        return dict(base, statut="muet", derniere_mesure=derniere,
                    silence_h=round(silence_h, 1),
                    raison=(f"Aucune mesure depuis {silence_h:.0f} h "
                            f"(seuil de silence : {silence_max_h} h)."))
    return dict(base, statut="actif", derniere_mesure=derniere,
                silence_h=round(silence_h, 1),
                raison=f"Dernière mesure il y a {silence_h:.1f} h.")


def detecter_trous(conn, code, debut=None, fin=None, bloc_min_h=1):
    """Localise les heures manquantes d'un capteur, regroupées en blocs continus.

    Entrée  : conn — connexion.
              code (str) — code du capteur.
              debut, fin (optionnels) — bornes incluses, en UTC.
              bloc_min_h (int) — ne retenir que les blocs d'au moins N heures.
    Sortie  : dict
                code, heures_attendues, heures_valides, heures_manquantes,
                trous_pct (float), n_blocs (int),
                blocs (DataFrame : debut, fin, duree_h), le plus long d'abord.
    Erreur  : CapteurInconnu si le code est inconnu.

    MÉTHODE : la grille horaire est déjà complète en base (l'ETL aligne chaque capteur
    sur une grille UTC et laisse les trous à NULL). Il suffit donc de repérer les
    valeurs NULL et de les regrouper en séquences consécutives.

    POURQUOI distinguer les blocs d'un simple pourcentage : 10 % de trous dispersés
    n'ont pas le même effet que 10 % en une seule coupure de trois semaines. La
    prévision, qui utilise des décalages jusqu'à 24 h, est insensible aux premiers et
    totalement bloquée par la seconde.
    """
    serie = lire_mesures(conn, code, debut, fin)["valeur"]
    colonnes = ["debut", "fin", "duree_h"]
    if serie.empty:
        return {"code": code, "heures_attendues": 0, "heures_valides": 0,
                "heures_manquantes": 0, "trous_pct": 0.0, "n_blocs": 0,
                "blocs": pd.DataFrame(columns=colonnes)}

    manquant = serie.isna()
    total, absents = len(serie), int(manquant.sum())

    blocs = []
    if absents:
        # Numérote les séquences consécutives de NaN.
        groupes = (manquant != manquant.shift()).cumsum()[manquant]
        for _, index in serie.index[manquant].to_series().groupby(groupes):
            duree = len(index)
            if duree >= bloc_min_h:
                # .iloc : `index` est une Series d'horodatages, donc index[0]
                # serait interprété comme une étiquette, pas une position.
                # pandas le déprécie et le changera dans une version future.
                blocs.append({"debut": index.iloc[0], "fin": index.iloc[-1],
                              "duree_h": duree})
    table = pd.DataFrame(blocs, columns=colonnes)
    if not table.empty:
        table = table.sort_values("duree_h", ascending=False).reset_index(drop=True)

    return {"code": code, "heures_attendues": total, "heures_valides": total - absents,
            "heures_manquantes": absents,
            "trous_pct": round(100.0 * absents / total, 2),
            "n_blocs": len(table), "blocs": table}


def collecter_mesures(code=None, sensor_id=None, debut=None, fin=None, essais=3,
                      pause=PAUSE_ENTRE_APPELS, session=None, conn=None):
    """Interroge l'API OpenAQ pour les mesures horaires d'un capteur, essais limités.

    Entrée  : code (str, optionnel) — code du capteur ; son sensor_id est alors lu en
                   base, ce qui exige `conn`.
              sensor_id (int, optionnel) — identifiant OpenAQ, à défaut de `code`.
              debut, fin (str ou datetime) — bornes de la demande, en UTC.
              essais (int) — nombre MAXIMUM de tentatives, au moins 1.
              pause (float) — secondes d'attente avant chaque appel (limite d'API).
              session (optionnel) — objet ayant une méthode .get(url, headers, params,
                   timeout) ; `requests` par défaut. Sert aussi aux tests.
              conn (optionnel) — connexion, nécessaire si `code` est fourni.
    Sortie  : dict
                statut ('succes' | 'echec' | 'vide'), raison (str),
                mesures (DataFrame indexé par ts, colonne valeur ; vide si échec),
                n_mesures (int), tentatives (int), sensor_id.
              L'échec n'est JAMAIS une exception : un agent doit pouvoir enchaîner
              sur les autres capteurs et journaliser celui qui a échoué.
    Erreur  : ErreurContrat si ni code ni sensor_id, si `code` est donné sans `conn`,
              si essais < 1, ou si la clé OPENAQ_API_KEY est absente.

    POURQUOI un plafond d'essais : 60 requêtes par minute et 2 000 par heure. Une
    boucle de reprise sans limite épuiserait le quota pour tout le projet. Le code
    HTTP 429 (limite atteinte) consomme donc une tentative, comme les autres erreurs.

    POURQUOI ne pas lever d'exception sur échec : la collecte est la seule étape qui
    dépend d'un service extérieur. Son échec est un événement normal, à tracer, pas
    un bogue qui doit arrêter le cycle de l'agent.
    """
    if essais < 1:
        raise ErreurContrat("essais doit valoir au moins 1.")
    if code is None and sensor_id is None:
        raise ErreurContrat("Fournir code (avec conn) ou sensor_id.")
    if code is not None and sensor_id is None:
        if conn is None:
            raise ErreurContrat("Pour utiliser `code`, fournir aussi `conn`.")
        ligne = _une_ligne(conn, "SELECT sensor_id FROM capteurs WHERE code = %(c)s",
                           {"c": code})
        if ligne is None or ligne["sensor_id"] is None:
            raise ErreurContrat(f"Aucun sensor_id OpenAQ connu pour « {code} ».")
        sensor_id = int(ligne["sensor_id"])

    cle = os.environ.get("OPENAQ_API_KEY")
    if not cle:
        raise ErreurContrat(
            "OPENAQ_API_KEY absente : la renseigner dans le fichier .env à la racine.")

    if session is None:  # pragma: no cover - évité dans les tests
        import requests
        session = requests

    url = f"{BASE_URL}/sensors/{sensor_id}/hours"
    params = {"datetime_from": _iso(debut), "datetime_to": _iso(fin),
              "limit": 1000, "page": 1}
    vide = pd.DataFrame(columns=["valeur"])
    vide.index = pd.DatetimeIndex([], tz="UTC", name="ts")

    derniere_raison = "Aucune tentative effectuée."
    for tentative in range(1, essais + 1):
        try:
            if pause:
                time.sleep(pause)
            rep = session.get(url, headers={"X-API-Key": cle}, params=params, timeout=45)
            code_http = getattr(rep, "status_code", None)
            if code_http == 429:
                derniere_raison = (f"Limite d'API atteinte (HTTP 429) à la tentative "
                                   f"{tentative}/{essais}.")
                continue
            if code_http is not None and code_http >= 400:
                derniere_raison = (f"HTTP {code_http} à la tentative "
                                   f"{tentative}/{essais}.")
                continue
            lignes = (rep.json() or {}).get("results", []) or []
        except Exception as e:
            derniere_raison = (f"{type(e).__name__} à la tentative "
                               f"{tentative}/{essais} : {e}")
            continue

        mesures = _en_mesures(lignes)
        if mesures.empty:
            return {"statut": "vide", "raison": "L'API a répondu sans aucune mesure "
                                                "sur cette période.",
                    "mesures": vide, "n_mesures": 0, "tentatives": tentative,
                    "sensor_id": sensor_id}
        return {"statut": "succes",
                "raison": f"{len(mesures)} mesures reçues en {tentative} tentative(s).",
                "mesures": mesures, "n_mesures": len(mesures),
                "tentatives": tentative, "sensor_id": sensor_id}

    return {"statut": "echec",
            "raison": f"Abandon après {essais} tentative(s). {derniere_raison}",
            "mesures": vide, "n_mesures": 0, "tentatives": essais,
            "sensor_id": sensor_id}


def rejouer_flux(conn, code=None, zone=None, debut=None, fin=None, pas_h=1,
                 methode_fusion="poids_adaptatifs"):
    """Rejoue l'historique heure par heure, comme si les mesures arrivaient maintenant.

    Entrée  : conn — connexion.
              code (str, optionnel) — capteur à rejouer.
              zone (str, optionnel) — série fusionnée à rejouer.
                   Fournir exactement l'un des deux.
              debut, fin (optionnels) — bornes du rejeu, en UTC.
              pas_h (int) — nombre d'heures livrées à chaque pas, au moins 1.
    Sortie  : générateur de dict, un par pas
                ts (Timestamp de l'heure courante du rejeu),
                valeur (float ou None si l'heure est un trou),
                fenetre (DataFrame de tout l'historique jusqu'à ts, trous compris),
                indice (int, numéro du pas), reste (int, pas restants).
    Erreur  : ErreurContrat si ni code ni zone, les deux, ou pas_h < 1.

    POURQUOI `fenetre` contient tout le passé jusqu'à ts : les outils d'anomalie et de
    prévision ont besoin de 24 h d'historique. Livrer la seule valeur courante
    obligerait l'agent à rouvrir la base à chaque pas.

    POURQUOI aucun trou n'est comblé : le rejeu doit reproduire la réalité, y compris
    les coupures de capteur. C'est ainsi qu'on vérifie que l'agent sait les gérer.

    >>> with connexion(lecture_seule=True) as conn:                  # doctest: +SKIP
    ...     for pas in rejouer_flux(conn, zone="los_angeles",
    ...                             debut="2026-12-01", fin="2026-12-02"):
    ...         print(pas["ts"], pas["valeur"])
    """
    if (code is None) == (zone is None):
        raise ErreurContrat("Fournir soit code (un capteur), soit zone (une série fusionnée).")
    if pas_h < 1:
        raise ErreurContrat("pas_h doit valoir au moins 1.")

    if code is not None:
        serie = lire_mesures(conn, code, debut, fin)["valeur"]
    else:
        from .mesures import lire_fusion
        serie = lire_fusion(conn, zone, methode_fusion, debut, fin)["valeur"]

    instants = list(serie.index)[::pas_h]
    total = len(instants)
    for i, ts in enumerate(instants):
        valeur = serie.loc[ts]
        yield {"ts": ts,
               "valeur": None if pd.isna(valeur) else float(valeur),
               "fenetre": serie.loc[:ts].to_frame("valeur"),
               "indice": i,
               "reste": total - i - 1}


def _iso(valeur):
    """Formate une borne de date pour l'API OpenAQ (usage interne)."""
    if valeur is None:
        return None
    ts = pd.Timestamp(valeur)
    if ts.tz is None:
        ts = ts.tz_localize("UTC")
    return ts.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")


def _en_mesures(lignes):
    """Transforme la réponse OpenAQ en série horaire (usage interne)."""
    points = []
    for r in lignes:
        periode = (r.get("period") or {}).get("datetimeFrom") or {}
        ts = periode.get("utc") or periode.get("local")
        if ts is None or r.get("value") is None:
            continue
        points.append({"ts": ts, "valeur": float(r["value"])})
    if not points:
        vide = pd.DataFrame(columns=["valeur"])
        vide.index = pd.DatetimeIndex([], tz="UTC", name="ts")
        return vide
    df = pd.DataFrame(points)
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    return df.set_index("ts").sort_index()[["valeur"]]
