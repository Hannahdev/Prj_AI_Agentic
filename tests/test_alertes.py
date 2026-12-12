# -*- coding: utf-8 -*-
"""Tests de l'émission d'alerte (src/tools/alertes.py).

C'est l'outil le plus sensible du projet : il transforme une mesure en message
adressé à une personne. Les tests portent donc surtout sur ce qu'il doit REFUSER.
"""

import pytest

from conftest import CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE, ZONE
from src.tools import (CapteurExclu, CapteurInconnu, ErreurContrat, emettre_alerte,
                       lire_alertes, seuil_sanitaire)

INSTANT = "2026-12-07 12:00+00"


# ------------------------------------------------- ce que l'outil doit REFUSER
def test_alerte_sanitaire_refusee_sur_donnees_non_calibrees(conn):
    """GARDE-FOU PRINCIPAL. Une alerte sanitaire affirme un niveau de pollution en
    valeur absolue : c'est impossible sans station de référence. L'outil doit
    refuser, et son message doit indiquer la bonne solution."""
    with pytest.raises(ErreurContrat) as err:
        emettre_alerte(conn, type="sanitaire", code=CAPTEUR_NON_CALIBRE,
                       message="Air mauvais à Marrakech.", valeur=120.0,
                       ts_emission=INSTANT)
    message = str(err.value)
    assert "non calibré" in message
    assert "anomalie_locale" in message, "le message doit proposer le bon type"


def test_la_base_refuse_aussi_une_alerte_sanitaire_non_calibree(conn):
    """DEUXIÈME GARDE-FOU, indépendant du code Python : la contrainte
    chk_sanitaire_calibree. Même en écrivant directement en SQL, la combinaison
    est impossible."""
    import psycopg2
    with pytest.raises(psycopg2.errors.CheckViolation):
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO alertes (zone, niveau, type, message, donnees_non_calibrees)
                VALUES ('test', 'alerte', 'sanitaire', 'contournement', TRUE)
            """)
    conn.rollback()


def test_alerte_refusee_sur_capteur_exclu(conn):
    with pytest.raises(CapteurExclu):
        emettre_alerte(conn, type="anomalie_locale", code=CAPTEUR_EXCLU,
                       message="Valeur inhabituelle.", valeur=90.0)


def test_alerte_type_inconnu(conn):
    with pytest.raises(ErreurContrat):
        emettre_alerte(conn, type="catastrophe", zone=ZONE, message="test")


def test_alerte_niveau_inconnu(conn):
    with pytest.raises(ErreurContrat):
        emettre_alerte(conn, type="pic_prevu", zone=ZONE, message="test", niveau="urgent")


def test_alerte_message_vide(conn):
    with pytest.raises(ErreurContrat):
        emettre_alerte(conn, type="pic_prevu", zone=ZONE, message="   ")


def test_alerte_sans_cible(conn):
    with pytest.raises(ErreurContrat):
        emettre_alerte(conn, type="pic_prevu", message="test")


def test_alerte_capteur_inconnu(conn):
    with pytest.raises(CapteurInconnu):
        emettre_alerte(conn, type="anomalie_locale", code="capteur_qui_nexiste_pas",
                       message="test")


# -------------------------------------------------- ce que l'outil doit PRODUIRE
def test_alerte_sanitaire_sur_capteur_calibre(conn):
    res = emettre_alerte(conn, type="sanitaire", code=CAPTEUR_CALIBRE,
                         message="Seuil dépassé.", valeur=60.0,
                         seuil=seuil_sanitaire(), ts_emission=INSTANT)
    assert res["deja_presente"] is False
    assert res["type"] == "sanitaire"
    assert res["donnees_non_calibrees"] is False
    assert res["niveau"] == "alerte", "60 µg/m³ sur données calibrées justifie 'alerte'"
    assert res["ville"] == "Los Angeles"


def test_anomalie_locale_est_marquee_et_etiquetee(conn):
    """Toute alerte issue d'un capteur non calibré doit porter le drapeau ET la
    mention dans le texte lu par le citoyen."""
    res = emettre_alerte(conn, type="anomalie_locale", code=CAPTEUR_NON_CALIBRE,
                         message="Valeur inhabituelle pour ce site.", valeur=120.0,
                         seuil=61.7, ts_emission=INSTANT)
    assert res["donnees_non_calibrees"] is True
    assert "NON CALIBRÉ" in res["message"].upper()


def test_niveau_plafonne_sur_donnees_non_calibrees(conn):
    """Même à 300 µg/m³, une donnée non calibrée ne peut pas déclencher le niveau
    maximal : le niveau absolu n'est pas garanti."""
    res = emettre_alerte(conn, type="anomalie_locale", code=CAPTEUR_NON_CALIBRE,
                         message="Valeur très inhabituelle.", valeur=300.0,
                         ts_emission=INSTANT)
    assert res["niveau"] == "vigilance"


def test_niveau_plafonne_meme_si_demande_explicitement(conn):
    res = emettre_alerte(conn, type="anomalie_locale", code=CAPTEUR_NON_CALIBRE,
                         message="Valeur inhabituelle.", niveau="alerte",
                         valeur=200.0, ts_emission=INSTANT)
    assert res["niveau"] == "vigilance"


def test_mention_non_ajoutee_deux_fois(conn):
    """Si l'agent a déjà écrit la mention, l'outil ne doit pas la répéter."""
    texte = "Valeur inhabituelle. Capteur NON CALIBRÉ, valeur indicative."
    res = emettre_alerte(conn, type="anomalie_locale", code=CAPTEUR_NON_CALIBRE,
                         message=texte, valeur=90.0, ts_emission=INSTANT)
    assert res["message"].upper().count("NON CALIBR") == 1


def test_recommandation_par_defaut_est_prudente(conn):
    res = emettre_alerte(conn, type="anomalie_locale", code=CAPTEUR_NON_CALIBRE,
                         message="Valeur inhabituelle.", valeur=90.0,
                         ts_emission=INSTANT)
    assert "ne peut pas être confirmée" in res["recommandation"]


def test_alerte_pic_prevu_sur_zone(conn):
    res = emettre_alerte(conn, type="pic_prevu", zone=ZONE, message="Pic prévu dans 2 h.",
                         valeur=22.0, horizon_h=2, ts_emission=INSTANT)
    assert res["type"] == "pic_prevu"
    assert res["horizon_h"] == 2
    assert res["donnees_non_calibrees"] is False


def test_alerte_panne_capteur_niveau_info(conn):
    res = emettre_alerte(conn, type="panne_capteur", code=CAPTEUR_CALIBRE,
                         message="Silence depuis 12 h.", ts_emission=INSTANT)
    assert res["niveau"] == "info"


# ------------------------------------------------------------------ lire_alertes
def test_lire_alertes_cas_normal(conn):
    df = lire_alertes(conn, limite=5)
    assert len(df) <= 5
    assert "donnees_non_calibrees" in df.columns


def test_toutes_les_alertes_marocaines_sont_marquees(conn):
    """Vérification d'ensemble sur les données déjà chargées."""
    for ville in ("Marrakech", "Benguerir"):
        df = lire_alertes(conn, ville=ville, limite=1000)
        if df.empty:
            continue
        assert df["donnees_non_calibrees"].all()
        assert (df["type"] == "anomalie_locale").all()
        assert not (df["niveau"] == "alerte").any()


def test_lire_alertes_filtre_sans_resultat(conn):
    df = lire_alertes(conn, ville="Atlantide")
    assert df.empty
    assert "message" in df.columns, "les colonnes doivent exister même sans résultat"
