# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Outils partagés par les pages du tableau de bord
# BUT     : le client API mémorisé, l'affichage d'erreur, la mise en cadre des
#           séries, et les garde-fous de calibration — écrits une fois.
# MÉTHODE : fonctions sans état, sauf le client gardé en session_state.
# POURQUOI: six pages répétaient le même code de conversion et le même bandeau
#           « NOT CALIBRATED ». Un garde-fou recopié six fois est un garde-fou
#           qui finit par manquer dans la septième page.
# LANGUE  : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard.api_client import API_PAR_DEFAUT, ClientAPI

MENTION_NON_CALIBRE = (
    "**NOT CALIBRATED.** No reference station is co-located with this sensor, so "
    "its readings cannot be confirmed. Values above 35 µg/m³ may be real dust, but "
    "nothing here proves it. Anomalies use this site's own p99 instead of the "
    "absolute threshold, and **no health advice can be issued** — that is a rule of "
    "the data contract, not a missing feature.")

NOTE_TROUS = "Missing hours stay empty — the project never imputes a measurement."


def client() -> ClientAPI:
    url = st.session_state.get("api_url", API_PAR_DEFAUT)
    if st.session_state.get("_client_url") != url:
        st.session_state["_client"] = ClientAPI(url)
        st.session_state["_client_url"] = url
    return st.session_state["_client"]


def montrer_erreur(err: dict, contexte: str = ""):
    """Affiche le corps d'erreur normalisé de l'API, aide comprise."""
    if not err:
        return
    titre = f"{contexte} — " if contexte else ""
    st.error(f"{titre}`{err['erreur']}`"
             + (f" (HTTP {err['code_http']})" if err.get("code_http") else "")
             + f"\n\n{err['detail']}")
    if err.get("aide"):
        st.caption(f"What you can do: {err['aide']}")


def graphique(fig, cle: str | None = None):
    """Trace une figure Plotly, ou ne fait rien si elle est vide."""
    if fig is None:
        return
    st.plotly_chart(fig, width="stretch", key=cle,
                    config={"displayModeBar": False, "scrollZoom": False})


def table_sous_graphique(df: pd.DataFrame, libelle="Show the data as a table"):
    """Vue tableau sous chaque graphique, repliée par défaut.

    POURQUOI: la règle d'accessibilité impose une sortie non graphique. Repliée,
    elle n'encombre pas la page — la refonte demandait d'éviter les tableaux
    bruts étalés partout, pas de les supprimer.
    """
    if df is None or df.empty:
        return
    with st.expander(libelle):
        st.dataframe(df, width="stretch", hide_index=True)


def badge_calibration(calibrable: bool, fiabilite: str | None = None):
    if not calibrable:
        st.warning(MENTION_NON_CALIBRE)
    if fiabilite == "exclu":
        st.error("**EXCLUDED SENSOR.** More than 80 % of its hours are missing. It "
                 "feeds no anomaly and no alert; the API answers 409 on its "
                 "anomalies. It is shown here only to document the gap.")
    elif fiabilite == "peu_fiable":
        st.info("**LOW RELIABILITY.** Between 50 % and 80 % of its hours are "
                "missing. Read its series with that in mind.")


def serie_en_cadre(points: list[dict], nom: str) -> pd.DataFrame:
    """Transforme une liste de points de l'API en DataFrame tracable."""
    if not points:
        return pd.DataFrame(columns=["ts", "valeur", "serie"])
    d = pd.DataFrame(points)
    d["ts"] = pd.to_datetime(d["ts"], utc=True)
    d["serie"] = nom
    # Type imposé : une série entièrement manquante arriverait sinon en colonne
    # d'objets, et pandas déprécie la concaténation de colonnes tout-NA dont le
    # type doit être deviné.
    d["valeur"] = pd.to_numeric(d["valeur"], errors="coerce").astype("float64")
    return d[["ts", "valeur", "serie"]]


def capteurs_visibles(fiches: list[dict]) -> list[dict]:
    villes = st.session_state.get("villes") or []
    garde = [c for c in fiches if not villes or c["ville"] in villes]
    if not st.session_state.get("voir_exclus", True):
        garde = [c for c in garde if c["fiabilite"] != "exclu"]
    return garde


def cadre_carte(visibles: list[dict]) -> pd.DataFrame:
    """Tableau des capteurs géolocalisés, avec leur statut de calibration."""
    return pd.DataFrame([{
        "code": c["code"], "ville": c["ville"], "pays": c["pays"],
        "status": ("Excluded" if c["fiabilite"] == "exclu"
                   else "Calibrated" if c["calibrable"] else "Uncalibrated"),
        "fiabilite": c["fiabilite"],
        "trous_pct": c["trous_pct"], "seuil_local": c["seuil_local"],
        "latitude": c["latitude"], "longitude": c["longitude"],
        "type": c["type"], "licence": c["licence"],
    } for c in visibles if c["latitude"] is not None])


def milliers(n) -> str:
    """99441 -> « 99 441 ». Espace fine insécable, pas de virgule anglaise."""
    try:
        return f"{int(n):,}".replace(",", " ")
    except (TypeError, ValueError):
        return "—"


# =====================================================================
# cache de lecture
# =====================================================================
@st.cache_data(ttl=300, show_spinner=False)
def previsions_cachees(base_url: str, zone: str, seuil: str,
                       horizons: tuple[int, ...]):
    """Prévisions mises en cache 5 minutes.

    POURQUOI : MESURÉ. /forecast relit toute la série fusionnée à chaque appel,
    et son temps de réponse va de 0,2 s à plus de 30 s selon la charge. Sur la
    page d'accueil — celle que le citoyen ouvre en premier — cette variabilité
    affichait parfois un bloc « timeout » à la place de la prévision.

    Le cache ne masque rien : les données de prévision ne changent qu'à l'heure,
    et 5 minutes restent très en deçà. L'URL de l'API fait partie de la clé,
    pour qu'un changement d'adresse ne resserve pas l'ancienne réponse.
    """
    return ClientAPI(base_url).previsions(zone=zone, seuil=seuil,
                                          horizons=list(horizons))
