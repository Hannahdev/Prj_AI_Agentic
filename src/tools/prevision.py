# -*- coding: utf-8 -*-
"""
Outil « prévision » à 1, 2 et 3 heures.

RÈGLE IMPOSÉE PAR LES RÉSULTATS (db/CONTRAT_DONNEES.md, section 4) : à 1 heure, la
persistance (« il fera comme maintenant ») reste MEILLEURE que les modèles appris —
RMSE 1,128 contre 1,176, soit −4,3 %. Le gain n'apparaît qu'à 2 h (+5,6 %) et 3 h
(+11,1 %).

Cet outil applique donc la persistance à 1 h et les modèles appris à 2 et 3 h, et dit
dans la colonne `modele` lequel a servi. Masquer ce résultat aurait donné une
démonstration plus flatteuse et un agent moins précis.

La prévision n'est disponible que sur une zone CALIBRÉE : les modèles ont été
entraînés sur la série fusionnée de Los Angeles. Aucun modèle n'existe pour le Maroc.
"""

import os

import joblib
import pandas as pd

from .db import ErreurContrat, ZONE_LA
from .calibration import FUSEAUX
from .mesures import lire_fusion

CHEMIN_MODELES = os.path.join("models", "forecast_models.pkl")

COLONNES = ["horizon_h", "ts_cible", "valeur_prevue", "modele",
            "seuil_pic", "pic_annonce"]

_CACHE = {}


def _charger_modeles():
    """Charge models/forecast_models.pkl une seule fois (usage interne)."""
    if "prev" not in _CACHE:
        if not os.path.exists(CHEMIN_MODELES):
            raise ErreurContrat(
                f"{CHEMIN_MODELES} absent : lancer 07_anomalies_prevision.ipynb.")
        _CACHE["prev"] = joblib.load(CHEMIN_MODELES)
    return _CACHE["prev"]


def seuils_pic():
    """Renvoie les deux seuils de pic disponibles, tels qu'ils ont été fixés à l'étape 3.

    Sortie : dict {'absolu': 35.0, 'relatif': 19.4...}

    POURQUOI deux seuils : sur la période de test, le seuil absolu de 35 µg/m³ n'est
    atteint AUCUNE fois à Los Angeles — il ne permet donc pas d'évaluer la détection
    de pics. Le seuil relatif (p90 de la période d'entraînement) donne 11 événements
    et des F1 mesurables. Le choix entre les deux est un point de coordination du
    binôme, pas une valeur à figer en silence.
    """
    s = _charger_modeles()["seuils_pic"]
    return {"absolu": float(s["absolu"]), "relatif": float(s["relatif_p90_train"])}


def prevoir(conn, zone=ZONE_LA, horizons=(1, 2, 3), ts=None, debut=None, fin=None,
            methode_fusion="poids_adaptatifs", seuil="relatif"):
    """Prévoit le PM2.5 d'une zone à 1, 2 et 3 heures.

    Entrée  : conn — connexion.
              zone (str) — zone calibrée, ex. 'los_angeles'.
              horizons (itérable d'int) — sous-ensemble de (1, 2, 3).
              ts (str ou datetime, optionnel) — une seule heure d'émission ;
                 si absent, toutes les heures de la période.
              debut, fin (optionnels) — bornes de la période, en UTC.
              methode_fusion (str) — série fusionnée utilisée en entrée.
              seuil (str ou float) — 'relatif' (défaut), 'absolu', ou une valeur.
    Sortie  : DataFrame indexé par ts_emission (UTC), une ligne par couple
              (heure, horizon), colonnes
                horizon_h     int    1, 2 ou 3
                ts_cible      ts     heure visée = ts_emission + horizon_h
                valeur_prevue float  NaN si le passé nécessaire manque
                modele        str    'Persistance' à 1 h, nom du modèle sinon
                seuil_pic     float  seuil retenu
                pic_annonce   bool   valeur_prevue >= seuil_pic
              DataFrame vide, avec ces colonnes, si la série d'entrée est vide.
    Erreur  : ErreurContrat si un horizon n'est pas prévu par les modèles,
              si `seuil` est invalide, ou si la zone n'a pas de série fusionnée.

    MÉTHODE : les variables sont reconstruites depuis la série fusionnée (décalages
    1, 2, 3, 6, 24 h ; moyennes 3, 6, 24 h ; variation horaire ; heure locale ; jour
    de la semaine). Toute heure dont une variable manque reste NaN — aucune
    imputation, donc aucune prévision inventée sur un trou.

    >>> with connexion() as conn:                                   # doctest: +SKIP
    ...     p = prevoir(conn, ts="2026-12-06 20:00+00")
    ...     p[["horizon_h", "valeur_prevue", "modele", "pic_annonce"]]
    """
    paquet = _charger_modeles()
    horizons = [int(h) for h in horizons]
    inconnus = [h for h in horizons if h != 1 and h not in paquet["models"]]
    if inconnus:
        raise ErreurContrat(
            f"Horizons non disponibles : {inconnus}. Horizons entraînés : "
            f"{sorted(paquet['models'])} (l'horizon 1 h utilise la persistance).")

    valeur_seuil = _resoudre_seuil(seuil)

    # On lit assez d'historique pour les décalages jusqu'à 24 h quand une seule
    # heure est demandée : sinon toutes les variables seraient manquantes.
    if ts is not None:
        ts = pd.Timestamp(ts)
        if ts.tz is None:
            ts = ts.tz_localize("UTC")
        debut, fin = ts - pd.Timedelta(hours=30), ts

    serie = lire_fusion(conn, zone, methode_fusion, debut, fin)["valeur"]
    if serie.empty:
        vide = pd.DataFrame(columns=COLONNES)
        vide.index = pd.DatetimeIndex([], tz="UTC", name="ts_emission")
        return vide

    X = _variables_prevision(serie, FUSEAUX.get(zone, "UTC"), paquet)
    utilisables = X.notna().all(axis=1)

    morceaux = []
    for h in horizons:
        bloc = pd.DataFrame(index=serie.index)
        bloc["horizon_h"] = h
        bloc["ts_cible"] = serie.index + pd.Timedelta(hours=h)
        bloc["valeur_prevue"] = float("nan")

        if h == 1:
            # Persistance : la meilleure prévision à 1 h d'après la comparaison de
            # l'étape 3. Elle n'a besoin que de la valeur courante.
            bloc["valeur_prevue"] = serie.astype(float)
            bloc["modele"] = "Persistance"
        else:
            if utilisables.any():
                bloc.loc[utilisables, "valeur_prevue"] = paquet["models"][h].predict(X[utilisables])
            bloc["modele"] = str(paquet["nom_modele"].get(h, f"modèle h{h}"))

        bloc["seuil_pic"] = valeur_seuil
        bloc["pic_annonce"] = (bloc["valeur_prevue"] >= valeur_seuil).fillna(False)
        morceaux.append(bloc)

    res = pd.concat(morceaux).sort_values(["horizon_h"]).sort_index(kind="stable")
    res.index.name = "ts_emission"
    if ts is not None:
        res = res[res.index == ts]
    return res[COLONNES]


def _resoudre_seuil(seuil):
    """Traduit 'relatif' / 'absolu' / un nombre en valeur de seuil (usage interne)."""
    if isinstance(seuil, str):
        disponibles = seuils_pic()
        if seuil not in disponibles:
            raise ErreurContrat(
                f"seuil doit valoir {sorted(disponibles)} ou un nombre, reçu « {seuil} ».")
        return disponibles[seuil]
    try:
        return float(seuil)
    except (TypeError, ValueError):
        raise ErreurContrat(f"seuil illisible : {seuil!r}.")


def _variables_prevision(serie, fuseau, paquet):
    """Reconstruit les variables des modèles de prévision (usage interne).

    Décalages et moyennes avec min_periods complet : une heure dont l'historique est
    incomplet garde des NaN et ne reçoit donc aucune prévision.
    """
    heures = serie.index.tz_convert(fuseau)
    X = pd.DataFrame(index=serie.index)
    X["pm25"] = serie
    for d in paquet["lags"]:
        X[f"lag{d}"] = serie.shift(d)
    for f in paquet["fenetres_moyennes"]:
        X[f"moy{f}h"] = serie.rolling(f, min_periods=f).mean()
    X["variation_1h"] = serie.diff()
    X["heure_locale"] = heures.hour
    X["jour_semaine"] = heures.dayofweek
    return X[paquet["features"]]
