# -*- coding: utf-8 -*-
# ============================================================
# TITRE   : Page d'accueil — VUE CITOYEN, Los Angeles
# BUT     : dire en cinq secondes comment est l'air et quoi faire, à quelqu'un
#           qui n'a jamais ouvert un tableau de bord de sa vie.
# MÉTHODE : le contenu vient du DERNIER cycle connu du graphe LangGraph pour
#           chaque zone (`run_agents_cache`, six heures, bouton « Refresh
#           now »). Le niveau, les conseils, la mention de non-calibration et
#           les prévisions sont ceux des agents — `src/tools/recommandation.py`
#           pour le bulletin, l'agent Prévisionniste-Pics pour les heures à
#           venir.
# POURQUOI : si le tableau de bord recalculait les niveaux dans son coin, il
#           tiendrait une deuxième vérité, qui finirait par contredire celle
#           que l'API garantit. L'interface n'ajoute que deux choses : la
#           traduction anglaise des phrases de
#           `config/regles_recommandation.json`, et, en option, leur mise en
#           mots par Gemini — sous garde-fous (voir dashboard/formulation.py).
#
# TON : la page ne parle ni d'agents, ni d'AQI, ni de seuils, ni de capteurs
#       par leur code. Ce vocabulaire existe, il est juste rangé : dans
#       l'expander replié, et dans les pages expertes.
#
# RÈGLES TENUES ICI, et ce sont des règles de FOND :
#   - Aucun niveau sanitaire sur une donnée non confirmée. Les capteurs de
#     Los Angeles sont calibrés contre la station de référence co-localisée ;
#     si l'API renvoyait malgré tout `non_calibre: true` (capteur dégradé,
#     référence absente), la carte sort en GRIS, sans conseil de santé.
#   - Aucune valeur ancienne présentée comme actuelle : l'âge exact de la
#     dernière mesure est écrit en toutes lettres.
#   - Les capteurs écartés par la règle des 80 % ne paraissent pas ici.
#   - Une prévision absente est annoncée, jamais laissée vide.
#   - Les nouvelles sont réécrites en anglais depuis les champs structurés de
#     l'alerte, jamais recopiées du message français de la base.
#
# LANGUE : textes affichés en anglais, commentaires en français.
# ============================================================

from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from dashboard import charts as ch
from dashboard import theme as th
from dashboard.commun import (ZONE, cadre_carte, client, graphique,
                              mise_en_mots_cache, montrer_erreur,
                              run_agents_cache, serie_en_cadre)

FENETRE_H = 48
FENETRE_REPLI_H = 720
VIEILLE_APRES_H = 3
ECHELLE_BARRE = 35.4

# --- traduction des règles du moteur ---------------------------------
# POURQUOI une table et non des phrases écrites ici : chaque entrée est la
# traduction EXACTE d'une phrase de `config/regles_recommandation.json`. Le
# choix de la phrase reste celui de l'agent Recommandeur-Citoyen ; l'interface
# ne fait que la dire en anglais.
BANDES_AQI = [(50, "bon"), (100, "modere"), (150, "mauvais_sensibles"),
              (200, "mauvais"), (300, "tres_mauvais"),
              (float("inf"), "dangereux")]

LIBELLE_EN = {"bon": "Good", "modere": "Moderate",
              "mauvais_sensibles": "Unhealthy for Sensitive Groups",
              "mauvais": "Unhealthy", "tres_mauvais": "Very Unhealthy",
              "dangereux": "Hazardous"}

# Le mot que porte la carte. Volontairement différent du libellé officiel :
# « Unhealthy for Sensitive Groups » est un terme de barème, pas une phrase.
BADGE_EN = {"bon": "CLEAN AIR", "modere": "ACCEPTABLE AIR",
            "mauvais_sensibles": "POOR IF YOU ARE SENSITIVE",
            "mauvais": "POOR AIR", "tres_mauvais": "VERY POOR AIR",
            "dangereux": "DANGEROUS AIR"}

# POURQUOI aucune de ces phrases ne dit « right now » : la carte affiche une
# mesure datée, parfois vieille de plusieurs jours. Un titre au présent
# immédiat contredirait la ligne « Measured 6 days ago; nothing since » juste
# en dessous. Le garde-fou de formulation.py refuse la même chose à Gemini.
RESUME_EN = {
    "bon": "Clean air in Los Angeles",
    "modere": "Acceptable air in Los Angeles",
    "mauvais_sensibles": "Poor air if you are sensitive to it",
    "mauvais": "Poor air for everyone",
    "tres_mauvais": "Very poor air",
    "dangereux": "Dangerous air for everyone",
}

CONSEIL_EN = {
    "Aucune précaution particulière : toutes les activités en extérieur sont "
    "possibles.":
        "No particular precaution: any outdoor activity is fine.",
    "Aucune précaution particulière.": "No particular precaution.",
    "Les activités en extérieur restent possibles sans restriction.":
        "Outdoor activities are fine, with no restriction.",
    "En cas de gêne respiratoire inhabituelle, réduire les efforts intenses "
    "et prolongés en extérieur.":
        "If you feel unusual breathing discomfort, cut back on long, hard "
        "efforts outdoors.",
    "Les activités en extérieur restent possibles.":
        "Outdoor activities are still fine.",
    "Réduire les efforts très intenses et prolongés.":
        "Cut back on very hard and long efforts.",
    "Réduire les efforts physiques en extérieur.":
        "Cut back on physical effort outdoors.",
    "Reporter le sport en extérieur si possible.":
        "Put off outdoor sport if you can.",
    "Garder son traitement habituel à portée de main (asthme notamment).":
        "Keep your usual medication within reach (asthma in particular).",
    "Reporter le sport en extérieur.": "Put off outdoor sport.",
    "Éviter les sorties non nécessaires.": "Avoid going out unless you need to.",
    "Rester à l'intérieur autant que possible.":
        "Stay indoors as much as you can.",
    "Consulter en cas de gêne respiratoire.":
        "See a doctor if you have breathing discomfort.",
    "Éviter toute activité physique en extérieur.":
        "Avoid any physical activity outdoors.",
    "Limiter les déplacements non nécessaires.":
        "Keep non-essential trips to a minimum.",
    "Rester à l'intérieur.": "Stay indoors.",
    "Consulter sans attendre en cas de difficulté respiratoire.":
        "See a doctor straight away if you have trouble breathing.",
    "Rester à l'intérieur, fenêtres fermées.":
        "Stay indoors, with the windows closed.",
    "Annuler toute activité en extérieur.": "Cancel any outdoor activity.",
    "Contacter un professionnel de santé au moindre symptôme.":
        "Contact a health professional at the first symptom.",
    "Aération possible sans restriction.":
        "You can air out your home freely.",
    "Aération possible, de préférence aux heures les moins chargées.":
        "You can air out your home, ideally at the quieter hours.",
    "Aérer brièvement, aux heures où les niveaux sont les plus bas.":
        "Air out your home briefly, when levels are at their lowest.",
    "Garder les fenêtres fermées ; aérer très brièvement si nécessaire.":
        "Keep the windows closed; air out very briefly if you must.",
    "Fenêtres fermées. Si un purificateur d'air est disponible, l'utiliser.":
        "Windows closed. Use an air purifier if you have one.",
    "Fenêtres fermées en permanence.": "Keep the windows closed at all times.",
}

# La réserve des zones non calibrées. Aucun conseil de santé : c'est ce que
# l'API refuse de produire sans station de référence, et ce que la page doit
# rendre visible plutôt que combler.
TITRE_NON_CALIBRE = "Rough reading only, with no official level"


def _actions_non_calibre(ville: str):
    return [("•", f"No reference station sits next to this sensor in {ville}, "
                  f"so no official level and no health advice can be given."),
            ("•", "If you notice dust or smoke outside, prefer indoor spaces "
                  "and take it easy.")]


# =====================================================================
# petites aides
# =====================================================================
def _maintenant():
    return pd.Timestamp.utcnow().floor("h")


def _fmt(ts) -> str:
    return "—" if ts is None else f"{ts:%d %b %Y %H:%M} UTC"


def _horodate(valeur):
    if not valeur:
        return None
    ts = pd.to_datetime(valeur, utc=True, errors="coerce")
    return None if pd.isna(ts) else ts


def _code_niveau(indice_aqi):
    """Bande officielle à partir de l'INDICE renvoyé par le moteur.

    POURQUOI l'indice et non le libellé : l'indice est un nombre, ses bornes
    sont celles de l'EPA, et il ne dépend pas de l'orthographe d'un libellé
    français qui pourrait changer dans le fichier de règles.
    """
    if indice_aqi is None:
        return None
    for borne, code in BANDES_AQI:
        if indice_aqi <= borne:
            return code
    return "dangereux"


def _traduire(phrases) -> list[str]:
    """Traduit les phrases du moteur ; ignore celles qu'elle ne connaît pas."""
    sorties = []
    for p in phrases or []:
        anglais = CONSEIL_EN.get((p or "").strip())
        if anglais:
            sorties.append(anglais)
    return sorties


def _age_en_mots(ts, fiche: dict | None) -> str:
    """L'âge exact de la mesure, en une ligne qu'on peut lire sans décoder."""
    if ts is None:
        if fiche is not None:
            vue = (fiche.get("date_derniere_mesure") or "")[:16].replace("T",
                                                                         " ")
            return ("No measurement in the last 30 days"
                    + (f"; last one ever: {vue} UTC" if vue else ""))
        return "No reading in the last 30 days"
    age = (_maintenant() - ts).total_seconds() / 3600
    if age > 48:
        return f"Measured {age / 24:.0f} days ago; nothing since"
    if age > VIEILLE_APRES_H:
        return f"Measured {int(age)} h ago; nothing since"
    return f"Measured at {_fmt(ts)}"


def _tendance(serie: pd.DataFrame) -> str:
    connus = serie.dropna(subset=["valeur"])
    if len(connus) < 2:
        return ""
    fin = connus.iloc[-1]
    avant = connus[connus["ts"] <= fin["ts"] - pd.Timedelta(hours=3)]
    if avant.empty:
        return ""
    ecart = float(fin["valeur"]) - float(avant.iloc[-1]["valeur"])
    if abs(ecart) < 0.5:
        return "steady"
    return "rising" if ecart > 0 else "falling"


def _lire_serie(zone_calibree: bool, code: str | None, heures: int):
    fin = _maintenant() + pd.Timedelta(hours=1)
    debut = fin - pd.Timedelta(hours=heures)
    f = fin.strftime("%Y-%m-%dT%H:%M:%SZ")
    d = debut.strftime("%Y-%m-%dT%H:%M:%SZ")
    if zone_calibree:
        rep, err = client().fusion(zone=ZONE, methode="poids_adaptatifs",
                                   debut=d, fin=f)
    else:
        rep, err = client().mesures(code=code, debut=d, fin=f,
                                    source="nettoyees")
    if err:
        return None
    return serie_en_cadre(rep.get("points") or [], code or ZONE)


def _tendance_zone(zone_calibree: bool, code: str | None) -> str:
    serie = _lire_serie(zone_calibree, code, FENETRE_H)
    if serie is None or serie.dropna(subset=["valeur"]).empty:
        serie = _lire_serie(zone_calibree, code, FENETRE_REPLI_H)
    return "" if serie is None else _tendance(serie)


# =====================================================================
# page
# =====================================================================
def afficher(sante: dict, fiches: list[dict]):
    # Un capteur écarté par la règle des 80 % n'entre pas dans une vue de
    # lecture : il fausserait la moyenne qu'on vient justement lire.
    actifs = [c for c in fiches if c["fiabilite"] != "exclu"]
    with st.spinner("Reading the latest check…"):
        lecture = _lire_zone(_zone_locale(actifs))

    # L'en-tête est écrit APRÈS la lecture : il porte l'âge réel de la mesure,
    # pas une promesse de fraîcheur écrite avant de savoir.
    age = (lecture.get("age") or "").replace("; nothing since", "").strip()
    th.entete("Air today", "Los Angeles, California",
              meta=[pd.Timestamp.utcnow().strftime("%A, %d %b %Y"),
                    f"Last {age.lower()}" if age else "No recent measurement",
                    "Stored readings, not live air"])

    th.titre_bande("Latest reading")
    gauche, droite = st.columns([1.55, 1], gap="large")
    with gauche:
        if lecture["carte"]:
            th.grille([lecture["carte"]])
    with droite:
        _stations(lecture)

    _coulisses([lecture])

    st.markdown("<div style='height:1.4rem'></div>", unsafe_allow_html=True)
    gauche, droite = st.columns([1.15, 1], gap="large")
    with gauche:
        _prochaines_heures([lecture])
    with droite:
        _nouvelles()

    st.markdown("<div style='height:1.4rem'></div>", unsafe_allow_html=True)
    _carte(actifs)


def _zone_locale(actifs: list[dict]) -> dict:
    """La seule zone servie : Los Angeles, lue sur sa série fusionnée.

    POURQUOI la fusion et non un capteur : Los Angeles a quatre capteurs
    calibrés et une station de référence. La valeur qui décrit la ville est
    celle de la fusion, pas celle d'un appareil choisi au hasard.
    """
    # La station de référence ne figure PAS dans la liste des stations : elle
    # est l'étalon, pas une mesure de plus. L'afficher à côté des trois
    # capteurs ferait croire à une quatrième source indépendante, alors que
    # c'est elle qui valide les autres — on la nomme donc à part.
    reference = next((c for c in actifs if c["type"] == "reference"), None)
    return {"titre": "Los Angeles", "calibre": True, "zone": ZONE,
            "code": None, "fiche": None, "reference": reference,
            "stations": [c for c in actifs
                         if c["calibrable"] and c["type"] != "reference"]}


# =====================================================================
# 1. une carte par zone, écrite depuis le bulletin des agents
# =====================================================================
def _lire_zone(z: dict) -> dict:
    """Relit le dernier cycle connu pour la zone et en tire la carte."""
    resultat, err, lu_a = run_agents_cache(client().base_url, z["zone"],
                                           z["code"])
    if err:
        # Une erreur ne se garde pas six heures : on vide, pour réessayer au
        # prochain affichage.
        run_agents_cache.clear()
        montrer_erreur(err, z["titre"])
        return {**z, "carte": "", "age": "", "resultat": None}

    bulletin = resultat.get("bulletin") or {}
    donnees = resultat.get("donnees") or {}
    ts = _horodate(donnees.get("ts"))
    valeur = bulletin.get("valeur")
    if valeur is None:
        valeur = donnees.get("derniere_valeur")
    code_niveau = _code_niveau(bulletin.get("indice_aqi"))
    # GARDE-FOU : une zone non calibrée n'a ni niveau ni conseil, et l'API le
    # dit elle-même. On ne « complète » pas ce vide.
    non_calibre = bool(bulletin.get("non_calibre", not z["calibre"]))
    prevu = bool(resultat.get("previsions"))
    age = _age_en_mots(ts, z["fiche"])

    if not non_calibre and code_niveau:
        couleur, icone = th.AQI[LIBELLE_EN[code_niveau]], "●"
        badge = BADGE_EN[code_niveau]
        titre = RESUME_EN[code_niveau]
        gestes = (_traduire(bulletin.get("conseils"))
                  + _traduire([bulletin.get("fenetres")]))[:2]
        puce = "✓" if code_niveau in ("bon", "modere") else "•"
        pied_note = "Checked against a reference monitor nearby"
        resume = f"{LIBELLE_EN[code_niveau].lower()} air, checked"
    else:
        couleur, icone = th.GRIS_NON_CALIBRE, "○"
        badge = "NOT CALIBRATED"
        titre = TITRE_NON_CALIBRE
        gestes = [t for _, t in _actions_non_calibre(z["titre"].split(",")[0])]
        puce = "•"
        pied_note = "Low-cost sensor, no reference monitor nearby"
        resume = "no official level, and no forecast"

    # Mise en mots optionnelle. Le texte modèle ci-dessus fait foi : Gemini ne
    # peut que le redire autrement, et toute sortie douteuse est écartée.
    faits = {"zone": z["titre"], "calibre": z["calibre"],
             "non_calibre": non_calibre, "niveau": LIBELLE_EN.get(code_niveau),
             "indice_aqi": bulletin.get("indice_aqi"), "valeur": valeur,
             "prevision_disponible": prevu, "age": age, "titre": titre,
             "gestes": gestes}
    propose, raison = mise_en_mots_cache(
        json.dumps(faits, ensure_ascii=False, sort_keys=True))
    if propose:
        titre, gestes = propose["titre"], propose["gestes"]

    tendance = _tendance_zone(z["calibre"], z["code"])
    lecture = ("No reading" if valeur is None else
               f"{float(valeur):.1f} µg/m³ of fine dust"
               + (f", {tendance}" if tendance else ""))
    carte = th.html_carte_citoyen(
        z["titre"], badge, couleur, icone, titre,
        [(puce, g) for g in gestes], [age, lecture, pied_note])
    return {**z, "carte": carte, "age": age, "resultat": resultat,
            "bulletin": bulletin,
            "valeur": valeur, "ts": ts, "couleur": couleur, "resume": resume,
            "non_calibre": non_calibre, "code_niveau": code_niveau,
            "prevu": prevu, "lu_a": lu_a, "mise_en_mots": raison}


def _stations(lecture: dict):
    """Les stations de Los Angeles et leur état, en clair.

    POURQUOI le nom et non le code : « N. Main Street Collocation » dit à un
    habitant où se trouve l'appareil ; `pm25_air_main` ne dit rien.
    """
    lignes = []
    for fiche in lecture.get("stations") or []:
        silencieux = _age_en_mots(_horodate(fiche.get("date_derniere_mesure")),
                                  fiche)
        couleur = (th.ETAT["good"] if fiche["fiabilite"] == "fiable"
                   else th.ETAT["warning"])
        etat = ("good coverage" if fiche["fiabilite"] == "fiable"
                else "patchy coverage")
        lignes.append((couleur, fiche.get("nom") or fiche["code"],
                       silencieux.replace("Measured ", "").replace(
                           "; nothing since", ""), etat))
    if lecture.get("reference"):
        # Distances MESURÉES sur les coordonnées : 9 m, 262 m et 1 182 m.
        bas = ("All three are compared with the EPA reference monitor on "
               "N. Main Street. The closest stands right beside it, the "
               "farthest about 1.2 km away.")
    else:
        # Sans étalon, la page ne peut plus prétendre à un niveau officiel.
        bas = ("No reference monitor is reporting, so today's readings carry "
               "no official level.")
    th.carte_liste("Monitoring stations", lignes, bas)


# =====================================================================
# 2. ce que les quatre agents ont conclu — replié, et c'est voulu
# =====================================================================
def _phrase_collecteur(r: dict) -> str:
    d = r.get("donnees") or {}
    if d.get("statut") != "presentes":
        return "Found no usable measurement for this zone."
    ts = _horodate(d.get("ts"))
    return (f"Collected {d.get('n_valides', 0):,} valid hours; the most recent "
            f"one is {_fmt(ts)}.".replace(",", " "))


def _phrase_calibrateur(r: dict) -> str:
    c = r.get("coherence") or {}
    voisins = c.get("voisins") or []
    if not voisins:
        # Deux vides très différents : une série fusionnée n'a pas de voisin
        # EXTÉRIEUR à comparer, un capteur isolé n'a personne autour. Les
        # confondre dirait au lecteur qu'un contrôle a eu lieu alors qu'aucun
        # n'était possible.
        if c.get("code"):
            return ("Could not cross-check this sensor: no other active "
                    "sensor sits close enough to compare it with.")
        return ("Nothing to cross-check: this series already combines several "
                "sensors checked against the reference monitor.")
    etat = {"valide": "they agree", "degrade": "they disagree"}.get(
        c.get("statut"), c.get("statut") or "checked")
    bout = (f"Compared this sensor with {len(voisins)} neighbour"
            f"{'s' if len(voisins) > 1 else ''} over "
            f"{c.get('heures_communes', 0)} shared hours — {etat}")
    if c.get("ecart_median") is not None:
        bout += f" (median gap {c['ecart_median']:+.1f} µg/m³"
        if c.get("correlation") is not None:
            bout += f", correlation {c['correlation']:.2f}"
        bout += ")"
    return bout + "."


def _phrase_previsionniste(r: dict) -> str:
    prev = r.get("previsions") or []
    if not prev:
        return ("Produced no forecast: the models were never trained for this "
                "zone.")
    pics = sum(1 for p in prev if p.get("pic_annonce"))
    modele = (prev[0].get("modele") or "").lower().replace("persistance",
                                                           "persistence")
    return (f"Forecast the next {len(prev)} hours with the {modele} model, "
            f"and announced {pics} peak{'s' if pics != 1 else ''} above the "
            f"{prev[0].get('seuil_pic', 0):.1f} µg/m³ peak threshold.")


def _phrase_recommandeur(r: dict) -> str:
    b = r.get("bulletin") or {}
    if not b:
        return "Issued no bulletin for this zone."
    if b.get("non_calibre"):
        return ("Issued no health level and no advice: this sensor is not "
                "calibrated, so the rules forbid it. Only an unusual-reading "
                "notice can be raised here.")
    code = _code_niveau(b.get("indice_aqi"))
    if not code:
        return ("Issued no health level: not enough recent data to classify "
                "the air.")
    n = len(b.get("conseils") or [])
    return (f"Classified the air as {LIBELLE_EN[code]} (AQI "
            f"{b.get('indice_aqi')}) from a {float(b['valeur']):.1f} µg/m³ "
            f"reading, and wrote {n} line{'s' if n != 1 else ''} of advice.")


AGENTS = [
    ("Collecteur-Capteurs", "gathers the measurements", _phrase_collecteur),
    ("Calibrateur-Croisé", "checks sensors against each other",
     _phrase_calibrateur),
    ("Prévisionniste-Pics", "looks a few hours ahead", _phrase_previsionniste),
    ("Recommandeur-Citoyen", "turns all of it into advice",
     _phrase_recommandeur),
]


def _coulisses(lectures: list[dict]):
    """L'expander replié : ce que chaque agent a conclu, et quand."""
    with st.expander("How the 4 AI agents checked this"):
        lu_a = next((lec.get("lu_a") for lec in lectures if lec.get("lu_a")),
                    None)
        haut, bouton = st.columns([3, 1], gap="small")
        with haut:
            st.caption(f"Last checked {_fmt(lu_a)}. This page reuses that "
                       f"check instead of starting a new one every time it "
                       f"opens, and writes nothing to the database.")
        with bouton:
            if st.button("Refresh now", width="stretch"):
                # Les deux caches partent ensemble : une nouvelle lecture
                # mérite une nouvelle phrase, pas celle de l'ancienne.
                run_agents_cache.clear()
                mise_en_mots_cache.clear()
                st.rerun()

        for lec in lectures:
            r = lec.get("resultat")
            if r is None:
                continue
            st.markdown(f"**{lec['titre']}**")
            for nom, role, phrase in AGENTS:
                st.markdown(
                    f"<div style='margin:.15rem 0 .45rem;font-size:.88rem'>"
                    f"<span style='color:{th.ACCENT};font-weight:600'>{nom}</span>"
                    f"<span style='color:{th.TEXTE_SECONDAIRE}'> — {role}</span>"
                    f"<br><span>{th.echapper(phrase(r))}</span></div>",
                    unsafe_allow_html=True)
            if lec.get("mise_en_mots"):
                st.caption(f"Wording: {lec['mise_en_mots']}")
            st.divider()


# =====================================================================
# 3. les prochaines heures, telles que les agents les ont produites
# =====================================================================
def _prochaines_heures(lectures: list[dict]):
    calibree = next((lec for lec in lectures
                     if lec.get("resultat") and lec.get("prevu")), None)
    titre = calibree["titre"].split(",")[0] if calibree else "Los Angeles"
    th.titre_bande(f"The next few hours in {titre}")
    prev = (calibree or {}).get("resultat", {}).get("previsions") or []
    if not prev:
        st.info("**No forecast right now** for this zone.")
        _reserve_prevision()
        return

    prev = sorted(prev, key=lambda p: p["horizon_h"])
    colonnes = st.columns(len(prev), gap="medium")
    for colonne, p in zip(colonnes, prev):
        valeur = float(p["valeur_prevue"])
        libelle, couleur, _, _ = th.niveau_aqi(valeur)
        heures = int(p["horizon_h"])
        with colonne:
            th.carte_horizon(f"In {heures} hour{'s' if heures > 1 else ''}",
                             valeur, " µg/m³", libelle, couleur,
                             valeur / ECHELLE_BARRE)

    pics = [p for p in prev if p.get("pic_annonce")]
    if not pics:
        st.markdown(
            f"<div style='margin-top:.85rem;font-size:.9rem;color:"
            f"{th.TEXTE_SECONDAIRE}'>The air should stay about as it is for "
            f"the next few hours.</div>", unsafe_allow_html=True)
    else:
        st.warning("**A short rise is expected** — up to "
                   f"{max(float(p['valeur_prevue']) for p in pics):.1f} µg/m³ "
                   f"within {max(int(p['horizon_h']) for p in pics)} hours. If "
                   "you had a long outdoor effort planned, move it earlier or "
                   "later.")
    _reserve_prevision()


def _reserve_prevision():
    """Une prévision absente est ANNONCÉE, jamais laissée vide."""
    st.caption("Forecast made from the last measured hour, for the next three "
               "hours only. It is an estimate, not a promise.")


# =====================================================================
# 4. les nouvelles du moment
# =====================================================================
# POURQUOI réécrire : le message de la base est en français et parle de seuils.
# Une nouvelle de la vue citoyen est une phrase anglaise construite ici, à
# partir des champs structurés de l'alerte.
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
        heures = (f" about {int(r.horizon_h)} hour"
                  f"{'s' if int(r.horizon_h) != 1 else ''} later") if pd.notna(
            r.horizon_h) else ""
        return ("Short rise expected", (
            f"A brief rise in fine dust was expected in {lieu}{heures}"
            + (f" ({valeur} µg/m³)." if valeur else ".")))
    if r.type == "panne_capteur":
        return ("Sensor silent", f"A sensor in {lieu} stopped sending "
                                 f"readings, so its area is not covered.")
    return ("Notice", f"Something was flagged in {lieu}.")


def _nouvelles():
    th.titre_bande("Latest updates")
    rep, err = client().alertes(zone=ZONE, limite=60)
    if err:
        montrer_erreur(err, "Updates")
        return
    alertes = rep.get("alertes") or []
    if not alertes:
        st.success("Nothing to report.")
        return

    a = pd.DataFrame(alertes)
    a["ts_emission"] = pd.to_datetime(a["ts_emission"], utc=True)
    a = a.sort_values("ts_emission", ascending=False)

    # DÉDOUBLONNAGE : une alerte sanitaire est réémise heure après heure tant
    # que le niveau tient. Afficher dix fois la même phrase ne dit rien de
    # plus ; on garde la plus récente de chaque type, et c'est tout.
    vues, lignes = set(), []
    for r in a.itertuples():
        titre, phrase = _en_clair(r)
        if titre in vues:
            continue
        vues.add(titre)
        lignes.append((r, titre, phrase))
        if len(lignes) == 2:          # deux nouvelles : au-delà, personne ne lit
            break

    if not lignes:
        st.success("Nothing to report.")
        return

    for r, titre, phrase in lignes:
        # GARDE-FOU conservé : une donnée non confirmée ne prend jamais une
        # couleur de gravité sanitaire, même à Los Angeles.
        if r.donnees_non_calibrees:
            couleur, icone = th.GRIS_NON_CALIBRE, "○"
        else:
            couleur = ch.COULEUR_NIVEAU.get(r.niveau, th.TEXTE_SECONDAIRE)
            icone = ch.ICONE_NIVEAU.get(r.niveau, "•")
        th.ligne_alerte(icone, couleur,
                        f"{titre} · {r.ts_emission:%d %b %Y, %H:%M} UTC",
                        phrase)


# =====================================================================
# 5. la carte des capteurs
# =====================================================================
def _carte(actifs: list[dict]):
    th.titre_bande("Where these readings come from")
    carte = cadre_carte(actifs)
    if carte.empty:
        st.info("No sensor with coordinates.")
        return
    # Le réglage du fond de carte est un détail : il se lit sous la carte, pas
    # au-dessus. On pose la valeur par défaut dans l'état avant de lire, pour
    # que le widget plus bas n'ait pas à porter de `value=`.
    st.session_state.setdefault("accueil_fond", True)
    fond = st.session_state["accueil_fond"]
    note = ("Circle = checked against a reference monitor, square = not "
            "checked. Colour is never the only cue.")
    # Pas de titre dans le graphique : la bande au-dessus le porte déjà.
    fig = (ch.carte_capteurs(carte, "", note) if fond
           else ch.nuage_capteurs(carte, "", note))
    graphique(fig, cle="accueil_carte")
    st.toggle("Base map", key="accueil_fond",
              help="Turn off to see the sensors' relative positions without "
                   "loading map tiles.")
