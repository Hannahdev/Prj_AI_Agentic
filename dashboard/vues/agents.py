# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Page « Agents » — la vitrine « IA agentique »
# BUT     : montrer le graphe LangGraph, lancer un cycle, et relire le journal
#           des décisions.
# MÉTHODE : le schéma est écrit en DOT et rendu par st.graphviz_chart. Il
#           reproduit exactement le câblage de src/agents/graphe.py : un seul
#           nœud de routage, le superviseur, et chaque agent qui lui revient.
# POURQUOI dessiner le graphe plutôt que le décrire : c'est la structure qui
#           fait le projet « agentique ». Une liste de quatre noms ne montre pas
#           la boucle de décision, ni les deux sorties.
# LANGUE : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.commun import (MENTION_NON_CALIBRE, client, graphique,
                              montrer_erreur, table_sous_graphique)

# Le schéma suit graphe.py : START → superviseur, routage conditionnel vers les
# quatre agents et les deux nœuds de clôture, retour systématique au superviseur.
DOT = f"""
digraph G {{
  bgcolor="transparent";
  rankdir=LR;
  nodesep=0.35; ranksep=1.1;
  node [shape=box style="rounded,filled" fontname="Segoe UI" fontsize=11
        color="{th.BORDURE}" fontcolor="{th.TEXTE}" fillcolor="{th.SURFACE_HAUTE}"];
  // decorate=true relie chaque étiquette à SON arête par un trait : sur un
  // graphe en éventail, graphviz pose sinon les libellés côte à côte et on ne
  // sait plus quelle condition va vers quel agent.
  edge [color="{th.TEXTE_SECONDAIRE}" fontname="Segoe UI" fontsize=9
        fontcolor="{th.TEXTE_SECONDAIRE}" decorate=true];

  start [label="START" shape=circle fillcolor="{th.PALETTE[1]}" fontcolor="#ffffff"];
  sup   [label="Supervisor\\n(routing)" fillcolor="{th.ACCENT}" fontcolor="#06231f"];
  col   [label="Collector\\nreads the data"];
  cal   [label="Cross-calibrator\\nchecks the neighbours"];
  pre   [label="Peak forecaster\\n1 to 3 hours ahead"];
  rec   [label="Citizen advisor\\nwrites the bulletin"];
  panne [label="Outage\\nalert" fillcolor="{th.ETAT['critical']}" fontcolor="#ffffff"];
  fin   [label="Close" fillcolor="{th.ETAT['good']}" fontcolor="#ffffff"];
  end   [label="END" shape=circle fillcolor="{th.SURFACE_HAUTE}"];

  start -> sup;
  sup -> col   [label="no data yet"];
  sup -> cal   [label="data present"];
  sup -> pre   [label="data valid"];
  sup -> rec   [label="forecast ready"];
  sup -> panne [label="3 attempts failed"];
  sup -> fin   [label="bulletin done"];
  col -> sup; cal -> sup; pre -> sup; rec -> sup;
  panne -> end; fin -> end;
}}
"""


def afficher(sante: dict, fiches: list[dict]):
    th.entete("Agents", "Four agents and one supervisor, on a LangGraph graph")

    st.graphviz_chart(DOT, width="stretch")
    st.caption("Every arrow out of the supervisor is a decision, and every "
               "decision is written to the database with its reason. No data → "
               "up to 3 collection attempts, then an outage alert. Incoherent "
               "data → one pass back to the calibrator, then carry on while "
               "reporting the degradation. Valid data → forecast, then advice.")

    _lancer(fiches)
    st.divider()
    _journal()
    _diagnostic(sante)


def _lancer(fiches: list[dict]):
    st.markdown("##### Run one cycle")
    codes = [c["code"] for c in fiches if c["fiabilite"] != "exclu"]
    c1, c2, c3, c4 = st.columns([1.4, 1, 1, 1])
    cible = c1.selectbox("Target",
                         ["zone: los_angeles"] + [f"sensor: {c}" for c in codes],
                         key="agents_cible")
    referentiel = c2.selectbox("Reference scale", ["epa", "oms"],
                               key="agents_referentiel",
                               help="EPA 2024 revision, or WHO 2021 guidelines.")
    public = c3.selectbox("Audience",
                          ["population_generale", "personnes_sensibles"],
                          key="agents_public")
    publier = c4.checkbox("Write alerts", value=False, key="agents_publier",
                          help="Off by default: the cycle is computed and fully "
                               "traced, but nothing is written to the alert "
                               "table.")

    if st.button("Run one cycle", type="primary"):
        corps = {"referentiel": referentiel, "public": public,
                 "publier": publier}
        if cible.startswith("zone: "):
            corps["zone"] = cible.removeprefix("zone: ")
        else:
            corps["code_capteur"] = cible.removeprefix("sensor: ")
        with st.spinner("Running the four agents — about 3.5 s…"):
            resultat, err = client().lancer_agents(corps)
        if err:
            montrer_erreur(err, "Agent run")
        else:
            st.session_state["dernier_run"] = resultat

    resultat = st.session_state.get("dernier_run")
    if resultat:
        _afficher_run(resultat)


def _afficher_run(resultat: dict):
    """Affiche le résultat d'un cycle, bulletin et garde-fous compris."""
    statut = resultat["statut_final"]
    entete = f"**{statut}** — {resultat.get('motif_final') or ''}"
    if statut == "termine":
        st.success(entete)
    elif statut == "panne":
        st.error(entete)
    else:
        st.warning(entete)

    cols = st.columns(4)
    with cols[0]:
        th.kpi("Target", resultat["cible"])
    with cols[1]:
        coherence = (resultat.get("coherence") or {}).get("statut") or "—"
        th.kpi("Coherence", coherence,
               note="'indecidable' = no neighbour within 50 km")
    with cols[2]:
        anomalies = resultat.get("anomalies") or {}
        th.kpi("Anomalies", anomalies.get("n_anomalies", "—"),
               note=f"threshold rule: {anomalies.get('seuil_origine') or '—'}")
    with cols[3]:
        th.kpi("Collection attempts", resultat.get("essais_collecte", 0))

    if resultat.get("degradation"):
        st.warning(f"**Degradation reported.** {resultat['degradation']}")

    bulletin = resultat.get("bulletin")
    if bulletin:
        st.markdown("##### Citizen bulletin produced by this cycle")
        if bulletin.get("non_calibre"):
            st.warning(MENTION_NON_CALIBRE)
        st.info(bulletin["message"])
        conseils = bulletin.get("conseils") or []
        if conseils:
            for c in conseils:
                st.markdown(f"- {c}")
        else:
            st.caption("No advice listed. On a sensor without a reference "
                       "monitor this is "
                       "required by the data contract, not an omission.")

    previsions = resultat.get("previsions") or []
    if previsions:
        p = pd.DataFrame(previsions)
        graphique(ch.aire_horizon(pd.DataFrame({
            "horizon": [f"+{int(h)} h" for h in p["horizon_h"]],
            "valeur": p["valeur_prevue"], "pic": p["pic_annonce"]}),
            "Forecasts from this cycle", "Red marks an announced peak."),
            cle="agents_run_prev")

    with st.expander("Full agent journal for this cycle"):
        for ligne in resultat.get("journal") or []:
            st.text(ligne)


def _journal():
    st.markdown("##### Decision log")
    runs, err = client().runs(limite=10)
    if err:
        montrer_erreur(err, "Run history")
        return
    if not runs["runs"]:
        st.info("No run recorded yet.")
        return
    r = pd.DataFrame(runs["runs"])
    r["debut"] = pd.to_datetime(r["debut"], utc=True)

    # On présente les passages par leur heure, pas par leur identifiant : le
    # run_id reste disponible, mais il n'a pas à être l'étiquette principale.
    etiquettes = {f"{d:%d %b %H:%M} · {e} steps": rid
                  for rid, d, e in zip(r["run_id"], r["debut"], r["etapes"])}
    choix = st.selectbox("Run", list(etiquettes), key="agents_run_choisi")
    if not choix:
        return
    journal, err = client().journal(etiquettes[choix])
    if err:
        montrer_erreur(err, "Decision log")
        return
    d = pd.DataFrame(journal["decisions"])
    if d.empty:
        st.info("This run has no recorded decision.")
        return
    d["ts"] = pd.to_datetime(d["ts"], utc=True)
    st.caption(f"{journal['n']} decisions, in order. Every agent step is "
               "recorded in the database, so a run can be re-read long after.")
    st.dataframe(
        d[["agent", "action", "outil", "statut", "duree_ms",
           "justification"]].rename(columns={
               "agent": "Agent", "action": "Action", "outil": "Tool",
               "statut": "Status", "duree_ms": "ms", "justification": "Why"}),
        width="stretch", hide_index=True)
    st.caption(f"Run id: `{etiquettes[choix]}`")


def _diagnostic(sante: dict):
    """Diagnostic technique, replié : il n'encombre aucune vue de lecture."""
    with st.expander("Technical diagnostics"):
        cols = st.columns(3)
        with cols[0]:
            th.kpi("API", sante.get("api") or "—",
                   note=f"status: {sante.get('statut')}")
        with cols[1]:
            th.kpi("Database", sante.get("base") or "—",
                   note=sante.get("detail") or "connected")
        with cols[2]:
            th.kpi("Cleaned measurements", sante.get("n_mesures") or 0)
        st.json(sante, expanded=False)
        st.caption("The dashboard never opens the database: every figure on "
                   "every page comes from an HTTP route.")
