# -*- coding: utf-8 -*-
"""Tests de la mise à jour de fiabilité (src/tools/fiabilite.py).

Rappel : les écritures de ces tests sont annulées à la fin (transaction annulée par
la fixture `conn`), donc la fiabilité réelle des capteurs n'est jamais modifiée.
"""

import pytest

from conftest import CAPTEUR_CALIBRE, CAPTEUR_EXCLU, CAPTEUR_NON_CALIBRE, ZONE
from src.tools import (CapteurInconnu, ErreurContrat, decrire_capteur,
                       evaluer_previsions, mettre_a_jour_fiabilite,
                       nombre_capteurs, resume_fiabilite)


# ----------------------------------------------------------- evaluer_previsions
def test_evaluer_previsions_cas_normal(conn):
    df = evaluer_previsions(conn)
    assert not df.empty
    assert sorted(df["horizon_h"]) == [1, 2, 3]
    assert (df["n"] > 0).all()
    assert (df["rmse"] > 0).all()


def test_evaluer_previsions_retrouve_le_resultat_du_projet(conn):
    """VÉRIFICATION DE FOND : l'outil doit retrouver le résultat établi à l'étape 3 —
    à 1 h la persistance gagne, à 2 et 3 h les modèles gagnent. Si ce test échoue,
    c'est soit l'outil, soit les données qui ont changé : dans les deux cas il faut
    le savoir avant de brancher les agents."""
    df = evaluer_previsions(conn, zone=ZONE).set_index("horizon_h")
    assert df.loc[1, "verdict"] == "persistance_meilleure"
    assert df.loc[1, "gain_rmse_pct"] < 0
    assert df.loc[2, "verdict"] == "modele_utile"
    assert df.loc[3, "verdict"] == "modele_utile"
    # Le gain doit croître avec l'horizon.
    assert df.loc[3, "gain_rmse_pct"] > df.loc[2, "gain_rmse_pct"]


def test_evaluer_previsions_filtre_horizon(conn):
    df = evaluer_previsions(conn, horizon=2)
    assert list(df["horizon_h"].unique()) == [2]


def test_evaluer_previsions_periode_vide(conn):
    df = evaluer_previsions(conn, debut="1990-01-01", fin="1990-12-31")
    assert df.empty
    assert "verdict" in df.columns, "les colonnes doivent exister même sans résultat"


def test_evaluer_previsions_zone_inconnue(conn):
    assert evaluer_previsions(conn, zone="zone_inexistante").empty


def test_evaluer_previsions_horizon_invalide(conn):
    with pytest.raises(ErreurContrat):
        evaluer_previsions(conn, horizon=0)


# ------------------------------------------------------ mettre_a_jour_fiabilite
def test_fiabilite_simulation_nécrit_rien(conn):
    """Mode simulation : on veut voir ce qui changerait sans rien toucher."""
    avant = decrire_capteur(conn, CAPTEUR_EXCLU)["fiabilite"]
    df = mettre_a_jour_fiabilite(conn, appliquer=False)
    assert not df.empty
    assert (df["applique"] == False).all()  # noqa: E712 - comparaison de colonne
    assert decrire_capteur(conn, CAPTEUR_EXCLU)["fiabilite"] == avant


def test_fiabilite_reproduit_la_regle_du_contrat(conn):
    """Les catégories doivent correspondre aux seuils de 50 % et 80 % de trous."""
    df = mettre_a_jour_fiabilite(conn, appliquer=False).set_index("code")
    for code, ligne in df.iterrows():
        trous = ligne["trous_pct"]
        attendu = ("exclu" if trous >= 80 else
                   "peu_fiable" if trous >= 50 else "fiable")
        assert ligne["fiabilite_apres"] == attendu, f"{code} : {trous} % de trous"


def test_fiabilite_stable_sur_les_donnees_actuelles(conn):
    """Relancer l'outil sur les mêmes données ne doit rien changer : la règle est
    la même que celle appliquée au chargement."""
    df = mettre_a_jour_fiabilite(conn, appliquer=False)
    assert not df["change"].any(), (
        "la règle de fiabilité de l'outil diverge de celle du chargement : "
        f"{list(df[df['change']]['code'])}")


def test_fiabilite_capteur_exclu_reste_exclu(conn):
    df = mettre_a_jour_fiabilite(conn, code=CAPTEUR_EXCLU, appliquer=False)
    assert len(df) == 1
    assert df["fiabilite_apres"].iloc[0] == "exclu"
    assert df["trous_pct"].iloc[0] >= 80.0


def test_fiabilite_ecriture_effective(conn):
    """Avec appliquer=True, la base doit être mise à jour (puis annulée par la
    fixture). On force un changement en dégradant artificiellement la couverture."""
    with conn.cursor() as cur:
        # On supprime la quasi-totalité des mesures valides d'un capteur fiable,
        # uniquement dans cette transaction annulée.
        cur.execute("""
            UPDATE mesures_nettoyees SET valeur = NULL
             WHERE capteur_id = (SELECT id FROM capteurs WHERE code = %s)
               AND ts < '2026-11-01'
        """, (CAPTEUR_NON_CALIBRE,))
    df = mettre_a_jour_fiabilite(conn, code=CAPTEUR_NON_CALIBRE, appliquer=True)
    assert bool(df["change"].iloc[0]) is True
    assert df["fiabilite_apres"].iloc[0] in ("peu_fiable", "exclu")
    assert decrire_capteur(conn, CAPTEUR_NON_CALIBRE)["fiabilite"] == \
        df["fiabilite_apres"].iloc[0]
    assert "passage de" in df["raison"].iloc[0]


def test_fiabilite_raison_toujours_renseignee(conn):
    df = mettre_a_jour_fiabilite(conn, appliquer=False)
    assert df["raison"].notna().all()
    assert (df["raison"].str.len() > 20).all()


def test_fiabilite_capteur_inconnu(conn):
    with pytest.raises(CapteurInconnu):
        mettre_a_jour_fiabilite(conn, code="capteur_qui_nexiste_pas")


# ---------------------------------------------------------------- vues de suivi
def test_resume_fiabilite(conn):
    df = resume_fiabilite(conn)
    assert len(df) == 8
    assert set(df["fiabilite"]) <= {"fiable", "peu_fiable", "exclu"}
    assert bool(df[df["code"] == CAPTEUR_CALIBRE]["calibrable"].iloc[0]) is True


def test_nombre_capteurs(conn):
    compte = nombre_capteurs(conn)
    assert sum(compte.values()) == 8
    assert compte.get("exclu", 0) == 1
