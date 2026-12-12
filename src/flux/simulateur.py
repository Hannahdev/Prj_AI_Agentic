# ============================================================
# TITRE   : Flux simulé — rejeu de l'historique heure par heure (étape 11)
# BUT     : faire tourner les quatre agents comme s'ils recevaient les mesures en
#           direct, pour la démonstration et pour mesurer la qualité réelle des
#           prévisions sur une période connue.
# MÉTHODE : `rejouer_flux` (src/tools/collecte.py) livre une heure à la fois ; à
#           chaque pas on lance un cycle complet du graphe d'agents avec ts fixé à
#           cette heure. Les prévisions émises sont mises de côté, puis confrontées
#           à la mesure réelle dès que l'heure visée arrive dans le rejeu.
# POURQUOI: c'est la seule façon d'évaluer la chaîne complète sans attendre le
#           temps réel. L'agent ne voit jamais que le passé : à l'heure t, la
#           fenêtre s'arrête à t, donc une prévision ne peut pas tricher.
#           Le rejeu ne comble aucun trou : les coupures de capteur sont rejouées
#           telles quelles, c'est ainsi qu'on vérifie que le superviseur sait les
#           traiter (3 collectes puis alerte de panne).
# ============================================================
"""Flux simulé : rejeu de l'historique à travers le graphe d'agents."""

from __future__ import annotations

import time
import uuid

import pandas as pd

from ..agents.graphe import construire_graphe, executer
from ..tools.collecte import rejouer_flux
from ..tools.db import ErreurContrat

# Par défaut on ne publie pas : le rejeu réécrirait des alertes datées du passé
# comme si elles venaient d'être émises. La mémoire des agents, elle, est toujours
# écrite : c'est la trace de la démonstration.
PUBLIER_PAR_DEFAUT = False

# Garde-fou : un rejeu complet de Los Angeles ferait 13 656 cycles d'agents, soit
# plusieurs heures de calcul. On borne, et on le dit.
PAS_MAX_DEFAUT = 200


def simuler(conn, zone=None, code=None, debut=None, fin=None, pas_h=1,
            horizons=(1, 2, 3), public="population_generale", referentiel="epa",
            seuil_pic="relatif", publier=PUBLIER_PAR_DEFAUT, pas_max=PAS_MAX_DEFAUT,
            vitesse=0.0, run_id=None, graphe=None):
    """Rejoue l'historique heure par heure en lançant les agents à chaque pas.

    Entrée  : conn — connexion.
              zone (str) OU code (str) — la cible du rejeu, exactement l'une des deux.
              debut, fin (optionnels) — bornes du rejeu, en UTC.
              pas_h (int) — heures livrées par pas ; 1 = chaque heure.
              horizons, public, referentiel, seuil_pic — passés aux agents.
              publier (bool) — à True, les alertes sont réellement écrites.
              pas_max (int) — nombre maximal de pas, pour borner la démonstration.
              vitesse (float) — secondes d'attente entre deux pas, pour un affichage
                   lisible en direct ; 0 = aussi vite que possible.
              run_id (optionnel) — identifiant partagé par tous les pas, pour relire
                   la simulation entière avec relire_run().
              graphe (optionnel) — graphe déjà compilé, pour ne pas le reconstruire.
    Sortie  : générateur de dict, un par pas :
                indice, reste, ts, valeur_reelle,
                statut_final, motif_final, coherence,
                n_anomalies, seuil_origine, previsions (liste),
                bulletin, n_alertes, verifications (liste), duree_s, run_id.
    Erreur  : ErreurContrat si ni zone ni code, les deux, ou pas_max < 1.

    `verifications` contient, à chaque pas, les prévisions arrivées à échéance :
    horizon_h, ts_emission, valeur_prevue, valeur_reelle, erreur, modele. La liste
    est vide aux premiers pas, le temps que les échéances tombent.

    >>> from src.tools import connexion                           # doctest: +SKIP
    >>> with connexion() as conn:                                 # doctest: +SKIP
    ...     for pas in simuler(conn, zone="los_angeles", pas_max=3):
    ...         print(pas["ts"], pas["valeur_reelle"], pas["statut_final"])
    """
    if (zone is None) == (code is None):
        raise ErreurContrat("Fournir soit zone (une série fusionnée), soit code (un capteur).")
    if pas_max < 1:
        raise ErreurContrat("pas_max doit valoir au moins 1.")

    run_id = run_id or str(uuid.uuid4())
    graphe = graphe or construire_graphe(conn)

    # ts cible -> prévisions en attente de vérification
    attente: dict[pd.Timestamp, list[dict]] = {}

    flux = rejouer_flux(conn, code=code, zone=zone, debut=debut, fin=fin, pas_h=pas_h)
    for pas in flux:
        if pas["indice"] >= pas_max:
            break
        depart = time.perf_counter()
        ts = pas["ts"]

        # --- les prévisions dont l'heure visée est arrivée ---
        verifications = []
        reelle = pas["valeur"]
        for p in attente.pop(ts, []):
            verifications.append({
                "horizon_h": p["horizon_h"],
                "ts_emission": p["ts_emission"],
                "valeur_prevue": p["valeur_prevue"],
                "valeur_reelle": reelle,
                "erreur": None if reelle is None or p["valeur_prevue"] is None
                else round(abs(p["valeur_prevue"] - reelle), 3),
                "modele": p["modele"],
            })

        resultat = executer(conn, zone=zone, code_capteur=code, ts=ts,
                            public=public, referentiel=referentiel,
                            seuil_pic=seuil_pic, horizons=tuple(horizons),
                            publier=publier, run_id=run_id, graphe=graphe)

        # --- mise en attente des prévisions de ce pas ---
        previsions = resultat.get("previsions") or []
        for p in previsions:
            cible = ts + pd.Timedelta(hours=int(p["horizon_h"]))
            attente.setdefault(cible, []).append({
                "horizon_h": int(p["horizon_h"]),
                "ts_emission": ts,
                "valeur_prevue": p.get("valeur_prevue"),
                "modele": p.get("modele"),
            })

        anomalies = resultat.get("anomalies") or {}
        yield {
            "indice": pas["indice"],
            "reste": max(0, min(pas["reste"], pas_max - pas["indice"] - 1)),
            "ts": ts,
            "valeur_reelle": pas["valeur"],
            "statut_final": resultat.get("statut_final"),
            "motif_final": resultat.get("motif_final"),
            "coherence": (resultat.get("coherence") or {}).get("statut"),
            "n_anomalies": anomalies.get("n_anomalies"),
            "taux_pct": anomalies.get("taux_pct"),
            "seuil_origine": anomalies.get("seuil_origine"),
            "previsions": previsions,
            "bulletin": resultat.get("bulletin"),
            "n_alertes": len(resultat.get("alertes") or []),
            "verifications": verifications,
            "duree_s": round(time.perf_counter() - depart, 3),
            "run_id": run_id,
        }

        if vitesse:
            time.sleep(vitesse)


def resumer(pas_list) -> dict:
    """Agrège les pas d'une simulation en un compte rendu chiffré.

    Entrée  : pas_list — la liste des dict produits par simuler().
    Sortie  : dict — n_pas, periode, statuts, n_trous, n_alertes,
              anomalies_moy_pct, previsions (par horizon : n, mae, biais),
              bulletins (par type d'alerte), duree_totale_s.

    POURQUOI une MAE par horizon : c'est la seule mesure honnête de la prévision
    dans la simulation, parce qu'elle ne compare que des prévisions réellement
    émises avant l'heure visée à la mesure réellement observée à cette heure.
    """
    pas_list = list(pas_list)
    if not pas_list:
        return {"n_pas": 0, "periode": None, "statuts": {}, "n_trous": 0,
                "n_alertes": 0, "anomalies_moy_pct": None, "previsions": {},
                "bulletins": {}, "duree_totale_s": 0.0}

    statuts: dict[str, int] = {}
    bulletins: dict[str, int] = {}
    par_horizon: dict[int, list[dict]] = {}
    taux = []

    for p in pas_list:
        statuts[p["statut_final"]] = statuts.get(p["statut_final"], 0) + 1
        type_alerte = (p.get("bulletin") or {}).get("type_alerte")
        if type_alerte:
            bulletins[type_alerte] = bulletins.get(type_alerte, 0) + 1
        if p.get("taux_pct") is not None:
            taux.append(float(p["taux_pct"]))
        for v in p["verifications"]:
            if v["erreur"] is not None:
                par_horizon.setdefault(v["horizon_h"], []).append(v)

    previsions = {}
    for h, lignes in sorted(par_horizon.items()):
        erreurs = [v["erreur"] for v in lignes]
        biais = [v["valeur_prevue"] - v["valeur_reelle"] for v in lignes]
        previsions[h] = {
            "n": len(erreurs),
            "mae": round(sum(erreurs) / len(erreurs), 3),
            "biais": round(sum(biais) / len(biais), 3),
        }

    return {
        "n_pas": len(pas_list),
        "periode": (pas_list[0]["ts"], pas_list[-1]["ts"]),
        "statuts": statuts,
        "n_trous": sum(1 for p in pas_list if p["valeur_reelle"] is None),
        "n_alertes": sum(p["n_alertes"] for p in pas_list),
        "anomalies_moy_pct": None if not taux else round(sum(taux) / len(taux), 2),
        "previsions": previsions,
        "bulletins": bulletins,
        "duree_totale_s": round(sum(p["duree_s"] for p in pas_list), 2),
        "run_id": pas_list[0]["run_id"],
    }


def texte_resume(res: dict) -> str:
    """Met en forme le compte rendu de resumer() pour l'affichage ou le rapport."""
    if not res["n_pas"]:
        return "Aucun pas rejoué : la période demandée est vide."
    debut, fin = res["periode"]
    lignes = [
        f"Simulation {res['run_id'][:8]} — {res['n_pas']} pas "
        f"({debut} -> {fin}) en {res['duree_totale_s']} s",
        f"  Statuts        : " + ", ".join(f"{k} x{v}" for k, v in res["statuts"].items()),
        f"  Heures sans mesure : {res['n_trous']} / {res['n_pas']}",
        f"  Alertes écrites    : {res['n_alertes']}",
    ]
    if res["bulletins"]:
        lignes.append("  Bulletins      : "
                      + ", ".join(f"{k} x{v}" for k, v in res["bulletins"].items()))
    if res["previsions"]:
        lignes.append("  Prévisions confrontées aux mesures réelles :")
        for h, s in res["previsions"].items():
            lignes.append(f"    +{h} h : n={s['n']}  MAE={s['mae']} µg/m³  "
                          f"biais={s['biais']:+} µg/m³")
    else:
        lignes.append("  Aucune prévision arrivée à échéance sur cette période.")
    return "\n".join(lignes)
