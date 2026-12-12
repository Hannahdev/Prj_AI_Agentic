# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Thème sombre du tableau de bord (refonte de l'étape 12)
# BUT     : un seul endroit qui porte les couleurs, l'espacement et les petits
#           composants d'affichage (cartes KPI, pastilles d'état, en-têtes).
# MÉTHODE : une feuille CSS injectée une fois, plus des fonctions qui écrivent
#           du HTML simple. Les couleurs viennent de PALETTE, jamais d'un littéral
#           écrit dans une page.
# POURQUOI: la version précédente dispersait les couleurs entre charts.py, app.py
#           et le thème Streamlit. Une refonte visuelle passait alors par trois
#           fichiers, et rien ne garantissait que les graphiques et les cartes
#           parlaient la même langue.
#
# LANGUE   : les textes affichés sont en ANGLAIS ; commentaires en français.
#
# COULEURS : la palette catégorielle a été validée par validate_palette.js en
# mode dark contre la surface #0f1b2d — bande de clarté, plancher de chroma,
# séparation daltonisme sur les paires voisines et contraste, tout passe. Les
# couleurs d'état (good/warning/serious/critical) sont réservées : elles ne
# servent JAMAIS de huitième série, et elles sortent toujours avec une icône et
# un libellé, jamais la couleur seule.
# ============================================================

from __future__ import annotations

import streamlit as st

# --- surfaces ---------------------------------------------------------
FOND = "#0b1320"            # fond de page
SURFACE = "#0f1b2d"         # surface des cartes et des graphiques (validée)
SURFACE_HAUTE = "#15253c"   # survol, en-têtes de tableau
BORDURE = "#1f3551"         # liseré des cartes
TEXTE = "#e6edf6"
TEXTE_SECONDAIRE = "#93a4bb"
GRILLE = "#1c2c45"

# --- palette catégorielle, ordre FIXE, jamais recyclée ----------------
# Une 9e série ne reçoit pas une teinte générée : elle est repliée dans
# « Other », ou le graphique est facetté.
PALETTE = [
    "#10a89a",  # teal     — accent principal du projet
    "#3b82f6",  # blue
    "#d97706",  # amber
    "#ec4899",  # pink
    "#8b5cf6",  # violet
    "#1eb356",  # green
    "#0ea5e9",  # sky
    "#e11d48",  # rose
]
ACCENT = PALETTE[0]
ACCENT_CLAIR = "#2dd4bf"

# --- couleurs d'état, réservées ---------------------------------------
# Ces pas sont DISTINCTS de la palette catégorielle, à une exception près,
# prévue par la méthode : en mode sombre, le vert « good » est le vert de série.
ETAT = {
    "good": "#1eb356",
    "warning": "#f59e0b",
    "serious": "#f97316",
    "critical": "#dc2626",
}

# --- échelle AQI de l'EPA (révision 2024) -----------------------------
# Ces teintes sont imposées par l'EPA : vert, jaune, orange, rouge, violet,
# marron. Ce n'est PAS une rampe ordinale d'une seule teinte, et le validateur
# le signale à juste titre (la clarté n'est pas monotone : le jaune est plus
# clair que le vert). On garde quand même l'échelle officielle, parce qu'un
# public habitué à l'AQI reconnaît ces couleurs — mais on applique la
# compensation prévue : icône + libellé + valeur chiffrée TOUJOURS affichés à
# côté, jamais la couleur seule.
AQI = {
    "Good": "#4ade80",
    "Moderate": "#facc15",
    "Unhealthy for Sensitive Groups": "#fb923c",
    "Unhealthy": "#f43f5e",
    "Very Unhealthy": "#c084fc",
    "Hazardous": "#a1527a",
}
# Bornes PM2.5 de la révision 2024, en µg/m³ (borne haute incluse).
BORNES_AQI = [
    (9.0, "Good", "●", "Air quality is satisfactory."),
    (35.4, "Moderate", "◐", "Acceptable; unusually sensitive people may react."),
    (55.4, "Unhealthy for Sensitive Groups", "◑",
     "Sensitive groups should limit prolonged outdoor exertion."),
    (125.4, "Unhealthy", "◕", "Everyone may begin to feel effects."),
    (225.4, "Very Unhealthy", "⬤", "Health alert: everyone may be affected."),
    (float("inf"), "Hazardous", "⬤", "Emergency conditions."),
]

# --- niveaux d'alerte du projet ---------------------------------------
COULEUR_NIVEAU = {"info": PALETTE[1], "vigilance": ETAT["warning"],
                  "alerte": ETAT["critical"]}
ICONE_NIVEAU = {"info": "ℹ", "vigilance": "▲", "alerte": "⬤"}

# --- types d'alerte ---------------------------------------------------
COULEUR_TYPE = {
    "sanitaire": ETAT["critical"],
    "pic_prevu": ETAT["warning"],
    "anomalie_locale": PALETTE[4],
    "panne_capteur": TEXTE_SECONDAIRE,
}
LIBELLE_TYPE = {
    "sanitaire": "Health alert (calibrated)",
    "pic_prevu": "Forecast peak",
    "anomalie_locale": "Local anomaly (uncalibrated)",
    "panne_capteur": "Sensor outage",
}


# =====================================================================
# niveau AQI
# =====================================================================
def niveau_aqi(valeur):
    """Renvoie (libelle, couleur, icone, phrase) pour une valeur PM2.5.

    POURQUOI ici et pas dans l'API : l'API renvoie déjà le niveau officiel pour
    les données calibrées. Cette fonction ne sert qu'à colorer un affichage
    lorsque l'API n'a pas de niveau à donner — et elle n'invente aucun conseil
    sanitaire, seulement la description de la bande.
    """
    if valeur is None:
        return "No data", TEXTE_SECONDAIRE, "—", "No measurement for this hour."
    for borne, libelle, icone, phrase in BORNES_AQI:
        if valeur <= borne:
            return libelle, AQI[libelle], icone, phrase
    return "Hazardous", AQI["Hazardous"], "⬤", "Emergency conditions."


# =====================================================================
# CSS
# =====================================================================
CSS = f"""
<style>
  /* --- fond et typographie ------------------------------------- */
  .stApp {{ background:
      radial-gradient(1200px 600px at 15% -10%, #12263d 0%, {FOND} 55%); }}
  section[data-testid="stSidebar"] {{
      background: {SURFACE}; border-right: 1px solid {BORDURE}; }}
  h1, h2, h3, h4 {{ letter-spacing: -0.01em; }}
  .block-container {{ padding-top: 2.2rem; max-width: 1500px; }}

  /* --- bandeau de titre ---------------------------------------- */
  .aq-entete {{
      display: flex; align-items: baseline; gap: .8rem;
      border-bottom: 1px solid {BORDURE}; padding-bottom: .7rem;
      margin-bottom: 1.3rem; }}
  .aq-entete .t {{ font-size: 1.55rem; font-weight: 650; color: {TEXTE}; }}
  .aq-entete .s {{ font-size: .9rem; color: {TEXTE_SECONDAIRE}; }}

  /* --- cartes KPI ---------------------------------------------- */
  .aq-kpi {{
      background: {SURFACE}; border: 1px solid {BORDURE};
      border-radius: 14px; padding: 1rem 1.1rem; height: 100%;
      box-shadow: 0 1px 2px rgba(0,0,0,.35); }}
  .aq-kpi .l {{ font-size: .72rem; text-transform: uppercase;
      letter-spacing: .09em; color: {TEXTE_SECONDAIRE}; }}
  .aq-kpi .v {{ font-size: 1.85rem; font-weight: 650; color: {TEXTE};
      line-height: 1.25; margin-top: .25rem; }}
  .aq-kpi .u {{ font-size: .95rem; font-weight: 500;
      color: {TEXTE_SECONDAIRE}; margin-left: .25rem; }}
  .aq-kpi .n {{ font-size: .78rem; color: {TEXTE_SECONDAIRE};
      margin-top: .35rem; }}

  /* --- pastilles ----------------------------------------------- */
  .aq-pastille {{
      display: inline-flex; align-items: center; gap: .4rem;
      font-size: .76rem; font-weight: 600; padding: .22rem .6rem;
      border-radius: 999px; border: 1px solid; margin-right: .35rem; }}

  /* --- ligne d'alerte ------------------------------------------ */
  .aq-alerte {{
      display: flex; gap: .9rem; align-items: flex-start;
      background: {SURFACE}; border: 1px solid {BORDURE};
      border-left: 4px solid {BORDURE};
      border-radius: 10px; padding: .75rem .95rem; margin-bottom: .55rem; }}
  .aq-alerte .q {{ font-size: 1rem; line-height: 1.3; }}
  .aq-alerte .c {{ flex: 1; }}
  /* PAS de text-transform ici : « µg/m³ » devenait « MG/M³ », une unité
     fausse. Les entêtes d'alerte portent des chiffres et des unités. */
  .aq-alerte .h {{ font-size: .75rem; color: {TEXTE_SECONDAIRE};
      letter-spacing: .04em; }}
  .aq-alerte .m {{ font-size: .9rem; color: {TEXTE}; margin-top: .2rem; }}

  /* --- carte de zone, vue citoyen ------------------------------ */
  /* POURQUOI cette carte est si sobre : elle est lue en cinq secondes par
     quelqu'un qui n'est pas du métier. Un seul titre lisible, deux lignes
     d'action, puis un pied discret. Pas de gros chiffre en haut : le chiffre
     ne dit rien à qui ne connaît pas l'échelle, la phrase si. */
  .aq-carte {{
      background: {SURFACE}; border: 1px solid {BORDURE};
      border-radius: 18px; padding: 1.5rem 1.6rem 1.25rem; height: 100%;
      display: flex; flex-direction: column; }}
  .aq-carte .z {{ font-size: .74rem; text-transform: uppercase;
      letter-spacing: .1em; color: {TEXTE_SECONDAIRE}; }}
  .aq-carte .b {{ display: inline-flex; align-items: center; gap: .4rem;
      font-size: .72rem; font-weight: 700; letter-spacing: .07em;
      margin-top: .7rem; }}
  .aq-carte .g {{ font-size: 1.35rem; font-weight: 650; color: {TEXTE};
      line-height: 1.3; margin-top: .5rem; }}
  .aq-carte .a {{ display: flex; gap: .6rem; align-items: flex-start;
      font-size: .92rem; color: {TEXTE}; margin-top: .75rem;
      line-height: 1.45; }}
  .aq-carte .a .k {{ flex: none; opacity: .9; }}
  .aq-carte .f {{ margin-top: auto; padding-top: 1.1rem;
      border-top: 1px solid {BORDURE}; font-size: .78rem;
      color: {TEXTE_SECONDAIRE}; line-height: 1.6; }}

  /* --- petites cartes d'horizon (1 h, 2 h, 3 h) ---------------- */
  .aq-horizon {{
      background: {SURFACE}; border: 1px solid {BORDURE};
      border-radius: 14px; padding: .9rem 1rem; }}
  .aq-horizon .l {{ font-size: .72rem; text-transform: uppercase;
      letter-spacing: .09em; color: {TEXTE_SECONDAIRE}; }}
  .aq-horizon .v {{ font-size: 1.5rem; font-weight: 650; color: {TEXTE};
      margin-top: .3rem; }}
  .aq-horizon .u {{ font-size: .8rem; color: {TEXTE_SECONDAIRE};
      margin-left: .25rem; font-weight: 400; }}
  .aq-horizon .m {{ font-size: .8rem; font-weight: 600; margin-top: .2rem; }}
  .aq-horizon .j {{ height: 5px; border-radius: 3px; margin-top: .7rem;
      background: {GRILLE}; }}
  .aq-horizon .j > div {{ height: 5px; border-radius: 3px; }}

  /* --- note douce, pleine largeur ------------------------------ */
  .aq-note {{
      background: {SURFACE}; border: 1px solid {BORDURE};
      border-left: 3px solid {TEXTE_SECONDAIRE}; border-radius: 12px;
      padding: .7rem 1.05rem; font-size: .84rem; color: {TEXTE_SECONDAIRE};
      margin-bottom: 1.4rem; }}

  /* --- titre de bande ------------------------------------------ */
  .aq-bande-t {{ margin: .4rem 0 .9rem; }}
  .aq-bande-t .t {{ font-size: 1.05rem; font-weight: 650; color: {TEXTE}; }}
  .aq-bande-t .s {{ font-size: .82rem; color: {TEXTE_SECONDAIRE};
      margin-top: .15rem; }}

  /* --- bandeau pleine largeur ---------------------------------- */
  .aq-banniere {{
      border: 1px solid; border-radius: 10px; padding: .55rem 1rem;
      font-weight: 700; letter-spacing: .14em; font-size: .8rem;
      text-align: center; margin-bottom: 1rem; }}

  /* --- onglets et tableaux ------------------------------------- */
  .stTabs [data-baseweb="tab-list"] {{ gap: .3rem; }}
  div[data-testid="stDataFrame"] {{ border: 1px solid {BORDURE};
      border-radius: 10px; }}
  div[data-testid="stExpander"] {{ border: 1px solid {BORDURE};
      border-radius: 10px; background: {SURFACE}; }}
</style>
"""


def appliquer():
    """Injecte la feuille de style une seule fois par session de rendu."""
    st.markdown(CSS, unsafe_allow_html=True)


# =====================================================================
# petits composants
# =====================================================================
def _echapper(texte) -> str:
    """Neutralise le HTML d'une valeur venue de l'API.

    POURQUOI: ces composants écrivent du HTML brut. Un message d'alerte vient de
    la base ; il ne doit pas pouvoir injecter de balise.
    """
    s = "" if texte is None else str(texte)
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
             .replace('"', "&quot;"))


def entete(titre: str, sous_titre: str = ""):
    st.markdown(
        f'<div class="aq-entete"><span class="t">{_echapper(titre)}</span>'
        f'<span class="s">{_echapper(sous_titre)}</span></div>',
        unsafe_allow_html=True)


def kpi(libelle: str, valeur, unite: str = "", note: str = ""):
    st.markdown(
        f'<div class="aq-kpi"><div class="l">{_echapper(libelle)}</div>'
        f'<div class="v">{_echapper(valeur)}'
        f'{f"<span class=u>{_echapper(unite)}</span>" if unite else ""}</div>'
        f'{f"<div class=n>{_echapper(note)}</div>" if note else ""}</div>',
        unsafe_allow_html=True)


def pastille(texte: str, couleur: str, icone: str = ""):
    """Pastille d'état : couleur ET icône ET texte, jamais la couleur seule."""
    return (f'<span class="aq-pastille" style="color:{couleur};'
            f'border-color:{couleur};background:{couleur}1a">'
            f'{_echapper(icone)} {_echapper(texte)}</span>')


def ligne_alerte(icone: str, couleur: str, entete_texte: str, message: str):
    st.markdown(
        f'<div class="aq-alerte" style="border-left-color:{couleur}">'
        f'<div class="q" style="color:{couleur}">{_echapper(icone)}</div>'
        f'<div class="c"><div class="h">{_echapper(entete_texte)}</div>'
        f'<div class="m">{_echapper(message)}</div></div></div>',
        unsafe_allow_html=True)


# =====================================================================
# carte de zone (vue citoyen)
# =====================================================================
GRIS_NON_CALIBRE = "#8b9bb4"


def carte_citoyen(zone: str, badge: str, couleur: str, icone: str,
                  titre: str, actions: list[tuple[str, str]], pied: list[str]):
    """Carte de zone, vue citoyen : une phrase, deux gestes, un pied discret.

    MÉTHODE : `badge` et `couleur` disent le niveau, `titre` est la phrase
    qu'on lit en premier, `actions` sont au plus deux lignes concrètes, et
    `pied` porte la lecture, la tendance et l'âge exact de la mesure.

    POURQUOI deux rendus ailleurs, un seul ici : la page appelante décide de la
    couleur. Une zone NON CALIBRÉE reçoit le gris et un badge « NOT
    CALIBRATED », jamais une couleur sanitaire ni un conseil de santé — lui
    peindre du vert ou du rouge publierait un avis que les données ne
    permettent pas de tenir.
    """
    lignes = "".join(
        f'<div class="a"><span class="k" style="color:{couleur}">'
        f'{_echapper(cle)}</span><span>{_echapper(texte)}</span></div>'
        for cle, texte in actions[:2])
    bas = "<br>".join(_echapper(t) for t in pied if t)
    st.markdown(
        f'<div class="aq-carte">'
        f'<div class="z">{_echapper(zone)}</div>'
        f'<div class="b" style="color:{couleur}">{_echapper(icone)} '
        f'{_echapper(badge)}</div>'
        f'<div class="g">{_echapper(titre)}</div>'
        f'{lignes}'
        f'<div class="f">{bas}</div>'
        f'</div>', unsafe_allow_html=True)


def carte_horizon(libelle: str, valeur, unite: str, mot: str, couleur: str,
                  fraction: float):
    """Petite carte d'horizon : +1 h, +2 h, +3 h.

    POURQUOI une carte et non un graphique : trois points ne font pas une
    courbe. La barre donne l'ordre de grandeur, le mot donne le sens.
    """
    v = "—" if valeur is None else f"{valeur:.1f}"
    part = max(3, min(100, int(round(fraction * 100))))
    st.markdown(
        f'<div class="aq-horizon">'
        f'<div class="l">{_echapper(libelle)}</div>'
        f'<div class="v">{v}<span class="u">{_echapper(unite)}</span></div>'
        f'<div class="m" style="color:{couleur}">{_echapper(mot)}</div>'
        f'<div class="j"><div style="width:{part}%;background:{couleur}">'
        f'</div></div></div>', unsafe_allow_html=True)


def note(texte: str):
    """Note douce pleine largeur : une réserve à lire, pas une alarme."""
    st.markdown(f'<div class="aq-note">{_echapper(texte)}</div>',
                unsafe_allow_html=True)


def titre_bande(titre: str, sous_titre: str = ""):
    """Titre de bande : sépare les sections sans ajouter de cadre."""
    st.markdown(
        f'<div class="aq-bande-t"><div class="t">{_echapper(titre)}</div>'
        f'<div class="s">{_echapper(sous_titre)}</div></div>',
        unsafe_allow_html=True)


def banniere(texte: str, couleur: str, icone: str = "▲"):
    """Bandeau pleine largeur, par exemple « SIMULATION »."""
    st.markdown(
        f'<div class="aq-banniere" style="border-color:{couleur};'
        f'background:{couleur}22;color:{couleur}">{_echapper(icone)} '
        f'{_echapper(texte)}</div>', unsafe_allow_html=True)
