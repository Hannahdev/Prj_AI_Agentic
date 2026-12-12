# -*- coding: utf-8 -*-
"""
Outils « calibration » et « fusion ».

BUT : corriger un capteur bas coût contre la station de référence co-localisée, puis
combiner plusieurs capteurs corrigés en une seule série de zone.

LIMITE STRUCTURELLE, à ne jamais contourner : la calibration suppose une référence
co-localisée. Il n'en existe aucune au Maroc. Ces deux outils refusent donc tout
capteur dont `calibrable` est faux, au lieu de produire une valeur « corrigée »
qui n'aurait aucune garantie (db/CONTRAT_DONNEES.md, section 1).
"""

import os

import joblib
import pandas as pd

from .db import ErreurContrat, ZONE_LA
from .mesures import decrire_capteur, lire_mesures

# Modèles entraînés à l'étape de calibration / fusion du projet.
CHEMIN_FUSION = os.path.join("models", "fusion_calibrateur.pkl")

# Fuseau utilisé pour les variables horaires des modèles, par zone.
FUSEAUX = {ZONE_LA: "America/Los_Angeles"}

_CACHE = {}


def _charger_fusion():
    """Charge models/fusion_calibrateur.pkl une seule fois (usage interne)."""
    if "fusion" not in _CACHE:
        if not os.path.exists(CHEMIN_FUSION):
            raise ErreurContrat(
                f"{CHEMIN_FUSION} absent : lancer le notebook 06_fusion_capteurs.ipynb.")
        _CACHE["fusion"] = joblib.load(CHEMIN_FUSION)
    return _CACHE["fusion"]


def calibrer_capteur(conn, code, debut=None, fin=None, zone=ZONE_LA):
    """Applique à un capteur bas coût le modèle de calibration appris sur la référence.

    Entrée  : conn — connexion.
              code (str) — capteur bas coût calibrable, ex. 'pm25_air_main'.
              debut, fin (optionnels) — bornes incluses, en UTC.
              zone (str) — sert à choisir le fuseau des variables horaires.
    Sortie  : DataFrame indexé par ts, colonnes
                brut    float — mesure nettoyée d'origine (NaN = trou)
                calibre float — mesure corrigée (NaN si brut est NaN, ou si le passé
                                nécessaire au modèle manque)
              Vide, avec ces colonnes, si la période ne contient rien.
    Erreur  : ErreurContrat si le capteur n'est pas calibrable, ou si aucun modèle
              n'existe pour lui ; CapteurInconnu si le code est inconnu.

    MÉTHODE : variables du modèle = valeur du capteur, sa valeur à l'heure précédente,
    sa moyenne sur 3 h, l'heure locale et le jour de la semaine. Les heures dont une
    variable manque restent NaN : aucune imputation (`min_periods` complet).

    POURQUOI refuser les capteurs non calibrables : sans référence, la correction ne
    peut pas être évaluée. Mieux vaut une erreur explicite qu'un chiffre rassurant.
    """
    fiche = decrire_capteur(conn, code)
    if not fiche["calibrable"]:
        raise ErreurContrat(
            f"Capteur « {code} » ({fiche['ville']}) non calibrable : aucune station de "
            f"référence co-localisée. Utiliser lire_mesures() et, pour les anomalies, "
            f"le seuil propre au site (seuil_local = {fiche['seuil_local']}).")

    paquet = _charger_fusion()
    modeles, variables = paquet["models"], paquet["features"]
    if code not in modeles:
        raise ErreurContrat(
            f"Aucun modèle de calibration pour « {code} ». "
            f"Modèles disponibles : {', '.join(sorted(modeles))}.")

    serie = lire_mesures(conn, code, debut, fin)[["valeur"]].rename(columns={"valeur": "brut"})
    if serie.empty:
        return pd.DataFrame(columns=["brut", "calibre"],
                            index=pd.DatetimeIndex([], tz="UTC", name="ts"))

    X = _variables_calibration(serie["brut"], FUSEAUX.get(zone, "UTC"), variables)
    serie["calibre"] = float("nan")
    utilisables = X.notna().all(axis=1)
    if utilisables.any():
        serie.loc[utilisables, "calibre"] = modeles[code].predict(X[utilisables])
    return serie[["brut", "calibre"]]


def _variables_calibration(brut, fuseau, variables):
    """Reconstruit les variables attendues par le modèle de calibration (usage interne)."""
    heures = brut.index.tz_convert(fuseau)
    X = pd.DataFrame(index=brut.index)
    X["air"] = brut
    X["air_lag1"] = brut.shift(1)
    # min_periods=3 : pas de moyenne calculée sur un historique incomplet.
    X["air_moy3h"] = brut.rolling(3, min_periods=3).mean()
    X["hour_local"] = heures.hour
    X["dayofweek"] = heures.dayofweek
    return X[variables]


def fuser_zone(conn, zone=ZONE_LA, methode="poids_fixes", debut=None, fin=None):
    """Combine les capteurs calibrés d'une zone en une seule série.

    Entrée  : conn — connexion.
              zone (str) — ex. 'los_angeles'.
              methode (str) — 'poids_fixes' (poids appris, par défaut)
                              ou 'moyenne_simple'.
              debut, fin (optionnels) — bornes incluses, en UTC.
    Sortie  : DataFrame indexé par ts, colonnes
                valeur     float — série fusionnée (NaN si aucun capteur disponible)
                n_capteurs int   — nombre de capteurs ayant contribué à cette heure
                poids      dict  — poids effectivement appliqués, renormalisés
              Vide, avec ces colonnes, si la zone n'a aucun capteur exploitable.
    Erreur  : ErreurContrat si methode est inconnue, ou si la zone n'a aucun capteur
              calibrable et actif.

    MÉTHODE : à chaque heure, seuls les capteurs disposant d'une valeur participent,
    et leurs poids sont renormalisés sur ceux-là. Une heure sans aucun capteur reste
    NaN : la fusion ne comble pas les trous, elle réduit seulement leur fréquence.

    POURQUOI pas 'poids_adaptatifs' ici : ces poids sont recalculés sur une fenêtre
    glissante par comparaison à la référence, donc hors ligne. La série correspondante
    est déjà en base ; la relire avec lire_fusion(zone, 'poids_adaptatifs').
    """
    if methode not in ("poids_fixes", "moyenne_simple"):
        raise ErreurContrat(
            "methode doit valoir 'poids_fixes' ou 'moyenne_simple'. Pour "
            "'poids_adaptatifs', utiliser lire_fusion(), la série est déjà en base.")

    paquet = _charger_fusion()
    poids_appris = paquet["poids_statiques"]

    from .mesures import capteurs_actifs
    codes = [c["code"] for c in capteurs_actifs(conn, calibrable=True)
             if c["code"] in paquet["models"]]
    if not codes:
        raise ErreurContrat(
            f"Zone « {zone} » : aucun capteur à la fois calibrable, actif et doté "
            f"d'un modèle de calibration.")

    colonnes = {}
    for code in codes:
        colonnes[code] = calibrer_capteur(conn, code, debut, fin, zone=zone)["calibre"]
    table = pd.DataFrame(colonnes)
    if table.empty:
        return pd.DataFrame(columns=["valeur", "n_capteurs", "poids"],
                            index=pd.DatetimeIndex([], tz="UTC", name="ts"))

    if methode == "moyenne_simple":
        poids_base = {c: 1.0 for c in codes}
    else:
        poids_base = {c: float(poids_appris.get(c, 0.0)) for c in codes}
        if sum(poids_base.values()) == 0:
            raise ErreurContrat("Les poids appris sont tous nuls pour ces capteurs.")

    poids_serie = pd.Series(poids_base)
    presence = table.notna()
    # Renormalisation heure par heure sur les capteurs réellement disponibles.
    total = presence.mul(poids_serie, axis=1).sum(axis=1)
    valeur = table.mul(poids_serie, axis=1).sum(axis=1, min_count=1) / total.replace(0, pd.NA)

    resultat = pd.DataFrame(index=table.index)
    resultat["valeur"] = pd.to_numeric(valeur, errors="coerce")
    resultat["n_capteurs"] = presence.sum(axis=1).astype(int)
    resultat["poids"] = [
        {c: round(poids_base[c] / t, 4) for c in codes if presence.loc[ts, c]} if t else {}
        for ts, t in total.items()
    ]
    return resultat
