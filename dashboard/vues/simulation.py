# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Page « Simulation » — rejeu de l'historique heure par heure
# BUT     : montrer la chaîne en marche, et confronter chaque prévision à la
#           mesure qui est réellement arrivée ensuite.
# MÉTHODE : /flux/start, /flux/stop, /flux/state. Le suivi se rafraîchit dans un
#           fragment, pour ne pas relancer toute la page toutes les 3 s.
# POURQUOI un bandeau « SIMULATION » TOUJOURS visible : les valeurs de cette
#           page sont rejouées depuis l'historique, pas mesurées maintenant. Un
#           écran de démonstration sans ce bandeau serait pris pour du direct.
# LANGUE : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.commun import (MENTION_NON_CALIBRE, NOTE_TROUS, client,
                              graphique, montrer_erreur, table_sous_graphique)

LIBELLE_STATUT = {"inactif": "idle", "en_cours": "running",
                  "arret_demande": "stopping after the current step",
                  "arrete": "stopped", "termine": "finished", "erreur": "error"}


def afficher(fiches: list[dict]):
    # Le bandeau est écrit AVANT tout le reste, et sans condition.
    th.banniere("SIMULATION — HISTORICAL HOURS REPLAYED, NOT LIVE DATA",
                th.ETAT["warning"])
    th.entete("Simulated stream",
              "History replayed one hour at a time through the four agents")

    st.markdown(
        "At hour *t* the window stops at *t*, so a forecast can never see the "
        "future. Each forecast is then checked against the measurement that "
        "actually arrived.")

    etat, err = client().flux_etat()
    if err:
        montrer_erreur(err, "Simulation state")
        return

    en_cours = etat["en_cours"]
    codes = [c["code"] for c in fiches if c["fiabilite"] != "exclu"]

    c1, c2, c3, c4 = st.columns([1.4, 1, 1, 1])
    cible = c1.selectbox("Target",
                         ["zone: los_angeles"] + [f"sensor: {c}" for c in codes],
                         key="flux_cible", disabled=en_cours)
    debut = c2.date_input("Start from", value=pd.Timestamp("2026-11-20").date(),
                          key="flux_debut", disabled=en_cours)
    pas_max = c3.number_input("Steps", min_value=1, max_value=500, value=24,
                              key="flux_pas_max", disabled=en_cours,
                              help="One step is a full agent cycle, about 3.5 s.")
    vitesse = c4.number_input("Pause between steps (s)", min_value=0.0,
                              max_value=10.0, value=0.0, step=0.5,
                              key="flux_vitesse", disabled=en_cours)

    b1, b2, b3 = st.columns([1, 1, 2])
    if b1.button("Start simulation", type="primary", disabled=en_cours):
        corps = {"debut": str(debut), "pas_max": int(pas_max),
                 "vitesse": float(vitesse), "publier": False}
        if cible.startswith("zone: "):
            corps["zone"] = cible.removeprefix("zone: ")
        else:
            corps["code"] = cible.removeprefix("sensor: ")
        _, err = client().flux_demarrer(corps)
        if err:
            montrer_erreur(err, "Start")
        st.rerun()

    if b2.button("Stop", disabled=not en_cours):
        _, err = client().flux_arreter()
        if err:
            montrer_erreur(err, "Stop")
        st.rerun()

    b3.checkbox("Refresh automatically every 3 s", value=True, key="flux_auto",
                help="Turn this off to keep the screen still while reading.")

    if st.session_state.get("flux_auto") and en_cours:
        _suivi_auto()
    else:
        _suivi()


@st.fragment(run_every=3)
def _suivi_auto():
    """Rafraîchit le suivi toutes les 3 s sans relancer toute la page."""
    _suivi()


def _suivi():
    etat, err = client().flux_etat()
    if err:
        montrer_erreur(err, "Simulation state")
        return

    statut = etat["statut"]
    if statut == "erreur":
        st.error(f"The simulation failed.\n\n```\n{etat.get('erreur')}\n```")
    elif statut == "en_cours":
        st.info(f"Status: running — {etat['n_pas']} step(s) replayed.")
    elif statut == "inactif":
        st.caption("Status: idle. Nothing has been replayed yet.")
    else:
        st.success(f"Status: {LIBELLE_STATUT.get(statut, statut)} — "
                   f"{etat['n_pas']} step(s) replayed.")

    pas = etat.get("pas") or []
    if not pas:
        return

    d = pd.DataFrame(pas)
    d["ts"] = pd.to_datetime(d["ts"], utc=True)
    dernier = pas[-1]

    if dernier.get("reste") and statut == "en_cours":
        total = dernier["indice"] + dernier["reste"] + 1
        st.progress((dernier["indice"] + 1) / total,
                    text=f"Step {dernier['indice'] + 1} of {total}")

    cols = st.columns(4)
    with cols[0]:
        th.kpi("Replayed hour", dernier["ts"][:16].replace("T", " "),
               note="UTC — a past hour, replayed")
    with cols[1]:
        v = dernier["valeur_reelle"]
        th.kpi("Observed", "no measurement" if v is None else f"{v:.1f}",
               "µg/m³" if v is not None else "")
    with cols[2]:
        th.kpi("Cycle status", dernier["statut_final"] or "—")
    with cols[3]:
        th.kpi("Seconds per cycle", f"{d['duree_s'].mean():.1f}")

    if dernier.get("bulletin_non_calibre"):
        st.warning(MENTION_NON_CALIBRE)
    if dernier.get("bulletin_message"):
        st.info(dernier["bulletin_message"])

    # --- prévision confrontée à la mesure réelle ---
    verifs = []
    for p in pas:
        for v in p["verifications"]:
            verifs.append({"ts": pd.to_datetime(p["ts"], utc=True),
                           "horizon_h": v["horizon_h"],
                           "valeur_prevue": v["valeur_prevue"],
                           "valeur_reelle": v["valeur_reelle"],
                           "erreur": v["erreur"], "modele": v["modele"]})

    st.markdown("##### Forecast against what actually happened")
    if not verifs:
        st.caption("No forecast has come due yet — the first checks appear from "
                   "the second step on.")
        return

    v = pd.DataFrame(verifs)
    trace = pd.concat([
        v[["ts", "valeur_reelle"]].drop_duplicates("ts")
        .rename(columns={"valeur_reelle": "valeur"}).assign(serie="Observed"),
        *[v[v["horizon_h"] == h][["ts", "valeur_prevue"]]
          .rename(columns={"valeur_prevue": "valeur"})
          .assign(serie=f"Forecast +{h} h")
          for h in sorted(v["horizon_h"].unique())]], ignore_index=True)
    ordre = ["Observed"] + [f"Forecast +{h} h"
                            for h in sorted(v["horizon_h"].unique())]
    graphique(ch.courbes_series(
        trace, "Replayed hours: what was forecast, and what was measured",
        "Each forecast is placed on the hour it targeted. " + NOTE_TROUS,
        ordre=ordre), cle="sim_courbe")

    # biais = moyenne de (prévu - réel), signée : elle dit si le modèle
    # surestime ou sous-estime. La MAE, elle, ne porte pas de signe.
    verifiees = v.dropna(subset=["erreur"]).copy()
    verifiees["ecart_signe"] = (verifiees["valeur_prevue"]
                                - verifiees["valeur_reelle"])
    scores = (verifiees.groupby("horizon_h")
              .agg(mae=("erreur", "mean"), n=("erreur", "size"),
                   biais=("ecart_signe", "mean")).reset_index())
    for r in scores.itertuples():
        sens = ("over-forecasting" if r.biais > 0.05
                else "under-forecasting" if r.biais < -0.05
                else "no systematic direction")
        st.caption(f"**+{int(r.horizon_h)} h** · n={int(r.n)} · "
                   f"MAE {r.mae:.3f} µg/m³ · bias {r.biais:+.3f} — {sens}. "
                   f"A short replay measures an episode, not a model.")

    table_sous_graphique(v, "Show every checked forecast")
    table_sous_graphique(
        d[["indice", "ts", "valeur_reelle", "statut_final", "coherence",
           "n_anomalies", "duree_s"]], "Show every replayed step")
