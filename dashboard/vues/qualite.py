# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Page « Quality » — VUE EXPERTE
# BUT     : dire ce que valent les données et les prévisions : heures
#           manquantes, fiabilité, calibration, et prévision contre persistance.
# MÉTHODE : /capteurs pour la fiabilité, /forecast/quality pour les scores déjà
#           calculés sur la période de test.
# POURQUOI la persistance est montrée même quand elle gagne : un modèle battu
#           par « je répète la dernière valeur » n'est pas utile, et le cacher
#           rendrait la page flatteuse et fausse.
# POURQUOI les capteurs EXCLUS paraissent ici, et seulement ici : c'est la page
#           qui documente les limites. Dans les vues de lecture, ils n'ont rien
#           à faire.
# LANGUE : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.commun import (cadre_carte, client, graphique, montrer_erreur,
                              table_sous_graphique)

VERDICTS = {"modele_utile": ("the learned model beats persistence", "good"),
            "persistance_meilleure": ("persistence wins — the model is not used",
                                      "warning"),
            "indecidable": ("too few points to decide", "info")}


def afficher(fiches: list[dict]):
    th.entete("Quality and evaluation",
              "What the data and the forecasts are actually worth")

    onglets = st.tabs(["Sensor reliability", "Forecast vs persistence"])
    with onglets[0]:
        _fiabilite(fiches)
    with onglets[1]:
        _previsions()


# =====================================================================
# fiabilité des capteurs
# =====================================================================
def _fiabilite(fiches: list[dict]):
    carte = cadre_carte(fiches)
    if carte.empty:
        st.info("No sensor with coordinates.")
        return

    cols = st.columns(4)
    with cols[0]:
        th.kpi("Sensors", len(fiches), note="all of them, excluded included")
    with cols[1]:
        n = sum(1 for c in fiches if c["calibrable"])
        th.kpi("Calibrated", n, note="co-located with a reference station")
    with cols[2]:
        n = sum(1 for c in fiches if c["fiabilite"] == "peu_fiable")
        th.kpi("Low reliability", n, note="50 % to 80 % missing hours")
    with cols[3]:
        n = sum(1 for c in fiches if c["fiabilite"] == "exclu")
        th.kpi("Excluded", n, note="over 80 % missing — no alert, no anomaly")

    graphique(ch.barres_fiabilite(
        carte, "Missing hours by sensor, over the whole dataset",
        "Dotted lines: 50 % = read with caution, 80 % = excluded. These are "
        "rules of the project, not display settings."), cle="qual_fiabilite")

    st.markdown("##### What the reference monitor changes")
    st.markdown(
        "- Every Los Angeles station sits within about 1 km of the AirNow "
        "reference monitor, so its readings are **confirmed**: anomalies use "
        "the absolute 35 µg/m³ threshold, and a health alert is allowed.\n"
        "- Without a co-located reference, a sensor can only be compared with "
        "itself: anomalies fall back to that site's own p99, and **no health "
        "advice is issued**. The database refuses a health alert on "
        "unconfirmed data, by a CHECK constraint — the rule holds whatever "
        "the interface shows.\n"
        "- The gap between a raw sensor and the reference, and the gap after "
        "fusion, are measured on the **Fusion** page, over the period you pick "
        "there.")

    table_sous_graphique(
        carte[["code", "ville", "pays", "status", "fiabilite", "trous_pct",
               "seuil_local"]], "Show the sensor table")


# =====================================================================
# prévision contre persistance
# =====================================================================
def _previsions():
    qual, err = client().qualite_previsions(zone="los_angeles")
    if err:
        montrer_erreur(err, "Forecast quality")
        return
    if not qual["qualite"]:
        st.info("**Not available for this zone.** No scored forecast yet.")
        return

    q = pd.DataFrame(qual["qualite"])
    barres = pd.DataFrame({"horizon": [f"+{int(h)} h" for h in q["horizon_h"]],
                           "mae": q["mae"], "n": q["n"]})
    graphique(ch.barres_erreur(
        barres, "Mean absolute error by horizon, Los Angeles",
        "Lower is better. Measured on the test period, which the models never "
        "saw during training."), cle="qual_mae")

    for r in q.itertuples():
        libelle, ton = VERDICTS.get(r.verdict, (r.verdict, "info"))
        texte = (f"**+{r.horizon_h} h** · {r.modele} · n={r.n} · "
                 f"RMSE {r.rmse:.3f} vs persistence {r.rmse_persistance:.3f} "
                 f"({r.gain_rmse_pct:+.1f} %) — {libelle}")
        if ton == "warning":
            st.warning(texte)
        elif ton == "good":
            st.success(texte)
        else:
            st.info(texte)

    st.caption("Persistence means repeating the last known value. A model that "
               "does not beat it is not used — that is the rule the project "
               "applies, and it is reported here even when it is unflattering.")
    st.caption("No forecast exists outside the calibrated Los Angeles zone: "
               "**not available for the Moroccan sensors**, because the models "
               "were never trained there.")
    table_sous_graphique(q, "Show the scoring table")
