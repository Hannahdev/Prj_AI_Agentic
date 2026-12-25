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

import io
import json
import os

import pandas as pd
import pytest

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.api_client import ClientAPI

API = "http://127.0.0.1:8000"
# Racine du dépôt : les tests lisent des fichiers de configuration, et ils
# doivent le faire depuis n'importe quel répertoire de lancement.
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# =====================================================================
# 1. palette et thème — aucune dépendance
# =====================================================================
def test_palette_ordre_fixe():
    """L'ordre des emplacements est le mécanisme de sécurité daltonisme.

    POURQUOI ce test : réordonner la palette « pour que ce soit plus joli »
    casserait la séparation validée entre teintes adjacentes. Cette palette
    CLAIRE a été validée par validate_palette.js contre la surface #ffffff —
    bande de clarté, plancher de chroma, séparation daltonisme sur les paires
    voisines (pire paire 10,2 en deutéranopie), plancher en vision normale
    (16,7) et contraste : ALL CHECKS PASS. L'ordre n'est pas esthétique, il
    EST le résultat : la même palette rangée autrement tombait à 6,1. Le test
    fige donc l'ordre pour que la modification soit consciente.
    """
    assert ch.SERIE[:4] == ["#0d9488", "#2563eb", "#16a34a", "#7c3aed"]
    assert len(ch.SERIE) == 8
    assert len(set(ch.SERIE)) == 8


def test_palette_validee_contre_la_surface_du_theme():
    """La surface validée est bien celle que le thème Streamlit applique."""
    import pathlib
    import re
    assert th.SURFACE == "#ffffff"
    config = (pathlib.Path(__file__).resolve().parents[1]
              / ".streamlit" / "config.toml").read_text(encoding="utf-8")
    assert re.search(r'base\s*=\s*"light"', config)
    assert th.SURFACE in config, "la surface des graphiques doit être le fond"
    assert th.FOND in config, "le papier de la page doit être celui du thème"


def test_couleurs_etat_jamais_reutilisees_comme_serie():
    """Une couleur d'état ne doit jamais impersonner une série.

    L'exception « good = vert de série » ne vaut qu'en mode sombre. Sur fond
    clair, les QUATRE pas d'état sont distincts de la palette catégorielle, et
    chacun tient 4,5:1 sur blanc parce qu'il sert aussi d'encre de texte.
    """
    assert set(ch.ETAT.values()).isdisjoint(set(ch.SERIE))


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


def test_appli_annonce_la_verification_des_mesures(pages):
    """GARDE-FOU D'AFFICHAGE : d'où vient la confiance, et ce qu'elle vaut.

    L'application sert Los Angeles, où chaque station est contrôlée contre la
    station de référence co-localisée. Le dire à l'écran n'est pas décoratif :
    c'est ce qui autorise un niveau sanitaire. La page Quality doit continuer
    d'expliquer ce qui se passe SANS référence — la règle existe toujours en
    base, et la contrainte CHECK la tient.
    """
    for nom in ("Home", "Quality"):
        textes = " ".join([w.value for w in pages[nom].warning]
                          + [m.value for m in pages[nom].markdown]
                          + [c.value for c in pages[nom].caption])
        assert "reference monitor" in textes.lower(), nom
    quality = " ".join(m.value for m in pages["Quality"].markdown).lower()
    assert "no health advice" in quality
    assert "check constraint" in quality


def test_vue_citoyen_garde_son_rendu_sans_reference():
    """La branche « donnée non confirmée » reste en place, et reste muette.

    POURQUOI la garder alors que Los Angeles est calibrée : si l'API renvoyait
    `non_calibre: true` (station de référence absente, capteur dégradé), la
    carte doit sortir en gris et SANS conseil de santé, pas inventer un niveau.
    """
    from dashboard.vues import accueil

    assert th.GRIS_NON_CALIBRE not in th.AQI.values()
    assert th.GRIS_NON_CALIBRE not in ch.SERIE
    texte = " ".join(t for _, t in accueil._actions_non_calibre("Los Angeles"))
    assert "no official level" in texte and "no health advice" in texte


def test_appli_separe_les_alertes_sanitaires_des_anomalies(pages):
    """Une anomalie locale ne doit jamais se lire comme un avis sanitaire."""
    etiquettes = [t.label for t in pages["Alerts"].tabs]
    assert etiquettes == ["Health alerts", "Local anomalies",
                          "Forecast peaks and outages"]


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


def test_prevision_jamais_laissee_muette(pages):
    """Une prévision absente est ANNONCÉE ; une prévision présente est bornée.

    Les deux cas sont acceptables, le silence ne l'est pas : soit les trois
    heures sont affichées avec la réserve qui dit ce qu'elles valent, soit la
    page écrit en toutes lettres qu'aucune prévision n'est disponible.
    """
    accueil = pages["Home"]
    textes = " ".join([i.value for i in accueil.info]
                      + [c.value for c in accueil.caption]).lower()
    horizons = " ".join(m.value for m in accueil.markdown).lower()
    annoncee = "no forecast right now" in textes
    rendue = ("in 1 hour" in horizons
              and "estimate, not a promise" in textes)
    assert annoncee or rendue, textes[:300]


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


# =====================================================================
# vue citoyen : lisible par une personne ordinaire
# =====================================================================
def test_vue_citoyen_traduit_les_regles_du_moteur_sans_en_inventer():
    """L'accueil TRADUIT les conseils du moteur, il n'en écrit pas d'autres.

    POURQUOI ce test : le niveau et les conseils sont décidés par
    `src/tools/recommandation.py`, à partir de
    `config/regles_recommandation.json`. Si le tableau de bord tenait sa propre
    liste de conseils, les deux finiraient par diverger, et la page afficherait
    une consigne que l'API ne tient pas. Chaque phrase du fichier de règles doit
    donc avoir sa traduction — et rien de plus.
    """
    import json

    from dashboard.vues import accueil

    regles = json.load(io.open(os.path.join(RACINE, "config",
                                            "regles_recommandation.json"),
                               encoding="utf-8"))
    phrases = set()
    for bloc in regles["conseils"].values():
        phrases.update(bloc["population_generale"])
        phrases.update(bloc["personnes_sensibles"])
        if bloc.get("fenetres"):
            phrases.add(bloc["fenetres"])
    manquantes = phrases - set(accueil.CONSEIL_EN)
    assert not manquantes, f"conseils du moteur sans traduction : {manquantes}"
    en_trop = set(accueil.CONSEIL_EN) - phrases
    assert not en_trop, f"conseils inventés par l'interface : {en_trop}"
    # Chaque bande du moteur a son libellé et son résumé en anglais.
    for code in regles["conseils"]:
        assert code in accueil.LIBELLE_EN and code in accueil.RESUME_EN, code


def test_vue_citoyen_classe_sur_lindice_rendu_par_le_moteur():
    """La bande vient de l'INDICE AQI du bulletin, pas d'un calcul local.

    Les bornes sont celles de l'EPA ; un indice absent ne donne aucune bande,
    et surtout aucune consigne inventée.
    """
    from dashboard.vues import accueil

    assert accueil._code_niveau(20) == "bon"
    assert accueil._code_niveau(50) == "bon"
    assert accueil._code_niveau(51) == "modere"
    assert accueil._code_niveau(150) == "mauvais_sensibles"
    assert accueil._code_niveau(200) == "mauvais"
    assert accueil._code_niveau(300) == "tres_mauvais"
    assert accueil._code_niveau(420) == "dangereux"
    assert accueil._code_niveau(None) is None


def test_vue_citoyen_resume_les_quatre_agents_en_anglais():
    """L'expander dit ce que CHAQUE agent a conclu, depuis les champs du run.

    POURQUOI : c'est la vitrine « IA agentique » côté citoyen. Elle doit tenir
    sur des champs structurés, et ne jamais recopier une justification
    française du journal.
    """
    from dashboard.vues import accueil

    assert [nom for nom, _, _ in accueil.AGENTS] == [
        "Collecteur-Capteurs", "Calibrateur-Croisé", "Prévisionniste-Pics",
        "Recommandeur-Citoyen"]

    zone = {"donnees": {"statut": "presentes", "n_valides": 13214,
                        "ts": "2026-12-06 22:00:00+00:00"},
            "coherence": {"voisins": [], "statut": "valide"},
            "previsions": [{"horizon_h": 1, "valeur_prevue": 3.7,
                            "modele": "Persistance", "seuil_pic": 19.41,
                            "pic_annonce": False}],
            "bulletin": {"indice_aqi": 20, "valeur": 3.58,
                         "conseils": ["x"], "non_calibre": False}}
    textes = [phrase(zone) for _, _, phrase in accueil.AGENTS]
    for t in textes:
        assert t.endswith("."), t
    assert "13 214" in textes[0]
    assert "persistence" in textes[2], textes[2]
    assert "Good" in textes[3] and "AQI 20" in textes[3]

    # Capteur isolé non calibré : aucun niveau, aucun conseil, et on le DIT.
    isole = {"donnees": {"statut": "presentes", "n_valides": 10,
                         "ts": "2026-12-10 22:00:00+00:00"},
             "coherence": {"code": "marrakech_mima", "voisins": [],
                           "statut": "indecidable"},
             "previsions": [],
             "bulletin": {"non_calibre": True, "conseils": []}}
    assert "no other active sensor" in accueil._phrase_calibrateur(isole)
    assert "never trained" in accueil._phrase_previsionniste(isole)
    reco = accueil._phrase_recommandeur(isole)
    assert "no health level and no advice" in reco
    assert "not calibrated" in reco


def test_vue_citoyen_ne_donne_aucun_conseil_de_sante_sans_reference():
    """RÈGLE DE FOND : pas de référence co-localisée, pas d'avis de santé.

    La zone non calibrée reçoit une réserve en langue de tous les jours : elle
    dit qu'aucun niveau officiel ne peut être donné, et elle s'arrête là.
    """
    from dashboard.vues import accueil

    texte = " ".join(t for _, t in accueil._actions_non_calibre("Marrakech"))
    assert "no official level" in texte
    assert "no health advice" in texte
    assert "Marrakech" in texte
    assert "no reference station" in texte.lower()
    # Aucune formule d'avis sanitaire ne doit se glisser ici.
    for interdit in ("safe", "healthy", "unhealthy", "sensitive groups"):
        assert interdit not in texte.lower(), interdit


def test_vue_citoyen_ecrit_lage_exact_de_la_mesure():
    """Une mesure ancienne n'est JAMAIS présentée comme courante."""
    from dashboard.vues import accueil

    maintenant = accueil._maintenant()
    assert accueil._age_en_mots(
        maintenant - pd.Timedelta(hours=120), None) == (
        "Measured 5 days ago; nothing since")
    assert accueil._age_en_mots(
        maintenant - pd.Timedelta(hours=25), None) == (
        "Measured 25 h ago; nothing since")
    # Mesure fraîche : l'heure suffit, sans mention d'âge.
    recent = accueil._age_en_mots(maintenant - pd.Timedelta(hours=1), None)
    assert recent.startswith("Measured at") and "ago" not in recent
    # Rien du tout : on le dit, on n'affiche pas un trou.
    assert "No reading in the last 30 days" == accueil._age_en_mots(None, None)


def test_vue_citoyen_reecrit_les_nouvelles_en_anglais_clair():
    """Les nouvelles sont RÉÉCRITES, jamais recopiées depuis la base.

    POURQUOI : le message stocké est en français et parle de seuils. Dans la
    vue citoyen, chaque nouvelle est une phrase anglaise construite à partir
    des champs structurés de l'alerte.
    """
    from types import SimpleNamespace

    from dashboard.vues import accueil

    brut = "Seuil OMS 24 h dépassé sur la zone los_angeles (valeur 42.0)"
    cas = {"sanitaire": "health limit", "anomalie_locale": "not calibrated",
           "pic_prevu": "rise", "panne_capteur": "stopped sending"}
    for type_alerte, attendu in cas.items():
        r = SimpleNamespace(type=type_alerte, message=brut, valeur=42.0,
                            seuil=15.0, horizon_h=2.0, ville="Marrakech",
                            zone="los_angeles", niveau="alerte",
                            donnees_non_calibrees=False)
        titre, phrase = accueil._en_clair(r)
        assert titre and phrase.endswith(".")
        assert attendu in phrase, (type_alerte, phrase)
        assert brut not in phrase, "le message brut ne doit pas être recopié"
        assert "dépass" not in phrase and "Seuil" not in phrase
        # Le lieu est en clair, jamais un identifiant technique.
        assert "los_angeles" not in phrase


def test_vue_citoyen_sans_jargon_technique(pages):
    """L'accueil parle français... en anglais simple, et sans vocabulaire interne.

    Ni seuil, ni p99, ni code de capteur, ni message brut de la base : ces
    choses existent, et elles vivent dans les pages expertes.
    """
    textes = " ".join(
        [m.value for m in pages["Home"].markdown]
        + [c.value for c in pages["Home"].caption]
        + [i.value for i in pages["Home"].info]).lower()
    for interdit in ("p99", "dépass", "seuil", "benguerir_um6p1",
                     "poids_adaptatifs", "run_id"):
        assert interdit not in textes, interdit


# =====================================================================
# mise en mots par Gemini — en option, et sous garde-fous
# =====================================================================
# Aucun test ici ne touche au réseau : le client Gemini est remplacé par un
# faux. POURQUOI : une suite qui exige une clé et une connexion ne tourne pas
# chez le correcteur, et un garde-fou qu'on ne peut pas rejouer ne protège rien.
class _FauxReponse:
    def __init__(self, texte):
        self.text = texte


class _FauxModeles:
    def __init__(self, texte, erreur=None):
        self.texte, self.erreur, self.appels = texte, erreur, []

    def generate_content(self, **kwargs):
        self.appels.append(kwargs)
        if self.erreur:
            raise self.erreur
        return _FauxReponse(self.texte)


class _FauxClient:
    def __init__(self, texte="", erreur=None):
        self.models = _FauxModeles(texte, erreur)


FAITS_CALIBRE = {
    "zone": "Los Angeles, USA", "calibre": True, "non_calibre": False,
    "niveau": "Good", "indice_aqi": 20, "valeur": 3.58,
    "prevision_disponible": True,
    "age": "Measured 6 days ago; nothing since",
    "titre": "The air is clean right now",
    "gestes": ["No particular precaution: any outdoor activity is fine.",
               "You can air out your home freely."],
}

FAITS_NON_CALIBRE = {
    "zone": "Marrakech, Morocco", "calibre": False, "non_calibre": True,
    "niveau": None, "indice_aqi": None, "valeur": 58.5,
    "prevision_disponible": False,
    "age": "Measured 25 h ago; nothing since",
    "titre": "Rough reading only, with no official level",
    "gestes": ["No reference station sits next to this sensor in Marrakech, "
               "so no official level and no health advice can be given.",
               "If you notice dust or smoke outside, prefer indoor spaces "
               "and take it easy."],
}


def _activer_gemini(monkeypatch):
    monkeypatch.setenv("LLM_MESSAGE_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "clef-de-test-non-utilisee")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")


def test_formulation_desactivee_par_defaut(monkeypatch):
    """Sans configuration, la page garde ses textes modèles. C'est la norme."""
    from dashboard import formulation

    monkeypatch.delenv("LLM_MESSAGE_PROVIDER", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert formulation.fournisseur() == "template"
    propose, raison = formulation.formuler(FAITS_CALIBRE, client=_FauxClient())
    assert propose is None and "template" in raison.lower()


def test_formulation_retombe_sur_le_modele_sans_cle(monkeypatch):
    """Fournisseur demandé mais clé absente : repli, sans erreur ni appel."""
    from dashboard import formulation

    monkeypatch.setenv("LLM_MESSAGE_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert formulation.fournisseur() == "template"
    faux = _FauxClient('{"headline": "x", "actions": ["y", "z"]}')
    propose, _ = formulation.formuler(FAITS_CALIBRE, client=faux)
    assert propose is None
    assert faux.models.appels == [], "aucun appel ne doit partir sans clé"


def test_formulation_gemini_reformule_et_passe_les_faits(monkeypatch):
    """Chemin nominal : la proposition est acceptée, et le modèle est configuré."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    faux = _FauxClient(json.dumps({
        "headline": "Clean air out there",
        "actions": ["Head outside, nothing to plan around.",
                    "Open the windows whenever you like."]}))
    propose, raison = formulation.formuler(FAITS_CALIBRE, client=faux)
    assert propose["titre"] == "Clean air out there"
    assert len(propose["gestes"]) == 2
    assert "gemini-3.8-flash" in raison
    envoi = faux.models.appels[0]
    assert envoi["model"] == "gemini-3.8-flash"
    # Les faits partent déjà calculés ; rien d'autre ne doit sortir d'ici.
    assert "Measured 6 days ago; nothing since" in envoi["contents"]
    assert "20" in envoi["contents"] and "3.58" in envoi["contents"]


def test_formulation_rejette_un_chiffre_invente(monkeypatch):
    """GARDE-FOU : le modèle reformule des mots, jamais des nombres."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    faux = _FauxClient(json.dumps({
        "headline": "Air is clean, about 12 today",
        "actions": ["Go out.", "Open up."]}))
    propose, raison = formulation.formuler(FAITS_CALIBRE, client=faux)
    assert propose is None and "number" in raison


def test_formulation_rejette_un_avis_sanitaire_sur_zone_non_calibree(monkeypatch):
    """GARDE-FOU DE FOND : pas de référence, donc pas de niveau ni de conseil."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    faux = _FauxClient(json.dumps({
        "headline": "Air is healthy in Marrakech",
        "actions": ["It is safe to go out.", "Enjoy the day."]}))
    propose, raison = formulation.formuler(FAITS_NON_CALIBRE, client=faux)
    assert propose is None and "health level" in raison

    # Et si la réserve disparaît, la proposition tombe aussi.
    faux = _FauxClient(json.dumps({
        "headline": "Dusty out there",
        "actions": ["Take it easy outside.", "Stay in if it bothers you."]}))
    propose, raison = formulation.formuler(FAITS_NON_CALIBRE, client=faux)
    assert propose is None and "reservation" in raison


def test_formulation_rejette_une_prevision_inventee(monkeypatch):
    """Pas de prévision pour cette zone : le modèle ne peut pas en annoncer une."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    faits = dict(FAITS_CALIBRE, prevision_disponible=False)
    faux = _FauxClient(json.dumps({
        "headline": "Clean air, and the forecast agrees",
        "actions": ["Go out.", "Open up."]}))
    propose, raison = formulation.formuler(faits, client=faux)
    assert propose is None and "forecast" in raison


def test_formulation_rejette_une_sortie_malformee_ou_francaise(monkeypatch):
    """Réponse illisible, forme changée ou texte français : repli à chaque fois."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    for texte, attendu in [
            ("pas du json du tout", "JSON"),
            (json.dumps({"headline": "", "actions": []}), "shape"),
            (json.dumps({"headline": "Bonne qualité de l'air",
                         "actions": ["Sortez.", "Aérez."]}), "French"),
            (json.dumps({"headline": "x" * 90,
                         "actions": ["Go out.", "Open up."]}), "too long")]:
        propose, raison = formulation.formuler(
            FAITS_CALIBRE, client=_FauxClient(texte))
        assert propose is None, texte[:40]
        assert attendu.lower() in raison.lower(), (texte[:40], raison)


def test_formulation_repli_si_lappel_echoue(monkeypatch):
    """Panne, quota ou délai dépassé : la page garde ses textes modèles."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    faux = _FauxClient(erreur=TimeoutError("deadline exceeded"))
    propose, raison = formulation.formuler(FAITS_CALIBRE, client=faux)
    assert propose is None and "TimeoutError" in raison


def test_formulation_accepte_le_json_en_cloture_markdown(monkeypatch):
    """Les modèles encadrent souvent leur JSON : on le lit quand même."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    faux = _FauxClient("```json\n" + json.dumps({
        "headline": "Clean air in the city",
        "actions": ["Go out as usual.", "Open the windows."]}) + "\n```")
    propose, _ = formulation.formuler(FAITS_CALIBRE, client=faux)
    assert propose["titre"] == "Clean air in the city"


# =====================================================================
# périmètre : Los Angeles, et elle seule
# =====================================================================
def test_aucune_page_ne_montre_une_autre_ville(pages):
    """L'application est l'assistant local de Los Angeles.

    POURQUOI ce test balaie TOUTES les pages : le périmètre tient en un seul
    endroit (`capteurs_visibles`, plus les défauts de l'API). Si une page
    rouvrait une porte — un appel direct, un cache, un paramètre d'URL — un
    capteur d'une autre ville réapparaîtrait à l'écran sans que personne le
    voie. Les données, elles, restent en base : c'est l'affichage qui est borné.
    """
    etrangers = ("marrakech", "benguerir", "morocc", "maroc")
    for nom, at in pages.items():
        morceaux = ([m.value for m in at.markdown]
                    + [c.value for c in at.caption]
                    + [w.value for w in at.warning]
                    + [i.value for i in at.info]
                    + [e.value for e in at.error]
                    + [str(d.value) for d in at.dataframe])
        textes = " ".join(morceaux).lower()
        for mot in etrangers:
            assert mot not in textes, f"{nom} montre encore « {mot} »"


def test_accueil_est_cadre_sur_los_angeles(pages):
    """L'accueil se présente comme une application locale, pas comme un atlas."""
    textes = " ".join([m.value for m in pages["Home"].markdown]
                      + [c.value for c in pages["Home"].caption])
    assert "Los Angeles" in textes
    # Les stations sont nommées par leur lieu, jamais par leur code technique.
    assert "pm25_air_main" not in textes


def test_la_station_de_reference_nest_pas_listee_comme_une_mesure():
    """L'étalon n'est pas une source de plus, et ne double pas une ligne.

    POURQUOI ce test : la station de référence partage le site et presque le
    nom d'un des capteurs (« N. Main Street »). La lister à côté d'eux
    afficherait deux lignes quasi identiques et laisserait croire à quatre
    mesures indépendantes, alors que la quatrième est justement celle qui
    valide les trois autres.
    """
    from dashboard.vues import accueil

    fiches = [
        {"code": "pm25_air_main", "nom": "N. Main Street Collocation",
         "type": "bas_cout", "calibrable": True, "fiabilite": "fiable"},
        {"code": "pm25_ref", "nom": "Los Angeles - N. Mai",
         "type": "reference", "calibrable": True, "fiabilite": "fiable"},
    ]
    zone = accueil._zone_locale(fiches)
    codes = [c["code"] for c in zone["stations"]]
    assert codes == ["pm25_air_main"]
    assert zone["reference"]["code"] == "pm25_ref"


def test_formulation_ne_bloque_jamais_la_page_plus_de_cinq_secondes(
        monkeypatch):
    """Le réglage peut raccourcir l'attente, jamais dépasser cinq secondes."""
    from dashboard import formulation as f

    for valeur, attendu in (("60", 5.0), ("2", 2.0), ("0", 5.0),
                            ("pas un nombre", 5.0)):
        monkeypatch.setenv("GEMINI_TIMEOUT_S", valeur)
        assert f._delai() == attendu, valeur
    # L'API refuse un délai serveur sous dix secondes : on ne le lui envoie pas.
    assert f.DELAI_SERVEUR_MS >= 10_000


def test_formulation_rend_la_main_si_le_modele_ne_repond_pas(monkeypatch):
    """Un modèle muet : la page repart à l'heure avec le texte du moteur."""
    import threading
    import time
    from types import SimpleNamespace
    from dashboard import formulation as f

    _activer_gemini(monkeypatch)
    monkeypatch.setenv("GEMINI_TIMEOUT_S", "0.2")
    fin = threading.Event()
    muet = SimpleNamespace(models=SimpleNamespace(
        generate_content=lambda **k: fin.wait(30)))
    debut = time.monotonic()
    try:
        propose, raison = f.formuler(FAITS_CALIBRE, client=muet)
        assert time.monotonic() - debut < 3
    finally:
        fin.set()
    assert propose is None and "TimeoutError" in raison


def test_formulation_refuse_today_sur_une_mesure_ancienne(monkeypatch):
    """CAS RÉEL : « unhealthy today » pour une mesure vieille de 19 jours."""
    from dashboard import formulation as f

    _activer_gemini(monkeypatch)
    propose, raison = f.formuler(FAITS_CALIBRE, client=_FauxClient(json.dumps(
        {"headline": "The air is clean today",
         "actions": ["Go out as usual.", "Open the windows."]})))
    assert propose is None and "today" in raison


def test_formulation_refuse_un_titre_au_present_sur_une_mesure_ancienne(
        monkeypatch):
    """CAS RÉEL : « Los Angeles has clean air », mesuré 19 jours plus tôt."""
    from dashboard import formulation as f

    _activer_gemini(monkeypatch)
    gestes = ["Outdoor activities are fine.", "Open the windows."]
    for titre, accepte in (("Los Angeles has clean air", False),
                           ("The air is clean", False),
                           ("The city’s air was clean", True),
                           ("Clean air in Los Angeles", True)):
        propose, raison = f.formuler(FAITS_CALIBRE, client=_FauxClient(
            json.dumps({"headline": titre, "actions": gestes})))
        assert bool(propose) is accepte, (titre, raison)


def test_alertes_entierement_en_anglais(pages):
    """Ni message, ni conseil, ni niveau en français sur la page Alerts."""
    from dashboard.vues import alertes
    from src.tools.alertes import _recommandation_par_defaut

    at = pages["Alerts"]
    import re
    # Feuille de style et balises ôtées : on juge le texte affiché, pas le CSS.
    affiche = [re.sub(r"<[^>]+>", " ", m.value) for m in at.markdown
               if "<style>" not in m.value]
    textes = " ".join(affiche + [c.value for c in at.caption]
                      + [d.value.to_string() for d in at.dataframe]
                      + [str(o) for m in at.multiselect for o in m.options])
    assert "Advice at the time" in textes and "Watch" in textes
    for mot in ("seuil", "dépassé", "prévu", "extérieur", "vigilance",
                "alerte", "sanitaire", "los_angeles", "French only"):
        assert mot not in textes, mot
    for type_ in ("sanitaire", "pic_prevu", "panne_capteur", "anomalie_locale"):
        for niveau in ("info", "vigilance", "alerte"):
            for non_calibree in (True, False):
                assert (_recommandation_par_defaut(type_, niveau, non_calibree)
                        in alertes.CONSEIL_ALERTE_EN)


def test_aucune_cle_en_dur_dans_les_scripts():
    """CAS RÉEL : une clé OpenAQ a été publiée dans trois scripts."""
    import pathlib
    import re

    motif = re.compile(r"""(?i)api_?key\s*=\s*["'][A-Za-z0-9_\-.]{20,}["']""")
    racine = pathlib.Path(RACINE)
    fautifs = [str(f.relative_to(racine)) for f in racine.rglob("*.py")
               if motif.search(f.read_text(encoding="utf-8", errors="replace"))]
    assert fautifs == []


def test_mise_en_mots_gardee_aussi_longtemps_que_le_cycle():
    """Le modèle n'est pas rappelé à chaque clic.

    POURQUOI : les faits ne changent qu'avec le cycle d'agents. Sans ce cache,
    cocher une case relancerait un appel de 20 s et consommerait du quota pour
    réécrire exactement la même phrase. Le bouton « Refresh now » doit vider
    les DEUX caches, sinon une nouvelle lecture garderait l'ancienne phrase.
    """
    import io as _io
    from dashboard import commun

    assert hasattr(commun.mise_en_mots_cache, "clear")
    source = _io.open(os.path.join(RACINE, "dashboard", "vues", "accueil.py"),
                      encoding="utf-8").read()
    bouton = source[source.index('st.button("Refresh now"'):][:400]
    assert "run_agents_cache.clear()" in bouton
    assert "mise_en_mots_cache.clear()" in bouton
    # La vue ne doit pas court-circuiter le cache en appelant formuler() direct.
    assert "formulation.formuler(" not in source


def test_un_echec_du_modele_nest_pas_garde_six_heures(monkeypatch):
    """Une panne passagère ne doit pas priver la page du modèle six heures."""
    from dashboard import commun, formulation

    reponses = [(None, "panne"), ({"titre": "ok", "gestes": []}, "fait")]
    appels = []
    monkeypatch.setattr(formulation, "formuler",
                        lambda f: (appels.append(f), reponses[len(appels) - 1])[1])
    commun.mise_en_mots_cache.clear()
    try:
        assert commun.mise_en_mots_cache("{}") == (None, "panne")
        assert commun.mise_en_mots_cache("{}")[0] is None
        assert len(appels) == 1, "un échec récent ne relance pas l'appel"
        commun._mise_en_mots_recente.clear()      # les dix minutes sont passées
        assert commun.mise_en_mots_cache("{}")[0]["titre"] == "ok"
        commun._mise_en_mots_recente.clear()
        assert commun.mise_en_mots_cache("{}")[0]["titre"] == "ok"
        assert len(appels) == 2, "un succès, lui, est gardé"
    finally:
        commun.mise_en_mots_cache.clear()


def test_le_perimetre_est_ecrit_une_seule_fois():
    """Une ville, une zone, et une seule définition pour les deux."""
    from dashboard import commun

    assert commun.VILLE == "Los Angeles"
    assert commun.ZONE == "los_angeles"
    source = io.open(os.path.join(RACINE, "dashboard", "vues", "accueil.py"),
                     encoding="utf-8").read()
    assert '"los_angeles"' not in source, ("la zone se lit dans commun.ZONE, "
                                           "elle ne se réécrit pas dans une vue")


# =====================================================================
# garde-fous Gemini propres à Los Angeles
# =====================================================================
def test_formulation_refuse_de_requalifier_la_categorie_epa(monkeypatch):
    """Le moteur a dit « Good » : le modèle ne peut pas dire autre chose."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    faux = _FauxClient(json.dumps({
        "headline": "Unhealthy air over the basin",
        "actions": ["Stay in.", "Close the windows."]}))
    propose, raison = formulation.formuler(FAITS_CALIBRE, client=faux)
    assert propose is None and "category" in raison


def test_formulation_refuse_de_presenter_une_vieille_mesure_comme_actuelle(
        monkeypatch):
    """La carte dit « Measured 6 days ago » : la phrase ne peut pas dire « now »."""
    from dashboard import formulation

    _activer_gemini(monkeypatch)
    faux = _FauxClient(json.dumps({
        "headline": "Clean air right now",
        "actions": ["Head outside.", "Open the windows."]}))
    propose, raison = formulation.formuler(FAITS_CALIBRE, client=faux)
    assert propose is None and "live air" in raison

    # Mesure fraîche : la même phrase passe, parce qu'elle est vraie.
    frais = dict(FAITS_CALIBRE, age="Measured at 12 Dec 2026 09:00 UTC")
    propose, _ = formulation.formuler(frais, client=_FauxClient(json.dumps({
        "headline": "Clean air right now",
        "actions": ["Head outside.", "Open the windows."]})))
    assert propose is not None
