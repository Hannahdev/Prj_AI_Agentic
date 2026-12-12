-- =====================================================================
-- Projet « Sujet 31 : agent de détection et de prévision de la pollution
-- de l'air par fusion de capteurs »
--
-- Schéma PostgreSQL / PostGIS.
-- Exécuté automatiquement au premier démarrage du conteneur
-- (monté dans /docker-entrypoint-initdb.d/ par docker-compose.yml).
--
-- Organisation : les tables suivent le pipeline du projet, de la mesure
-- brute jusqu'à la décision de l'agent.
--   capteurs            -> le catalogue des stations (avec coordonnées PostGIS)
--   mesures_brutes      -> ce que l'API OpenAQ a renvoyé (etl_01, etl_04, etl_06)
--   mesures_nettoyees   -> après bornes physiques et retrait des pics isolés (etl_02, etl_05)
--   mesures_fusionnees  -> sortie de la fusion pondérée (notebook 06)
--   previsions          -> sorties des modèles h+1, h+2, h+3 (notebook 07)
--   anomalies           -> sorties du détecteur Isolation Forest + seuil (notebook 07)
--   alertes             -> ce qui est envoyé à l'utilisateur
--   decisions_agents    -> la mémoire des agents (trace de chaque action)
-- =====================================================================

CREATE EXTENSION IF NOT EXISTS postgis;

-- ---------------------------------------------------------------------
-- Types énumérés
-- ---------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'type_capteur') THEN
        CREATE TYPE type_capteur AS ENUM ('reference', 'bas_cout');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'niveau_alerte') THEN
        CREATE TYPE niveau_alerte AS ENUM ('info', 'vigilance', 'alerte');
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'statut_execution') THEN
        CREATE TYPE statut_execution AS ENUM ('succes', 'echec', 'ignore');
    END IF;
    -- Liste FERMÉE des types d'alerte : c'est le cœur du contrat de données.
    --   sanitaire       : dépassement d'un seuil de santé publique en valeur absolue.
    --                     Réservé aux capteurs CALIBRÉS (une référence co-localisée
    --                     permet de garantir la valeur). Peut justifier un conseil
    --                     sanitaire au citoyen.
    --   anomalie_locale : valeur inhabituelle PAR RAPPORT À L'HISTORIQUE DU SITE
    --                     (seuil p99 propre au capteur). Utilisé pour les capteurs
    --                     non calibrés : on signale l'inhabituel, on n'affirme pas
    --                     le niveau de pollution.
    --   pic_prevu       : pic annoncé par le modèle de prévision (zone calibrée).
    --   panne_capteur   : silence prolongé ou mesures invraisemblables.
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'type_alerte') THEN
        CREATE TYPE type_alerte AS ENUM
            ('sanitaire', 'anomalie_locale', 'pic_prevu', 'panne_capteur');
    END IF;
    -- Fiabilité d'un capteur, évaluée sur sa couverture réelle.
    --   fiable     : couverture suffisante pour alimenter les agents.
    --   peu_fiable : à utiliser avec prudence (trous importants).
    --   exclu      : écarté des anomalies et des alertes ; les mesures restent
    --                en base pour la traçabilité et le rapport.
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'fiabilite_capteur') THEN
        CREATE TYPE fiabilite_capteur AS ENUM ('fiable', 'peu_fiable', 'exclu');
    END IF;
END
$$;


-- ---------------------------------------------------------------------
-- 1. capteurs — catalogue des stations, avec leur position géographique
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS capteurs (
    id                  SERIAL PRIMARY KEY,
    code                TEXT NOT NULL UNIQUE,          -- clé courte utilisée dans les CSV (ex. pm25_air_main)
    nom                 TEXT NOT NULL,                 -- nom OpenAQ de la station
    ville               TEXT NOT NULL,
    pays                TEXT NOT NULL,
    type                type_capteur NOT NULL,         -- reference (officielle) ou bas_cout
    source              TEXT NOT NULL DEFAULT 'OpenAQ',
    location_id         INTEGER,                       -- identifiant OpenAQ de la location
    sensor_id           INTEGER,                       -- identifiant OpenAQ du capteur PM2.5
    parametre           TEXT NOT NULL DEFAULT 'pm25',
    unite               TEXT NOT NULL DEFAULT 'µg/m³',
    fournisseur         TEXT,
    licence             TEXT,
    timezone            TEXT,
    -- Position : colonne PostGIS pour les requêtes spatiales (distance, rayon),
    -- plus latitude/longitude en clair pour la lecture et les exports.
    geom                GEOGRAPHY(POINT, 4326),
    latitude            DOUBLE PRECISION,
    longitude           DOUBLE PRECISION,
    -- Faux pour toutes les stations marocaines : aucune référence n'existe au Maroc
    -- dans OpenAQ, donc leurs mesures ne peuvent pas être calibrées.
    calibrable          BOOLEAN NOT NULL DEFAULT FALSE,
    -- Fiabilité et garde-fous d'usage (voir db/CONTRAT_DONNEES.md).
    fiabilite           fiabilite_capteur NOT NULL DEFAULT 'fiable',
    trous_pct           DOUBLE PRECISION,              -- part d'heures manquantes sur la période collectée
    -- Seuil d'anomalie propre au site (p99 de son propre historique), utilisé pour
    -- les capteurs non calibrés à la place du seuil absolu de 35 µg/m³ : un capteur
    -- marocain dépasse 35 jusqu'à 12 % du temps, ce qui rendrait l'alerte inutile.
    seuil_local         DOUBLE PRECISION,
    seuil_local_methode TEXT,
    date_premiere_mesure TIMESTAMPTZ,
    date_derniere_mesure TIMESTAMPTZ,
    commentaire         TEXT,
    cree_le             TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_capteurs_geom  ON capteurs USING GIST (geom);
CREATE INDEX IF NOT EXISTS idx_capteurs_ville ON capteurs (ville);
CREATE INDEX IF NOT EXISTS idx_capteurs_type  ON capteurs (type);

COMMENT ON TABLE capteurs IS
    'Catalogue des stations de mesure PM2.5 (référence et bas coût), avec position PostGIS.';
COMMENT ON COLUMN capteurs.calibrable IS
    'FAUX quand aucune station de référence co-localisée n''existe (cas du Maroc) : les mesures ne sont pas calibrées.';


-- ---------------------------------------------------------------------
-- 2. mesures_brutes — ce que l'API a renvoyé, sans transformation
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS mesures_brutes (
    id              BIGSERIAL PRIMARY KEY,
    capteur_id      INTEGER NOT NULL REFERENCES capteurs(id) ON DELETE CASCADE,
    ts              TIMESTAMPTZ NOT NULL,              -- début de l'heure, en UTC
    valeur          DOUBLE PRECISION,                  -- NULL = trou, jamais imputé
    unite           TEXT NOT NULL DEFAULT 'µg/m³',
    fichier_source  TEXT,
    charge_le       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_brutes UNIQUE (capteur_id, ts)
);

CREATE INDEX IF NOT EXISTS idx_brutes_ts         ON mesures_brutes (ts);
CREATE INDEX IF NOT EXISTS idx_brutes_capteur_ts ON mesures_brutes (capteur_id, ts DESC);

COMMENT ON TABLE mesures_brutes IS
    'Mesures horaires telles que renvoyées par OpenAQ. Les trous restent NULL : aucune imputation.';


-- ---------------------------------------------------------------------
-- 3. mesures_nettoyees — après les règles ETL (bornes + pics isolés)
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS mesures_nettoyees (
    id              BIGSERIAL PRIMARY KEY,
    capteur_id      INTEGER NOT NULL REFERENCES capteurs(id) ON DELETE CASCADE,
    ts              TIMESTAMPTZ NOT NULL,
    valeur          DOUBLE PRECISION,                  -- NULL si écartée ou absente
    hors_bornes     BOOLEAN NOT NULL DEFAULT FALSE,    -- valeur < 0 ou > 500 µg/m³
    pic_isole       BOOLEAN NOT NULL DEFAULT FALSE,    -- artefact d'une heure retiré
    regle_nettoyage TEXT DEFAULT 'bornes[0,500] + mediane glissante 5h (ecart>15 et ratio>3)',
    charge_le       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_nettoyees UNIQUE (capteur_id, ts)
);

CREATE INDEX IF NOT EXISTS idx_nettoyees_ts         ON mesures_nettoyees (ts);
CREATE INDEX IF NOT EXISTS idx_nettoyees_capteur_ts ON mesures_nettoyees (capteur_id, ts DESC);

COMMENT ON TABLE mesures_nettoyees IS
    'Mesures après contrôle qualité. Les marqueurs gardent la trace de ce qui a été retiré, pour le rapport.';


-- ---------------------------------------------------------------------
-- 4. mesures_fusionnees — une valeur par heure et par zone
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS mesures_fusionnees (
    id              BIGSERIAL PRIMARY KEY,
    zone            TEXT NOT NULL,                     -- ex. 'los_angeles'
    ts              TIMESTAMPTZ NOT NULL,
    methode         TEXT NOT NULL,                     -- 'moyenne_simple' | 'poids_fixes' | 'poids_adaptatifs'
    valeur          DOUBLE PRECISION,
    poids           JSONB,                             -- poids de chaque capteur à cette heure
    n_capteurs      SMALLINT,                          -- capteurs réellement disponibles
    charge_le       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_fusion UNIQUE (zone, ts, methode)
);

CREATE INDEX IF NOT EXISTS idx_fusion_zone_ts ON mesures_fusionnees (zone, ts DESC);

COMMENT ON TABLE mesures_fusionnees IS
    'Sortie de la fusion pondérée : la valeur de référence du système, celle que lisent les agents.';
COMMENT ON COLUMN mesures_fusionnees.poids IS
    'Poids appliqués à chaque capteur, en JSON, pour expliquer la valeur a posteriori.';


-- ---------------------------------------------------------------------
-- 5. previsions — sorties des modèles h+1, h+2, h+3
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS previsions (
    id              BIGSERIAL PRIMARY KEY,
    zone            TEXT NOT NULL,
    ts_emission     TIMESTAMPTZ NOT NULL,              -- instant où la prévision est faite
    horizon_h       SMALLINT NOT NULL CHECK (horizon_h > 0),
    ts_cible        TIMESTAMPTZ NOT NULL,              -- ts_emission + horizon_h
    valeur_prevue   DOUBLE PRECISION NOT NULL,
    valeur_observee DOUBLE PRECISION,                  -- rempli plus tard, pour le suivi de performance
    modele          TEXT NOT NULL,                     -- 'Random Forest', 'Linéaire', 'Persistance'...
    version_modele  TEXT,                              -- fichier .pkl utilisé
    seuil_pic       DOUBLE PRECISION,
    pic_annonce     BOOLEAN NOT NULL DEFAULT FALSE,
    charge_le       TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT uq_prevision UNIQUE (zone, ts_emission, horizon_h, modele)
);

CREATE INDEX IF NOT EXISTS idx_prev_cible ON previsions (zone, ts_cible DESC);
CREATE INDEX IF NOT EXISTS idx_prev_pic   ON previsions (pic_annonce) WHERE pic_annonce;

COMMENT ON TABLE previsions IS
    'Prévisions de l''agent Prévisionniste-Pics. valeur_observee permet de mesurer l''erreur réelle après coup.';


-- ---------------------------------------------------------------------
-- 6. anomalies — heures signalées par le détecteur
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS anomalies (
    id                BIGSERIAL PRIMARY KEY,
    capteur_id        INTEGER REFERENCES capteurs(id) ON DELETE CASCADE,  -- NULL si l'anomalie porte sur une zone fusionnée
    zone              TEXT,
    ts                TIMESTAMPTZ NOT NULL,
    valeur            DOUBLE PRECISION,
    score             DOUBLE PRECISION,                -- score Isolation Forest (plus grand = plus anormal)
    anomalie_iforest  BOOLEAN NOT NULL DEFAULT FALSE,
    depasse_seuil     BOOLEAN NOT NULL DEFAULT FALSE,
    seuil             DOUBLE PRECISION,
    -- Dit CONTRE QUOI depasse_seuil a été évalué : 'absolu_35' (capteur calibré)
    -- ou 'p99_site' (capteur non calibré). Sans cette colonne, deux anomalies
    -- de sens très différent seraient indistinguables.
    seuil_origine     TEXT,
    methode           TEXT NOT NULL DEFAULT 'isolation_forest + seuil',
    version_modele    TEXT,
    charge_le         TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- NULLS NOT DISTINCT (PostgreSQL 15+) : une anomalie de capteur a zone NULL
    -- et une anomalie de zone a capteur_id NULL. Sans cette clause, PostgreSQL
    -- considere deux NULL comme differents et le rechargement cree des doublons.
    CONSTRAINT uq_anomalie UNIQUE NULLS NOT DISTINCT (capteur_id, zone, ts, methode),
    CONSTRAINT chk_anomalie_cible CHECK (capteur_id IS NOT NULL OR zone IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_anomalies_ts ON anomalies (ts DESC);

COMMENT ON TABLE anomalies IS
    'Heures inhabituelles : Isolation Forest (comportement) OU dépassement du seuil absolu (niveau).';


-- ---------------------------------------------------------------------
-- 7. alertes — ce qui est effectivement communiqué à l'utilisateur
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS alertes (
    id              BIGSERIAL PRIMARY KEY,
    ts_emission     TIMESTAMPTZ NOT NULL DEFAULT now(),
    zone            TEXT,
    ville           TEXT,
    capteur_id      INTEGER REFERENCES capteurs(id) ON DELETE SET NULL,
    niveau          niveau_alerte NOT NULL,
    -- Type fermé (ENUM) : une alerte sanitaire et une anomalie locale ne se lisent
    -- pas de la même façon, et le texte libre laissait les deux se confondre.
    type            type_alerte NOT NULL,
    message         TEXT NOT NULL,                     -- texte destiné au citoyen
    recommandation  TEXT,                              -- conseil de l'agent Recommandeur
    valeur          DOUBLE PRECISION,
    seuil           DOUBLE PRECISION,
    horizon_h       SMALLINT,
    anomalie_id     BIGINT REFERENCES anomalies(id) ON DELETE SET NULL,
    prevision_id    BIGINT REFERENCES previsions(id) ON DELETE SET NULL,
    statut          TEXT NOT NULL DEFAULT 'emise',     -- 'emise' | 'acquittee' | 'annulee'
    -- Vrai quand l'alerte repose sur des capteurs non calibrés (stations marocaines) :
    -- le message doit alors rester prudent sur la valeur absolue.
    donnees_non_calibrees BOOLEAN NOT NULL DEFAULT FALSE,
    -- NULLS NOT DISTINCT (PostgreSQL 15+) : une alerte liée à une anomalie a
    -- prevision_id NULL, et inversement ; sans cette clause les doublons passeraient.
    CONSTRAINT uq_alerte UNIQUE NULLS NOT DISTINCT (type, ts_emission, anomalie_id, prevision_id),
    -- GARDE-FOU du contrat : une alerte sanitaire affirme un niveau de pollution en
    -- valeur absolue. C'est impossible à partir d'un capteur non calibré : la base
    -- refuse donc cette combinaison, plutôt que de compter sur la vigilance du code.
    CONSTRAINT chk_sanitaire_calibree
        CHECK (type <> 'sanitaire' OR donnees_non_calibrees = FALSE)
);

CREATE INDEX IF NOT EXISTS idx_alertes_ts    ON alertes (ts_emission DESC);
CREATE INDEX IF NOT EXISTS idx_alertes_ville ON alertes (ville, ts_emission DESC);

COMMENT ON TABLE alertes IS
    'Alertes citoyennes émises par le système, avec leur origine (anomalie ou prévision de pic).';


-- ---------------------------------------------------------------------
-- 8. decisions_agents — la mémoire du système multi-agents
-- ---------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS decisions_agents (
    id              BIGSERIAL PRIMARY KEY,
    run_id          UUID NOT NULL,                     -- un passage complet du graphe LangGraph
    parent_id       BIGINT REFERENCES decisions_agents(id) ON DELETE SET NULL,
    ts              TIMESTAMPTZ NOT NULL DEFAULT now(),
    agent           TEXT NOT NULL,                     -- 'Superviseur', 'Collecteur-Capteurs',
                                                       -- 'Calibrateur-Croisé', 'Prévisionniste-Pics',
                                                       -- 'Recommandeur-Citoyen'
    action          TEXT NOT NULL,                     -- ce que l'agent a décidé de faire
    outil           TEXT,                              -- outil appelé (modèle .pkl, requête SQL, API...)
    entree          JSONB,                             -- contexte reçu
    sortie          JSONB,                             -- résultat produit
    justification   TEXT,                              -- pourquoi, pour la traçabilité et le rapport
    statut          statut_execution NOT NULL DEFAULT 'succes',
    duree_ms        INTEGER,
    zone            TEXT,
    ville           TEXT
);

CREATE INDEX IF NOT EXISTS idx_decisions_run   ON decisions_agents (run_id, ts);
CREATE INDEX IF NOT EXISTS idx_decisions_agent ON decisions_agents (agent, ts DESC);
CREATE INDEX IF NOT EXISTS idx_decisions_entree ON decisions_agents USING GIN (entree);

COMMENT ON TABLE decisions_agents IS
    'Mémoire des agents : une ligne par action, chaînée par parent_id, pour rejouer et expliquer un run.';


-- ---------------------------------------------------------------------
-- Vues de confort pour le dashboard Streamlit
-- ---------------------------------------------------------------------
CREATE OR REPLACE VIEW v_dernieres_mesures AS
SELECT c.code, c.nom, c.ville, c.type, c.calibrable,
       c.latitude, c.longitude,
       m.ts, m.valeur
FROM capteurs c
LEFT JOIN LATERAL (
    SELECT ts, valeur
    FROM mesures_nettoyees mn
    WHERE mn.capteur_id = c.id AND mn.valeur IS NOT NULL
    ORDER BY ts DESC
    LIMIT 1
) m ON TRUE;

COMMENT ON VIEW v_dernieres_mesures IS
    'Dernière mesure valide de chaque capteur : alimente la carte du dashboard.';

CREATE OR REPLACE VIEW v_qualite_capteurs AS
SELECT c.code, c.ville, c.type, c.calibrable, c.fiabilite, c.seuil_local,
       count(mn.*)                                           AS heures_couvertes,
       count(mn.valeur)                                      AS heures_valides,
       round(100.0 * (1 - count(mn.valeur)::numeric
             / NULLIF(count(mn.*), 0)), 2)                   AS trous_pct,
       round(avg(mn.valeur)::numeric, 2)                     AS moyenne,
       round(max(mn.valeur)::numeric, 2)                     AS maximum,
       count(*) FILTER (WHERE mn.pic_isole)                  AS pics_retires
FROM capteurs c
LEFT JOIN mesures_nettoyees mn ON mn.capteur_id = c.id
GROUP BY c.code, c.ville, c.type, c.calibrable, c.fiabilite, c.seuil_local;

COMMENT ON VIEW v_qualite_capteurs IS
    'Bilan qualité par capteur : équivalent SQL des audits produits par les scripts ETL.';
