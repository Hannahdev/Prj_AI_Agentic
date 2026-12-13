# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Graphiques du tableau de bord (Plotly, thème clair)
# BUT     : une fonction par forme de graphique, chacune rendant une figure
#           Plotly prête à passer à st.plotly_chart.
# MÉTHODE : la forme suit le travail de la donnée — courbe pour une évolution,
#           barres pour une magnitude comparée, nuage pour une position. Les
#           couleurs viennent de theme.PALETTE et suivent l'ENTITÉ, jamais son
#           rang : un filtre qui retire une série ne repeint pas les autres.
# POURQUOI Plotly et non Altair : la refonte demande des graphiques interactifs
#           (survol, zoom, sélection de plage) et une carte. Altair rendait des
#           spécifications correctes mais sans survol construit, et sans fond de
#           carte possible.
#
# RÈGLES TENUES ICI :
#   - une seule échelle en ordonnée, jamais deux axes y ;
#   - traits de 2 px, marqueurs d'au moins 8 px, grille discrète ;
#   - légende dès deux séries, et étiquette directe en bout de courbe quand
#     elles sont peu nombreuses — l'identité ne tient jamais à la couleur seule ;
#   - les trous restent des trous : connectgaps est FAUX partout. Le projet
#     n'impute aucune mesure, et une ligne qui enjambe une absence mentirait.
#
# LANGUE : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go

from dashboard import theme as th

# Noms conservés depuis la version Altair : les pages et les tests les utilisent.
SERIE = list(th.PALETTE)
ETAT = dict(th.ETAT)
TEXTE = th.TEXTE
TEXTE_SECONDAIRE = th.TEXTE_SECONDAIRE
GRILLE = th.GRILLE
COULEUR_NIVEAU = dict(th.COULEUR_NIVEAU)
ICONE_NIVEAU = dict(th.ICONE_NIVEAU)
COULEUR_TYPE = dict(th.COULEUR_TYPE)
LIBELLE_TYPE = dict(th.LIBELLE_TYPE)
HAUTEUR = 340


# =====================================================================
# socle commun
# =====================================================================
def couleur_de(nom: str, ordre: list[str]) -> str:
    """Couleur d'une entité, fixée par sa place dans l'ordre déclaré.

    POURQUOI: la couleur suit l'entité. L'ordre est celui des capteurs tel que
    la page le déclare, pas celui des séries qui restent après un filtre.
    """
    if nom in ordre:
        i = ordre.index(nom)
    else:
        i = abs(hash(nom)) % len(SERIE)
    return SERIE[i % len(SERIE)]


def _mise_en_page(fig: go.Figure, titre: str, note: str = "",
                  hauteur: int = HAUTEUR, legende: bool = True) -> go.Figure:
    """Applique le même habillage clair à toutes les figures."""
    sous_titre = (f"<br><span style='font-size:12px;color:{TEXTE_SECONDAIRE}'>"
                  f"{note}</span>") if note else ""
    fig.update_layout(
        title=dict(text=f"<span style='font-size:15px'>{titre}</span>{sous_titre}",
                   x=0, xanchor="left", y=0.94, yanchor="top",
                   font=dict(color=TEXTE)),
        height=hauteur,
        # Sans titre, la figure n'a pas à réserver la place d'un titre : la
        # page porte déjà son intitulé au-dessus du graphique.
        margin=dict(l=10, r=95,
                    t=(110 if note else 70) if titre else (55 if note else 20),
                    b=10),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, Segoe UI, system-ui, sans-serif", size=12,
                  color=TEXTE_SECONDAIRE),
        hovermode="x unified",
        hoverlabel=dict(bgcolor=th.SURFACE_HAUTE, bordercolor=th.BORDURE,
                        font=dict(color=TEXTE, size=12)),
        showlegend=legende,
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="right",
                    x=1, bgcolor="rgba(0,0,0,0)", font=dict(color=TEXTE)),
        dragmode="pan",
    )
    fig.update_xaxes(showgrid=False, zeroline=False, linecolor=th.BORDURE,
                     ticks="outside", tickcolor=th.BORDURE,
                     tickfont=dict(color=TEXTE_SECONDAIRE))
    fig.update_yaxes(showgrid=True, gridcolor=GRILLE, zeroline=False,
                     linecolor="rgba(0,0,0,0)",
                     tickfont=dict(color=TEXTE_SECONDAIRE))
    return fig


def _plage_de_temps(fig: go.Figure) -> go.Figure:
    """Sélecteur de plage : la refonte demande une période choisissable."""
    fig.update_xaxes(rangeslider=dict(visible=False),
                     rangeselector=dict(
                         buttons=[dict(count=24, label="24 h", step="hour",
                                       stepmode="backward"),
                                  dict(count=3, label="3 d", step="day",
                                       stepmode="backward"),
                                  dict(count=7, label="7 d", step="day",
                                       stepmode="backward"),
                                  dict(step="all", label="All")],
                         bgcolor=th.SURFACE_HAUTE, activecolor=th.ACCENT,
                         bordercolor=th.BORDURE, borderwidth=1,
                         font=dict(color=TEXTE, size=11),
                         # Juste au-dessus de la zone de tracé : plus haut, les
                         # boutons retombaient sur la note du graphique.
                         x=0, y=1.02, xanchor="left", yanchor="bottom"))
    return fig


# =====================================================================
# courbes de séries temporelles
# =====================================================================
def courbes_series(df: pd.DataFrame, titre: str, note: str = "",
                   ordre: list[str] | None = None, unite: str = "µg/m³",
                   plage: bool = True, hauteur: int = HAUTEUR):
    """Une ligne par série, les trous laissés vides.

    Entrée : colonnes ts, valeur, serie.
    """
    if df is None or df.empty:
        return None
    ordre = ordre or list(dict.fromkeys(df["serie"]))
    fig = go.Figure()
    peu = len(ordre) <= 4   # au-delà, l'étiquette en bout se chevauche
    bouts = []
    # Écart minimal, en unités de la donnée, sous lequel deux étiquettes se
    # chevauchent : 6 % de l'amplitude tracée.
    valeurs = df["valeur"].dropna()
    amplitude = (float(valeurs.max()) - float(valeurs.min())) if len(valeurs) else 0
    ecart_min = amplitude * 0.06

    for nom in ordre:
        d = df[df["serie"] == nom].sort_values("ts")
        if d.empty:
            continue
        couleur = couleur_de(nom, ordre)
        fig.add_trace(go.Scatter(
            x=d["ts"], y=d["valeur"], name=nom, mode="lines",
            line=dict(color=couleur, width=2, shape="linear"),
            connectgaps=False,          # un trou reste un trou
            hovertemplate=f"<b>{nom}</b> %{{y:.1f}} {unite}<extra></extra>"))
        if peu:
            fini = d.dropna(subset=["valeur"])
            if not fini.empty:
                bouts.append((float(fini["valeur"].iloc[-1]),
                              fini["ts"].iloc[-1], nom, couleur))

    # Étiquettes directes en bout de courbe : l'identité ne tient pas à la seule
    # couleur, exigence d'accessibilité. Elles sont écartées verticalement quand
    # deux séries finissent à la même hauteur — sinon elles se superposent et
    # n'identifient plus rien.
    bouts.sort(key=lambda b: -b[0])
    precedent, empiles = None, 0
    for valeur, x, nom, couleur in bouts:
        if precedent is not None and precedent - valeur < ecart_min:
            empiles += 1          # décalage cumulé : trois étiquettes serrées
            valeur = precedent - ecart_min   # s'écartent de trois crans
        else:
            empiles = 0
        decalage = -14 * empiles
        precedent = valeur
        fig.add_annotation(x=x, y=valeur, text=nom, showarrow=False,
                           xanchor="left", xshift=8, yshift=decalage,
                           font=dict(color=couleur, size=11))

    fig.update_yaxes(title_text=unite, title_font=dict(size=11))
    _mise_en_page(fig, titre, note, hauteur, legende=len(ordre) >= 2)
    if plage:
        _plage_de_temps(fig)
    return fig


def courbe_prevision(reel: pd.DataFrame, prevu: pd.DataFrame, seuil,
                     titre: str, note: str = ""):
    """Observé en trait plein, prévisions en pointillé, sur UNE échelle.

    Entrée reel : ts, valeur. Entrée prevu : ts, valeur, modele, horizon_h, pic.
    """
    if (reel is None or reel.empty) and (prevu is None or prevu.empty):
        return None
    fig = go.Figure()

    if reel is not None and not reel.empty:
        r = reel.sort_values("ts")
        fig.add_trace(go.Scatter(
            x=r["ts"], y=r["valeur"], name="Observed", mode="lines",
            line=dict(color=SERIE[0], width=2), connectgaps=False,
            hovertemplate="<b>Observed</b> %{y:.1f} µg/m³<extra></extra>"))

    if prevu is not None and not prevu.empty:
        p = prevu.sort_values("ts")
        # La prévision part de la dernière valeur observée : sans ce raccord, la
        # courbe pointillée flotte à l'écart du trait plein.
        xs, ys = list(p["ts"]), list(p["valeur"])
        if reel is not None and not reel.empty:
            fini = reel.dropna(subset=["valeur"]).sort_values("ts")
            if not fini.empty:
                xs = [fini["ts"].iloc[-1]] + xs
                ys = [fini["valeur"].iloc[-1]] + ys
        fig.add_trace(go.Scatter(
            x=xs, y=ys, name="Forecast", mode="lines+markers",
            line=dict(color=SERIE[2], width=2, dash="dash"),
            marker=dict(size=9, color=SERIE[2],
                        line=dict(width=2, color=th.SURFACE)),
            hovertemplate="<b>Forecast</b> %{y:.1f} µg/m³<extra></extra>"))
        pics = p[p["pic"]] if "pic" in p.columns else p.iloc[0:0]
        if not pics.empty:
            fig.add_trace(go.Scatter(
                x=pics["ts"], y=pics["valeur"], name="Announced peak",
                mode="markers",
                marker=dict(size=15, symbol="triangle-up", color=ETAT["critical"],
                            line=dict(width=2, color=th.SURFACE)),
                hovertemplate="<b>Peak announced</b> %{y:.1f} µg/m³"
                              "<extra></extra>"))

    if seuil is not None:
        fig.add_hline(y=float(seuil), line=dict(color=ETAT["warning"], width=1,
                                                dash="dot"),
                      annotation_text=f"Peak threshold {float(seuil):.1f}",
                      annotation_position="top left",
                      annotation_font=dict(color=ETAT["warning"], size=11))

    fig.update_yaxes(title_text="µg/m³", title_font=dict(size=11))
    return _mise_en_page(fig, titre, note)


def aire_horizon(df: pd.DataFrame, titre: str, note: str = ""):
    """Prévisions par horizon, en barres groupées — magnitude comparée.

    Entrée : horizon, valeur, pic.
    """
    if df is None or df.empty:
        return None
    couleurs = [ETAT["critical"] if p else SERIE[0] for p in df["pic"]]
    fig = go.Figure(go.Bar(
        x=df["horizon"], y=df["valeur"], marker=dict(color=couleurs),
        width=0.5, text=[f"{v:.1f}" for v in df["valeur"]],
        textposition="outside", textfont=dict(color=TEXTE),
        hovertemplate="%{x}: %{y:.1f} µg/m³<extra></extra>"))
    # Marge au-dessus : sans elle, l'étiquette de la plus haute barre est coupée.
    haut = float(df["valeur"].max()) * 1.2 or 1
    fig.update_yaxes(title_text="µg/m³", title_font=dict(size=11),
                     range=[0, haut])
    fig.update_traces(marker_line_width=2, marker_line_color=th.SURFACE)
    return _mise_en_page(fig, titre, note, hauteur=260, legende=False)


# =====================================================================
# barres
# =====================================================================
def barres_erreur(df: pd.DataFrame, titre: str, note: str = ""):
    """Erreur moyenne par horizon. Entrée : horizon, mae, n."""
    if df is None or df.empty:
        return None
    fig = go.Figure(go.Bar(
        x=df["horizon"], y=df["mae"], width=0.45,
        marker=dict(color=SERIE[1], line=dict(width=2, color=th.SURFACE)),
        text=[f"{v:.2f}" for v in df["mae"]], textposition="outside",
        textfont=dict(color=TEXTE),
        customdata=df["n"],
        hovertemplate="%{x}: MAE %{y:.3f} µg/m³ · n=%{customdata}"
                      "<extra></extra>"))
    haut = float(df["mae"].max()) * 1.2 or 1
    fig.update_yaxes(title_text="MAE (µg/m³)", title_font=dict(size=11),
                     range=[0, haut])
    return _mise_en_page(fig, titre, note, hauteur=280, legende=False)


def barres_alertes(df: pd.DataFrame, titre: str, note: str = ""):
    """Alertes par type, en barres horizontales. Entrée : type, libelle, n."""
    if df is None or df.empty:
        return None
    d = df.sort_values("n")
    couleurs = [COULEUR_TYPE.get(t, SERIE[0]) for t in d["type"]]
    fig = go.Figure(go.Bar(
        x=d["n"], y=d["libelle"], orientation="h",
        marker=dict(color=couleurs, line=dict(width=2, color=th.SURFACE)),
        text=d["n"], textposition="outside", textfont=dict(color=TEXTE),
        hovertemplate="%{y}: %{x} alert(s)<extra></extra>"))
    fig.update_xaxes(showgrid=True, gridcolor=GRILLE, title_text="alerts",
                     title_font=dict(size=11))
    fig.update_yaxes(showgrid=False)
    fig = _mise_en_page(fig, titre, note, hauteur=270, legende=False)
    fig.update_layout(hovermode="closest", margin=dict(l=10, r=60, t=70, b=10))
    return fig


# =====================================================================
# capteurs
# =====================================================================
STATUTS = ["Calibrated", "Uncalibrated", "Excluded"]
COULEUR_STATUT = {"Calibrated": SERIE[0], "Uncalibrated": SERIE[2],
                  "Excluded": ETAT["critical"]}
FORME_STATUT = {"Calibrated": "circle", "Uncalibrated": "square",
                "Excluded": "x"}


def carte_capteurs(carte: pd.DataFrame, titre: str, note: str = ""):
    """Carte interactive des capteurs, fond de carte OpenStreetMap.

    POURQUOI un fond de carte en ligne : les tuiles sont servies par le CDN de
    Plotly/OSM. Sans réseau, les marqueurs s'affichent quand même, sur un fond
    vide — la position relative des capteurs reste lisible, et c'est elle dont
    la fusion dépend.

    La couleur est doublée par la forme et par une étiquette au survol : le
    statut de calibration ne tient jamais à la seule couleur.
    """
    if carte is None or carte.empty:
        return None
    fig = go.Figure()
    for statut in STATUTS:
        d = carte[carte["status"] == statut]
        if d.empty:
            continue
        fig.add_trace(go.Scattermap(
            lat=d["latitude"], lon=d["longitude"], name=statut, mode="markers",
            marker=dict(size=16, color=COULEUR_STATUT[statut]),
            customdata=d[["code", "ville", "fiabilite", "trous_pct"]].values,
            hovertemplate="<b>%{customdata[0]}</b><br>%{customdata[1]}<br>"
                          + statut
                          + "<br>reliability: %{customdata[2]}"
                            "<br>missing hours: %{customdata[3]:.1f} %"
                            "<extra></extra>"))
    centre = dict(lat=float(carte["latitude"].mean()),
                  lon=float(carte["longitude"].mean()))
    # Zoom déduit de l'étendue des points : serré sur le bassin de Los
    # Angeles, large si un jour la carte portait des capteurs éloignés.
    etendue = max(carte["latitude"].max() - carte["latitude"].min(),
                  carte["longitude"].max() - carte["longitude"].min())
    zoom = 9.5 if etendue < 0.5 else 4 if etendue < 20 else 1
    fig.update_layout(
        # Fond clair : le même jeu de tuiles que « darkmatter », en version
        # jour. Garder le fond noir sous une page blanche ferait de la
        # carte un trou dans la feuille.
        map=dict(style="carto-positron", center=centre, zoom=zoom),
        # Sans titre, pas de bandeau vide au-dessus de la carte : la page
        # porte déjà son intitulé.
        height=420, margin=dict(l=0, r=0, t=78 if titre else 44, b=0),
        paper_bgcolor="rgba(0,0,0,0)",
        title=dict(text=f"<span style='font-size:15px;color:{TEXTE}'>{titre}"
                        f"</span>" + (f"<br><span style='font-size:12px;"
                                      f"color:{TEXTE_SECONDAIRE}'>{note}</span>"
                                      if note else ""),
                   x=0, xanchor="left"),
        # Légende DANS la carte, en bas à gauche : au-dessus, elle retombait
        # sur le sous-titre du graphique.
        legend=dict(orientation="h", yanchor="bottom", y=0.01, xanchor="left",
                    x=0.01, bgcolor="rgba(15,27,45,.85)", bordercolor=th.BORDURE,
                    borderwidth=1, font=dict(color=TEXTE, size=11)),
        font=dict(family="Inter, Segoe UI, system-ui, sans-serif",
                  color=TEXTE_SECONDAIRE),
        hoverlabel=dict(bgcolor=th.SURFACE_HAUTE, bordercolor=th.BORDURE,
                        font=dict(color=TEXTE)))
    return fig


def nuage_capteurs(carte: pd.DataFrame, titre: str, note: str = ""):
    """Repli sans fond de carte : position relative en degrés.

    POURQUOI le garder : si les tuiles ne chargent pas, cette vue reste lisible
    et annoncée comme telle. La forme double la couleur ici aussi.
    """
    if carte is None or carte.empty:
        return None
    fig = go.Figure()
    for statut in STATUTS:
        d = carte[carte["status"] == statut]
        if d.empty:
            continue
        fig.add_trace(go.Scatter(
            x=d["longitude"], y=d["latitude"], name=statut, mode="markers+text",
            text=d["code"], textposition="top center",
            textfont=dict(color=TEXTE_SECONDAIRE, size=10),
            marker=dict(size=13, color=COULEUR_STATUT[statut],
                        symbol=FORME_STATUT[statut],
                        line=dict(width=2, color=th.SURFACE)),
            hovertemplate="<b>%{text}</b><br>" + statut
                          + "<br>%{y:.4f}, %{x:.4f}<extra></extra>"))
    fig.update_xaxes(title_text="Longitude (°)", title_font=dict(size=11),
                     showgrid=True, gridcolor=GRILLE)
    fig.update_yaxes(title_text="Latitude (°)", title_font=dict(size=11))
    fig = _mise_en_page(fig, titre, note, hauteur=380)
    fig.update_layout(hovermode="closest")
    return fig


def barres_fiabilite(df: pd.DataFrame, titre: str, note: str = ""):
    """Taux d'heures manquantes par capteur. Entrée : code, trous_pct, status."""
    if df is None or df.empty:
        return None
    d = df.sort_values("trous_pct")
    couleurs = [ETAT["critical"] if v >= 80 else ETAT["warning"] if v >= 50
                else SERIE[0] for v in d["trous_pct"]]
    fig = go.Figure(go.Bar(
        x=d["trous_pct"], y=d["code"], orientation="h",
        marker=dict(color=couleurs, line=dict(width=2, color=th.SURFACE)),
        text=[f"{v:.1f} %" for v in d["trous_pct"]], textposition="outside",
        textfont=dict(color=TEXTE),
        hovertemplate="<b>%{y}</b>: %{x:.1f} % missing hours<extra></extra>"))
    # Annotations AU-DESSUS du tracé : posées sur les barres, elles masquaient
    # les valeurs qu'elles sont censées expliquer.
    fig.add_vline(x=50, line=dict(color=ETAT["warning"], width=1, dash="dot"),
                  annotation_text="50 %", annotation_position="top",
                  annotation_font=dict(color=ETAT["warning"], size=10))
    fig.add_vline(x=80, line=dict(color=ETAT["critical"], width=1, dash="dot"),
                  annotation_text="80 %", annotation_position="top",
                  annotation_font=dict(color=ETAT["critical"], size=10))
    fig.update_xaxes(showgrid=True, gridcolor=GRILLE,
                     title_text="missing hours (%)", title_font=dict(size=11),
                     range=[0, 115])
    fig.update_yaxes(showgrid=False)
    fig = _mise_en_page(fig, titre, note, hauteur=300, legende=False)
    fig.update_layout(hovermode="closest")
    return fig
