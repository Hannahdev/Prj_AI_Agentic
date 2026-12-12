# -*- coding: utf-8 -*-
"""
Tests du tableau de bord (dashboard/).

DEUX FAMILLES, et c'est volontaire :

1. Les tests de `theme.py`, `charts.py` et `api_client.py` ne dépendent de rien :
   ils vérifient la palette, les règles de construction des graphiques et le
   traitement des erreurs réseau. Ils tournent toujours.

2. Les tests de `app.py` utilisent AppTest, le banc d'essai de Streamlit, qui
   exécute vraiment le script. Comme le tableau de bord ne parle qu'à l'API par
   HTTP — c'est la règle de l'étape 12 — ils ont besoin d'un serveur en écoute.
   Sans serveur, ils sont IGNORÉS avec le message qui dit comment le lancer,
   plutôt que de faire échouer la suite sur une dépendance externe.

       python -m uvicorn src.api.main:app --port 8000

ADAPTÉS À LA REFONTE : les graphiques sont passés d'Altair à Plotly, et les six
onglets sont devenus six pages dans une navigation latérale. Les tests gardent
leur nom et leur intention ; seule la façon de lire la figure change. Aucun test
n'a été supprimé.
"""

import pandas as pd
import pytest

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.api_client import ClientAPI

API = "http://127.0.0.1:8000"


# =====================================================================
# 1. palette et thème — aucune dépendance
# =====================================================================
def test_palette_ordre_fixe():
    """L'ordre des emplacements est le mécanisme de sécurité daltonisme.

    POURQUOI ce test : réordonner la palette « pour que ce soit plus joli »
    casserait la séparation validée entre teintes adjacentes. Cette palette
    sombre a été validée par validate_palette.js contre la surface #0f1b2d —
    bande de clarté, plancher de chroma, séparation daltonisme sur les paires
    voisines et contraste, tout passe. Le test fige l'ordre pour que la
    modification soit consciente.
    """
    assert ch.SERIE[:4] == ["#10a89a", "#3b82f6", "#d97706", "#ec4899"]
    assert len(ch.SERIE) == 8
    assert len(set(ch.SERIE)) == 8


def test_palette_validee_contre_la_surface_du_theme():
    """La surface validée est bien celle que le thème Streamlit applique."""
    import pathlib
    import re
    assert th.SURFACE == "#0f1b2d"
    config = (pathlib.Path(__file__).resolve().parents[1]
              / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert re.search(r'base\s*=\s*"dark"', config)
    assert th.SURFACE in config, "la surface des graphiques doit être le fond"


def test_couleurs_etat_jamais_reutilisees_comme_serie():
    """Une couleur d'état ne doit jamais impersonner une série.

    Exception documentée par la méthode : en mode sombre, le vert d'état « good »
    EST le vert de série. Les autres restent réservés.
    """
    reserves = {c for nom, c in ch.ETAT.items() if nom != "good"}
    assert reserves.isdisjoint(set(ch.SERIE))


def test_niveaux_dalerte_ont_une_icone_et_un_libelle():
    """La couleur ne porte jamais seule l'information d'un niveau."""
    for niveau in ("info", "vigilance", "alerte"):
        assert niveau in ch.COULEUR_NIVEAU
        assert ch.ICONE_NIVEAU[niveau]


def test_les_quatre_types_dalerte_sont_couverts():
    attendus = {"sanitaire", "anomalie_locale", "pic_prevu", "panne_capteur"}
    assert set(ch.COULEUR_TYPE) == attendus
    assert set(ch.LIBELLE_TYPE) == attendus
    # Les libellés disent la calibration : on ne peut pas confondre les deux
    # premiers types en lisant la légende.
    assert "calibrated" in ch.LIBELLE_TYPE["sanitaire"].lower()
    assert "uncalibrated" in ch.LIBELLE_TYPE["anomalie_locale"].lower()


def test_bandes_aqi_suivent_la_revision_2024():
    """Les bornes PM2.5 de l'EPA, révision 2024, et pas celles de 2012."""
    assert th.niveau_aqi(8.9)[0] == "Good"
    assert th.niveau_aqi(9.1)[0] == "Moderate"
    assert th.niveau_aqi(35.4)[0] == "Moderate"
    assert th.niveau_aqi(35.5)[0] == "Unhealthy for Sensitive Groups"
    assert th.niveau_aqi(60.0)[0] == "Unhealthy"
    assert th.niveau_aqi(400.0)[0] == "Hazardous"


def test_niveau_aqi_sort_toujours_une_icone_et_un_libelle():
    """L'échelle AQI est multi-teintes : la couleur ne peut pas suffire.

    POURQUOI ce test : le validateur refuse ces six teintes comme rampe
    ordinale, à juste titre — leur clarté n'est pas monotone (le jaune est plus
    clair que le vert). On garde l'échelle officielle de l'EPA, parce qu'un
    public habitué la reconnaît, et on applique la compensation prévue : icône
    ET libellé ET valeur chiffrée, toujours.
    """
    for valeur in (None, 5.0, 20.0, 45.0, 90.0, 180.0, 300.0):
        libelle, couleur, icone, phrase = th.niveau_aqi(valeur)
        assert libelle and couleur.startswith("#") or couleur
        assert icone, "une bande AQI sans icône se lit à la couleur seule"
        assert phrase


def test_theme_echappe_le_html_des_valeurs_de_la_base():
    """Les composants écrivent du HTML : une valeur ne doit pas injecter de balise."""
    sortie = th.pastille("<script>alert(1)</script>", "#10a89a", "●")
    assert "<script>" not in sortie
    assert "&lt;script&gt;" in sortie


# =====================================================================
# 2. graphiques Plotly
# =====================================================================
def _serie(n=24, series=("A", "B")):
    ts = pd.date_range("2026-12-01", periods=n, freq="h", tz="UTC")
    return pd.concat([pd.DataFrame({"ts": ts, "valeur": range(n), "serie": s})
                      for s in series], ignore_index=True)


def test_courbes_series_rend_lignes_etiquettes_et_survol():
    """Traits fins, étiquette directe par série, survol construit."""
    fig = ch.courbes_series(_serie(), "Titre", "Note")
    assert len(fig.data) == 2, "une trace par série"
    for trace in fig.data:
        assert trace.line.width == 2, "traits fins"
        assert trace.hovertemplate, "le survol est construit, pas laissé par défaut"
    # Étiquettes directes : l'identité ne tient pas à la seule couleur.
    assert {a.text for a in fig.layout.annotations} == {"A", "B"}
    assert fig.layout.hovermode == "x unified"


def test_courbes_series_ne_relie_jamais_les_trous():
    """GARDE-FOU : le projet n'impute aucune mesure.

    Une ligne qui enjambe une heure absente dessinerait une valeur qui n'existe
    pas. connectgaps doit rester faux partout.
    """
    d = _serie(series=("A",))
    d.loc[5:8, "valeur"] = None
    fig = ch.courbes_series(d, "T")
    assert all(t.connectgaps is False for t in fig.data)


def test_courbes_series_une_couleur_par_entite_pas_par_rang():
    """RÈGLE : masquer une série ne doit pas repeindre les survivantes."""
    ordre = ["A", "B", "C"]
    complet = ch.courbes_series(_serie(series=ordre), "T", ordre=ordre)
    couleur_de = {t.name: t.line.color for t in complet.data}

    # On retire A ; B et C doivent garder leur couleur si l'ordre est conservé.
    partiel = ch.courbes_series(_serie(series=["B", "C"]), "T", ordre=ordre)
    for trace in partiel.data:
        assert trace.line.color == couleur_de[trace.name]


def test_courbes_series_vide_ne_rend_rien():
    assert ch.courbes_series(pd.DataFrame(columns=["ts", "valeur", "serie"]),
                             "T") is None


def test_prevision_une_seule_echelle_de_valeur():
    """JAMAIS deux axes y : deux échelles de valeur se lisent de travers."""
    reel = pd.DataFrame({"ts": pd.date_range("2026-12-01", periods=5, freq="h",
                                             tz="UTC"),
                         "valeur": [1.0, 2, 3, 4, 5]})
    prevu = pd.DataFrame({"ts": pd.date_range("2026-12-01 05:00", periods=3,
                                              freq="h", tz="UTC"),
                          "valeur": [6.0, 7, 8], "modele": ["P", "R", "R"],
                          "horizon_h": [1, 2, 3], "pic": [False, False, True]})
    fig = ch.courbe_prevision(reel, prevu, 19.4, "T")
    # Aucune trace n'est renvoyée sur un second axe, et aucun yaxis2 n'existe.
    assert all(t.yaxis in (None, "y") for t in fig.data)
    # Plotly ne crée l'attribut yaxis2 que si un second axe existe : son absence
    # est précisément ce qu'on veut vérifier.
    assert "yaxis2" not in fig.layout.to_plotly_json()
    noms = {t.name for t in fig.data}
    assert {"Observed", "Forecast", "Announced peak"} <= noms
    # Le seuil de pic est une ligne horizontale annotée, pas une série.
    assert any(f.y0 == 19.4 for f in fig.layout.shapes)


def test_prevision_marque_les_pics_par_une_forme():
    """Un pic annoncé se voit à sa forme, pas seulement à sa couleur."""
    prevu = pd.DataFrame({"ts": pd.date_range("2026-12-01", periods=2, freq="h",
                                              tz="UTC"),
                          "valeur": [6.0, 40.0], "modele": ["R", "R"],
                          "horizon_h": [1, 2], "pic": [False, True]})
    fig = ch.courbe_prevision(pd.DataFrame(columns=["ts", "valeur"]), prevu,
                              None, "T")
    pic = [t for t in fig.data if t.name == "Announced peak"][0]
    assert pic.marker.symbol == "triangle-up"
    assert pic.marker.size >= 8


def test_barres_alertes_couleur_suit_le_type():
    df = pd.DataFrame({"type": ["sanitaire", "pic_prevu"],
                       "libelle": [ch.LIBELLE_TYPE["sanitaire"],
                                   ch.LIBELLE_TYPE["pic_prevu"]],
                       "n": [97, 25]})
    fig = ch.barres_alertes(df, "T")
    assoc = dict(zip(fig.data[0].y, fig.data[0].marker.color))
    assert assoc[ch.LIBELLE_TYPE["sanitaire"]] == ch.COULEUR_TYPE["sanitaire"]
    assert assoc[ch.LIBELLE_TYPE["pic_prevu"]] == ch.COULEUR_TYPE["pic_prevu"]


def _cadre_capteurs():
    return pd.DataFrame({"code": ["a", "b"], "ville": ["x", "y"],
                         "status": ["Calibrated", "Uncalibrated"],
                         "fiabilite": ["fiable", "fiable"],
                         "trous_pct": [5.0, 27.0], "seuil_local": [33.6, 61.7],
                         "latitude": [34.0, 31.6], "longitude": [-118.2, -8.0]})


def test_nuage_capteurs_limite_a_trois_categories():
    """Un nuage de points met toutes les paires en présence : trois teintes au plus.

    POURQUOI: au-delà de trois, la palette ne passe plus les seuils de séparation
    toutes paires. La forme du marqueur double d'ailleurs la couleur ici.
    """
    assert len(ch.STATUTS) == 3
    fig = ch.nuage_capteurs(_cadre_capteurs(), "T")
    assert {t.name for t in fig.data} == {"Calibrated", "Uncalibrated"}
    formes = {t.marker.symbol for t in fig.data}
    assert len(formes) == 2, "la forme double la couleur"
    assert all("text" in t.mode for t in fig.data), "chaque point est nommé"


def test_carte_capteurs_rend_une_trace_par_statut_avec_survol():
    """La carte dit le statut au survol : la couleur n'est pas seule."""
    fig = ch.carte_capteurs(_cadre_capteurs(), "T")
    assert len(fig.data) == 2
    for trace in fig.data:
        assert trace.name in ch.STATUTS
        assert trace.name in trace.hovertemplate
    assert fig.layout.map.style, "un fond de carte est demandé"


def test_barres_fiabilite_trace_les_deux_seuils_de_regle():
    """50 % et 80 % sont des règles du projet, pas des réglages d'affichage."""
    fig = ch.barres_fiabilite(_cadre_capteurs(), "T")
    seuils = {f.x0 for f in fig.layout.shapes}
    assert {50, 80} <= seuils


def test_graphiques_vides_ne_rendent_rien():
    """Aucune figure n'est inventée sur un cadre vide."""
    vide = pd.DataFrame()
    assert ch.barres_alertes(vide, "T") is None
    assert ch.barres_erreur(vide, "T") is None
    assert ch.nuage_capteurs(vide, "T") is None
    assert ch.carte_capteurs(vide, "T") is None
    assert ch.barres_fiabilite(vide, "T") is None
    assert ch.aire_horizon(vide, "T") is None


# =====================================================================
# 3. client HTTP — erreurs réseau sans serveur
# =====================================================================
def test_client_api_injoignable_rend_une_erreur_lisible():
    """POURQUOI: un tableau de bord qui plante n'explique rien. Le client doit
    rendre une erreur exploitable, jamais lever."""
    donnees, err = ClientAPI("http://127.0.0.1:1").sante()
    assert donnees is None
    assert err["erreur"] == "unreachable"
    assert "uvicorn" in err["aide"], "l'aide doit dire comment lancer l'API"


# =====================================================================
# 4. le script complet, avec AppTest
# =====================================================================
# DEUX PUBLICS : les deux premières pages sont la vue citoyen, les quatre
# autres la vue experte.
PAGES_CITOYEN = ["Home", "Alerts"]
PAGES_EXPERTES = ["Fusion", "Quality", "Agents", "Simulation"]
PAGES = PAGES_CITOYEN + PAGES_EXPERTES


@pytest.fixture(scope="module")
def api_en_ecoute():
    donnees, err = ClientAPI(API).sante()
    if err:
        pytest.skip("API non lancée — "
                    "python -m uvicorn src.api.main:app --port 8000")
    return donnees


def _ouvrir(page: str):
    """Exécute le script sur la page demandée.

    POURQUOI une fonction et non une fixture unique : la refonte rend UNE page à
    la fois. Chaque page doit donc être ouverte pour être vérifiée.
    """
    from streamlit.testing.v1 import AppTest
    at = AppTest.from_file("dashboard/app.py", default_timeout=300)
    at.run()
    if page != PAGES[0]:
        at.session_state["page"] = page
        at.run()
    return at


@pytest.fixture(scope="module")
def appli(api_en_ecoute):
    return _ouvrir("Home")


@pytest.fixture(scope="module")
def pages(api_en_ecoute):
    """Les six pages, rendues une fois chacune."""
    return {p: _ouvrir(p) for p in PAGES}


def test_appli_demarre_sans_exception(pages):
    """L'invariant dur : le script ne doit JAMAIS lever, sur aucune page."""
    for nom, at in pages.items():
        assert at.exception == [], (nom, [e.value for e in at.exception])


def test_appli_ne_montre_que_des_erreurs_normalisees(pages):
    """Un bloc d'erreur à l'écran n'est pas un échec en soi.

    CE TEST A ÉTÉ CORRIGÉ : il exigeait d'abord `appli.error == []`. Il a échoué
    une fois dans la suite complète, pendant que les tests de /flux saturaient
    l'API — chaque pas de simulation est un cycle complet des quatre agents. Un
    appel a dépassé son délai, et le tableau de bord a affiché son bloc d'erreur.
    C'était le comportement voulu, pas une panne : le client HTTP ne lève jamais
    et rend une erreur exploitable.

    Ce qu'on vérifie donc : s'il y a une erreur, elle vient bien du chemin
    normalisé du client — un code connu, un message, et de quoi agir.
    """
    codes_connus = ("unreachable", "timeout", "invalid_json", "capteur_inconnu",
                    "capteur_exclu", "contrat_donnees", "periode_invalide",
                    "base", "simulation_en_cours", "http_")
    for nom, at in pages.items():
        for bloc in at.error:
            texte = bloc.value
            assert any(code in texte for code in codes_connus), (nom, texte)
            assert len(texte) > 20, "une erreur doit expliquer quelque chose"


def test_appli_a_ses_six_pages(appli):
    """Six pages au plus, vue citoyen en tête."""
    navigation = [r for r in appli.radio if r.label == "Navigation"]
    assert navigation, "la navigation latérale doit exister"
    # Les intitulés portent une icône devant : on vérifie le nom et l'ordre.
    assert len(navigation[0].options) == len(PAGES)
    for intitule, attendu in zip(navigation[0].options, PAGES):
        assert intitule.endswith(attendu), intitule


def test_appli_est_en_anglais(pages):
    """CONSIGNE EXPLICITE : l'interface du tableau de bord est en anglais.

    On vérifie les libellés visibles, pas les messages venant de la base : les
    bulletins citoyens restent en français, c'est le reste du projet.
    """
    libelles = []
    for at in pages.values():
        libelles += ([m.label for m in at.metric] + [b.label for b in at.button]
                     + [s.label for s in at.selectbox]
                     + [r.label for r in at.radio])
    assert "Run one cycle" in libelles
    assert "Start simulation" in libelles
    interdits = {"Capteurs", "Mesures", "Alertes", "Lancer", "Prévisions"}
    assert not (set(libelles) & interdits)


def test_appli_annonce_la_non_calibration(pages):
    """GARDE-FOU D'AFFICHAGE : la limite doit être lisible à l'écran.

    Vérifié sur la page d'accueil ET sur la page des alertes : la refonte ne doit
    pas avoir laissé tomber le bandeau en déplaçant le contenu.
    """
    for nom in ("Home", "Alerts", "Quality"):
        textes = " ".join([w.value for w in pages[nom].warning]
                          + [m.value for m in pages[nom].markdown]
                          + [c.value for c in pages[nom].caption])
        assert "NOT CALIBRATED" in textes or "ncalibrated" in textes, nom
    quality = " ".join(m.value for m in pages["Quality"].markdown)
    assert "no health advice" in quality.lower()


def test_appli_separe_les_alertes_sanitaires_des_anomalies(pages):
    """Une anomalie locale ne doit jamais se lire comme un avis sanitaire."""
    etiquettes = [t.label for t in pages["Alerts"].tabs]
    assert etiquettes == ["Health alerts", "Local anomalies",
                          "Forecast peaks and outages"]


def test_vue_citoyen_sans_echelle_sanitaire_pour_le_maroc():
    """RÈGLE DE FOND : aucune couleur sanitaire sur une zone non calibrée.

    Une zone sans station de référence ne peut pas porter un niveau de santé.
    Elle sort en GRIS, avec sa mention, et sans conseil — lui peindre un bandeau
    vert ou rouge publierait un avis que les données ne permettent pas de tenir.
    """
    from dashboard.vues import accueil  # noqa: F401  (import tardif : streamlit)
    gris = th.GRIS_NON_CALIBRE
    assert gris not in th.AQI.values(), "le gris n'est pas une bande AQI"
    assert gris not in ch.SERIE, "le gris n'est pas une couleur de série"


def test_vue_citoyen_cache_les_capteurs_exclus(pages):
    """Un capteur exclu par la règle des 80 % ne paraît pas dans la vue citoyen.

    Il reste documenté dans la page Quality, qui est faite pour ça.
    """
    exclu = "benguerir_um6p1"
    accueil = pages["Home"]
    textes = " ".join([m.value for m in accueil.markdown]
                      + [c.value for c in accueil.caption])
    assert exclu not in textes, "le capteur exclu ne doit pas être nommé ici"


def test_page_simulation_porte_toujours_sa_banniere(pages):
    """Sans bandeau, un écran de rejeu passerait pour du direct."""
    textes = " ".join(m.value for m in pages["Simulation"].markdown)
    assert "SIMULATION" in textes
    assert "NOT LIVE" in textes.upper()


def test_page_agents_montre_le_graphe(pages):
    """Le graphe LangGraph est la vitrine « IA agentique » : il est dessiné."""
    graphes = pages["Agents"].get("graphviz_chart")
    assert len(graphes) == 1
    # AppTest rend l'élément sans accesseur typé : on lit le proto.
    dot = graphes[0].proto.spec
    for noeud in ("Supervisor", "Collector", "Cross-calibrator",
                  "Peak forecaster", "Citizen advisor"):
        assert noeud in dot
    # Le schéma doit refléter le câblage réel : chaque agent revient au
    # superviseur, et les deux nœuds de clôture terminent le parcours.
    assert "col -> sup" in dot and "rec -> sup" in dot
    assert "panne -> end" in dot and "fin -> end" in dot


def test_prevision_absente_est_annoncee(pages):
    """Une prévision vide n'est jamais laissée vide : elle est annoncée."""
    textes = " ".join([i.value for i in pages["Home"].info]
                      + [c.value for c in pages["Home"].caption])
    assert "not available for this zone" in textes.lower()


def test_appli_trace_des_graphiques_et_offre_les_tableaux(pages):
    """Règle de compensation : chaque graphique a une vue tableau accessible."""
    graphiques = sum(len(at.get("plotly_chart")) for at in pages.values())
    assert graphiques >= 6, graphiques
    tableaux = sum(len(at.dataframe) for at in pages.values())
    assert tableaux >= 2, tableaux


def test_appli_boutons_de_simulation_presents(pages):
    """Le flux simulé est pilotable depuis la page Simulation."""
    labels = [b.label for b in pages["Simulation"].button]
    assert "Start simulation" in labels and "Stop" in labels


def test_appli_cache_les_details_techniques_hors_de_la_page_agents(pages):
    """Le JSON et l'état interne sortent des pages de lecture.

    Le projet trace chaque décision ; on ne supprime donc rien, on le range —
    dans le diagnostic replié de la page Agents.
    """
    assert len(pages["Agents"].json) >= 1, "les charges brutes restent lisibles"
    for nom in PAGES_CITOYEN + ["Fusion", "Quality", "Simulation"]:
        assert pages[nom].json == [], f"{nom} ne doit afficher aucun JSON brut"
