# -*- coding: utf-8 -*-
"""
Chargement dans PostgreSQL/PostGIS de toutes les données déjà préparées par le projet.

Prérequis :
    docker compose up -d          (la base doit être « healthy »)
    pip install psycopg2-binary python-dotenv pandas

Usage :
    python db/load_data.py                # charge tout
    python db/load_data.py --vider        # vide les tables de données avant de charger

Le script est idempotent : chaque table a une contrainte d'unicité et les insertions
utilisent ON CONFLICT DO UPDATE. On peut donc le relancer après une nouvelle collecte
sans créer de doublons.

Sources lues (toutes produites par les scripts et notebooks du projet) :
    results/la_stations_metadata.csv     -> capteurs (Los Angeles)
    results/maroc_stations_metadata.csv  -> capteurs (Benguerir, Marrakech)
    data/raw/*.csv                       -> mesures_brutes
    data/processed/la_multi_clean.csv    -> mesures_nettoyees (Los Angeles)
    data/processed/maroc_pm25_clean.csv  -> mesures_nettoyees (Maroc)
    data/processed/*_full_flagged.csv    -> marqueurs pic_isole / hors_bornes
    results/fusion_series.csv            -> mesures_fusionnees
    results/prevision_test_predictions.csv -> previsions
    results/anomalies_series.csv         -> anomalies (série fusionnée de Los Angeles)
    results/maroc_anomalies.csv          -> anomalies (capteurs marocains)
"""

import argparse
import os
import sys
import uuid

import pandas as pd

try:
    import psycopg2
    from psycopg2.extras import execute_values, Json
except ImportError:
    sys.exit("psycopg2 est requis :  pip install psycopg2-binary")

try:
    from dotenv import load_dotenv
    load_dotenv(".env")
except ImportError:
    pass

def _mot_de_passe():
    """Lit le mot de passe de la base, sans valeur de repli.

    Erreur : RuntimeError avec la marche à suivre.

    POURQUOI aucun repli : un mot de passe écrit dans le code est versionné, donc
    publié. L'ancien repli de développement figurait dans quatre fichiers du dépôt.
    Mieux vaut un échec immédiat et explicite qu'une valeur par défaut que personne
    ne pense à changer.
    """
    valeur = os.environ.get("POSTGRES_PASSWORD")
    if not valeur:
        raise RuntimeError(
            "POSTGRES_PASSWORD n'est pas défini. Copier .env.example vers .env et "
            "y mettre un mot de passe, puis relancer. En conteneur, la variable "
            "est fournie par docker-compose.yml.")
    return valeur


# ------------------------------------------------------------------
# Connexion : mêmes valeurs par défaut que docker-compose.yml
# ------------------------------------------------------------------
DSN = dict(
    host=os.environ.get("POSTGRES_HOST", "localhost"),
    port=int(os.environ.get("POSTGRES_PORT", 5432)),
    dbname=os.environ.get("POSTGRES_DB", "airquality"),
    user=os.environ.get("POSTGRES_USER", "airq"),
    password=_mot_de_passe(),
)

ZONE_LA = "los_angeles"
MODELE_FUSION = {"Moyenne simple": "moyenne_simple",
                 "Fusion poids fixes": "poids_fixes",
                 "Fusion poids adaptatifs": "poids_adaptatifs"}

# Correspondance colonne CSV -> code de capteur en base
CAPTEURS_LA = ["pm25_ref", "pm25_air_main", "pm25_air_park", "pm25_air_solano"]
CAPTEURS_MA = ["benguerir_um6p2", "benguerir_arc", "benguerir_um6p1", "marrakech_mima"]

# Fichiers bruts -> code de capteur
RAW_FILES = {
    "data/raw/raw_ref_7936_pm25.csv": "pm25_ref",
    "data/raw/raw_air_2945078_pm25.csv": "pm25_air_main",
    "data/raw/raw_pm25_air_park_4433531_pm25.csv": "pm25_air_park",
    "data/raw/raw_pm25_air_solano_947235_pm25.csv": "pm25_air_solano",
    "data/raw/raw_maroc_benguerir_um6p2_3171796_pm25.csv": "benguerir_um6p2",
    "data/raw/raw_maroc_benguerir_arc_3847229_pm25.csv": "benguerir_arc",
    "data/raw/raw_maroc_benguerir_um6p1_2707661_pm25.csv": "benguerir_um6p1",
    "data/raw/raw_maroc_marrakech_mima_2851582_pm25.csv": "marrakech_mima",
}

SEUIL_ABSOLU = 35.0


def propre(v):
    """NaN / NaT / pd.NA de pandas -> None, pour que psycopg2 envoie NULL.

    POURQUOI : les colonnes datetime_first / datetime_last des CSV de métadonnées
    sont vides (OpenAQ ne les renvoie pas pour ces capteurs). Sans conversion,
    pandas fournit un float NaN que PostgreSQL refuse dans une colonne timestamptz.
    """
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def lire_csv_horaire(chemin):
    df = pd.read_csv(chemin, index_col="datetime_utc")
    df.index = pd.to_datetime(df.index, utc=True)
    return df


def inserer(cur, sql, lignes, taille=5000):
    if not lignes:
        return 0
    execute_values(cur, sql, lignes, page_size=taille)
    return len(lignes)


# ------------------------------------------------------------------
# 1. capteurs
# ------------------------------------------------------------------
def charger_capteurs(cur):
    lignes = []

    if os.path.exists("results/la_stations_metadata.csv"):
        for _, r in pd.read_csv("results/la_stations_metadata.csv").iterrows():
            lignes.append((
                r["code"], str(r["nom"]).strip(), "Los Angeles", "US", r["type"], "OpenAQ",
                int(r["location_id"]), int(r["sensor_id"]), "pm25", "µg/m³",
                r.get("provider"), r.get("licences"), r.get("timezone"),
                float(r["longitude"]), float(r["latitude"]),
                True,  # calibrable : une référence co-localisée existe
                r.get("datetime_first"), r.get("datetime_last"), r.get("role"),
            ))
    else:
        print("  ! results/la_stations_metadata.csv absent : lancer fetch_la_metadata.py")

    if os.path.exists("results/maroc_stations_metadata.csv"):
        for _, r in pd.read_csv("results/maroc_stations_metadata.csv").iterrows():
            lignes.append((
                r["label"], str(r["nom"]).strip(), r["ville"], "MA", "bas_cout", "OpenAQ",
                int(r["location_id"]), int(r["sensor_id"]), "pm25", "µg/m³",
                r.get("provider"), r.get("licences"), r.get("timezone"),
                float(r["longitude"]), float(r["latitude"]),
                False,  # aucune station de référence au Maroc : non calibrable
                r.get("datetime_first"), r.get("datetime_last"),
                "Capteur bas coût NON calibré : aucune station de référence au Maroc dans OpenAQ.",
            ))
    else:
        print("  ! results/maroc_stations_metadata.csv absent : lancer etl_06_collect_maroc.py")

    sql = """
        INSERT INTO capteurs (code, nom, ville, pays, type, source, location_id, sensor_id,
                              parametre, unite, fournisseur, licence, timezone,
                              geom, latitude, longitude, calibrable,
                              date_premiere_mesure, date_derniere_mesure, commentaire)
        VALUES %s
        ON CONFLICT (code) DO UPDATE SET
            nom = EXCLUDED.nom,
            fournisseur = EXCLUDED.fournisseur,
            licence = EXCLUDED.licence,
            geom = EXCLUDED.geom,
            latitude = EXCLUDED.latitude,
            longitude = EXCLUDED.longitude,
            date_derniere_mesure = EXCLUDED.date_derniere_mesure,
            commentaire = EXCLUDED.commentaire
    """
    gabarit = ("(%s,%s,%s,%s,%s::type_capteur,%s,%s,%s,%s,%s,%s,%s,%s,"
               "ST_SetSRID(ST_MakePoint(%s,%s),4326)::geography,%s,%s,%s,%s,%s,%s)")
    # geom construit depuis (longitude, latitude), puis latitude/longitude en clair
    lignes_ordonnees = [
        tuple(propre(v) for v in (l[:13] + (l[13], l[14], l[14], l[13]) + l[15:]))
        for l in lignes
    ]
    execute_values(cur, sql, lignes_ordonnees, template=gabarit)
    print(f"  capteurs                : {len(lignes_ordonnees)} lignes")

    cur.execute("SELECT code, id FROM capteurs")
    return dict(cur.fetchall())


# ------------------------------------------------------------------
# 2. mesures_brutes
# ------------------------------------------------------------------
def charger_brutes(cur, ids):
    total = 0
    for chemin, code in RAW_FILES.items():
        if not os.path.exists(chemin) or code not in ids:
            if not os.path.exists(chemin):
                print(f"  ! {chemin} absent, ignoré")
            continue
        d = pd.read_csv(chemin)
        d["datetime_utc"] = pd.to_datetime(d["datetime_utc"], utc=True)
        d = d.dropna(subset=["datetime_utc"]).drop_duplicates("datetime_utc")
        unites = d["unit"] if "unit" in d.columns else pd.Series("µg/m³", index=d.index)
        lignes = [(ids[code], ts.to_pydatetime(),
                   None if pd.isna(v) else float(v),
                   u if isinstance(u, str) else "µg/m³",
                   os.path.basename(chemin))
                  for ts, v, u in zip(d["datetime_utc"], d["value"], unites)]
        total += inserer(cur, """
            INSERT INTO mesures_brutes (capteur_id, ts, valeur, unite, fichier_source)
            VALUES %s
            ON CONFLICT (capteur_id, ts) DO UPDATE SET valeur = EXCLUDED.valeur
        """, lignes)
    print(f"  mesures_brutes          : {total} lignes")


# ------------------------------------------------------------------
# 3. mesures_nettoyees
# ------------------------------------------------------------------
def charger_nettoyees(cur, ids):
    sources = [
        ("data/processed/la_multi_clean.csv", "data/processed/la_multi_full_flagged.csv", CAPTEURS_LA),
        ("data/processed/maroc_pm25_clean.csv", "data/processed/maroc_full_flagged.csv", CAPTEURS_MA),
    ]
    total = 0
    for chemin_clean, chemin_flags, codes in sources:
        if not os.path.exists(chemin_clean):
            print(f"  ! {chemin_clean} absent, ignoré")
            continue
        clean = lire_csv_horaire(chemin_clean)
        flags = lire_csv_horaire(chemin_flags) if os.path.exists(chemin_flags) else None

        for code in codes:
            if code not in clean.columns or code not in ids:
                continue
            serie = clean[code]
            pics = (flags[f"spike_{code}"].reindex(serie.index).fillna(False).astype(bool)
                    if flags is not None and f"spike_{code}" in flags.columns
                    else pd.Series(False, index=serie.index))

            # hors_bornes : on le recalcule depuis le fichier BRUT, car le fichier
            # « flagged » a déjà remplacé ces valeurs par des NaN (règle d'etl_05).
            hors = pd.Series(False, index=serie.index)
            chemin_raw = next((p for p, c in RAW_FILES.items() if c == code), None)
            if chemin_raw and os.path.exists(chemin_raw):
                raw = pd.read_csv(chemin_raw)
                raw["datetime_utc"] = pd.to_datetime(raw["datetime_utc"], utc=True)
                raw = raw.drop_duplicates("datetime_utc").set_index("datetime_utc")["value"]
                raw = raw.reindex(serie.index)
                hors = ((raw < 0) | (raw > 500)).fillna(False)

            lignes = [(ids[code], ts.to_pydatetime(),
                       None if pd.isna(v) else float(v), bool(hb), bool(pi))
                      for ts, v, hb, pi in zip(serie.index, serie.values,
                                               hors.values, pics.values)]
            total += inserer(cur, """
                INSERT INTO mesures_nettoyees (capteur_id, ts, valeur, hors_bornes, pic_isole)
                VALUES %s
                ON CONFLICT (capteur_id, ts) DO UPDATE SET
                    valeur = EXCLUDED.valeur,
                    hors_bornes = EXCLUDED.hors_bornes,
                    pic_isole = EXCLUDED.pic_isole
            """, lignes)
    print(f"  mesures_nettoyees       : {total} lignes")


# ------------------------------------------------------------------
# 4. mesures_fusionnees
# ------------------------------------------------------------------
def charger_fusion(cur):
    chemin = "results/fusion_series.csv"
    if not os.path.exists(chemin):
        print(f"  ! {chemin} absent, ignoré")
        return
    fus = lire_csv_horaire(chemin)

    # Nombre de capteurs réellement disponibles à chaque heure (pour expliquer la valeur)
    n_capteurs = None
    if os.path.exists("data/processed/la_multi_clean.csv"):
        clean = lire_csv_horaire("data/processed/la_multi_clean.csv")
        dispo = [c for c in CAPTEURS_LA if c != "pm25_ref" and c in clean.columns]
        n_capteurs = clean[dispo].notna().sum(axis=1).reindex(fus.index)

    # Poids réellement appliqués à chaque heure, produits par etl_07_poids_fusion.py.
    # POURQUOI: le notebook 06 n'exportait que les séries. Sans ce fichier, deux
    # méthodes sur trois arrivaient en base avec un poids NULL, et le graphique
    # des contributions du tableau de bord restait vide.
    poids_horaires = {}
    chemin_poids = "results/fusion_poids.csv"
    if os.path.exists(chemin_poids):
        tp = pd.read_csv(chemin_poids)
        tp["datetime_utc"] = pd.to_datetime(tp["datetime_utc"], utc=True)
        for (ts, methode), bloc in tp.groupby(["datetime_utc", "methode"], sort=False):
            poids_horaires[(ts, methode)] = dict(
                zip(bloc["capteur"], bloc["poids"].astype(float).round(6)))
        print(f"  poids horaires relus    : {len(poids_horaires)} couples (heure, méthode)")
    else:
        print(f"  ! {chemin_poids} absent : lancer python etl_07_poids_fusion.py")

    # Repli : les poids de validation, constants, si le fichier horaire manque.
    poids_statiques = None
    if not poids_horaires and os.path.exists("models/fusion_calibrateur.pkl"):
        try:
            import joblib
            poids_statiques = joblib.load("models/fusion_calibrateur.pkl").get("poids_statiques")
        except Exception as e:  # le .pkl dépend de la version de scikit-learn
            print(f"  ! poids non relus depuis le .pkl ({type(e).__name__})")

    total = 0
    for colonne, methode in MODELE_FUSION.items():
        if colonne not in fus.columns:
            continue
        serie = fus[colonne]
        repli = (Json(poids_statiques)
                 if (poids_statiques and methode == "poids_fixes") else None)
        lignes = []
        for ts, v in zip(serie.index, serie.values):
            p = poids_horaires.get((ts, methode))
            lignes.append((
                ZONE_LA, ts.to_pydatetime(), methode,
                None if pd.isna(v) else float(v),
                Json(p) if p else repli,
                len(p) if p is not None
                else (None if n_capteurs is None or pd.isna(n_capteurs.loc[ts])
                      else int(n_capteurs.loc[ts]))))
        total += inserer(cur, """
            INSERT INTO mesures_fusionnees (zone, ts, methode, valeur, poids, n_capteurs)
            VALUES %s
            ON CONFLICT (zone, ts, methode) DO UPDATE SET
                valeur = EXCLUDED.valeur,
                poids = EXCLUDED.poids,
                n_capteurs = EXCLUDED.n_capteurs
        """, lignes)
    print(f"  mesures_fusionnees      : {total} lignes")


# ------------------------------------------------------------------
# 5. previsions
# ------------------------------------------------------------------
def charger_previsions(cur):
    chemin = "results/prevision_test_predictions.csv"
    if not os.path.exists(chemin):
        print(f"  ! {chemin} absent, ignoré")
        return
    pred = lire_csv_horaire(chemin)

    noms, seuil = {}, SEUIL_ABSOLU
    if os.path.exists("models/forecast_models.pkl"):
        try:
            import joblib
            b = joblib.load("models/forecast_models.pkl")
            noms = {int(k): v for k, v in (b.get("nom_modele") or {}).items()}
            seuil = (b.get("seuils_pic") or {}).get("relatif_p90_train", SEUIL_ABSOLU)
        except Exception as e:
            print(f"  ! modèles non relus depuis le .pkl ({type(e).__name__})")

    lignes = []
    for h in (1, 2, 3):
        cp, co = f"prevu_h{h}", f"observe_h{h}"
        if cp not in pred.columns:
            continue
        modele = noms.get(h, "inconnu")
        for ts, vp, vo in zip(pred.index, pred[cp], pred[co]):
            if pd.isna(vp):
                continue
            lignes.append((ZONE_LA, ts.to_pydatetime(), h,
                           (ts + pd.Timedelta(hours=h)).to_pydatetime(),
                           float(vp), None if pd.isna(vo) else float(vo),
                           modele, "models/forecast_models.pkl",
                           float(seuil), bool(vp >= seuil)))
    n = inserer(cur, """
        INSERT INTO previsions (zone, ts_emission, horizon_h, ts_cible, valeur_prevue,
                                valeur_observee, modele, version_modele, seuil_pic, pic_annonce)
        VALUES %s
        ON CONFLICT (zone, ts_emission, horizon_h, modele) DO UPDATE SET
            valeur_prevue = EXCLUDED.valeur_prevue,
            valeur_observee = EXCLUDED.valeur_observee,
            pic_annonce = EXCLUDED.pic_annonce
    """, lignes)
    print(f"  previsions              : {n} lignes")


# ------------------------------------------------------------------
# 6. anomalies
# ------------------------------------------------------------------
def charger_anomalies(cur, ids):
    """Charge les anomalies avec DEUX régimes de seuil distincts.

    POURQUOI deux régimes : appliquer le seuil absolu de 35 µg/m³ (hérité de
    Los Angeles) aux capteurs marocains produisait 11 à 18 % d'heures en anomalie
    et 3 475 alertes. Un agent qui alerte en permanence n'informe plus. Les
    capteurs non calibrés sont donc comparés à LEUR PROPRE historique (p99 du
    site), ce qui ramène le taux à environ 1 % par site, comme à Los Angeles.

    MÉTHODE :
      - zone fusionnée / capteur calibré -> seuil absolu 35 µg/m³ (seuil_origine 'absolu_35')
      - capteur non calibré              -> seuil p99 du site     (seuil_origine 'p99_site')
      - capteur de fiabilité 'exclu'     -> aucune anomalie chargée
    """
    total = 0

    # Seuils et garde-fous tels que qualifier_capteurs() les a fixés en base.
    cur.execute("SELECT code, seuil_local, fiabilite::text FROM capteurs")
    reglage = {c: {"seuil": sl, "fiabilite": f} for c, sl, f in cur.fetchall()}

    sql_insert = """
        INSERT INTO anomalies (capteur_id, zone, ts, valeur, score, anomalie_iforest,
                               depasse_seuil, seuil, seuil_origine, methode, version_modele)
        VALUES %s
        ON CONFLICT (capteur_id, zone, ts, methode) DO NOTHING
    """

    # 6a. Série fusionnée de Los Angeles : capteurs calibrés, donc seuil absolu.
    chemin = "results/anomalies_series.csv"
    if os.path.exists(chemin):
        a = lire_csv_horaire(chemin)
        a = a[a["anomalie"].astype(str).str.lower().isin(["true", "1", "1.0"])]
        rangees = [(None, ZONE_LA, ts.to_pydatetime(), float(r["pm25"]),
                    float(r["score_iforest"]),
                    str(r["anomalie_iforest"]).lower() in ("true", "1", "1.0"),
                    str(r["depasse_seuil"]).lower() in ("true", "1", "1.0"),
                    SEUIL_ABSOLU, "absolu_35",
                    "isolation_forest + seuil absolu", "models/anomaly_detector.pkl")
                   for ts, r in a.iterrows()]
        n = inserer(cur, sql_insert, rangees)
        total += n
        print(f"    zone {ZONE_LA} (seuil absolu {SEUIL_ABSOLU:g}) : {n}")
    else:
        print(f"  ! {chemin} absent, ignoré")

    # 6b. Capteurs marocains : non calibrés, donc seuil relatif au site.
    chemin = "results/maroc_anomalies.csv"
    if os.path.exists(chemin):
        a = lire_csv_horaire(chemin)
        for code, sous in a.groupby("capteur"):
            if code not in ids:
                continue
            r_code = reglage.get(code, {})
            if r_code.get("fiabilite") == "exclu":
                print(f"    {code:<16} : écarté des anomalies (fiabilité 'exclu')")
                continue
            seuil = r_code.get("seuil")
            if seuil is None:
                print(f"    {code:<16} : pas de seuil local, capteur ignoré")
                continue
            # L'anomalie retenue est le dépassement du seuil du site. Le drapeau
            # Isolation Forest est conservé comme information mais ne déclenche
            # plus rien : entraîné sur Los Angeles, il se déclenche trop ici.
            retenues = sous[sous["pm25"] >= seuil]
            rangees = [(ids[code], None, ts.to_pydatetime(), float(r["pm25"]),
                        float(r["score_iforest"]),
                        str(r["anomalie_iforest"]).lower() in ("true", "1", "1.0"),
                        True, float(seuil), "p99_site",
                        "seuil p99 du site", "etl_06_collect_maroc.py")
                       for ts, r in retenues.iterrows()]
            n = inserer(cur, sql_insert, rangees)
            total += n
            part = 100.0 * len(retenues) / max(len(sous), 1)
            print(f"    {code:<16} (p99 = {seuil:5.1f}) : {n:>4}  ({part:.1f} % de ses heures)")
    else:
        print(f"  ! {chemin} absent, ignoré")

    print(f"  anomalies               : {total} lignes")


# ------------------------------------------------------------------
# 7. alertes (dérivées des anomalies et des pics annoncés)
# ------------------------------------------------------------------
def charger_alertes(cur):
    """Jeu d'alertes de départ, en séparant strictement les deux natures d'alerte.

    POURQUOI : une alerte sanitaire affirme un niveau de pollution et peut justifier
    une consigne ; une anomalie locale dit seulement « inhabituel pour ce site ».
    Les confondre sur des capteurs non calibrés revient à affirmer ce qu'on ne peut
    pas prouver. La contrainte chk_sanitaire_calibree, en base, rend la confusion
    impossible au lieu de simplement la déconseiller.
    """
    total = 0

    # 7a. Alerte SANITAIRE : seulement sur des mesures calibrées (Los Angeles).
    cur.execute("""
        INSERT INTO alertes (ts_emission, zone, ville, capteur_id, niveau, type, message,
                             recommandation, valeur, seuil, anomalie_id, donnees_non_calibrees)
        SELECT a.ts, a.zone, coalesce(c.ville, 'Los Angeles'), a.capteur_id,
               CASE WHEN a.valeur >= 55 THEN 'alerte'::niveau_alerte
                    ELSE 'vigilance'::niveau_alerte END,
               'sanitaire'::type_alerte,
               format('PM2.5 à %s µg/m³ : seuil de %s µg/m³ dépassé à %s.',
                      round(a.valeur::numeric, 1), round(a.seuil::numeric, 0),
                      coalesce(c.nom, a.zone)),
               CASE WHEN a.valeur >= 55
                    THEN 'Limiter les activités en extérieur, surtout pour les personnes sensibles.'
                    ELSE 'Situation à surveiller ; les personnes sensibles peuvent réduire les efforts en extérieur.'
               END,
               a.valeur, a.seuil, a.id, FALSE
          FROM anomalies a
          LEFT JOIN capteurs c ON c.id = a.capteur_id
         WHERE a.depasse_seuil
           AND a.seuil_origine = 'absolu_35'
           AND coalesce(c.calibrable, TRUE)   -- NULL = anomalie de zone fusionnée, calibrée
        ON CONFLICT DO NOTHING
    """)
    total += cur.rowcount
    print(f"    sanitaire       : {cur.rowcount}")

    # 7b. ANOMALIE LOCALE : capteurs non calibrés, seuil propre au site.
    #     Le message reste prudent : la valeur ne peut pas être confirmée.
    cur.execute("""
        INSERT INTO alertes (ts_emission, zone, ville, capteur_id, niveau, type, message,
                             recommandation, valeur, seuil, anomalie_id, donnees_non_calibrees)
        SELECT a.ts, a.zone, c.ville, a.capteur_id,
               'vigilance'::niveau_alerte,  -- jamais 'alerte' : le niveau absolu n'est pas garanti
               'anomalie_locale'::type_alerte,
               format('Valeur inhabituelle pour ce site : %s µg/m³ à %s, contre %s µg/m³ pour ses heures les plus chargées (p99). Capteur bas coût NON CALIBRÉ : niveau indicatif, non confirmé par une station de référence.',
                      round(a.valeur::numeric, 1), c.nom, round(a.seuil::numeric, 1)),
               'Épisode probable de poussière ou de pollution locale. Faute de station de référence, la valeur ne peut pas être confirmée : à recouper avant toute consigne sanitaire.',
               a.valeur, a.seuil, a.id, TRUE
          FROM anomalies a
          JOIN capteurs c ON c.id = a.capteur_id
         WHERE a.seuil_origine = 'p99_site'
           AND c.fiabilite <> 'exclu'
        ON CONFLICT DO NOTHING
    """)
    total += cur.rowcount
    print(f"    anomalie_locale : {cur.rowcount}  (toutes marquées non calibrées)")

    # 7c. PIC PRÉVU : zone de Los Angeles, données calibrées.
    cur.execute("""
        INSERT INTO alertes (ts_emission, zone, ville, niveau, type, message, recommandation,
                             valeur, seuil, horizon_h, prevision_id, donnees_non_calibrees)
        SELECT p.ts_emission, p.zone, 'Los Angeles',
               'vigilance'::niveau_alerte,
               'pic_prevu'::type_alerte,
               format('Pic de PM2.5 prévu dans %s h : %s µg/m³ attendus (seuil %s).',
                      p.horizon_h, round(p.valeur_prevue::numeric, 1),
                      round(p.seuil_pic::numeric, 1)),
               'Pic annoncé par le modèle de prévision : éviter les efforts intenses en extérieur.',
               p.valeur_prevue, p.seuil_pic, p.horizon_h, p.id, FALSE
          FROM previsions p
         WHERE p.pic_annonce
        ON CONFLICT DO NOTHING
    """)
    total += cur.rowcount
    print(f"    pic_prevu       : {cur.rowcount}")
    print(f"  alertes                 : {total} lignes (dérivées)")


# ------------------------------------------------------------------
# 8. decisions_agents (mémoire : trace du pipeline déjà exécuté)
# ------------------------------------------------------------------
def charger_decisions(cur):
    """
    Trace de référence : une ligne par étape du pipeline réellement exécutée,
    pour que la table mémoire soit utilisable (et testable) avant même que
    l'orchestration LangGraph n'existe.
    """
    # Identifiant FIXE (uuid5) et non aleatoire : ce run est une trace de reference
    # rejouable, pas une execution reelle. Un rechargement doit donc le remplacer,
    # pas en creer une copie.
    run = str(uuid.uuid5(uuid.NAMESPACE_URL, "projet31/run-reference"))
    cur.execute("DELETE FROM decisions_agents WHERE run_id = %s", (run,))
    etapes = [
        ("Collecteur-Capteurs", "Collecte OpenAQ Los Angeles",
         "etl_01_collect_align.py",
         {"locations": [7936, 2945078], "periode": "2024-07 -> 2026-12"},
         {"heures": 20664, "manquants_ref_pct": 4.4, "manquants_capteur_pct": 17.9},
         "Référence et capteur co-localisés à 0,01 km : paire retenue pour la calibration.",
         ZONE_LA, "Los Angeles"),
        ("Collecteur-Capteurs", "Collecte des capteurs supplémentaires",
         "etl_04_extra_sensors.py",
         {"locations": [4433531, 947235]},
         {"heures_communes": 8397},
         "Deux capteurs de plus près de la même référence, nécessaires pour la fusion.",
         ZONE_LA, "Los Angeles"),
        ("Collecteur-Capteurs", "Collecte Benguerir et Marrakech",
         "etl_06_collect_maroc.py",
         {"locations": [3171796, 3847229, 2707661, 2851582]},
         {"capteurs": 4, "tous_bas_cout": True, "calibrable": False},
         "Dimension locale du projet. Aucune référence au Maroc : mesures non calibrées.",
         None, "Benguerir / Marrakech"),
        ("Calibrateur-Croisé", "Nettoyage et calibration des 3 capteurs",
         "06_fusion_capteurs.ipynb",
         {"modele": "RandomForest", "variables": ["air", "air_lag1", "air_moy3h",
                                                  "hour_local", "dayofweek"]},
         {"park_rmse_avant": 6.02, "park_rmse_apres": 3.20},
         "La calibration rattrape le capteur le moins fiable ; le meilleur capteur ne gagne rien.",
         ZONE_LA, "Los Angeles"),
        ("Calibrateur-Croisé", "Fusion pondérée des capteurs",
         "06_fusion_capteurs.ipynb",
         {"methode": "poids adaptatifs 7 jours"},
         {"rmse": 2.93, "couverture_test_pct": 99.9},
         "La fusion égale le meilleur capteur en précision et couvre presque toutes les heures.",
         ZONE_LA, "Los Angeles"),
        ("Prévisionniste-Pics", "Entraînement du détecteur d'anomalies",
         "07_anomalies_prevision.ipynb",
         {"modele": "IsolationForest", "contamination": 0.01},
         {"anomalies": 122, "heures": 12988},
         "Complété par une règle de seuil absolu pour ne jamais rater un dépassement.",
         ZONE_LA, "Los Angeles"),
        ("Prévisionniste-Pics", "Entraînement des modèles de prévision",
         "07_anomalies_prevision.ipynb",
         {"horizons": [1, 2, 3], "baseline": "persistance"},
         {"gain_rmse_h1_pct": -4.3, "gain_rmse_h2_pct": 5.6, "gain_rmse_h3_pct": 11.1},
         "Le gain n'apparaît qu'à partir de 2 h : à 1 h la persistance reste imbattable.",
         ZONE_LA, "Los Angeles"),
    ]
    lignes = [(run, agent, action, outil, Json(entree), Json(sortie), just, "succes", zone, ville)
              for agent, action, outil, entree, sortie, just, zone, ville in etapes]
    execute_values(cur, """
        INSERT INTO decisions_agents (run_id, agent, action, outil, entree, sortie,
                                      justification, statut, zone, ville)
        VALUES %s
    """, lignes, template="(%s,%s,%s,%s,%s,%s,%s,%s::statut_execution,%s,%s)")
    print(f"  decisions_agents        : {len(lignes)} lignes (run {run[:8]})")


# ------------------------------------------------------------------
# 3bis. qualification des capteurs : fiabilité et seuil propre au site
# ------------------------------------------------------------------
# Règle de fiabilité, appliquée à la part d'heures manquantes de chaque capteur.
# Volontairement simple et explicite, pour être justifiable dans le rapport.
SEUIL_PEU_FIABLE = 50.0   # au-delà : utilisable, mais avec prudence
SEUIL_EXCLU = 80.0        # au-delà : écarté des anomalies et des alertes


def qualifier_capteurs(cur):
    """Calcule trous_pct, seuil_local (p99 du site) et fiabilite, directement en SQL.

    BUT : donner à chaque capteur ses propres garde-fous, au lieu d'appliquer à tous
    le seuil absolu de 35 µg/m³ pensé pour Los Angeles.

    MÉTHODE : le p99 est calculé sur les mesures nettoyées du capteur lui-même, donc
    reproductible depuis la base sans dépendre d'un CSV. La fiabilité découle de la
    couverture : benguerir_um6p1, avec 87 % de trous et plus aucune mesure depuis
    mars 2025, tombe ainsi en 'exclu' par la règle, et non par une décision manuelle.

    POURQUOI en SQL : la base reste la source de vérité ; relancer la fonction après
    une nouvelle collecte remet les seuils à jour sans retoucher le code.
    """
    cur.execute("""
        UPDATE capteurs c
           SET trous_pct = q.trous_pct,
               seuil_local = q.p99,
               seuil_local_methode = 'p99 des mesures nettoyées du capteur',
               fiabilite = CASE WHEN q.trous_pct >= %(exclu)s THEN 'exclu'::fiabilite_capteur
                                WHEN q.trous_pct >= %(peu)s   THEN 'peu_fiable'::fiabilite_capteur
                                ELSE 'fiable'::fiabilite_capteur END
          FROM (SELECT capteur_id,
                       round(100.0 * (1 - count(valeur)::numeric
                             / NULLIF(count(*), 0)), 2)                  AS trous_pct,
                       percentile_cont(0.99) WITHIN GROUP (ORDER BY valeur) AS p99
                  FROM mesures_nettoyees
                 GROUP BY capteur_id) q
         WHERE q.capteur_id = c.id
    """, {"exclu": SEUIL_EXCLU, "peu": SEUIL_PEU_FIABLE})
    print(f"  qualification capteurs  : {cur.rowcount} capteurs")

    cur.execute("""SELECT code, round(trous_pct::numeric,1), round(seuil_local::numeric,1),
                          fiabilite::text, calibrable
                     FROM capteurs ORDER BY fiabilite DESC, code""")
    for code, trous, p99, fia, cal in cur.fetchall():
        marque = "calibré" if cal else "NON calibré"
        print(f"    {code:<16} trous {trous:>5} %  p99 {p99:>5}  {fia:<11} {marque}")


# ------------------------------------------------------------------
# 9. dates de couverture des capteurs
# ------------------------------------------------------------------
def dater_capteurs(cur):
    """Renseigne date_premiere_mesure / date_derniere_mesure depuis les mesures chargees.

    BUT : OpenAQ ne renvoie pas ces dates pour nos capteurs ; on les deduit donc
    des donnees reellement en base, ce qui est de toute facon plus fiable.
    """
    cur.execute("""
        UPDATE capteurs c
           SET date_premiere_mesure = s.ts_min,
               date_derniere_mesure = s.ts_max
          FROM (SELECT capteur_id, min(ts) AS ts_min, max(ts) AS ts_max
                  FROM mesures_brutes
                 GROUP BY capteur_id) s
         WHERE s.capteur_id = c.id
    """)
    print(f"  dates de couverture     : {cur.rowcount} capteurs mis a jour")


def main():
    ap = argparse.ArgumentParser(description="Chargement des données du projet dans PostgreSQL.")
    ap.add_argument("--vider", action="store_true",
                    help="vide toutes les tables de données avant de charger")
    args = ap.parse_args()

    if not os.path.exists("results"):
        sys.exit("Lancer ce script depuis la racine du projet (dossier Prj_AI_Agentic).")

    print(f"Connexion à {DSN['user']}@{DSN['host']}:{DSN['port']}/{DSN['dbname']}")
    with psycopg2.connect(**DSN) as conn:
        conn.autocommit = False
        with conn.cursor() as cur:
            cur.execute("SELECT postgis_version()")
            print(f"PostGIS : {cur.fetchone()[0]}")

            if args.vider:
                cur.execute("""TRUNCATE alertes, anomalies, previsions, mesures_fusionnees,
                                        mesures_nettoyees, mesures_brutes, decisions_agents,
                                        capteurs RESTART IDENTITY CASCADE""")
                print("Tables vidées.")

            print("\nChargement :")
            ids = charger_capteurs(cur)
            charger_brutes(cur, ids)
            charger_nettoyees(cur, ids)
            # Doit précéder les anomalies : c'est ici que les seuils par site
            # et la fiabilité de chaque capteur sont fixés.
            qualifier_capteurs(cur)
            charger_fusion(cur)
            charger_previsions(cur)
            charger_anomalies(cur, ids)
            charger_alertes(cur)
            charger_decisions(cur)
            dater_capteurs(cur)
        conn.commit()

        with conn.cursor() as cur:
            print("\nContenu de la base :")
            for t in ("capteurs", "mesures_brutes", "mesures_nettoyees", "mesures_fusionnees",
                      "previsions", "anomalies", "alertes", "decisions_agents"):
                cur.execute(f"SELECT count(*) FROM {t}")
                print(f"  {t:<22}: {cur.fetchone()[0]:>8} lignes")
    print("\nTerminé.")


if __name__ == "__main__":
    main()
