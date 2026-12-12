# -*- coding: utf-8 -*-
"""Tests du moteur de recommandations (src/tools/recommandation.py).

Couverture demandée : un test par niveau, un test avec Ollama coupé, un test sur un
capteur marocain (aucun conseil sanitaire) et un test sur la tentative interdite
d'alerte sanitaire non calibrée.
"""

import pytest

from conftest import CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE, ZONE
from src.tools import (ErreurContrat, charger_regles, emettre_alerte,
                       emettre_recommandation, lire_alertes, niveau_pour, nowcast,
                       recommander, referentiels_disponibles, reformuler_message)

NIVEAUX = ["bon", "modere", "mauvais_sensibles", "mauvais", "tres_mauvais", "dangereux"]


# ------------------------------------------------- référentiel et bornes figées
def test_referentiels_disponibles():
    assert set(referentiels_disponibles()) == {"epa", "oms"}


def test_regles_citent_leur_source_et_leur_version():
    """Le rapport doit pouvoir citer la source : elle doit donc être dans le fichier."""
    regles = charger_regles()
    for nom in ("epa", "oms"):
        ref = regles["referentiels"][nom]
        assert ref["source"] and ref["url"] and ref["version_bornes"]
    assert regles["date_verification"] == "2026-12-11"


def test_bornes_epa_sont_bien_celles_de_la_revision_2024(conn):
    """VÉRIFICATION DES SEUILS AVANT DE LES FIGER. La révision de 2024 a abaissé la
    borne bon/modéré à 9,0 µg/m³ et déplacé les bornes hautes de 150,4 et 250,4
    (table de 2012) vers 125,4 et 225,4. Utiliser l'ancienne table surestimerait la
    qualité de l'air."""
    niveaux = charger_regles()["referentiels"]["epa"]["niveaux"]
    hauts = [n["pm25"][1] for n in niveaux]
    assert hauts == [9.0, 35.4, 55.4, 125.4, 225.4, 325.4]
    assert 150.4 not in hauts and 250.4 not in hauts, "table de 2012 encore en place"


def test_un_niveau_par_palier_epa():
    assert [n["code"] for n in charger_regles()["referentiels"]["epa"]["niveaux"]] == NIVEAUX


@pytest.mark.parametrize("valeur,attendu", [
    (0.0, "bon"), (5.0, "bon"), (9.0, "bon"),
    (9.1, "modere"), (20.0, "modere"), (35.4, "modere"),
    (35.5, "mauvais_sensibles"), (55.4, "mauvais_sensibles"),
    (55.5, "mauvais"), (125.4, "mauvais"),
    (125.5, "tres_mauvais"), (225.4, "tres_mauvais"),
    (225.5, "dangereux"), (400.0, "dangereux"),
])
def test_niveau_pour_chaque_palier_epa(valeur, attendu):
    """UN TEST PAR NIVEAU, bornes incluses des deux côtés."""
    assert niveau_pour(valeur, "epa")["code"] == attendu


def test_niveau_hors_echelle_reste_dangereux():
    """Une valeur au-delà de la table n'est pas une valeur inconnue : elle est
    dangereuse."""
    n = niveau_pour(5000.0, "epa")
    assert n["code"] == "dangereux"
    assert n["indice_aqi"] == 500


def test_indice_aqi_aux_bornes():
    assert niveau_pour(9.0)["indice_aqi"] == 50
    assert niveau_pour(35.4)["indice_aqi"] == 100
    assert niveau_pour(55.4)["indice_aqi"] == 150


def test_referentiel_oms_est_plus_strict():
    """La valeur guide de l'OMS (15 µg/m³ sur 24 h) est bien plus basse que la borne
    bon/modéré de l'EPA : à 20 µg/m³, l'OMS est déjà dépassée."""
    assert niveau_pour(20.0, "oms")["code"] == "modere"
    assert niveau_pour(14.0, "oms")["code"] == "bon"
    assert niveau_pour(100.0, "oms")["code"] == "dangereux"


def test_niveau_referentiel_inconnu():
    with pytest.raises(ErreurContrat):
        niveau_pour(10.0, "indice_maison")


def test_niveau_valeur_manquante():
    with pytest.raises(ErreurContrat):
        niveau_pour(None)


def test_niveau_valeur_negative():
    with pytest.raises(ErreurContrat):
        niveau_pour(-3.0)


def test_un_conseil_par_niveau_et_par_public():
    """Chaque niveau doit porter un conseil pour les deux publics."""
    conseils = charger_regles()["conseils"]
    for code in NIVEAUX:
        for public in ("population_generale", "personnes_sensibles"):
            assert conseils[code][public], f"{code}/{public} sans conseil"
        assert isinstance(conseils[code]["masque"], bool)
        assert conseils[code]["fenetres"]


def test_masque_recommande_seulement_aux_niveaux_eleves():
    conseils = charger_regles()["conseils"]
    assert conseils["bon"]["masque"] is False
    assert conseils["modere"]["masque"] is False
    assert conseils["mauvais"]["masque"] is True
    assert conseils["dangereux"]["masque"] is True


# ---------------------------------------------------------------------- nowcast
def test_nowcast_cas_normal():
    import pandas as pd
    index = pd.date_range("2026-12-01", periods=12, freq="h", tz="UTC")
    serie = pd.Series([10.0] * 12, index=index)
    r = nowcast(serie)
    assert r["methode"] == "nowcast_epa"
    # Série constante : le NowCast vaut la valeur constante.
    assert r["valeur"] == pytest.approx(10.0, abs=0.01)


def test_nowcast_privilegie_les_heures_recentes():
    import pandas as pd
    index = pd.date_range("2026-12-01", periods=12, freq="h", tz="UTC")
    montante = pd.Series(list(range(1, 13)), index=index, dtype=float)
    r = nowcast(montante)
    # Doit être plus proche de la dernière heure (12) que de la moyenne simple (6,5).
    assert r["valeur"] > 6.5


def test_nowcast_ignore_les_trous_sans_imputer():
    import pandas as pd
    index = pd.date_range("2026-12-01", periods=12, freq="h", tz="UTC")
    serie = pd.Series([10.0] * 12, index=index)
    serie.iloc[3:7] = None
    r = nowcast(serie)
    assert r["heures_utilisees"] == 8
    assert r["valeur"] == pytest.approx(10.0, abs=0.01)


def test_nowcast_repli_si_historique_insuffisant():
    import pandas as pd
    index = pd.date_range("2026-12-01", periods=2, freq="h", tz="UTC")
    r = nowcast(pd.Series([42.0, 44.0], index=index))
    assert r["methode"] == "valeur_horaire_brute"
    assert r["valeur"] == 44.0


def test_nowcast_serie_vide():
    import pandas as pd
    r = nowcast(pd.Series(dtype=float))
    assert r["valeur"] is None and r["methode"] == "aucune_donnee"


# --------------------------------------------------------------- recommandation
def test_recommander_zone_calibree(conn):
    r = recommander(conn, zone=ZONE)
    assert r["statut"] == "ok"
    assert r["type_alerte"] == "sanitaire"
    assert r["non_calibre"] is False
    assert r["niveau_referentiel"]["code"] in NIVEAUX
    assert r["conseils"], "une zone calibrée doit recevoir des conseils"
    assert r["source"] and r["version_bornes"]
    assert r["message_modele"] == r["message"]


def test_recommander_capteur_marocain_sans_conseil_sanitaire(conn):
    """RÈGLE DU CONTRAT : sur un capteur non calibré, aucun conseil sanitaire, aucun
    niveau de référentiel, et la mention « non calibré » dans le message."""
    r = recommander(conn, code=CAPTEUR_NON_CALIBRE)
    assert r["type_alerte"] == "anomalie_locale"
    assert r["non_calibre"] is True
    assert r["conseils"] == [], "un capteur non calibré ne doit donner aucun conseil"
    assert r["niveau_referentiel"] is None, "aucun niveau sanitaire ne peut être affirmé"
    assert r["masque"] is None and r["fenetres"] is None
    assert "NON CALIBRÉ" in r["message"].upper()
    # Le plafond du contrat est 'vigilance' : jamais 'alerte' sans référence. Le
    # niveau exact dépend de la valeur du moment, il n'est donc pas figé ici.
    assert r["niveau_alerte"] in ("info", "vigilance")
    assert r["niveau_alerte"] != "alerte", "jamais 'alerte' sans référence"
    assert "Aucune consigne sanitaire" in r["message"]


def _heure_au_dessus_du_p99(conn, code):
    """Trouve une heure où le capteur dépasse son propre seuil local."""
    from src.tools.mesures import decrire_capteur, lire_mesures
    seuil = decrire_capteur(conn, code)["seuil_local"]
    serie = lire_mesures(conn, code)["valeur"].dropna()
    hautes = serie[serie >= seuil]
    assert not hautes.empty, f"{code} ne dépasse jamais son p99 : jeu inattendu"
    return hautes.index[-1], float(hautes.iloc[-1]), float(seuil)


def test_non_calibre_valeur_ordinaire_nest_pas_annoncee_comme_inhabituelle(conn):
    """RÉGRESSION (règles 1.0) : tout bulletin non calibré annonçait « valeur
    inhabituelle » et un niveau 'vigilance', même à 12 µg/m³ contre un p99 de 61,7.

    POURQUOI c'est grave : c'est la même sur-alerte que celle corrigée au niveau des
    alertes, mais restée dans le texte. Un message qui crie à l'anomalie neuf fois
    sur dix ne sera plus lu, et le rapport affirmerait une anomalie là où il n'y en a
    pas.
    """
    r = recommander(conn, code=CAPTEUR_NON_CALIBRE, ts="2026-12-01T00:00:00Z")
    assert r["valeur_brute"] < r["seuil"], "cette heure doit être sous le p99 du site"
    assert r["depasse_seuil_local"] is False
    assert r["niveau_alerte"] == "info"
    assert "habituelle pour ce site" in r["message"]
    assert "INHABITUELLE" not in r["message"]
    # Le contrat tient quand même : mention et absence de conseil.
    assert "NON CALIBRÉ" in r["message"].upper()
    assert r["conseils"] == []
    assert r["seuil"] is not None, "le seuil local doit rester chiffré dans le texte"


def test_non_calibre_valeur_au_dessus_du_seuil_est_bien_signalee(conn):
    """L'autre moitié de la correction : au-dessus du p99, le signalement doit rester."""
    ts, valeur, seuil = _heure_au_dessus_du_p99(conn, CAPTEUR_NON_CALIBRE)
    r = recommander(conn, code=CAPTEUR_NON_CALIBRE, ts=ts.isoformat())
    assert r["valeur_brute"] >= seuil
    assert r["depasse_seuil_local"] is True
    assert r["niveau_alerte"] == "vigilance"
    assert "INHABITUELLE" in r["message"]
    assert r["conseils"] == [], "toujours aucun conseil sanitaire"


def test_recommander_mentionne_un_capteur_peu_fiable(conn):
    r = recommander(conn, code="benguerir_um6p2")
    assert r["fiabilite"] == "peu_fiable"
    assert r["mention_fiabilite"] is not None
    assert "prudence" in r["message"].lower()
    assert "%" in r["message"], "le taux de trous doit être chiffré"


def test_recommander_mentionne_un_capteur_exclu(conn):
    """Ce capteur n'émet plus depuis mars 2025 : le bulletin doit refuser de conclure
    sur l'air actuel, dire depuis quand, et rappeler qu'il est écarté."""
    r = recommander(conn, code=CAPTEUR_EXCLU)
    assert r["fiabilite"] == "exclu"
    assert r["statut"] == "sans_donnees"
    assert "Aucune mesure récente" in r["message"]
    assert "écarté du système" in r["message"]


def test_recommander_ne_publie_jamais_une_vieille_mesure_comme_actuelle(conn):
    """GARDE-FOU : un bulletin porte sur l'air MAINTENANT. Pour un capteur muet, il
    ne doit jamais présenter sa dernière valeur connue comme la valeur du moment."""
    r = recommander(conn, code=CAPTEUR_EXCLU)
    assert r["valeur"] is None
    assert r["niveau_referentiel"] is None
    assert r["conseils"] == []


def test_recommander_avec_prevision(conn):
    r = recommander(conn, zone=ZONE, prevision={"horizon_h": 2, "valeur_prevue": 12.3})
    assert "Prévision à 2 h" in r["message"]
    assert "12.3" in r["message"]


def test_recommander_public_sensible_recoit_d_autres_conseils(conn):
    generale = recommander(conn, zone=ZONE, public="population_generale")
    sensible = recommander(conn, zone=ZONE, public="personnes_sensibles")
    assert generale["conseils"] != sensible["conseils"]


def test_recommander_public_inconnu(conn):
    with pytest.raises(ErreurContrat):
        recommander(conn, zone=ZONE, public="enfants_de_moins_de_trois_ans")


def test_recommander_sans_donnees(conn):
    """Cas « données vides » : pas d'exception, mais un statut explicite."""
    r = recommander(conn, zone=ZONE, ts="1990-01-01")
    assert r["statut"] == "sans_donnees"
    assert r["conseils"] == []
    assert "Aucune mesure disponible" in r["message"]


def test_recommander_exige_code_ou_zone(conn):
    with pytest.raises(ErreurContrat):
        recommander(conn)
    with pytest.raises(ErreurContrat):
        recommander(conn, code=CAPTEUR_CALIBRE, zone=ZONE)


# ------------------------------------------------------- reformulation par LLM
class SessionLLM:
    """Faux Ollama : renvoie, ou lève, ce qu'on lui a demandé."""

    def __init__(self, reponse=None, exception=None, status_code=200):
        self.reponse, self.exception, self.status_code = reponse, exception, status_code
        self.appels = 0

    def post(self, url, json=None, timeout=None):
        self.appels += 1
        if self.exception:
            raise self.exception
        session = self

        class Rep:
            status_code = session.status_code

            def json(self):
                return {"response": session.reponse}
        return Rep()


def test_reformulation_cas_normal():
    texte = "Qualité de l'air à Los Angeles : Bon (3.6 µg/m³). L'air est de bonne qualité."
    propose = "À Los Angeles, l'air est bon : 3.6 µg/m³. Vous pouvez sortir sans crainte."
    resultat, raison = reformuler_message(texte, session=SessionLLM(propose))
    assert resultat == propose
    assert "chiffres vérifiés" in raison


def test_reformulation_ollama_coupe_repli_sur_le_modele(conn):
    """OLLAMA COUPÉ : le texte modèle doit être conservé, sans exception."""
    session = SessionLLM(exception=ConnectionError("connexion refusée"))
    resultat, raison = reformuler_message("Texte modèle.", session=session)
    assert resultat is None
    assert "indisponible" in raison
    assert session.appels == 1


def test_reformulation_ollama_coupe_dans_le_bulletin(conn):
    """Vu de bout en bout : le bulletin reste produit, avec le texte modèle."""
    import src.tools.recommandation as module
    session = SessionLLM(exception=TimeoutError("délai dépassé"))
    vrai = module.reformuler_message
    module.reformuler_message = lambda texte, regles=None, **kw: vrai(
        texte, regles=regles, session=session)
    try:
        r = recommander(conn, zone=ZONE, reformuler=True)
    finally:
        module.reformuler_message = vrai
    assert r["statut"] == "ok"
    assert r["reformule"] is False
    assert r["message"] == r["message_modele"], "le texte modèle doit être conservé"
    assert "indisponible" in r["raison_reformulation"]


def test_reformulation_rejetee_si_le_llm_invente_un_chiffre():
    """GARDE-FOU : le LLM reformule, il ne calcule pas. Un chiffre absent du texte
    d'origine fait rejeter toute la reformulation."""
    texte = "Qualité de l'air : Bon (3.6 µg/m³)."
    resultat, raison = reformuler_message(
        texte, session=SessionLLM("L'air est bon, 3.6 µg/m³, soit un indice de 42."))
    assert resultat is None
    assert "chiffre" in raison and "42" in raison


def test_reformulation_rejetee_si_la_mention_non_calibre_disparait():
    """Le LLM n'a pas le droit de faire disparaître une réserve."""
    texte = ("Marrakech : 58.5 µg/m³. Capteur bas coût NON CALIBRÉ : niveau indicatif.")
    resultat, raison = reformuler_message(
        texte, session=SessionLLM("À Marrakech, on mesure 58.5 µg/m³ dans l'air."))
    assert resultat is None
    assert "calibration a disparu" in raison


def test_reformulation_rejetee_si_reponse_vide():
    resultat, raison = reformuler_message("Texte.", session=SessionLLM(""))
    assert resultat is None and "vide" in raison


def test_reformulation_rejetee_si_trop_longue():
    resultat, raison = reformuler_message("Court.", session=SessionLLM("mot " * 200))
    assert resultat is None and "longue" in raison


def test_reformulation_erreur_http():
    resultat, raison = reformuler_message("Texte.", session=SessionLLM("x", status_code=500))
    assert resultat is None and "HTTP 500" in raison


def test_reformulation_desactivee_dans_les_regles():
    regles = dict(charger_regles())
    regles["reformulation_llm"] = dict(regles["reformulation_llm"], actif=False)
    session = SessionLLM("ne devrait pas être appelé")
    resultat, raison = reformuler_message("Texte.", regles=regles, session=session)
    assert resultat is None
    assert "désactivée" in raison
    assert session.appels == 0, "le LLM a été appelé alors qu'il est désactivé"


# ------------------------------------------------------- écriture dans la base
def test_emettre_recommandation_ne_publie_pas_un_bulletin_bon(conn):
    """Un bulletin « Bon » est une information de dashboard, pas une alerte."""
    r = emettre_recommandation(conn, zone=ZONE)
    assert r["bulletin"]["niveau_alerte"] == "info"
    assert r["publiee"] is False
    assert r["alerte"] is None
    assert "non publié" in r["raison"]


def test_emettre_recommandation_publie_une_anomalie_locale(conn):
    """Au-dessus du seuil local, l'anomalie est écrite, marquée non calibrée."""
    ts, _, _ = _heure_au_dessus_du_p99(conn, CAPTEUR_NON_CALIBRE)
    r = emettre_recommandation(conn, code=CAPTEUR_NON_CALIBRE, ts=ts.isoformat())
    assert r["bulletin"]["type_alerte"] == "anomalie_locale"
    assert r["alerte"] is not None
    assert r["alerte"]["donnees_non_calibrees"] is True
    assert r["alerte"]["niveau"] == "vigilance"
    assert "NON CALIBRÉ" in r["alerte"]["message"].upper()


def test_emettre_recommandation_ne_publie_rien_sur_une_valeur_ordinaire(conn):
    """POURQUOI: écrire une alerte pour dire « tout est normal » est exactement ce qui
    avait produit 3 475 alertes marocaines. Le niveau 'info' n'est pas publié."""
    r = emettre_recommandation(conn, code=CAPTEUR_NON_CALIBRE,
                               ts="2026-12-01T00:00:00Z")
    assert r["bulletin"]["niveau_alerte"] == "info"
    assert r["publiee"] is False and r["alerte"] is None
    assert "non publié" in r["raison"]


def test_emettre_recommandation_choisit_toujours_le_bon_type(conn):
    """Le moteur ne peut pas produire une alerte sanitaire non calibrée : il choisit
    lui-même le type d'après capteurs.calibrable."""
    for code in (CAPTEUR_NON_CALIBRE, "benguerir_arc", "benguerir_um6p2",
                 CAPTEUR_EXCLU):
        bulletin = recommander(conn, code=code)
        # Le type suit le capteur, même quand aucune mesure récente n'est disponible.
        assert bulletin["type_alerte"] == "anomalie_locale", code
        assert bulletin["conseils"] == [], code


def test_alerte_sanitaire_non_calibree_reste_interdite(conn):
    """TENTATIVE INTERDITE, en contournant le moteur : le refus doit venir de la
    couche alertes, puis de la base elle-même."""
    with pytest.raises(ErreurContrat) as err:
        emettre_alerte(conn, type="sanitaire", code=CAPTEUR_NON_CALIBRE,
                       message="Air mauvais, restez chez vous.", valeur=200.0)
    assert "anomalie_locale" in str(err.value)


def test_emettre_recommandation_sans_donnees(conn):
    r = emettre_recommandation(conn, zone=ZONE, ts="1990-01-01")
    assert r["publiee"] is False
    assert r["alerte"] is None
    assert "Aucune donnée" in r["raison"]


def test_emettre_recommandation_est_relisible(conn):
    emettre_recommandation(conn, code=CAPTEUR_NON_CALIBRE)
    df = lire_alertes(conn, ville="Marrakech", limite=5)
    assert not df.empty
    assert df["donnees_non_calibrees"].all()
