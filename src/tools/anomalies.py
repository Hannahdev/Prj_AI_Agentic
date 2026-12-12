# -*- coding: utf-8 -*-
"""
Outil « détection d'anomalie », avec le régime de seuil propre à chaque capteur.

RÈGLE CENTRALE (db/CONTRAT_DONNEES.md, sections 1 et 4) :

  capteur calibré ou zone fusionnée -> seuil ABSOLU de 35 µg/m³   seuil_origine 'absolu_35'
  capteur non calibré               -> seuil p99 DU SITE          seuil_origine 'p99_site'
  capteur de fiabilité 'exclu'      -> refus explicite (CapteurExclu)

POURQUOI : le seuil absolu hérité de Los Angeles signalait 11 à 18 % des heures sur
les capteurs marocains, soit 3 475 alertes. En comparant chaque capteur non calibré à
son propre historique, on retombe à environ 1 % de ses heures, comme à Los Angeles.

Le détecteur Isolation Forest entraîné sur Los Angeles est conservé comme INFORMATION
(colonnes score, anomalie_iforest) mais ne déclenche rien hors de Los Angeles :
il ne se transfère pas.
"""

import os

import joblib
import pandas as pd

from .db import CapteurExclu, ErreurContrat, SEUIL_SANITAIRE, ZONE_LA
from .calibration import FUSEAUX
from .mesures import decrire_capteur, lire_fusion, lire_mesures

CHEMIN_DETECTEUR = os.path.join("models", "anomaly_detector.pkl")

# Fuseau par ville, pour la variable « heure locale » du détecteur.
FUSEAUX_VILLES = {"Benguerir": "Africa/Casablanca", "Marrakech": "Africa/Casablanca",
                  "Los Angeles": "America/Los_Angeles"}

COLONNES = ["valeur", "seuil", "seuil_origine", "depasse_seuil",
            "score", "anomalie_iforest", "anomalie"]

_CACHE = {}


def _charger_detecteur():
    """Charge models/anomaly_detector.pkl une seule fois (usage interne)."""
    if "det" not in _CACHE:
        if not os.path.exists(CHEMIN_DETECTEUR):
            raise ErreurContrat(
                f"{CHEMIN_DETECTEUR} absent : lancer 07_anomalies_prevision.ipynb.")
        _CACHE["det"] = joblib.load(CHEMIN_DETECTEUR)
    return _CACHE["det"]


def _vide():
    """DataFrame de résultat vide mais complet (usage interne)."""
    df = pd.DataFrame(columns=COLONNES)
    df.index = pd.DatetimeIndex([], tz="UTC", name="ts")
    return df


def detecter_anomalies(conn, code=None, zone=None, debut=None, fin=None,
                       methode_fusion="poids_adaptatifs"):
    """Détecte les heures anormales d'un capteur, ou d'une zone fusionnée.

    Entrée  : conn — connexion.
              code (str, optionnel) — code de capteur, ex. 'marrakech_mima'.
              zone (str, optionnel) — zone fusionnée, ex. 'los_angeles'.
                   Fournir exactement l'un des deux.
              debut, fin (optionnels) — bornes incluses, en UTC.
              methode_fusion (str) — méthode lue quand on travaille sur une zone.
    Sortie  : DataFrame indexé par ts, colonnes
                valeur           float  mesure (NaN = trou, jamais comblé)
                seuil            float  seuil appliqué à cette heure
                seuil_origine    str    'absolu_35' ou 'p99_site'
                depasse_seuil    bool   valeur >= seuil
                score            float  score Isolation Forest (plus grand = plus anormal)
                anomalie_iforest bool   drapeau du modèle, à titre informatif
                anomalie         bool   CONCLUSION retenue par l'outil
              Les trous sont conservés, avec anomalie = False.
              DataFrame vide, avec ces colonnes, si la période ne contient rien.
    Erreur  : CapteurExclu si le capteur est de fiabilité 'exclu' ;
              CapteurInconnu si le code est inconnu ;
              ErreurContrat si ni code ni zone, ou les deux à la fois.

    MÉTHODE de la colonne `anomalie`, selon le régime :
      - zone fusionnée / capteur calibré : Isolation Forest OU valeur >= 35 µg/m³ ;
      - capteur non calibré             : valeur >= p99 du site, uniquement.

    POURQUOI deux définitions : hors de Los Angeles, le modèle n'a pas été validé
    contre une référence. Le faire décider reviendrait à transférer une conclusion
    sans preuve ; il reste donc affiché, mais ne tranche pas.

    >>> with connexion() as conn:                                  # doctest: +SKIP
    ...     a = detecter_anomalies(conn, code="marrakech_mima")
    ...     a[a["anomalie"]].head()
    """
    if (code is None) == (zone is None):
        raise ErreurContrat("Fournir soit code (un capteur), soit zone (une série fusionnée).")

    if zone is not None:
        serie = lire_fusion(conn, zone, methode_fusion, debut, fin)["valeur"]
        return _evaluer(serie, seuil=SEUIL_SANITAIRE, origine="absolu_35",
                        fuseau=FUSEAUX.get(zone, "UTC"), iforest_decide=True)

    fiche = decrire_capteur(conn, code)
    if fiche["fiabilite"] == "exclu":
        raise CapteurExclu(
            f"Capteur « {code} » de fiabilité 'exclu' ({fiche['trous_pct']} % de trous) : "
            f"il ne doit alimenter ni anomalie ni alerte. Ses mesures restent lisibles "
            f"avec lire_mesures(). Pour parcourir les capteurs utilisables : capteurs_actifs().")

    serie = lire_mesures(conn, code, debut, fin)["valeur"]
    fuseau = FUSEAUX_VILLES.get(fiche["ville"], "UTC")

    if fiche["calibrable"]:
        return _evaluer(serie, seuil=SEUIL_SANITAIRE, origine="absolu_35",
                        fuseau=fuseau, iforest_decide=True)

    seuil = fiche["seuil_local"]
    if seuil is None:
        raise ErreurContrat(
            f"Capteur « {code} » non calibré et sans seuil_local : lancer "
            f"qualifier_capteurs() de db/load_data.py pour le calculer.")
    return _evaluer(serie, seuil=float(seuil), origine="p99_site",
                    fuseau=fuseau, iforest_decide=False)


def _evaluer(serie, seuil, origine, fuseau, iforest_decide):
    """Applique le détecteur et le seuil à une série (usage interne).

    iforest_decide : si vrai, le drapeau Isolation Forest participe à la conclusion ;
    sinon il est seulement reporté.
    """
    if serie.empty:
        return _vide()

    paquet = _charger_detecteur()
    X = _variables_detecteur(serie, fuseau, paquet["features"], paquet["fenetre_mediane_h"])
    utilisables = X.notna().all(axis=1)

    res = pd.DataFrame(index=serie.index)
    res["valeur"] = serie.astype(float)
    res["seuil"] = float(seuil)
    res["seuil_origine"] = origine
    res["depasse_seuil"] = (res["valeur"] >= seuil).fillna(False)
    res["score"] = float("nan")
    res["anomalie_iforest"] = False

    if utilisables.any():
        sous = X[utilisables]
        # score_samples : plus la valeur est basse, plus le point est atypique.
        # On l'inverse pour que « plus grand = plus anormal », comme en base.
        res.loc[utilisables, "score"] = -paquet["model"].score_samples(sous)
        res.loc[utilisables, "anomalie_iforest"] = paquet["model"].predict(sous) == -1

    if iforest_decide:
        res["anomalie"] = res["anomalie_iforest"] | res["depasse_seuil"]
    else:
        res["anomalie"] = res["depasse_seuil"]
    # Une heure sans mesure n'est pas une anomalie : c'est un trou.
    res.loc[res["valeur"].isna(), "anomalie"] = False
    return res[COLONNES]


def _variables_detecteur(serie, fuseau, variables, fenetre_h):
    """Reconstruit les variables du détecteur d'anomalies (usage interne).

    Mêmes variables qu'à l'entraînement : valeur, variation sur 1 h, écart à la médiane
    des dernières 24 h, heure locale. Aucune imputation : min_periods est complet, donc
    les heures dont l'historique manque restent NaN et ne sont pas évaluées.
    """
    heures = serie.index.tz_convert(fuseau)
    X = pd.DataFrame(index=serie.index)
    X["pm25"] = serie
    X["variation_1h"] = serie.diff()
    X["ecart_mediane_24h"] = serie - serie.rolling(fenetre_h, min_periods=fenetre_h).median()
    X["heure_locale"] = heures.hour
    return X[variables]
