# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Tableau de bord Streamlit (étape 12, refonte)
# BUT     : rendre lisible tout ce que la chaîne produit — état courant, séries,
#           capteurs, prévisions, alertes, agents et flux simulé.
# MÉTHODE : une coquille de navigation ici, une page par sujet dans
#           dashboard/vues/. Toutes les données viennent de l'API par HTTP.
#           Aucune requête SQL, aucun import de src/tools dans ce dossier.
# POURQUOI: l'étape 12 demande une interface connectée à l'API. Si le tableau de
#           bord ouvrait la base directement, il pourrait afficher un chiffre que
#           l'API refuserait de donner, et le contrat ne serait plus vérifiable
#           en un seul endroit.
#
# POURQUOI une navigation latérale et non six onglets : une seule page est
# rendue à la fois, donc une seule série d'appels HTTP. La version en onglets
# interrogeait les six sujets à chaque clic.
#
# LANGUE   : l'interface est en ANGLAIS, comme demandé. Les commentaires et les
#            docstrings restent en français, comme le reste du projet.
#
# GARDE-FOU D'AFFICHAGE : partout où une valeur de capteur non calibré est
# montrée, le bandeau « NOT CALIBRATED » l'accompagne. L'API garantit déjà
# qu'aucun conseil sanitaire ne sort sur ces capteurs ; le tableau de bord doit
# rendre cette limite visible, pas la masquer derrière un joli graphique.
# ============================================================
"""streamlit run dashboard/app.py"""

from __future__ import annotations

import os
import sys

import streamlit as st

# POURQUOI lire .env ici : lancé à la main (`streamlit run`), le tableau de bord
# n'hérite que du shell. Les réglages facultatifs de mise en mots — fournisseur,
# clé, modèle, délai — vivent dans .env, hors du dépôt. Sans cette lecture, la
# page retomberait silencieusement sur ses textes modèles alors que la clé est
# là. En conteneur, compose les passe déjà, et `load_dotenv` ne les écrase pas.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:  # pragma: no cover - dépendance facultative
    pass

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RACINE not in sys.path:
    sys.path.insert(0, RACINE)

from dashboard import formulation                        # noqa: E402
from dashboard import theme as th                        # noqa: E402
from dashboard.api_client import API_PAR_DEFAUT          # noqa: E402
from dashboard.commun import VILLE, client, montrer_erreur  # noqa: E402
from dashboard.vues import accueil, agents, alertes       # noqa: E402
from dashboard.vues import fusion, qualite, simulation     # noqa: E402

st.set_page_config(page_title="Los Angeles Air Quality",
                   page_icon="◼", layout="wide",
                   initial_sidebar_state="expanded")

# DEUX PUBLICS, deux groupes de pages. Les deux premières répondent à « quel
# air je respire » ; les quatre suivantes montrent comment le système y répond.
PAGES_CITOYEN = ["Home", "Alerts"]
PAGES_EXPERTES = ["Fusion", "Quality", "Agents", "Simulation"]
PAGES = PAGES_CITOYEN + PAGES_EXPERTES
ICONES = {"Home": "◉", "Alerts": "▲", "Fusion": "◍", "Quality": "◎",
          "Agents": "◈", "Simulation": "⚙"}


# =====================================================================
# barre latérale
# =====================================================================
def barre_laterale():
    """Navigation, état de l'API et périmètre. Renvoie (sante, fiches, page)."""
    st.sidebar.markdown(
        f"<div style='font-size:1.15rem;font-weight:700;color:{th.TEXTE}'>"
        f"<span style='color:{th.ACCENT}'>◼</span> Air Quality Agent</div>"
        f"<div style='font-size:.78rem;color:{th.TEXTE_SECONDAIRE};"
        f"margin-bottom:.9rem'>Los Angeles, California<br>"
        f"PM2.5 · U.S. EPA scale</div>", unsafe_allow_html=True)

    # Page d'arrivée lisible dans l'URL : ?page=Alerts. POURQUOI : un lien vers
    # une page précise se partage, et c'est aussi ce qui permet de capturer
    # chaque page sans la cliquer.
    demandee = st.query_params.get("page")
    if demandee in PAGES and "page" not in st.session_state:
        st.session_state["page"] = demandee

    page = st.sidebar.radio("Navigation", PAGES, key="page",
                            format_func=lambda p: f"{ICONES[p]}  {p}",
                            label_visibility="collapsed")
    st.sidebar.divider()

    sante, err = client().sante()
    if err:
        st.sidebar.error(f"API unreachable\n\n{err['detail']}")
        if err.get("aide"):
            st.sidebar.caption(err["aide"])
        st.sidebar.button("Retry", width="stretch")
        with st.sidebar.expander("Connection"):
            st.text_input("API base URL", value=API_PAR_DEFAUT, key="api_url")
        return None, None, page

    if sante["statut"] == "ok":
        st.sidebar.markdown(
            th.pastille("API online", th.ETAT["good"], "●")
            + th.pastille("Database connected", th.ETAT["good"], "●"),
            unsafe_allow_html=True)
    else:
        st.sidebar.markdown(
            th.pastille("API degraded", th.ETAT["warning"], "▲"),
            unsafe_allow_html=True)
        st.sidebar.caption(sante.get("detail") or sante["base"])

    # L'API répond déjà pour Los Angeles quand aucune ville n'est nommée ; on
    # le demande quand même ici, pour que le périmètre de l'application soit
    # lisible dans le code du tableau de bord et non seulement côté serveur.
    fiches_rep, err = client().capteurs(ville=VILLE)
    if err:
        montrer_erreur(err, "Sensor list")
        return sante, None, page
    fiches = fiches_rep["capteurs"]

    st.sidebar.divider()
    # Plus de sélecteur de villes : l'application sert une ville. Ce qui reste
    # ici est le minimum technique, et il est REPLIÉ — la barre latérale sert
    # d'abord à naviguer et à dire si l'API répond.
    with st.sidebar.expander("Settings"):
        # DÉCOCHÉ par défaut : un capteur écarté par la règle des 80 % n'a rien
        # à faire dans une vue de lecture. La page Quality le documente.
        st.checkbox("Show sensors excluded by rule", value=False,
                    key="voir_exclus",
                    help="A sensor with more than 80 % missing hours is "
                         "excluded from anomalies and alerts by rule. The "
                         "Quality page always lists it.")
        st.text_input("API base URL", value=API_PAR_DEFAUT, key="api_url")
        st.caption("All times are UTC. Levels follow the U.S. EPA AQI, "
                   "2024 revision.")
    return sante, fiches, page


# =====================================================================
# page
# =====================================================================
def main():
    th.appliquer()
    formulation.prechauffer()
    sante, fiches, page = barre_laterale()

    if sante is None or fiches is None:
        st.title("Air quality: detection and short-term forecasting")
        st.info("The dashboard reads everything through the API. Start it, then "
                "press Retry in the sidebar.")
        st.stop()

    if page == "Home":
        accueil.afficher(sante, fiches)
    elif page == "Alerts":
        alertes.afficher()
    elif page == "Fusion":
        fusion.afficher(fiches)
    elif page == "Quality":
        qualite.afficher(fiches)
    elif page == "Agents":
        agents.afficher(sante, fiches)
    else:
        simulation.afficher(fiches)


if __name__ == "__main__":
    main()
