# -*- coding: utf-8 -*-
"""
Outil « mise à jour de la fiabilité », par comparaison du passé prévu au passé mesuré.

BUT : ne pas garder éternellement la fiabilité fixée au chargement. Un capteur se
dégrade, un modèle vieillit ; la base doit s'en apercevoir.

DEUX MESURES DISTINCTES, à ne pas confondre :

  evaluer_previsions()       juge le MODÈLE : ses prévisions passées se sont-elles
                             vérifiées ? Comparaison aux mesures réelles, par horizon.
  mettre_a_jour_fiabilite()  juge les CAPTEURS : leur couverture est-elle encore
                             suffisante ? Met à jour capteurs.fiabilite.

POURQUOI les séparer : une prévision fausse peut venir d'un modèle dépassé ou d'un
capteur qui dérive. Les mélanger dans un seul indicateur empêcherait de savoir
laquelle des deux causes agir.

Cet outil écrit dans capteurs.fiabilite, colonne prévue par le schéma. Il ne modifie
pas le schéma et applique exactement la règle de db/CONTRAT_DONNEES.md, section 3 —
la même que qualifier_capteurs() de db/load_data.py.
"""

import pandas as pd

from .db import ErreurContrat, _lignes
from .mesures import decrire_capteur

# Règle de fiabilité, identique à celle du chargement (contrat, section 3).
SEUIL_PEU_FIABLE = 50.0
SEUIL_EXCLU = 80.0


def evaluer_previsions(conn, zone=None, horizon=None, debut=None, fin=None):
    """Compare les prévisions déjà enregistrées aux mesures réellement observées.

    Entrée  : conn — connexion.
              zone (str, optionnel) — filtre, ex. 'los_angeles'.
              horizon (int, optionnel) — 1, 2 ou 3 ; tous si absent.
              debut, fin (optionnels) — bornes sur ts_emission, en UTC.
    Sortie  : DataFrame, une ligne par couple (zone, horizon, modèle), colonnes
                zone, horizon_h, modele, n (nombre de prévisions vérifiables),
                mae, rmse, biais,
                mae_persistance, rmse_persistance (même période, pour comparaison),
                gain_rmse_pct (positif = le modèle fait mieux que la persistance),
                verdict ('modele_utile' | 'persistance_meilleure' | 'indecidable').
              Vide, avec ces colonnes, si aucune prévision n'est vérifiable.

    MÉTHODE : seules les prévisions dont la valeur observée est connue entrent dans le
    calcul. La persistance de référence est la valeur fusionnée à l'heure d'émission.
    Aucune imputation : une prévision sans observation est simplement écartée.

    POURQUOI comparer systématiquement à la persistance : c'est ce qui a montré qu'à
    1 h les modèles appris ne servaient à rien (RMSE 1,176 contre 1,128). Un indicateur
    de qualité sans point de comparaison n'aurait pas permis de le voir.

    >>> with connexion(lecture_seule=True) as conn:                  # doctest: +SKIP
    ...     evaluer_previsions(conn)[["horizon_h", "modele", "gain_rmse_pct", "verdict"]]
    """
    if horizon is not None and int(horizon) <= 0:
        raise ErreurContrat("horizon doit être un entier strictement positif.")

    lignes = _lignes(conn, """
        SELECT p.zone, p.horizon_h, p.modele, p.valeur_prevue, p.valeur_observee,
               f.valeur AS valeur_emission
          FROM previsions p
          LEFT JOIN mesures_fusionnees f
                 ON f.zone = p.zone AND f.ts = p.ts_emission
                AND f.methode = 'poids_adaptatifs'
         WHERE p.valeur_observee IS NOT NULL
           AND (%(zone)s::text IS NULL OR p.zone = %(zone)s)
           AND (%(h)s::int IS NULL OR p.horizon_h = %(h)s)
           AND (%(debut)s::timestamptz IS NULL OR p.ts_emission >= %(debut)s)
           AND (%(fin)s::timestamptz   IS NULL OR p.ts_emission <= %(fin)s)
    """, {"zone": zone, "h": horizon, "debut": debut, "fin": fin})

    colonnes = ["zone", "horizon_h", "modele", "n", "mae", "rmse", "biais",
                "mae_persistance", "rmse_persistance", "gain_rmse_pct", "verdict"]
    if not lignes:
        return pd.DataFrame(columns=colonnes)

    df = pd.DataFrame(lignes)
    resultats = []
    for (z, h, modele), sous in df.groupby(["zone", "horizon_h", "modele"]):
        erreur = sous["valeur_prevue"] - sous["valeur_observee"]
        mae = float(erreur.abs().mean())
        rmse = float((erreur ** 2).mean() ** 0.5)
        biais = float(erreur.mean())

        # Persistance : « il fera comme à l'heure d'émission ».
        pers = sous.dropna(subset=["valeur_emission"])
        if len(pers) >= 2:
            err_p = pers["valeur_emission"] - pers["valeur_observee"]
            mae_p = float(err_p.abs().mean())
            rmse_p = float((err_p ** 2).mean() ** 0.5)
            gain = 100.0 * (rmse_p - rmse) / rmse_p if rmse_p else None
        else:
            mae_p = rmse_p = gain = None

        if len(sous) < 30 or gain is None:
            verdict = "indecidable"
        elif gain > 0:
            verdict = "modele_utile"
        else:
            verdict = "persistance_meilleure"

        resultats.append({
            "zone": z, "horizon_h": int(h), "modele": modele, "n": int(len(sous)),
            "mae": round(mae, 3), "rmse": round(rmse, 3), "biais": round(biais, 3),
            "mae_persistance": round(mae_p, 3) if mae_p is not None else None,
            "rmse_persistance": round(rmse_p, 3) if rmse_p is not None else None,
            "gain_rmse_pct": round(gain, 1) if gain is not None else None,
            "verdict": verdict})

    return pd.DataFrame(resultats, columns=colonnes).sort_values(
        ["zone", "horizon_h"]).reset_index(drop=True)


def mettre_a_jour_fiabilite(conn, code=None, appliquer=True):
    """Recalcule la fiabilité des capteurs d'après leur couverture réelle.

    Entrée  : conn — connexion.
              code (str, optionnel) — un seul capteur ; tous si absent.
              appliquer (bool) — si False, calcule et renvoie les changements SANS
                   rien écrire (mode simulation, utile avant de décider).
    Sortie  : DataFrame, une ligne par capteur examiné, colonnes
                code, trous_pct, seuil_local,
                fiabilite_avant, fiabilite_apres, change (bool), raison (str),
                applique (bool).
              Vide, avec ces colonnes, si aucun capteur n'a de mesures.
    Erreur  : CapteurInconnu si `code` est fourni et inconnu.

    MÉTHODE : la part d'heures manquantes est recalculée depuis mesures_nettoyees,
    puis la règle du contrat est appliquée — trous ≥ 80 % : 'exclu' ; ≥ 50 % :
    'peu_fiable' ; sinon 'fiable'. Le seuil p99 du site est rafraîchi au passage,
    puisque de nouvelles mesures le déplacent.

    POURQUOI une règle et non un jugement : un capteur écarté doit l'être pour un
    motif chiffré, vérifiable et identique pour tous. C'est ce qui rend la décision
    défendable à la soutenance.

    >>> with connexion() as conn:                                     # doctest: +SKIP
    ...     mettre_a_jour_fiabilite(conn, appliquer=False)   # simulation
    """
    if code is not None:
        decrire_capteur(conn, code)  # lève CapteurInconnu le cas échéant

    mesures = _lignes(conn, """
        SELECT c.code, c.fiabilite::text AS fiabilite_avant,
               round(100.0 * (1 - count(m.valeur)::numeric
                     / NULLIF(count(m.*), 0)), 2)                      AS trous_pct,
               percentile_cont(0.99) WITHIN GROUP (ORDER BY m.valeur)  AS seuil_local
          FROM capteurs c JOIN mesures_nettoyees m ON m.capteur_id = c.id
         WHERE (%(code)s::text IS NULL OR c.code = %(code)s)
         GROUP BY c.code, c.fiabilite
         ORDER BY c.code
    """, {"code": code})

    colonnes = ["code", "trous_pct", "seuil_local", "fiabilite_avant",
                "fiabilite_apres", "change", "raison", "applique"]
    if not mesures:
        return pd.DataFrame(columns=colonnes)

    resultats = []
    for r in mesures:
        trous = float(r["trous_pct"]) if r["trous_pct"] is not None else 100.0
        apres = _fiabilite_pour(trous)
        change = apres != r["fiabilite_avant"]

        if change:
            raison = (f"Couverture recalculée : {trous:.2f} % de trous "
                      f"-> passage de '{r['fiabilite_avant']}' à '{apres}' "
                      f"(seuils : {SEUIL_PEU_FIABLE:g} % et {SEUIL_EXCLU:g} %).")
        else:
            raison = (f"Couverture inchangée dans sa catégorie : {trous:.2f} % de "
                      f"trous, fiabilité maintenue à '{apres}'.")

        if appliquer:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE capteurs
                       SET fiabilite = %(f)s::fiabilite_capteur,
                           trous_pct = %(trous)s,
                           seuil_local = %(seuil)s,
                           seuil_local_methode = 'p99 des mesures nettoyées du capteur'
                     WHERE code = %(code)s
                """, {"f": apres, "trous": trous, "seuil": r["seuil_local"],
                      "code": r["code"]})

        resultats.append({
            "code": r["code"], "trous_pct": round(trous, 2),
            "seuil_local": round(float(r["seuil_local"]), 2) if r["seuil_local"] is not None else None,
            "fiabilite_avant": r["fiabilite_avant"], "fiabilite_apres": apres,
            "change": change, "raison": raison, "applique": bool(appliquer)})

    return pd.DataFrame(resultats, columns=colonnes)


def _fiabilite_pour(trous_pct):
    """Applique la règle de fiabilité du contrat de données (usage interne)."""
    if trous_pct >= SEUIL_EXCLU:
        return "exclu"
    if trous_pct >= SEUIL_PEU_FIABLE:
        return "peu_fiable"
    return "fiable"


def resume_fiabilite(conn):
    """Photographie de la fiabilité actuelle de tous les capteurs.

    Entrée  : conn — connexion.
    Sortie  : DataFrame (code, ville, calibrable, fiabilite, trous_pct, seuil_local,
              derniere_mesure), trié par fiabilité puis code. Pratique pour le
              dashboard et pour la justification écrite d'un agent.
    """
    lignes = _lignes(conn, """
        SELECT code, ville, calibrable, fiabilite::text AS fiabilite,
               trous_pct, seuil_local, date_derniere_mesure AS derniere_mesure
          FROM capteurs
         ORDER BY fiabilite DESC, code
    """)
    return pd.DataFrame(lignes, columns=["code", "ville", "calibrable", "fiabilite",
                                         "trous_pct", "seuil_local", "derniere_mesure"])


def nombre_capteurs(conn):
    """Compte les capteurs par niveau de fiabilité (dict), pour une trace compacte."""
    lignes = _lignes(conn, """
        SELECT fiabilite::text AS fiabilite, count(*) AS n
          FROM capteurs GROUP BY fiabilite
    """)
    return {r["fiabilite"]: int(r["n"]) for r in lignes}
