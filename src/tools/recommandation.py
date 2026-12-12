# -*- coding: utf-8 -*-
"""
Moteur de recommandations, pour l'agent Recommandeur-Citoyen.

BUT : transformer un résultat technique (une valeur, un seuil, une prévision) en un
message compréhensible, sans jamais dire plus que ce que les données permettent.

RÉFÉRENTIELS, vérifiés le 11 décembre 2026 avant d'être figés :
  - EPA, indice de qualité de l'air (AQI) pour le PM2.5, RÉVISION DE 2024 : la borne
    bon/modéré est passée à 9,0 µg/m³, et les bornes hautes de 150,4 et 250,4 à
    125,4 et 225,4. Utiliser l'ancienne table surestimerait la qualité de l'air.
  - OMS, lignes directrices mondiales de 2021 : valeur guide de 15 µg/m³ sur 24 h,
    paliers supérieurs reprenant les cibles intermédiaires 4 à 1.
Sources et numéros de version dans config/regles_recommandation.json, à citer dans
le rapport.

PRÉCAUTION DE MÉTHODE, à ne pas passer sous silence : ces bornes portent sur des
MOYENNES SUR 24 HEURES, alors que nos mesures sont horaires. Le module applique donc
le NowCast de l'EPA — moyenne pondérée des 12 dernières heures, qui privilégie les
heures récentes — comme le fait AirNow pour publier un niveau à partir de données
horaires. Sans historique suffisant, la valeur horaire brute sert de repli et la
sortie le signale dans `methode_valeur`.

LE CONTRAT DE DONNÉES PRIME SUR LE RÉFÉRENTIEL :
  - capteur calibré     -> niveau sanitaire et conseils, type d'alerte 'sanitaire' ;
  - capteur non calibré -> AUCUN conseil sanitaire, type 'anomalie_locale', mention
                           « non calibré », niveau plafonné à 'vigilance' ;
  - capteur 'peu_fiable' ou 'exclu' -> le message le dit explicitement.

RÔLE DU LLM : reformuler, rien d'autre. Il ne choisit pas le niveau, ne calcule rien
et n'a pas le droit d'introduire un chiffre. La sortie est vérifiée ; au moindre
doute, le texte modèle est conservé.
"""

import json
import os

import pandas as pd

from .db import ErreurContrat
from .alertes import emettre_alerte
from .mesures import decrire_capteur, lire_fusion, lire_mesures

CHEMIN_REGLES = os.path.join("config", "regles_recommandation.json")

# NowCast de l'EPA : 12 heures, poids plancher de 0,5.
NOWCAST_HEURES = 12
NOWCAST_POIDS_MIN = 0.5

_CACHE = {}


# ---------------------------------------------------------------- règles
def charger_regles(chemin=None, recharger=False):
    """Charge le fichier de règles de recommandation.

    Entrée  : chemin (str, optionnel) — par défaut config/regles_recommandation.json.
              recharger (bool) — ignorer le cache, utile après modification du fichier.
    Sortie  : dict complet du fichier de règles.
    Erreur  : ErreurContrat si le fichier est absent ou illisible.

    POURQUOI un fichier et non du code : les seuils et les conseils doivent pouvoir
    être relus, discutés et corrigés par les deux membres du binôme sans toucher au
    Python, et cités tels quels dans le rapport.
    """
    chemin = chemin or CHEMIN_REGLES
    if recharger or chemin not in _CACHE:
        if not os.path.exists(chemin):
            raise ErreurContrat(f"Fichier de règles absent : {chemin}.")
        try:
            with open(chemin, encoding="utf-8") as f:
                _CACHE[chemin] = json.load(f)
        except json.JSONDecodeError as e:
            raise ErreurContrat(f"{chemin} illisible : {e}")
    return _CACHE[chemin]


def referentiels_disponibles(chemin=None):
    """Liste les référentiels de niveaux disponibles : ('epa', 'oms')."""
    return tuple(charger_regles(chemin)["referentiels"])


def nowcast(serie):
    """Calcule le NowCast de l'EPA à partir d'une série horaire.

    Entrée  : serie (Series indexée par ts, valeurs horaires, NaN admis).
    Sortie  : dict {valeur (float ou None), methode (str), heures_utilisees (int)}.

    MÉTHODE : sur les 12 dernières heures, w = 1 - (max - min) / max, borné à 0,5 ;
    la moyenne est pondérée par w^i, i croissant vers le passé. Les heures manquantes
    sont simplement absentes du calcul — aucune imputation. Au moins 2 des 3 dernières
    heures doivent être présentes, comme le prévoit la méthode de l'EPA ; sinon la
    fonction renvoie la dernière valeur horaire et le dit.

    POURQUOI : les bornes de l'AQI décrivent une moyenne sur 24 h. Classer une valeur
    horaire brute avec ces bornes exagérerait chaque pic passager.
    """
    if serie is None or len(serie) == 0:
        return {"valeur": None, "methode": "aucune_donnee", "heures_utilisees": 0}

    recentes = serie.tail(NOWCAST_HEURES).astype(float)
    valides = recentes.dropna()
    derniere = valides.iloc[-1] if not valides.empty else None

    # Règle de l'EPA : au moins deux des trois dernières heures.
    if recentes.tail(3).notna().sum() < 2 or len(valides) < 3:
        if derniere is None:
            return {"valeur": None, "methode": "aucune_donnee", "heures_utilisees": 0}
        return {"valeur": float(derniere), "methode": "valeur_horaire_brute",
                "heures_utilisees": int(len(valides))}

    maxi, mini = float(valides.max()), float(valides.min())
    poids = 1.0 - (maxi - mini) / maxi if maxi > 0 else 1.0
    poids = max(poids, NOWCAST_POIDS_MIN)

    # i = 0 pour l'heure la plus récente, croissant vers le passé.
    ordre = valides.iloc[::-1]
    coefs = pd.Series([poids ** i for i in range(len(ordre))], index=ordre.index)
    valeur = float((ordre * coefs).sum() / coefs.sum())
    return {"valeur": round(valeur, 2), "methode": "nowcast_epa",
            "heures_utilisees": int(len(valides))}


def niveau_pour(valeur, referentiel="epa", chemin=None):
    """Classe une concentration de PM2.5 dans le référentiel choisi.

    Entrée  : valeur (float) — concentration en µg/m³, déjà agrégée si nécessaire.
              referentiel (str) — 'epa' (défaut) ou 'oms'.
              chemin (str, optionnel) — autre fichier de règles.
    Sortie  : dict
                code ('bon' | 'modere' | 'mauvais_sensibles' | 'mauvais' |
                      'tres_mauvais' | 'dangereux'),
                libelle, couleur, bornes [bas, haut], aqi [bas, haut] ou None,
                indice_aqi (int ou None, interpolé pour l'EPA),
                referentiel, source, version_bornes.
    Erreur  : ErreurContrat si le référentiel est inconnu ou la valeur inutilisable.

    MÉTHODE : au-dessus de la dernière borne, le niveau le plus grave est retenu —
    une valeur hors échelle reste une valeur dangereuse, pas une valeur inconnue.
    """
    regles = charger_regles(chemin)
    if referentiel not in regles["referentiels"]:
        raise ErreurContrat(
            f"Référentiel « {referentiel} » inconnu. Disponibles : "
            f"{', '.join(regles['referentiels'])}.")
    if valeur is None or pd.isna(valeur):
        raise ErreurContrat("Aucune valeur à classer : la mesure est manquante.")
    valeur = float(valeur)
    if valeur < 0:
        raise ErreurContrat(f"Concentration négative impossible : {valeur}.")

    ref = regles["referentiels"][referentiel]
    niveaux = ref["niveaux"]
    choisi = niveaux[-1]
    for n in niveaux:
        if valeur <= n["pm25"][1]:
            choisi = n
            break

    return {"code": choisi["code"], "libelle": choisi["libelle"],
            "couleur": choisi.get("couleur"), "bornes": choisi["pm25"],
            "aqi": choisi.get("aqi"),
            "indice_aqi": _indice_aqi(valeur, choisi),
            "referentiel": referentiel, "source": ref["source"],
            "version_bornes": ref["version_bornes"]}


def _indice_aqi(valeur, niveau):
    """Interpole l'indice AQI dans sa tranche, selon la formule de l'EPA (interne)."""
    if not niveau.get("aqi"):
        return None
    c_bas, c_haut = niveau["pm25"]
    i_bas, i_haut = niveau["aqi"]
    if valeur >= c_haut:
        return int(i_haut)
    if c_haut == c_bas:
        return int(i_bas)
    return int(round((i_haut - i_bas) / (c_haut - c_bas) * (valeur - c_bas) + i_bas))


# ---------------------------------------------------------------- recommandation
def recommander(conn, code=None, zone=None, ts=None, referentiel="epa",
                public="population_generale", prevision=None, reformuler=False,
                chemin_regles=None, methode_fusion="poids_adaptatifs"):
    """Produit un bulletin lisible pour un capteur ou une zone.

    Entrée  : conn — connexion.
              code (str, optionnel) — capteur concerné.
              zone (str, optionnel) — zone fusionnée. Fournir exactement l'un des deux.
              ts (optionnel) — heure du bulletin ; dernière heure disponible si absent.
              referentiel (str) — 'epa' ou 'oms'.
              public (str) — 'population_generale' ou 'personnes_sensibles'.
              prevision (dict, optionnel) — {'horizon_h': int, 'valeur_prevue': float}
                   pour mentionner la prévision dans le message.
              reformuler (bool) — tenter la reformulation par le LLM local.
              chemin_regles (str, optionnel) — autre fichier de règles.
    Sortie  : dict
                statut ('ok' | 'sans_donnees'),
                type_alerte ('sanitaire' | 'anomalie_locale'),
                niveau_referentiel (dict de niveau_pour, ou None si non calibré),
                niveau_alerte ('info' | 'vigilance' | 'alerte'),
                valeur, valeur_brute, methode_valeur, seuil,
                conseils (liste de str ; VIDE sur données non calibrées),
                depasse_seuil_local (bool, seulement en régime non calibré :
                    vrai si la valeur atteint le p99 du site),
                masque (bool ou None), fenetres (str ou None),
                message_modele (str, toujours présent),
                message (str, reformulé si possible, sinon identique au modèle),
                reformule (bool), raison_reformulation (str),
                non_calibre (bool), fiabilite, mention_fiabilite (str ou None),
                lieu, ts, referentiel, source, version_bornes.
    Erreur  : ErreurContrat si ni code ni zone, les deux, ou si `public` est inconnu ;
              CapteurInconnu si le code est inconnu.

    POURQUOI aucun conseil sanitaire sur un capteur non calibré : le conseil découle
    du NIVEAU, et le niveau découle d'une valeur absolue que rien ne confirme sans
    station de référence. Le bulletin situe alors la valeur par rapport au seuil
    propre au site — inhabituelle ou ordinaire — et dit pourquoi on ne peut pas en
    dire plus. Le niveau d'alerte ne monte à 'vigilance' que si le site sort
    réellement de ses habitudes.

    >>> with connexion(lecture_seule=True) as conn:                   # doctest: +SKIP
    ...     r = recommander(conn, zone="los_angeles")
    ...     print(r["niveau_referentiel"]["libelle"], "-", r["message"])
    """
    if (code is None) == (zone is None):
        raise ErreurContrat("Fournir soit code (un capteur), soit zone (une série fusionnée).")
    regles = charger_regles(chemin_regles)
    if public not in ("population_generale", "personnes_sensibles"):
        raise ErreurContrat(
            "public doit valoir 'population_generale' ou 'personnes_sensibles'.")

    modeles = regles["modeles_texte"]
    unite = regles["unite"]

    # --- contexte : capteur ou zone
    if code is not None:
        fiche = decrire_capteur(conn, code)
        lieu, non_calibre = fiche["nom"], not fiche["calibrable"]
        fiabilite, seuil = fiche["fiabilite"], fiche["seuil_local"]
        serie = lire_mesures(conn, code, fin=ts)["valeur"]
    else:
        fiche, lieu, non_calibre = None, zone.replace("_", " ").title(), False
        fiabilite, seuil = "fiable", None
        serie = lire_fusion(conn, zone, methode_fusion, fin=ts)["valeur"]

    mention_fiabilite = None
    if fiabilite == "exclu":
        mention_fiabilite = modeles["mention_fiabilite_exclu"].format(
            trous_pct=_pct(fiche))
    elif fiabilite == "peu_fiable":
        mention_fiabilite = modeles["mention_fiabilite_peu_fiable"].format(
            trous_pct=_pct(fiche))

    agrege = nowcast(serie)
    if agrege["valeur"] is None:
        # POURQUOI ne pas remonter plus loin dans le passé : un bulletin porte sur
        # l'air MAINTENANT. Publier la dernière valeur connue d'un capteur muet
        # depuis des mois serait une information fausse. On dit donc qu'on ne sait
        # pas, en précisant depuis quand — ce qui est exploitable par l'agent.
        valides_anciennes = serie.dropna()
        if valides_anciennes.empty:
            message = (f"Aucune mesure disponible pour {lieu} : aucun bulletin ne "
                       f"peut être produit.")
        else:
            derniere = valides_anciennes.index[-1]
            message = (f"Aucune mesure récente pour {lieu} : la dernière remonte au "
                       f"{derniere:%d/%m/%Y à %Hh} (UTC). Aucun bulletin ne peut être "
                       f"produit sur l'air actuel.")
        if mention_fiabilite:
            message = f"{message} {mention_fiabilite}"
        return {"statut": "sans_donnees",
                # Le type d'alerte dépend du capteur, pas de la disponibilité des
                # données : il reste donc renseigné, pour que la sortie soit uniforme.
                "type_alerte": "anomalie_locale" if non_calibre else "sanitaire",
                "niveau_referentiel": None, "niveau_alerte": "info",
                "valeur": None, "valeur_brute": None,
                "methode_valeur": agrege["methode"], "seuil": seuil,
                "conseils": [], "masque": None, "fenetres": None,
                "message_modele": message, "message": message,
                "reformule": False, "raison_reformulation": "Aucune donnée à reformuler.",
                "non_calibre": non_calibre, "fiabilite": fiabilite,
                "mention_fiabilite": mention_fiabilite, "lieu": lieu,
                "ts": valides_anciennes.index[-1] if not valides_anciennes.empty else None,
                "referentiel": referentiel, "source": None, "version_bornes": None}

    valeur = agrege["valeur"]
    valides = serie.dropna()
    valeur_brute = float(valides.iloc[-1])
    horodatage = valides.index[-1]
    mention_methode = ("" if agrege["methode"] == "nowcast_epa"
                       else ", valeur horaire brute")

    # --- régime non calibré : information locale, sans conseil sanitaire
    if non_calibre:
        # La valeur dépasse-t-elle le seuil propre au site ?
        # POURQUOI ce test : en version 1.0 des règles, tout bulletin de capteur non
        # calibré annonçait « valeur inhabituelle » et un niveau 'vigilance', même à
        # 12 µg/m³ contre un p99 de 61,7. C'était la même sur-alerte que celle
        # corrigée au niveau des alertes, restée dans le texte du bulletin. Un
        # message qui crie à l'anomalie neuf fois sur dix ne sera plus lu.
        au_dessus = seuil is not None and valeur_brute >= seuil
        modele = (modeles["anomalie_locale"] if au_dessus
                  else modeles["anomalie_locale_sous_seuil"])
        message_modele = modele.format(
            lieu=lieu, valeur=f"{valeur_brute:.1f}", unite=unite,
            seuil=f"{seuil:.1f}" if seuil is not None else "—",
            mention_non_calibre=modeles["mention_non_calibre"])
        if mention_fiabilite:
            message_modele = f"{message_modele} {mention_fiabilite}"
        resultat = {
            "statut": "ok", "type_alerte": "anomalie_locale",
            "niveau_referentiel": None,
            # 'vigilance' seulement quand le site sort de ses propres habitudes.
            # Le plafond du contrat reste 'vigilance' : jamais 'alerte' sans référence.
            "niveau_alerte": "vigilance" if au_dessus else "info",
            "depasse_seuil_local": bool(au_dessus),
            "valeur": valeur_brute, "valeur_brute": valeur_brute,
            "methode_valeur": "valeur_horaire_brute", "seuil": seuil,
            # Volontairement vide : aucun conseil sanitaire sans référence.
            "conseils": [], "masque": None, "fenetres": None,
            "message_modele": message_modele, "non_calibre": True,
            "fiabilite": fiabilite, "mention_fiabilite": mention_fiabilite,
            "lieu": lieu, "ts": horodatage, "referentiel": referentiel,
            "source": None, "version_bornes": None}
        return _finir(resultat, regles, reformuler)

    # --- régime calibré : niveau du référentiel et conseils
    niveau = niveau_pour(valeur, referentiel, chemin_regles)
    conseils_niveau = regles["conseils"][niveau["code"]]
    conseils = list(conseils_niveau[public])

    if prevision and prevision.get("valeur_prevue") is not None:
        message_modele = modeles["sanitaire_avec_prevision"].format(
            lieu=lieu, libelle_niveau=niveau["libelle"], valeur=f"{valeur:.1f}",
            unite=unite, mention_methode=mention_methode,
            resume=conseils_niveau["resume"], conseil_general=conseils[0],
            horizon_h=prevision.get("horizon_h", "?"),
            valeur_prevue=f"{float(prevision['valeur_prevue']):.1f}")
    else:
        message_modele = modeles["sanitaire"].format(
            lieu=lieu, libelle_niveau=niveau["libelle"], valeur=f"{valeur:.1f}",
            unite=unite, mention_methode=mention_methode,
            resume=conseils_niveau["resume"], conseil_general=conseils[0])
    if mention_fiabilite:
        message_modele = f"{message_modele} {mention_fiabilite}"

    resultat = {
        "statut": "ok", "type_alerte": "sanitaire",
        "niveau_referentiel": niveau,
        "niveau_alerte": _niveau_alerte(niveau["code"]),
        "valeur": valeur, "valeur_brute": valeur_brute,
        "methode_valeur": agrege["methode"], "seuil": None,
        "conseils": conseils, "masque": conseils_niveau.get("masque"),
        "fenetres": conseils_niveau.get("fenetres"),
        "message_modele": message_modele, "non_calibre": False,
        "fiabilite": fiabilite, "mention_fiabilite": mention_fiabilite,
        "lieu": lieu, "ts": horodatage, "referentiel": referentiel,
        "source": niveau["source"], "version_bornes": niveau["version_bornes"]}
    return _finir(resultat, regles, reformuler)


def _finir(resultat, regles, reformuler):
    """Ajoute le message final, reformulé ou non (usage interne)."""
    if not reformuler:
        resultat["message"] = resultat["message_modele"]
        resultat["reformule"] = False
        resultat["raison_reformulation"] = "Reformulation non demandée."
        return resultat
    texte, raison = reformuler_message(resultat["message_modele"], regles=regles)
    resultat["message"] = texte or resultat["message_modele"]
    resultat["reformule"] = texte is not None
    resultat["raison_reformulation"] = raison
    return resultat


def _niveau_alerte(code_niveau):
    """Traduit un niveau du référentiel en niveau d'alerte de la base (interne)."""
    if code_niveau in ("bon", "modere"):
        return "info"
    if code_niveau == "mauvais_sensibles":
        return "vigilance"
    return "alerte"


def _pct(fiche):
    """Taux de trous d'un capteur, formaté (usage interne)."""
    if not fiche or fiche.get("trous_pct") is None:
        return "?"
    return f"{float(fiche['trous_pct']):.0f}"


# ---------------------------------------------------------------- reformulation
def reformuler_message(texte, regles=None, session=None, chemin_regles=None):
    """Fait reformuler un message par le LLM local (Ollama), avec repli automatique.

    Entrée  : texte (str) — le message modèle, qui fait foi.
              regles (dict, optionnel) — règles déjà chargées.
              session (optionnel) — objet avec .post(url, json, timeout) ; `requests`
                   par défaut. Sert aussi aux tests.
              chemin_regles (str, optionnel).
    Sortie  : tuple (texte_reformule ou None, raison (str)).
              None signifie « garder le texte modèle », et la raison dit pourquoi.

    GARDE-FOUS, appliqués dans cet ordre :
      1. reformulation désactivée dans le fichier de règles -> repli ;
      2. Ollama injoignable, en erreur ou trop lent -> repli ;
      3. réponse vide, ou longue de plus du double du texte d'origine -> repli ;
      4. la reformulation contient un NOMBRE absent du texte d'origine -> repli ;
      5. une mention d'incertitude du texte d'origine a disparu -> repli.

    POURQUOI vérifier les chiffres : un LLM qui « arrondit » 58,3 en 60, ou qui ajoute
    un seuil de son cru, transformerait un bulletin en information fausse. Le modèle
    n'a le droit de reformuler que des mots.
    """
    regles = regles or charger_regles(chemin_regles)
    config = regles.get("reformulation_llm", {})
    if not config.get("actif"):
        return None, "Reformulation désactivée dans le fichier de règles."

    if session is None:  # pragma: no cover - évité dans les tests
        try:
            import requests as session
        except ImportError:
            return None, "Bibliothèque requests absente : texte modèle conservé."

    # L'environnement a le dernier mot sur le fichier de règles : en local Ollama
    # écoute sur la machine, dans docker compose c'est le service « ollama ».
    # Figer l'adresse dans le JSON obligerait à modifier un fichier versionné
    # pour changer de déploiement.
    url = os.environ.get("OLLAMA_URL") or config.get(
        "url", "http://localhost:11434/api/generate")
    modele = os.environ.get("OLLAMA_MODELE") or config.get("modele", "llama3.2")

    invite = (f"{config.get('consigne_systeme', '')}\n\n"
              f"Texte à reformuler :\n{texte}")
    try:
        rep = session.post(
            url,
            json={"model": modele, "prompt": invite,
                  "stream": False,
                  "options": {"temperature": config.get("temperature", 0.2)}},
            timeout=config.get("delai_max_s", 20))
        code_http = getattr(rep, "status_code", None)
        if code_http is not None and code_http >= 400:
            return None, f"Ollama a répondu HTTP {code_http} : texte modèle conservé."
        propose = ((rep.json() or {}).get("response") or "").strip()
    except Exception as e:
        return None, (f"Ollama indisponible ({type(e).__name__}) : texte modèle "
                      f"conservé.")

    if not propose:
        return None, "Ollama a renvoyé une réponse vide : texte modèle conservé."
    if len(propose) > 2 * len(texte) + 80:
        return None, "Reformulation anormalement longue : texte modèle conservé."

    inventes = _nombres(propose) - _nombres(texte)
    if inventes:
        return None, (f"Reformulation rejetée : chiffre(s) absent(s) du texte "
                      f"d'origine ({', '.join(sorted(inventes))}).")

    for mention in ("NON CALIBR", "non calibr"):
        if mention.lower() in texte.lower() and "calibr" not in propose.lower():
            return None, ("Reformulation rejetée : la mention d'absence de "
                          "calibration a disparu.")
    return propose, f"Reformulé par {modele}, chiffres vérifiés."


def _nombres(texte):
    """Ensemble des nombres présents dans un texte, normalisés (usage interne)."""
    import re
    trouves = set()
    for brut in re.findall(r"\d+(?:[.,]\d+)?", texte or ""):
        trouves.add(f"{float(brut.replace(',', '.')):g}")
    return trouves


# ---------------------------------------------------------------- écriture
def emettre_recommandation(conn, code=None, zone=None, ts=None, referentiel="epa",
                           public="population_generale", prevision=None,
                           reformuler=False, chemin_regles=None,
                           niveaux_a_publier=("vigilance", "alerte")):
    """Produit un bulletin et l'enregistre comme alerte, si son niveau le justifie.

    Entrée  : mêmes paramètres que recommander(), plus
              niveaux_a_publier (tuple) — niveaux d'alerte donnant lieu à écriture ;
                   par défaut, on ne publie pas les bulletins 'info'.
    Sortie  : dict
                bulletin (la sortie complète de recommander()),
                publiee (bool), alerte (dict de l'alerte écrite, ou None),
                raison (str).
    Erreur  : celles de recommander() et de emettre_alerte(), notamment ErreurContrat
              si une alerte sanitaire était tentée sur des données non calibrées —
              ce que ce module ne fait jamais, puisqu'il choisit lui-même le type.

    POURQUOI ne pas tout publier : un bulletin « Bon » est une information de
    dashboard, pas une alerte. Inonder la table d'alertes rendrait les vraies
    invisibles — c'est exactement l'écueil des 3 475 alertes marocaines initiales.

    >>> with connexion() as conn:                                     # doctest: +SKIP
    ...     emettre_recommandation(conn, zone="los_angeles")
    """
    bulletin = recommander(conn, code=code, zone=zone, ts=ts, referentiel=referentiel,
                           public=public, prevision=prevision, reformuler=reformuler,
                           chemin_regles=chemin_regles)

    if bulletin["statut"] != "ok":
        return {"bulletin": bulletin, "publiee": False, "alerte": None,
                "raison": "Aucune donnée : rien à publier."}
    if bulletin["niveau_alerte"] not in niveaux_a_publier:
        return {"bulletin": bulletin, "publiee": False, "alerte": None,
                "raison": (f"Niveau « {bulletin['niveau_alerte']} » non publié "
                           f"(niveaux publiés : {', '.join(niveaux_a_publier)}).")}

    alerte = emettre_alerte(
        conn, type=bulletin["type_alerte"], message=bulletin["message"],
        niveau=bulletin["niveau_alerte"], code=code, zone=zone,
        valeur=bulletin["valeur_brute"], seuil=bulletin["seuil"],
        horizon_h=(prevision or {}).get("horizon_h"),
        recommandation=" ".join(bulletin["conseils"]) or None,
        ts_emission=bulletin["ts"])
    return {"bulletin": bulletin, "publiee": not alerte.get("deja_presente", False),
            "alerte": alerte,
            "raison": ("Alerte déjà présente, rien n'a été ajouté."
                       if alerte.get("deja_presente") else "Alerte enregistrée.")}
