# -*- coding: utf-8 -*-
"""
Outil « lecture des mesures ».

BUT : fournir aux agents les séries PM2.5 et la fiche d'identité de chaque capteur,
sans qu'ils écrivent une ligne de SQL.

RÈGLE RESPECTÉE PARTOUT : aucune imputation. Une heure sans mesure reste une ligne
dont la valeur est NaN. C'est la règle du projet depuis l'ETL (db/CONTRAT_DONNEES.md,
section 4) : un trou doit rester visible, car le combler fabriquerait de la donnée.
"""

import pandas as pd

from .db import CapteurInconnu, _lignes, _une_ligne


def decrire_capteur(conn, code):
    """Fiche d'identité et garde-fous d'un capteur.

    Entrée  : conn — connexion PostgreSQL.
              code (str) — code court du capteur, ex. 'pm25_ref', 'marrakech_mima'.
    Sortie  : dict avec les clés
              code, nom, ville, pays, type, calibrable (bool), fiabilite
              ('fiable' | 'peu_fiable' | 'exclu'), trous_pct, seuil_local,
              seuil_local_methode, latitude, longitude, licence,
              date_premiere_mesure, date_derniere_mesure.
    Erreur  : CapteurInconnu si le code n'existe pas.

    POURQUOI c'est le premier outil appelé par les autres : 'calibrable' et
    'fiabilite' décident du régime de seuil et du type d'alerte autorisé.
    """
    fiche = _une_ligne(conn, """
        SELECT code, nom, ville, pays, type::text AS type, calibrable,
               fiabilite::text AS fiabilite, trous_pct, seuil_local, seuil_local_methode,
               latitude, longitude, licence,
               date_premiere_mesure, date_derniere_mesure
          FROM capteurs WHERE code = %(code)s
    """, {"code": code})
    if fiche is None:
        connus = [r["code"] for r in _lignes(conn, "SELECT code FROM capteurs ORDER BY code")]
        raise CapteurInconnu(f"Capteur « {code} » inconnu. Capteurs en base : {', '.join(connus)}.")
    return fiche


def capteurs_actifs(conn, ville=None, calibrable=None):
    """Liste les capteurs utilisables, c'est-à-dire de fiabilité différente de 'exclu'.

    Entrée  : conn — connexion.
              ville (str, optionnel) — filtre, ex. 'Marrakech'.
              calibrable (bool, optionnel) — True pour les seuls capteurs calibrés.
    Sortie  : liste de dict (mêmes clés que decrire_capteur, en version courte),
              triée par ville puis code. Liste vide si aucun capteur ne correspond.

    POURQUOI : c'est la bonne façon de parcourir les capteurs. detecter_anomalies()
    refuse un capteur 'exclu' ; passer par cette liste évite de le lui demander.
    """
    return _lignes(conn, """
        SELECT code, nom, ville, type::text AS type, calibrable,
               fiabilite::text AS fiabilite, trous_pct, seuil_local
          FROM capteurs
         WHERE fiabilite <> 'exclu'
           AND (%(ville)s::text IS NULL OR ville = %(ville)s)
           AND (%(cal)s::boolean IS NULL OR calibrable = %(cal)s)
         ORDER BY ville, code
    """, {"ville": ville, "cal": calibrable})


def lire_mesures(conn, code, debut=None, fin=None, source="nettoyees"):
    """Série PM2.5 horaire d'un capteur, trous compris.

    Entrée  : conn — connexion.
              code (str) — code du capteur.
              debut, fin (str ou datetime, optionnels) — bornes incluses, en UTC.
              source (str) — 'nettoyees' (par défaut) ou 'brutes'.
    Sortie  : DataFrame indexé par ts (DatetimeIndex UTC, nom 'ts'), colonnes :
                valeur      float, NaN quand l'heure est un trou
                hors_bornes bool   (source 'nettoyees' seulement)
                pic_isole   bool   (source 'nettoyees' seulement)
              DataFrame vide, mais avec ces colonnes, si la période ne contient rien.
    Erreur  : CapteurInconnu si le code n'existe pas ; ValueError si source est
              autre que 'nettoyees' ou 'brutes'.

    MÉTHODE : les lignes sont lues telles quelles. Les valeurs NULL de PostgreSQL
    deviennent des NaN pandas et ne sont NI supprimées NI remplacées.

    POURQUOI renvoyer les trous : les modèles de prévision utilisent des décalages
    horaires ; un trou masqué décalerait silencieusement toute la série.
    """
    if source not in ("nettoyees", "brutes"):
        raise ValueError("source doit valoir 'nettoyees' ou 'brutes'.")
    decrire_capteur(conn, code)  # lève CapteurInconnu le cas échéant

    if source == "nettoyees":
        sql = """
            SELECT m.ts, m.valeur, m.hors_bornes, m.pic_isole
              FROM mesures_nettoyees m JOIN capteurs c ON c.id = m.capteur_id
             WHERE c.code = %(code)s
               AND (%(debut)s::timestamptz IS NULL OR m.ts >= %(debut)s)
               AND (%(fin)s::timestamptz   IS NULL OR m.ts <= %(fin)s)
             ORDER BY m.ts
        """
        colonnes = ["valeur", "hors_bornes", "pic_isole"]
    else:
        sql = """
            SELECT m.ts, m.valeur
              FROM mesures_brutes m JOIN capteurs c ON c.id = m.capteur_id
             WHERE c.code = %(code)s
               AND (%(debut)s::timestamptz IS NULL OR m.ts >= %(debut)s)
               AND (%(fin)s::timestamptz   IS NULL OR m.ts <= %(fin)s)
             ORDER BY m.ts
        """
        colonnes = ["valeur"]

    lignes = _lignes(conn, sql, {"code": code, "debut": debut, "fin": fin})
    return _en_serie(lignes, colonnes)


def lire_fusion(conn, zone, methode="poids_adaptatifs", debut=None, fin=None):
    """Série fusionnée d'une zone, telle qu'elle est stockée en base.

    Entrée  : conn — connexion.
              zone (str) — ex. 'los_angeles'.
              methode (str) — 'moyenne_simple' | 'poids_fixes' | 'poids_adaptatifs'.
              debut, fin (optionnels) — bornes incluses, en UTC.
    Sortie  : DataFrame indexé par ts, colonnes valeur (NaN = trou), n_capteurs, poids
              (dict des contributions, {} si l'heure n'a aucun capteur — jamais None,
              pour que les agents n'aient pas à tester la valeur). Vide si rien ne
              correspond.

    POURQUOI 'poids_adaptatifs' par défaut : c'est la méthode retenue à l'étape de
    fusion (RMSE 2,93 et couverture de 99,9 % sur le test).
    """
    lignes = _lignes(conn, """
        SELECT ts, valeur, n_capteurs, poids
          FROM mesures_fusionnees
         WHERE zone = %(zone)s AND methode = %(methode)s
           AND (%(debut)s::timestamptz IS NULL OR ts >= %(debut)s)
           AND (%(fin)s::timestamptz   IS NULL OR ts <= %(fin)s)
         ORDER BY ts
    """, {"zone": zone, "methode": methode, "debut": debut, "fin": fin})
    df = _en_serie(lignes, ["valeur", "n_capteurs", "poids"])
    if not df.empty:
        # Un JSONB NULL devient {} : même forme que la sortie de fuser_zone().
        df["poids"] = [p if isinstance(p, dict) else {} for p in df["poids"]]
    return df


def _en_serie(lignes, colonnes):
    """Convertit des lignes SQL en DataFrame indexé par ts (usage interne).

    Garantit que les colonnes attendues existent même quand il n'y a aucune ligne :
    un agent peut alors écrire df['valeur'] sans test préalable.
    """
    if not lignes:
        vide = pd.DataFrame(columns=colonnes)
        vide.index = pd.DatetimeIndex([], tz="UTC", name="ts")
        return vide
    df = pd.DataFrame(lignes)
    df["ts"] = pd.to_datetime(df["ts"], utc=True)
    df = df.set_index("ts").sort_index()
    return df[colonnes]
