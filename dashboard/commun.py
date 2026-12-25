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

import json

import pandas as pd
import streamlit as st

from dashboard.api_client import API_PAR_DEFAUT, ClientAPI

# =====================================================================
# périmètre de l'application
# =====================================================================
# Une seule ville, une seule zone : l'application est l'assistant local de
# Los Angeles. Les capteurs d'autres villes restent EN BASE et restent lisibles
# par l'API en les nommant ; ils n'entrent simplement dans aucune page.
VILLE = "Los Angeles"
ZONE = "los_angeles"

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
    """Les capteurs que l'application montre : ceux de Los Angeles.

    POURQUOI filtrer ici alors que l'API répond déjà pour Los Angeles : c'est
    le point de passage de toutes les pages. Un capteur d'une autre ville
    arrivé par un appel direct, un cache ou un paramètre d'URL n'a aucun chemin
    pour atteindre l'écran. Le périmètre tient en un seul endroit.
    """
    garde = [c for c in fiches if c["ville"] == VILLE]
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
# Six heures : la page d'accueil REUTILISE le dernier cycle connu pour chaque
# zone au lieu d'en lancer un à chaque ouverture. POURQUOI : un cycle laisse
# dix décisions dans la mémoire des agents. Si trois cycles partaient à chaque
# affichage, le journal de la page Agents finirait rempli de passages déclenchés
# par un simple coup d'œil, et on n'y lirait plus les vraies évaluations.
# Le bouton « Refresh » de la page d'accueil vide ce cache à la demande.
FRAICHEUR_RUN_S = 6 * 3600


@st.cache_data(ttl=FRAICHEUR_RUN_S, show_spinner=False)
def run_agents_cache(base_url: str, zone: str | None, code: str | None,
                     referentiel: str = "epa"):
    """Dernier cycle connu du graphe LangGraph pour une zone, EN LECTURE SEULE.

    Renvoie (resultat, erreur, heure de lecture). Le premier appel lance un
    cycle ; pendant six heures, tous les suivants relisent le même résultat.

    POURQUOI passer par les agents et non par un calcul local : le niveau, les
    conseils et la mention de non-calibration sont décidés par
    `src/tools/recommandation.py`, appelé par l'agent Recommandeur-Citoyen. Le
    tableau de bord ne doit pas en tenir une deuxième version, qui finirait par
    diverger du contrat vérifié côté API.

    POURQUOI `publier: False` : la vue citoyen LIT l'état du système. Elle ne
    doit écrire aucune alerte en base simplement parce qu'une page a été
    ouverte. Le bouton d'écriture reste sur la page Agents.

    POURQUOI ne pas relire le journal stocké plutôt que relancer un cycle :
    VÉRIFIÉ. La ligne du Recommandeur dans `decisions_agents` ne garde que le
    niveau, le message français, `non_calibre` et le type d'alerte — ni indice
    AQI, ni liste de conseils, ni valeurs de prévision. Le journal ne suffit
    donc pas à peindre la carte ; c'est le cycle mis en cache qui tient ce rôle.
    """
    corps = {"publier": False, "referentiel": referentiel}
    if zone:
        corps["zone"] = zone
    if code:
        corps["code_capteur"] = code
    resultat, err = ClientAPI(base_url).lancer_agents(corps)
    return resultat, err, pd.Timestamp.utcnow()


# Un échec du modèle (surcharge, réseau, délai) est passager : le garder six
# heures priverait la page de Gemini longtemps après son retour. Ne pas le
# garder du tout ferait attendre jusqu'à 5 s à chaque clic. D'où dix minutes.
REPRISE_ECHEC_S = 10 * 60


class _MiseEnMotsRefusee(Exception):
    """Aucun texte retenu. Une exception n'est jamais mise en cache."""


@st.cache_data(ttl=FRAICHEUR_RUN_S, show_spinner=False)
def _mise_en_mots_reussie(faits_json: str):
    from dashboard import formulation
    resultat, raison = formulation.formuler(json.loads(faits_json))
    if resultat is None:
        raise _MiseEnMotsRefusee(raison)
    return resultat, raison


@st.cache_data(ttl=REPRISE_ECHEC_S, show_spinner=False)
def _mise_en_mots_recente(faits_json: str):
    try:
        return _mise_en_mots_reussie(faits_json)
    except _MiseEnMotsRefusee as e:
        return None, str(e)


def mise_en_mots_cache(faits_json: str):
    """Mise en mots de la carte : six heures si réussie, dix minutes sinon.

    Renvoie (resultat | None, raison), exactement comme `formulation.formuler`.

    POURQUOI un cache ici : les faits ne changent que lorsque le cycle change.
    Sans cache, le moindre clic — cocher une case, ouvrir un dépliant —
    relancerait un appel au modèle, ralentirait la page et userait le quota
    en reformulations identiques.

    POURQUOI la clé est une chaîne JSON : Streamlit exige des arguments
    hachables, et un dictionnaire ne l'est pas. Le JSON trié rend deux séries
    de faits identiques strictement interchangeables.

    Le bouton « Refresh now » vide ce cache en même temps que celui des
    agents : un nouveau cycle mérite une nouvelle phrase.
    """
    return _mise_en_mots_recente(faits_json)


def _vider_mise_en_mots():
    _mise_en_mots_recente.clear()
    _mise_en_mots_reussie.clear()


mise_en_mots_cache.clear = _vider_mise_en_mots
