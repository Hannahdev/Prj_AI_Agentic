# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Page « Fusion » — VUE EXPERTE
# BUT     : montrer sur UN graphique la référence, les capteurs bruts et la
#           valeur fusionnée, puis l'évolution des poids et la couverture.
# MÉTHODE : /measurements par capteur, /fusion pour la série fusionnée et ses
#           poids horaires. Tout vient de l'API, rien de la base.
# POURQUOI ce graphique est la démonstration du projet : la fusion n'a d'intérêt
#           que si on la voit suivre la référence mieux que chaque capteur pris
#           seul. Le cacher derrière des moyennes reviendrait à demander qu'on
#           la croie sur parole.
# LANGUE : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.commun import (NOTE_TROUS, client, graphique, montrer_erreur,
                              serie_en_cadre, table_sous_graphique)

REFERENCE = "pm25_ref"
LIBELLE_FUSION = {"poids_adaptatifs": "Adaptive weights",
                  "poids_fixes": "Fixed weights",
                  "moyenne_simple": "Simple average"}


def afficher(fiches: list[dict]):
    th.entete("Sensor fusion",
              "Reference, raw sensors and the fused value, on one scale")

    # La fusion n'existe que sur la zone calibrée. Les capteurs exclus n'y
    # entrent pas, et ils ne sont pas tracés ici.
    locaux = [c for c in fiches
              if c["ville"] == "Los Angeles" and c["fiabilite"] != "exclu"]
    if not locaux:
        st.info("No Los Angeles sensor in scope. The fusion is defined for the "
                "calibrated zone only.")
        return

    c1, c2, c3 = st.columns([1, 1, 1.2])
    debut = c1.date_input("From", value=pd.Timestamp("2026-12-01").date(),
                          key="fusion_debut")
    fin = c2.date_input("To", value=pd.Timestamp("2026-12-06").date(),
                        key="fusion_fin")
    methode = c3.selectbox("Fusion method", list(LIBELLE_FUSION),
                           format_func=lambda m: LIBELLE_FUSION[m],
                           key="fusion_methode")
    if debut > fin:
        st.error("`periode_invalide` — the start date is after the end date.")
        return

    cadres = []
    for fiche in locaux:
        donnees, err = client().mesures(code=fiche["code"], debut=str(debut),
                                        fin=str(fin), source="nettoyees")
        if err:
            montrer_erreur(err, fiche["code"])
            continue
        if donnees["statut"] == "periode_vide":
            continue
        nom = ("Reference station" if fiche["code"] == REFERENCE
               else fiche["code"])
        cadres.append(serie_en_cadre(donnees["points"], nom))

    fus, err = client().fusion(zone="los_angeles", methode=methode,
                               debut=str(debut), fin=str(fin))
    if err:
        montrer_erreur(err, "Fusion")
        return
    fusionnee = serie_en_cadre(fus.get("points") or [], "Fused value")
    cadres.append(fusionnee)

    cadres = [c for c in cadres if c["valeur"].notna().sum() > 0]
    if not cadres:
        st.info("No series carries a value over this period.")
        return
    df = pd.concat(cadres, ignore_index=True)

    # Ordre FIXE : la référence en premier, la fusion en dernier. La couleur
    # suit l'entité, donc changer la période ne repeint aucune courbe.
    ordre = (["Reference station"]
             + sorted(n for n in df["serie"].unique()
                      if n not in ("Reference station", "Fused value"))
             + ["Fused value"])
    ordre = [n for n in ordre if n in set(df["serie"])]

    _ecarts(df)

    graphique(ch.courbes_series(
        df, f"Reference, raw sensors and the fused value — "
            f"{LIBELLE_FUSION[methode]}",
        "The fused value is built from the raw sensors only; the reference "
        "station is shown to judge it, never to feed it. " + NOTE_TROUS,
        ordre=ordre, hauteur=400), cle="fusion_principal")
    table_sous_graphique(df.pivot_table(index="ts", columns="serie",
                                        values="valeur").reset_index())

    with st.expander("Hourly weights and coverage"):
        _poids(fus, methode)
        _couverture(df)


def _ecarts(df: pd.DataFrame):
    """Écart moyen à la référence, capteur par capteur et pour la fusion.

    POURQUOI ce tableau de cartes : c'est la mesure de l'avant / après. Un
    capteur brut s'écarte de la référence d'un certain nombre de µg/m³ ; la
    fusion doit faire mieux. Si elle fait moins bien, la carte le dit.
    """
    pivot = df.pivot_table(index="ts", columns="serie", values="valeur")
    if "Reference station" not in pivot.columns:
        st.caption("No reference station over this period: the gap to the "
                   "reference cannot be measured.")
        return
    reference = pivot["Reference station"]
    scores = []
    for nom in pivot.columns:
        if nom == "Reference station":
            continue
        ecart = (pivot[nom] - reference).abs().dropna()
        if len(ecart):
            scores.append((nom, float(ecart.mean()), len(ecart)))
    if not scores:
        return
    scores.sort(key=lambda s: s[1])
    colonnes = st.columns(len(scores))
    for colonne, (nom, mae, n) in zip(colonnes, scores):
        with colonne:
            th.kpi(nom, f"{mae:.2f}", "µg/m³",
                   f"mean gap to the reference · {n} shared hours")
    meilleur = scores[0][0]
    if meilleur == "Fused value":
        st.success("Over this period the **fused value is closer to the "
                   "reference than any single sensor**.")
    else:
        st.warning(f"Over this period **{meilleur} alone is closer to the "
                   f"reference than the fusion**. Fusion buys coverage here, "
                   f"not accuracy — a short period measures an episode, not a "
                   f"method.")


def _poids(fus: dict, methode: str):
    """Contribution horaire de chaque capteur à la valeur fusionnée."""
    lignes = []
    for p in fus.get("points") or []:
        for capteur, poids in (p["poids"] or {}).items():
            lignes.append({"ts": pd.to_datetime(p["ts"], utc=True),
                           "serie": capteur, "valeur": poids})
    if not lignes:
        st.info("No weights over this period: no sensor measured at all.")
        return
    d = pd.DataFrame(lignes)
    graphique(ch.courbes_series(
        d, f"Hourly weights — {LIBELLE_FUSION[methode]}",
        "Weights are renormalised over the sensors actually present, so they "
        "sum to 1. An hour with no sensor has no weight and no fused value.",
        ordre=sorted(d["serie"].unique()), unite="weight", hauteur=280),
        cle="fusion_poids")


def _couverture(df: pd.DataFrame):
    """Part des heures réellement mesurées, série par série."""
    total = df["ts"].nunique()
    lignes = []
    for nom, groupe in df.groupby("serie"):
        lignes.append({"code": nom,
                       "trous_pct": 100 * (1 - groupe["valeur"].notna().sum()
                                           / max(total, 1))})
    graphique(ch.barres_fiabilite(
        pd.DataFrame(lignes), "Missing hours over this period",
        "This is what the fusion buys: it keeps a value on hours where one "
        "sensor is silent."), cle="fusion_couverture")
