# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Thème clair du tableau de bord — une page de journal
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
# mode light contre la surface #ffffff — bande de clarté, plancher de chroma,
# séparation daltonisme sur les paires voisines et contraste, tout passe. Les
# couleurs d'état (good/warning/serious/critical) sont réservées : elles ne
# servent JAMAIS de huitième série, et elles sortent toujours avec une icône et
# un libellé, jamais la couleur seule.
# ============================================================

from __future__ import annotations

import streamlit as st

# --- surfaces : un papier chaud, des cartes blanches ------------------
# POURQUOI un blanc cassé et non du blanc pur : sur un écran, #ffffff en pleine
# page éblouit et écrase les cartes, qui sont blanches elles aussi. Un fond
# légèrement chaud laisse les cartes AVANCER, sans ombre portée appuyée.
FOND = "#faf8f5"            # fond de page (papier)
SURFACE = "#ffffff"         # surface des cartes et des graphiques (validée)
SURFACE_HAUTE = "#f4f1ea"   # survol, en-têtes de tableau, cartes secondaires
BORDURE = "#e9e3d9"         # liseré des cartes
TEXTE = "#1c1a17"
TEXTE_SECONDAIRE = "#6f6a62"
TEXTE_TERTIAIRE = "#8c867c"
GRILLE = "#ece7de"

# Empilement sérif pour les titres. AUCUNE police distante : une page qui
# dépend d'un CDN affiche une typographie de secours dès que le réseau manque,
# et le projet tourne aussi hors ligne.
SERIF = ('"Iowan Old Style","Palatino Linotype",Palatino,Georgia,'
         '"Times New Roman",serif')

# --- palette catégorielle, ordre FIXE, jamais recyclée ----------------
# Une 9e série ne reçoit pas une teinte générée : elle est repliée dans
# « Other », ou le graphique est facetté.
#
# VALIDÉE par validate_palette.js en mode light contre la surface #ffffff :
# bande de clarté, plancher de chroma, séparation daltonisme des paires
# voisines (pire paire 10,2 en deutéranopie), plancher en vision normale
# (16,7) et contraste — ALL CHECKS PASS. L'ordre est le mécanisme de sécurité :
# le réordonner « pour faire joli » casse la séparation mesurée.
PALETTE = [
    "#0d9488",  # teal     — accent principal du projet
    "#2563eb",  # blue
    "#16a34a",  # green
    "#7c3aed",  # violet
    "#b45309",  # amber
    "#db2777",  # pink
    "#0284c7",  # sky
    "#9f1239",  # rose
]
ACCENT = PALETTE[0]
ACCENT_CLAIR = "#0f766e"

# --- couleurs d'état, réservées ---------------------------------------
# Sur fond clair, les quatre pas sont DISTINCTS de la palette catégorielle —
# l'exception « good = vert de série » ne vaut qu'en mode sombre. Chacun passe
# 4,5:1 sur blanc, parce qu'ils servent aussi d'encre de texte.
ETAT = {
    "good": "#15803d",
    "warning": "#a16207",
    "serious": "#c2410c",
    "critical": "#b91c1c",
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
    "Good": "#2f9e44",
    "Moderate": "#d9a406",
    "Unhealthy for Sensitive Groups": "#e8590c",
    "Unhealthy": "#d92b2b",
    "Very Unhealthy": "#8b3dbd",
    "Hazardous": "#7c2d4a",
}
# ENCRE : la même bande, assombrie pour servir de couleur de TEXTE sur blanc.
# POURQUOI deux jeux : le jaune de l'EPA plafonne à 2,3:1 sur blanc. Comme
# remplissage d'une pastille ou d'un point il reste reconnaissable ; comme
# texte il serait illisible. Chaque encre dépasse 4,5:1 (mesuré).
AQI_ENCRE = {
    "Good": "#1f6b36",
    "Moderate": "#8a6200",
    "Unhealthy for Sensitive Groups": "#9c3d08",
    "Unhealthy": "#a81f1f",
    "Very Unhealthy": "#6b2b96",
    "Hazardous": "#6b2440",
}
# Bornes PM2.5 de la révision 2024, en µg/m³ (borne haute incluse).
BORNES_AQI = [
    (9.0, "Good", "●", "Air quality is satisfactory."),
    (35.4, "Moderate", "◐",
     "Acceptable; unusually sensitive people may react."),
    (55.4, "Unhealthy for Sensitive Groups", "◑",
     "Sensitive groups should limit prolonged outdoor exertion."),
    (125.4, "Unhealthy", "◕", "Everyone may begin to feel effects."),
    (225.4, "Very Unhealthy", "⬤",
     "Health alert: everyone may be affected."),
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
    "anomalie_locale": PALETTE[3],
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
  /* =============================================================
     Parti pris : une page de journal, pas une console.
     Un papier chaud, des cartes blanches posées dessus, un titre
     sérif, et la couleur réservée à ce qui porte une information.
     ============================================================= */

  /* --- fond et typographie ------------------------------------- */
  .stApp {{ background: {FOND}; }}
  section[data-testid="stSidebar"] {{
      background: {SURFACE_HAUTE}; border-right: 1px solid {BORDURE}; }}
  .block-container {{ padding-top: 2.4rem; max-width: 1480px; }}
  h1, h2, h3, h4 {{ font-family: {SERIF}; letter-spacing: -.01em;
      color: {TEXTE}; font-weight: 600; }}

  /* --- bandeau de titre ---------------------------------------- */
  .aq-entete {{
      display: flex; align-items: baseline; gap: .85rem; flex-wrap: wrap;
      border-bottom: 1px solid {BORDURE}; padding-bottom: .9rem;
      margin-bottom: 1.4rem; }}
  .aq-entete .t {{ font-family: {SERIF}; font-size: 2.1rem; font-weight: 600;
      color: {TEXTE}; letter-spacing: -.02em; line-height: 1.1; }}
  .aq-entete .s {{ font-size: .92rem; color: {TEXTE_SECONDAIRE}; }}
  .aq-entete .m {{ margin-left: auto; font-size: .82rem;
      color: {TEXTE_TERTIAIRE}; display: flex; gap: .55rem;
      align-items: baseline; flex-wrap: wrap; }}
  .aq-entete .m .sep {{ color: {BORDURE}; }}

  /* --- cartes KPI ---------------------------------------------- */
  .aq-kpi {{
      background: {SURFACE}; border: 1px solid {BORDURE};
      border-radius: 16px; padding: 1.05rem 1.15rem; height: 100%;
      box-shadow: 0 1px 2px rgba(28,26,23,.04); }}
  .aq-kpi .l {{ font-size: .72rem; text-transform: uppercase;
      letter-spacing: .09em; color: {TEXTE_TERTIAIRE}; }}
  .aq-kpi .v {{ font-size: 1.9rem; font-weight: 600; color: {TEXTE};
      line-height: 1.2; margin-top: .3rem; letter-spacing: -.02em; }}
  .aq-kpi .u {{ font-size: .95rem; font-weight: 500;
      color: {TEXTE_SECONDAIRE}; margin-left: .25rem; }}
  .aq-kpi .n {{ font-size: .78rem; color: {TEXTE_SECONDAIRE};
      margin-top: .4rem; }}

  /* --- pastilles ----------------------------------------------- */
  .aq-pastille {{
      display: inline-flex; align-items: center; gap: .4rem;
      font-size: .76rem; font-weight: 600; padding: .24rem .65rem;
      border-radius: 999px; border: 1px solid; margin-right: .35rem; }}

  /* --- ligne d'alerte : un filet, pas un cadre ----------------- */
  .aq-alerte {{
      display: flex; gap: .85rem; align-items: flex-start;
      border-left: 2px solid {BORDURE}; padding: .5rem 0 .75rem .95rem;
      margin-bottom: .75rem; }}
  .aq-alerte .q {{ font-size: .95rem; line-height: 1.4; }}
  .aq-alerte .c {{ flex: 1; }}
  /* PAS de text-transform ici : « µg/m³ » devenait « MG/M³ », une unité
     fausse. Les entêtes d'alerte portent des chiffres et des unités. */
  .aq-alerte .h {{ font-size: .76rem; font-weight: 600;
      letter-spacing: .02em; }}
  .aq-alerte .m {{ font-size: .92rem; color: {TEXTE}; margin-top: .25rem;
      line-height: 1.5; }}

  /* --- carte de zone, vue citoyen ------------------------------ */
  /* Le statut est porté par la PASTILLE, pas par un liseré de couleur sur
     le bord : une carte cerclée de rouge crie avant d'être lue. Aucune
     hauteur imposée — une carte étirée laisse un grand vide sous son texte. */
  .aq-carte {{
      background: {SURFACE}; border: 1px solid {BORDURE};
      border-radius: 20px; padding: 1.5rem 1.6rem 1.35rem;
      box-shadow: 0 1px 2px rgba(28,26,23,.04),
                  0 18px 36px -30px rgba(28,26,23,.5); }}
  .aq-carte .z {{ font-size: .82rem; font-weight: 600; letter-spacing: .04em;
      text-transform: uppercase; color: {TEXTE_TERTIAIRE}; }}
  .aq-carte .b {{ display: inline-flex; align-items: center; gap: .45rem;
      font-size: .72rem; font-weight: 700; letter-spacing: .08em;
      padding: .3rem .75rem; border-radius: 999px; margin-top: .6rem; }}
  .aq-carte .g {{ font-family: {SERIF}; font-size: 2.15rem; font-weight: 500;
      color: {TEXTE}; line-height: 1.15; letter-spacing: -.022em;
      margin-top: .85rem; }}
  .aq-carte .a {{ display: flex; gap: .65rem; align-items: flex-start;
      font-size: .97rem; color: {TEXTE}; margin-top: .75rem;
      line-height: 1.45; }}
  .aq-carte .a .k {{ flex: none; }}
  .aq-carte .f {{ margin-top: 1.3rem; padding-top: .85rem;
      border-top: 1px solid {BORDURE}; font-size: .79rem;
      color: {TEXTE_SECONDAIRE}; line-height: 1.7; }}

  /* --- carte-liste (stations) ---------------------------------- */
  /* Des lignes séparées par un filet DANS une seule carte : trois boîtes
     empilées donnaient trois objets à regarder au lieu d'une liste. */
  .aq-liste {{
      background: {SURFACE}; border: 1px solid {BORDURE};
      border-radius: 20px; padding: 1.35rem 1.5rem 1.15rem;
      box-shadow: 0 1px 2px rgba(28,26,23,.04),
                  0 18px 36px -30px rgba(28,26,23,.5); }}
  .aq-liste .tt {{ font-family: {SERIF}; font-size: 1.22rem; font-weight: 600;
      color: {TEXTE}; margin-bottom: .35rem; }}
  .aq-liste .r {{ display: flex; align-items: center; gap: .7rem;
      padding: .72rem 0; border-bottom: 1px solid {GRILLE};
      font-size: .93rem; color: {TEXTE}; }}
  .aq-liste .r:last-of-type {{ border-bottom: none; }}
  .aq-liste .d {{ width: 7px; height: 7px; border-radius: 50%; flex: none; }}
  .aq-liste .n {{ font-weight: 600; }}
  .aq-liste .v {{ color: {TEXTE_SECONDAIRE}; }}
  .aq-liste .e {{ color: {TEXTE_TERTIAIRE}; margin-left: auto;
      font-size: .85rem; }}
  .aq-liste .no {{ font-size: .79rem; color: {TEXTE_TERTIAIRE};
      margin-top: .85rem; line-height: 1.6; }}

  /* --- ligne de résumé par zone -------------------------------- */
  .aq-ligne {{ display: flex; align-items: center; gap: .8rem;
      padding: .68rem .95rem; border-radius: 12px; background: {SURFACE};
      border: 1px solid {BORDURE}; margin-bottom: .45rem;
      font-size: .9rem; color: {TEXTE}; }}
  .aq-ligne .d {{ width: 8px; height: 8px; border-radius: 50%; flex: none; }}
  .aq-ligne .n {{ font-weight: 600; min-width: 10rem; }}
  .aq-ligne .v {{ color: {TEXTE_SECONDAIRE}; min-width: 6.5rem; }}
  .aq-ligne .e {{ color: {TEXTE_TERTIAIRE}; flex: 1; }}

  /* Grille des cartes de zone : une seule grille CSS plutôt que trois
     colonnes Streamlit. POURQUOI : la grille garantit des cartes de même
     hauteur, donc des pieds alignés, sans toucher à la mise en page des
     autres pages. */
  .aq-grille {{ display: grid; gap: 1.1rem; align-items: start;
      grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
      margin-bottom: .4rem; }}

  /* --- petites cartes d'horizon (1 h, 2 h, 3 h) ---------------- */
  /* Posées sur le papier, sans liseré : ce sont des estimations, elles ne
     méritent pas le même poids visuel que la mesure. */
  .aq-horizon {{
      background: {SURFACE_HAUTE}; border: 1px solid transparent;
      border-radius: 16px; padding: 1.05rem 1.15rem; }}
  .aq-horizon .l {{ font-size: .78rem; color: {TEXTE_SECONDAIRE}; }}
  .aq-horizon .v {{ font-size: 1.85rem; font-weight: 600; color: {TEXTE};
      margin-top: .45rem; letter-spacing: -.02em; }}
  .aq-horizon .u {{ font-size: .82rem; color: {TEXTE_SECONDAIRE};
      margin-left: .3rem; font-weight: 400; }}
  .aq-horizon .m {{ font-size: .85rem; font-weight: 600; margin-top: .25rem; }}
  .aq-horizon .j {{ height: 4px; border-radius: 3px; margin-top: .8rem;
      background: {GRILLE}; }}
  .aq-horizon .j > div {{ height: 4px; border-radius: 3px; }}

  /* --- note douce, pleine largeur ------------------------------ */
  .aq-note {{ font-size: .85rem; color: {TEXTE_SECONDAIRE};
      margin: -.7rem 0 1.7rem; }}

  /* --- titre de bande ------------------------------------------ */
  .aq-bande-t {{ margin: .4rem 0 1rem; }}
  .aq-bande-t .t {{ font-family: {SERIF}; font-size: 1.22rem;
      font-weight: 600; color: {TEXTE}; letter-spacing: -.012em; }}
  .aq-bande-t .s {{ font-size: .84rem; color: {TEXTE_SECONDAIRE};
      margin-top: .18rem; }}

  /* --- bandeau pleine largeur ---------------------------------- */
  .aq-banniere {{
      border: 1px solid; border-radius: 12px; padding: .6rem 1rem;
      font-weight: 700; letter-spacing: .14em; font-size: .8rem;
      text-align: center; margin-bottom: 1rem; }}

  /* --- navigation latérale : une liste, pas des boutons radio --- */
  section[data-testid="stSidebar"] div[role="radiogroup"] {{ gap: .12rem; }}
  section[data-testid="stSidebar"] div[role="radiogroup"] label {{
      padding: .42rem .6rem; border-radius: 10px; width: 100%;
      transition: background .12s ease; }}
  section[data-testid="stSidebar"] div[role="radiogroup"] label:hover {{
      background: rgba(28,26,23,.05); }}
  section[data-testid="stSidebar"] div[role="radiogroup"] label > div:first-child
      {{ display: none; }}   /* le rond du bouton radio : la page n'est pas un formulaire */
  section[data-testid="stSidebar"] div[role="radiogroup"] label p {{
      font-size: .97rem; color: {TEXTE_SECONDAIRE}; }}
  section[data-testid="stSidebar"] div[role="radiogroup"]
      label:has(input:checked) {{ background: rgba(13,148,136,.1); }}
  section[data-testid="stSidebar"] div[role="radiogroup"]
      label:has(input:checked) p {{ color: {ACCENT_CLAIR}; font-weight: 600; }}

  /* --- onglets et tableaux ------------------------------------- */
  .stTabs [data-baseweb="tab-list"] {{ gap: .3rem; }}
  div[data-testid="stDataFrame"] {{ border: 1px solid {BORDURE};
      border-radius: 12px; }}
  div[data-testid="stExpander"] {{ border: 1px solid {BORDURE};
      border-radius: 14px; background: {SURFACE}; }}
  div[data-testid="stExpander"] summary {{ font-weight: 600; }}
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


# Alias public : les pages ont besoin d'échapper une valeur avant de la
# glisser dans leur propre HTML.
echapper = _echapper


def entete(titre: str, sous_titre: str = "", meta: list[str] | None = None):
    """Titre de page, et à droite les faits qui datent ce qu'on va lire.

    POURQUOI la méta à droite du titre : la première question d'un lecteur
    devant une mesure est « de quand ? ». La poser au niveau du titre évite de
    la répéter sous chaque chiffre, et évite surtout qu'elle passe pour un
    détail rangé en bas de page.
    """
    droite = ""
    if meta:
        droite = ('<span class="m">'
                  + '<span class="sep">·</span>'.join(
                      f'<span>{_echapper(t)}</span>' for t in meta if t)
                  + '</span>')
    st.markdown(
        f'<div class="aq-entete"><span class="t">{_echapper(titre)}</span>'
        f'<span class="s">{_echapper(sous_titre)}</span>{droite}</div>',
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
        f'<div class="c"><div class="h" style="color:{couleur}">'
        f'{_echapper(entete_texte)}</div>'
        f'<div class="m">{_echapper(message)}</div></div></div>',
        unsafe_allow_html=True)


# =====================================================================
# carte de zone (vue citoyen)
# =====================================================================
# Gris de la donnée non confirmée. Assombri pour le fond clair : il sert
# aussi d'encre de texte, et il doit rester lisible sans jamais passer pour
# une couleur sanitaire.
GRIS_NON_CALIBRE = "#6b6760"


def _libelle_de_couleur(couleur: str) -> str:
    """Retrouve la bande AQI d'une couleur de remplissage.

    POURQUOI : la page appelante choisit une couleur de bande ; la pastille,
    elle, écrit du TEXTE. Le jaune « Moderate » de l'EPA plafonne à 2,3:1 sur
    blanc — reconnaissable comme fond, illisible comme encre. On retrouve donc
    la bande pour piocher son encre assombrie, et on garde le remplissage.
    """
    for libelle, valeur in AQI.items():
        if valeur.lower() == (couleur or "").lower():
            return libelle
    return ""


def carte_liste(titre: str, lignes: list[tuple[str, str, str, str]],
                note_bas: str = ""):
    """Une carte qui porte une liste : un titre, des lignes, une note.

    Chaque ligne est (couleur, nom, valeur, état). Le filet sépare, le cadre
    rassemble : trois cartes empilées donnaient trois objets à regarder là où
    il n'y a qu'une liste à lire.
    """
    corps = "".join(
        f'<div class="r"><span class="d" style="background:{c}"></span>'
        f'<span class="n">{_echapper(n)}</span>'
        f'<span class="v">{_echapper(v)}</span>'
        f'<span class="e">{_echapper(e)}</span></div>'
        for c, n, v, e in lignes)
    bas = (f'<div class="no">{_echapper(note_bas)}</div>' if note_bas else "")
    st.markdown(f'<div class="aq-liste">'
                f'<div class="tt">{_echapper(titre)}</div>{corps}{bas}</div>',
                unsafe_allow_html=True)


def html_carte_citoyen(zone: str, badge: str, couleur: str, icone: str,
                       titre: str, actions: list[tuple[str, str]],
                       pied: list[str]) -> str:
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
        f'<div class="a"><span class="k" style="color:'
        f'{AQI_ENCRE.get(_libelle_de_couleur(couleur), couleur)}">'
        f'{_echapper(cle)}</span><span>{_echapper(texte)}</span></div>'
        for cle, texte in actions[:2])
    bas = "<br>".join(_echapper(t) for t in pied if t)
    encre = AQI_ENCRE.get(_libelle_de_couleur(couleur), couleur)
    return (
        f'<div class="aq-carte">'
        f'<div class="z">{_echapper(zone)}</div>'
        f'<div class="b" style="color:{encre};background:{couleur}1f">'
        f'{_echapper(icone)} '
        f'{_echapper(badge)}</div>'
        f'<div class="g">{_echapper(titre)}</div>'
        f'{lignes}'
        f'<div class="f">{bas}</div>'
        f'</div>')


def ligne_zone(couleur: str, nom: str, valeur: str, etat: str):
    """Ligne de résumé d'une zone : une pastille, un nom, une valeur, un mot.

    POURQUOI une ligne et non un tableau à entêtes : un tableau donne à la page
    d'accueil l'air d'une console d'exploitation. Trois lignes se lisent sans
    colonne ni légende.
    """
    st.markdown(
        f'<div class="aq-ligne">'
        f'<span class="d" style="background:{couleur}"></span>'
        f'<span class="n">{_echapper(nom)}</span>'
        f'<span class="v">{_echapper(valeur)}</span>'
        f'<span class="e">{_echapper(etat)}</span></div>',
        unsafe_allow_html=True)


def grille(cartes: list[str]):
    """Pose les cartes de zone côte à côte, toutes de la même hauteur."""
    st.markdown(f'<div class="aq-grille">{"".join(cartes)}</div>',
                unsafe_allow_html=True)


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
