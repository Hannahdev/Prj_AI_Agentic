# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Page d'accueil — VUE CITOYEN
# BUT     : répondre en cinq secondes à trois questions d'une personne
#           ordinaire : comment est l'air, qu'en conclut le système, et que
#           puis-je faire ?
# MÉTHODE : trois bandes aérées. En haut une carte par zone (phrase lisible,
#           deux gestes concrets, pied discret) ; au milieu les trois
#           prochaines heures d'un côté, les nouvelles du moment de l'autre ;
#           en bas la carte des capteurs.
# POURQUOI aucun identifiant, aucun tableau, aucun JSON, aucun seuil technique
#           ici : un citoyen n'a rien à faire d'un `run_id` ni d'un p99. Tout
#           le matériel technique vit dans les pages expertes.
#
# RÈGLES TENUES ICI, et ce sont des règles de FOND :
#   - Aucune échelle de couleur sanitaire pour le Maroc. Une zone non calibrée
#     sort en GRIS, avec son badge « NOT CALIBRATED », et sans conseil de santé.
#   - Aucune valeur ancienne présentée comme actuelle : chaque carte écrit
#     l'âge exact de sa dernière mesure, et la page rappelle en haut que le jeu
#     de données est un instantané passé.
#   - Les capteurs exclus (plus de 80 % d'heures manquantes) ne paraissent pas
#     ici, ni dans les nouvelles. Ils sont documentés dans la page Quality.
#   - Une prévision absente est annoncée en toutes lettres, pas laissée vide.
#   - Les nouvelles sont RÉÉCRITES en anglais clair depuis les champs de
#     l'alerte. On ne recopie pas le message brut de la base : il est en
#     français, il est long, et il parle de seuils.
#
# LANGUE : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import pandas as pd
import streamlit as st

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.commun import (cadre_carte, client, graphique, montrer_erreur,
                              previsions_cachees, serie_en_cadre)

# Fenêtre de lecture pour la valeur courante et la tendance.
FENETRE_H = 48
# Repli : le jeu de données est historique et toutes les zones ne s'arrêtent pas
# le même jour. Plutôt qu'une carte vide, on remonte jusqu'à un mois et on écrit
# l'âge de la mesure en toutes lettres.
FENETRE_REPLI_H = 720
# Au-delà, la dernière mesure n'est plus « récente » et on le dit.
VIEILLE_APRES_H = 3

# Échelle de lecture de la petite barre d'horizon : le haut de la bande
# « Moderate » de l'EPA. Au-delà, la barre est pleine.
ECHELLE_BARRE = 35.4

# Ce que fait une personne ordinaire, par bande EPA. Deux gestes au plus, en
# langue de tous les jours. POURQUOI ces phrases et pas le texte de l'EPA :
# « avoid prolonged or heavy exertion » ne se lit pas en cinq secondes.
CONSEILS = {
    "Good": (
        "Great day to be outside",
        [("✓", "Normal walks, errands and outdoor sport all fit right in."),
         ("✓", "Fine to open the windows and air out your home.")]),
    "Moderate": (
        "A normal day for almost everyone",
        [("✓", "Go about your day as usual, outdoor plans included."),
         ("•", "If air usually bothers you, keep the longest hard efforts "
               "a bit shorter.")]),
    "Unhealthy for Sensitive Groups": (
        "Take it easier if air bothers you",
        [("•", "Children, older people, and anyone with asthma or a heart "
               "condition: keep hard outdoor effort short today."),
         ("✓", "Everyone else can keep normal plans.")]),
    "Unhealthy": (
        "Go easy on hard effort outdoors",
        [("•", "Move long runs, sport and heavy work indoors if you can."),
         ("•", "Keep windows closed while the air stays this heavy.")]),
    "Very Unhealthy": (
        "Stay indoors as much as you can",
        [("•", "Put off outdoor sport and long walks until the air clears."),
         ("•", "Keep windows and doors closed; run a filter if you have one.")]),
    "Hazardous": (
        "Avoid being outside",
        [("•", "Stay indoors with windows closed, and go out only if needed."),
         ("•", "Anyone with breathing trouble should take extra care.")]),
    "No data": (
        "No recent reading for this zone",
        [("•", "Nothing was measured here lately, so nothing can be said "
               "about the air right now.")]),
}

# La réserve des zones non calibrées, en langue de tous les jours. Elle ne
# contient AUCUN conseil de santé : c'est précisément ce qu'on ne peut pas
# donner sans station de référence.
TITRE_NON_CALIBRE = "Rough reading only — no official air quality level"


def _actions_non_calibre(zone: str):
    return [("•", f"There is no reference station next to this sensor in "
                  f"{zone}, so no official air quality level and no health "
                  f"advice can be given here."),
            ("•", "Everyday note: if you notice dust, smoke or discomfort "
                  "outside, prefer indoor spaces and take it easy.")]


def _maintenant():
    return pd.Timestamp.utcnow().floor("h")


def _fmt(ts) -> str:
    return "—" if ts is None else f"{ts:%d %b %Y %H:%M} UTC"


def _tendance(serie: pd.DataFrame):
    """Tendance en mots : dernière valeur contre celle de trois heures avant.

    Renvoie (texte, écart) ou ("", None) si la comparaison est impossible. On ne
    devine pas une tendance sur un seul point.
    """
    connus = serie.dropna(subset=["valeur"])
    if len(connus) < 2:
        return "", None
    fin = connus.iloc[-1]
    avant = connus[connus["ts"] <= fin["ts"] - pd.Timedelta(hours=3)]
    if avant.empty:
        return "", None
    ecart = float(fin["valeur"]) - float(avant.iloc[-1]["valeur"])
    if abs(ecart) < 0.5:
        return "steady", ecart
    return ("rising" if ecart > 0 else "falling"), ecart


def _lire(zone_calibree: bool, code: str | None, heures: int):
    fin = _maintenant() + pd.Timedelta(hours=1)
    debut = fin - pd.Timedelta(hours=heures)
    f = fin.strftime("%Y-%m-%dT%H:%M:%SZ")
    d = debut.strftime("%Y-%m-%dT%H:%M:%SZ")
    if zone_calibree:
        rep, err = client().fusion(zone="los_angeles",
                                   methode="poids_adaptatifs", debut=d, fin=f)
    else:
        rep, err = client().mesures(code=code, debut=d, fin=f,
                                    source="nettoyees")
    if err:
        return None, err
    return serie_en_cadre(rep.get("points") or [], code or "los_angeles"), None


def _serie_zone(zone_calibree: bool, code: str | None):
    """Série des dernières heures : fusion pour Los Angeles, capteur sinon.

    POURQUOI le repli à un mois : une carte « No data » sur la zone calibrée
    n'apprend rien. On préfère la dernière heure réellement mesurée, avec son
    âge écrit à côté — ce qui est l'inverse de faire passer une vieille valeur
    pour l'heure courante.
    """
    serie, err = _lire(zone_calibree, code, FENETRE_H)
    if err:
        return None, err
    if not serie.dropna(subset=["valeur"]).empty:
        return serie, None
    return _lire(zone_calibree, code, FENETRE_REPLI_H)


def afficher(sante: dict, fiches: list[dict]):
    th.entete("How is the air?",
              "What the sensors measured, and what you can do about it")

    # POURQUOI cette note et non le bandeau « SIMULATION » : cette page montre
    # de vraies mesures enregistrées, pas une relecture. Mais ces mesures
    # s'arrêtent à une date passée, et le dire est la seule façon de ne pas
    # faire passer un instantané pour de l'air en direct.
    th.note("These readings come from stored measurement history — a past "
            "snapshot, not live air. Each card below says exactly how old its "
            "reading is.")

    # Les capteurs exclus ne paraissent pas dans la vue citoyen.
    actifs = [c for c in fiches if c["fiabilite"] != "exclu"]

    th.titre_bande("Right now, and what you can do",
                   "One card per zone. Los Angeles has a reference station "
                   "next to it; the Moroccan sensors do not.")
    _cartes_zones(actifs)

    st.markdown("<div style='height:1.6rem'></div>", unsafe_allow_html=True)
    gauche, droite = st.columns([1.15, 1], gap="large")
    with gauche:
        _prochaines_heures()
    with droite:
        _nouvelles()

    st.markdown("<div style='height:1.6rem'></div>", unsafe_allow_html=True)
    _carte(actifs)


# =====================================================================
# 1. une carte par zone
# =====================================================================
def _cartes_zones(actifs: list[dict]):
    # Los Angeles d'abord : c'est la seule zone calibrée, la seule qui peut
    # porter un niveau sanitaire.
    zones = [("Los Angeles, USA", True, None)]
    for ville in sorted({c["ville"] for c in actifs if c["pays"] == "MA"}):
        # Dans une ville non calibrée, on lit le capteur dont la mesure est la
        # plus récente : c'est celui qui décrit le mieux l'heure courante.
        candidats = [c for c in actifs if c["ville"] == ville]
        candidats.sort(key=lambda c: c.get("date_derniere_mesure") or "",
                       reverse=True)
        if candidats:
            zones.append((f"{ville}, Morocco", False, candidats[0]))

    colonnes = st.columns(len(zones), gap="large")
    for colonne, (titre, calibre, fiche) in zip(colonnes, zones):
        with colonne:
            _carte_zone(titre, calibre, fiche)


def _age_en_mots(ts, fiche: dict | None) -> str:
    """L'âge exact de la mesure, en une ligne qu'on peut lire sans décoder."""
    if ts is None:
        if fiche is not None:
            vue = (fiche.get("date_derniere_mesure") or "")[:16].replace("T",
                                                                         " ")
            return (f"No measurement in the last 30 days"
                    + (f"; last one ever: {vue} UTC" if vue else ""))
        return "No fused value in the last 30 days"
    age = (_maintenant() - ts).total_seconds() / 3600
    if age > 48:
        return f"Measured {age / 24:.0f} days ago; nothing since"
    if age > VIEILLE_APRES_H:
        return f"Measured {int(age)} h ago; nothing since"
    return f"Measured at {_fmt(ts)}"


def _carte_zone(titre: str, calibre: bool, fiche: dict | None):
    serie, err = _serie_zone(calibre, fiche["code"] if fiche else None)
    if err:
        montrer_erreur(err, titre)
        return

    connus = serie.dropna(subset=["valeur"]) if serie is not None else None
    valeur = ts = None
    if connus is not None and not connus.empty:
        valeur = float(connus.iloc[-1]["valeur"])
        ts = connus.iloc[-1]["ts"]
    tendance, _ = _tendance(serie) if serie is not None else ("", None)

    if calibre:
        libelle, couleur, icone, _ = th.niveau_aqi(valeur)
        badge = libelle.upper()
        phrase, actions = CONSEILS.get(libelle, CONSEILS["No data"])
        note_pied = "Checked against a reference monitor nearby"
    else:
        # GRIS, et pas de conseil de santé : il n'y a pas de référence ici.
        couleur, icone = th.GRIS_NON_CALIBRE, "○"
        badge = "NOT CALIBRATED · INDICATIVE READING"
        phrase = TITRE_NON_CALIBRE
        actions = _actions_non_calibre(titre.split(",")[0])
        note_pied = "Low-cost sensor, never checked against a reference monitor"

    lecture = ("No reading" if valeur is None else
               f"{valeur:.1f} µg/m³ of fine dust (PM2.5)"
               + (f", {tendance}" if tendance else ""))
    th.carte_citoyen(titre, badge, couleur, icone, phrase, actions,
                     [_age_en_mots(ts, fiche), lecture, note_pied])


# =====================================================================
# 2. les trois prochaines heures
# =====================================================================
def _prochaines_heures():
    th.titre_bande("The next 3 hours — Los Angeles",
                   "What the forecast expects after the last measured hour.")
    rep, err = previsions_cachees(client().base_url, "los_angeles", "relatif",
                                  (1, 2, 3))
    if err:
        montrer_erreur(err, "Forecast")
        _reserve_prevision()
        return
    if rep["statut"] == "periode_vide" or not rep["previsions"]:
        st.info("**Not available right now.** No forecast could be produced "
                "from the readings available.")
        _reserve_prevision()
        return

    prev = pd.DataFrame(rep["previsions"]).sort_values("horizon_h")
    prev["ts_cible"] = pd.to_datetime(prev["ts_cible"], utc=True)

    colonnes = st.columns(len(prev), gap="medium")
    for colonne, r in zip(colonnes, prev.itertuples()):
        valeur = float(r.valeur_prevue)
        libelle, couleur, _, _ = th.niveau_aqi(valeur)
        heures = int(r.horizon_h)
        with colonne:
            th.carte_horizon(f"In {heures} hour{'s' if heures > 1 else ''}",
                             valeur, " µg/m³", libelle, couleur,
                             valeur / ECHELLE_BARRE)

    pics = prev[prev["pic_annonce"]]
    bas, haut = prev["valeur_prevue"].min(), prev["valeur_prevue"].max()
    if pics.empty:
        st.markdown(
            f"<div style='margin-top:.9rem;font-size:.9rem;color:"
            f"{th.TEXTE_SECONDAIRE}'>In short: the air is expected to stay "
            f"between {bas:.1f} and {haut:.1f} µg/m³ over the next three "
            f"hours — no sharp rise announced.</div>",
            unsafe_allow_html=True)
    else:
        st.warning("**A short rise is expected** — up to "
                   f"{pics['valeur_prevue'].max():.1f} µg/m³ within "
                   f"{int(pics['horizon_h'].max())} hours. If you had a long "
                   "outdoor effort planned, move it earlier or later.")
    _reserve_prevision()


def _reserve_prevision():
    """Une prévision absente est ANNONCÉE, jamais laissée vide."""
    st.caption("Forecasts cover the calibrated Los Angeles zone only. For the "
               "Moroccan sensors: **not available for this zone** — the models "
               "were never trained there.")


# =====================================================================
# 3. les nouvelles du moment
# =====================================================================
# POURQUOI réécrire : le message de la base est en français et parle de seuils.
# Une nouvelle de la vue citoyen est une phrase anglaise construite ici, à
# partir des champs de l'alerte.
def _lieu(r) -> str:
    """Le lieu en clair, jamais un identifiant de capteur."""
    for champ in ("ville", "zone"):
        valeur = getattr(r, champ, None)
        if isinstance(valeur, str) and valeur:
            return valeur.replace("_", " ").title()
    return "the monitored area"


def _en_clair(r) -> tuple[str, str]:
    """(titre court, phrase) d'une alerte, en anglais de tous les jours."""
    lieu = _lieu(r)
    valeur = f"{r.valeur:.1f}" if pd.notna(r.valeur) else None
    if r.type == "sanitaire":
        return ("Air quality notice", (
            f"Fine dust rose above the health limit in {lieu}"
            + (f" ({valeur} µg/m³)." if valeur else ".")
            + " People sensitive to air were advised to keep heavy outdoor "
              "effort short."))
    if r.type == "anomalie_locale":
        return ("Unusual reading", (
            f"A sensor in {lieu} read much higher than it usually does"
            + (f" ({valeur} µg/m³)." if valeur else ".")
            + " This sensor is not calibrated, so this is something to look "
              "into, not a health warning."))
    if r.type == "pic_prevu":
        heures = f" about {int(r.horizon_h)} hours later" if pd.notna(
            r.horizon_h) else ""
        return ("Short rise expected", (
            f"A brief rise in fine dust was expected in {lieu}{heures}"
            + (f" ({valeur} µg/m³)." if valeur else ".")))
    if r.type == "panne_capteur":
        return ("Sensor silent", f"A sensor in {lieu} stopped sending "
                                 f"readings, so its area is not covered.")
    return ("Notice", f"Something was flagged in {lieu}.")


def _nouvelles():
    th.titre_bande("Latest updates",
                   "What the system flagged most recently, in plain words.")
    rep, err = client().alertes(limite=40)
    if err:
        montrer_erreur(err, "Updates")
        return
    alertes = rep.get("alertes") or []
    if not alertes:
        st.success("Nothing to report — no notice has been issued.")
        return

    a = pd.DataFrame(alertes)
    a["ts_emission"] = pd.to_datetime(a["ts_emission"], utc=True)
    # Le capteur exclu par la règle des 80 % reste hors de la vue citoyen.
    if "capteur" in a:
        a = a[a["capteur"] != "benguerir_um6p1"]
    a = a.sort_values("ts_emission", ascending=False)
    if a.empty:
        st.success("Nothing to report — no notice has been issued.")
        return

    # DEUX nouvelles, pas dix : au-delà, personne ne lit.
    for r in a.head(2).itertuples():
        # Une anomalie locale n'est pas une alerte sanitaire : elle sort en
        # gris, jamais dans une couleur de gravité.
        if r.donnees_non_calibrees:
            couleur, icone = th.GRIS_NON_CALIBRE, "○"
        else:
            couleur = ch.COULEUR_NIVEAU.get(r.niveau, th.TEXTE_SECONDAIRE)
            icone = ch.ICONE_NIVEAU.get(r.niveau, "•")
        titre, phrase = _en_clair(r)
        th.ligne_alerte(icone, couleur,
                        f"{titre} · {r.ts_emission:%d %b %Y, %H:%M} UTC",
                        phrase)

    st.caption("The Alerts page keeps health alerts, which exist only where a "
               "reference station confirms the readings, separate from local "
               "anomalies.")


# =====================================================================
# 4. la carte des capteurs
# =====================================================================
def _carte(actifs: list[dict]):
    th.titre_bande("Sensors and their status",
                   "Where the readings come from, and how much each one can "
                   "be trusted.")
    carte = cadre_carte(actifs)
    if carte.empty:
        st.info("No sensor with coordinates.")
        return
    note = ("Circle = checked against a reference monitor, square = not "
            "checked. Colour is never the only cue. Sensors excluded by rule "
            "are not shown here.")
    fond = st.session_state.get("accueil_fond", True)
    fig = (ch.carte_capteurs(carte, "Sensor network", note) if fond
           else ch.nuage_capteurs(carte, "Sensor positions", note))
    graphique(fig, cle="accueil_carte")
    st.caption("**Calibrated** (Los Angeles): a reference station sits within "
               "about 1 km, so an official air quality level can be stated. "
               "**Not calibrated** (Morocco): no reference nearby, so the "
               "readings are indicative and carry no health advice.")
    st.toggle("Base map", value=True, key="accueil_fond",
              help="Turn off to see the sensors' relative positions without "
                   "loading map tiles.")
