# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Page « Alerts » — sanitaires et anomalies locales, séparées
# BUT     : ne jamais mélanger une alerte sanitaire, qui n'existe que sur des
#           données calibrées, avec une anomalie locale, qui dit seulement
#           « cette valeur est inhabituelle pour ce site ».
# MÉTHODE : deux onglets distincts alimentés par /alerts, plus un onglet pour
#           les pics prévus et les pannes de capteur.
# POURQUOI cette séparation à l'écran, même à Los Angeles où tout est calibré :
#           une liste mélangée laisserait croire qu'une valeur « inhabituelle
#           pour ce site » est un avis sanitaire. La base interdit déjà
#           l'inverse par une contrainte CHECK ; l'interface rend la même
#           distinction visible, et l'onglet vide est une information.
# LANGUE : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.commun import (ZONE, client, graphique, montrer_erreur,
                              table_sous_graphique)

NIVEAUX = ["info", "vigilance", "alerte"]
# Les codes restent ceux de la base ; seul l'affichage est traduit.
NIVEAU_EN = {"info": "Info", "vigilance": "Watch", "alerte": "Alert"}

# Conseils enregistrés avec les alertes (src/tools/alertes.py et superviseur).
# Un test vérifie que chaque conseil par défaut du moteur figure ici.
CONSEIL_ALERTE_EN = {
    "Limiter les activités en extérieur, surtout pour les personnes sensibles.":
        "Limit outdoor activities, especially if you are sensitive to air "
        "pollution.",
    "Situation à surveiller ; les personnes sensibles peuvent réduire les "
    "efforts en extérieur.":
        "Keep an eye on the situation; sensitive people can cut back on "
        "outdoor effort.",
    "Pic annoncé par le modèle de prévision : éviter les efforts intenses en "
    "extérieur.":
        "Peak announced by the forecast model: avoid hard outdoor effort.",
    "Vérifier le capteur : silence prolongé ou mesures invraisemblables.":
        "Check the sensor: long silence or implausible readings.",
    "Vérifier le capteur : alimentation, connexion, ou arrêt définitif de la "
    "station.":
        "Check the sensor: power, connection, or a station shut down for good.",
    "Épisode probable de poussière ou de pollution locale. Faute de station "
    "de référence, la valeur ne peut pas être confirmée : à recouper avant "
    "toute consigne sanitaire.":
        "Probably local dust or pollution. With no reference monitor, the "
        "value cannot be confirmed: cross-check it before giving any health "
        "advice.",
}


def afficher():
    th.entete("Alerts", "Health alerts and local anomalies do not say the "
                        "same thing")

    c1, c2 = st.columns([1.4, 1])
    niveaux = c1.multiselect("Levels", NIVEAUX, default=NIVEAUX,
                             format_func=lambda n: NIVEAU_EN.get(n, n),
                             key="alertes_niveaux")
    limite = c2.slider("Rows read from the API", 20, 500, 200, step=20,
                       key="alertes_limite")

    rep, err = client().alertes(zone=ZONE, limite=limite)
    if err:
        montrer_erreur(err, "Alerts")
        return
    if not rep["alertes"]:
        st.info("No alert stored yet. Load the database: python db/load_data.py")
        return

    a = pd.DataFrame(rep["alertes"])
    a["ts_emission"] = pd.to_datetime(a["ts_emission"], utc=True)
    a = a[a["niveau"].isin(niveaux)] if niveaux else a.iloc[0:0]
    if a.empty:
        st.info("No alert matches the selected levels.")
        return

    # --- synthèse ------------------------------------------------------
    cols = st.columns(4)
    with cols[0]:
        th.kpi("Health alerts", int((a["type"] == "sanitaire").sum()),
               note="calibrated data only — enforced by a database CHECK")
    with cols[1]:
        th.kpi("Local anomalies", int((a["type"] == "anomalie_locale").sum()),
               note="each site against its own p99")
    with cols[2]:
        th.kpi("Forecast peaks", int((a["type"] == "pic_prevu").sum()),
               note="issued 1 to 3 hours ahead")
    with cols[3]:
        th.kpi("Sensor outages", int((a["type"] == "panne_capteur").sum()),
               note="a station stopped reporting")

    comptes = a.groupby("type").size().rename("n").reset_index()
    comptes["libelle"] = comptes["type"].map(ch.LIBELLE_TYPE)
    graphique(ch.barres_alertes(
        comptes, "Stored alerts by type",
        "Health alerts exist only on data confirmed by a reference monitor. "
        "A local anomaly carries no health advice and is capped at the "
        "Watch level."),
        cle="alertes_types")

    onglets = st.tabs(["Health alerts", "Local anomalies",
                       "Forecast peaks and outages"])
    with onglets[0]:
        st.caption("Calibrated sensors only, against the absolute 35 µg/m³ "
                   "threshold. These are the only alerts that may carry health "
                   "advice.")
        _liste(a[a["type"] == "sanitaire"])
    with onglets[1]:
        locales = a[a["type"] == "anomalie_locale"]
        if locales.empty:
            st.info("**None in Los Angeles.** A local anomaly only says « this "
                    "value is unusual for this site », and it is what the "
                    "system falls back to when a sensor has no reference "
                    "monitor. Every Los Angeles station has one, so its "
                    "readings get a real health level instead.")
        else:
            st.warning("**Unconfirmed data.** These alerts say a value is "
                       "unusual for its own site, measured against that site's "
                       "p99. They are not health alerts and carry no advice.")
        _liste(locales)
    with onglets[2]:
        _liste(a[a["type"].isin(["pic_prevu", "panne_capteur"])])


def _lieu(r) -> str:
    return r.capteur or r.ville or (r.zone or "").replace("_", " ").title()


def _message_en(r) -> str:
    """Phrase anglaise d'une alerte, écrite depuis ses champs structurés.

    POURQUOI ne pas traduire le message stocké : il est en français et porte
    déjà ses chiffres. Le relire serait fragile ; les champs disent la même
    chose. Un conseil inconnu n'est pas inventé : on signale qu'il existe.
    """
    def nombre(v):
        return f"{v:.1f} µg/m³" if pd.notna(v) else "an unrecorded value"

    if r.type == "sanitaire":
        texte = (f"PM2.5 reached {nombre(r.valeur)}, above the "
                 f"{nombre(r.seuil)} health threshold.")
    elif r.type == "pic_prevu":
        h = int(r.horizon_h) if pd.notna(r.horizon_h) else None
        quand = f" {h} hour{'s' if h != 1 else ''} ahead" if h else ""
        texte = (f"PM2.5 was forecast to peak at {nombre(r.valeur)}{quand} "
                 f"(peak threshold {nombre(r.seuil)}).")
    elif r.type == "anomalie_locale":
        texte = (f"Unusual for this site: {nombre(r.valeur)}, against "
                 f"{nombre(r.seuil)} for its busiest hours (p99).")
    elif r.type == "panne_capteur":
        texte = "No usable measurement was received."
    else:
        texte = "Something was flagged here."
    if r.recommandation:
        conseil = CONSEIL_ALERTE_EN.get(r.recommandation.strip())
        texte += (f" Advice at the time: {conseil}" if conseil else
                  " The advice recorded with it is available in French only.")
    return texte


def _liste(d: pd.DataFrame):
    """Liste d'alertes en lignes lisibles, sans JSON ni colonne technique."""
    if d.empty:
        st.info("No alert of this kind in the rows read.")
        return
    d = d.sort_values("ts_emission", ascending=False)

    for r in d.head(30).itertuples():
        # GRIS pour une donnée non calibrée : lui donner une couleur de
        # gravité sanitaire ferait passer une anomalie locale pour un avis de
        # santé, que les données ne permettent pas de tenir.
        if r.donnees_non_calibrees:
            couleur, icone = th.GRIS_NON_CALIBRE, "○"
        else:
            couleur = ch.COULEUR_NIVEAU.get(r.niveau, th.TEXTE_SECONDAIRE)
            icone = ch.ICONE_NIVEAU.get(r.niveau, "•")
        lieu = _lieu(r)
        entete = (f"{r.ts_emission:%d %b %Y %H:%M} UTC · "
                  f"{ch.LIBELLE_TYPE.get(r.type, r.type)} · "
                  f"{NIVEAU_EN.get(r.niveau, r.niveau)}"
                  + (f" · {lieu}" if lieu else ""))
        message = _message_en(r)
        if r.donnees_non_calibrees:
            message = "[uncalibrated data, no health advice] " + message
        th.ligne_alerte(icone, couleur, entete, message)

    if len(d) > 30:
        st.caption(f"Showing the 30 most recent of {len(d)}.")
    table = d.assign(type=d["type"].map(ch.LIBELLE_TYPE).fillna(d["type"]),
                     niveau=d["niveau"].map(NIVEAU_EN).fillna(d["niveau"]))
    table_sous_graphique(
        table[["ts_emission", "type", "niveau", "capteur", "ville", "valeur",
               "seuil", "donnees_non_calibrees"]].rename(columns={
                   "ts_emission": "Issued (UTC)", "type": "Type",
                   "niveau": "Level", "capteur": "Sensor", "ville": "City",
                   "valeur": "Value (µg/m³)", "seuil": "Threshold (µg/m³)",
                   "donnees_non_calibrees": "Uncalibrated"}),
        "Show these alerts as a table")
