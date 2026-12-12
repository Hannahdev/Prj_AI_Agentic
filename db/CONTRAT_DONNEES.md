# Contrat de données — base `airquality`

Schéma figé le 11 décembre 2026, avant l'écriture des modules `src/tools/` et des
agents LangGraph. Toute fonction appelée par un agent doit respecter ce contrat ;
toute évolution du schéma passe par une modification de `db/schema.sql` **et** de ce
document, validée par les deux membres du binôme.

Référence : `db/schema.sql`. Chargement : `db/load_data.py`.

---

## 1. Règle fondatrice : calibré ou non calibré

Le projet mélange deux familles de mesures, et c'est la distinction la plus importante
de toute la base.

| | Los Angeles | Benguerir et Marrakech |
|---|---|---|
| Station de référence co-localisée | oui (AirNow, à 0,01 km) | **aucune** |
| Calibration possible | oui | **non** |
| `capteurs.calibrable` | `TRUE` | `FALSE` |
| Seuil d'anomalie | absolu, 35 µg/m³ | **p99 propre au site** |
| Type d'alerte autorisé | `sanitaire`, `pic_prevu` | `anomalie_locale` uniquement |

**À retenir pour le rapport.** Un capteur marocain qui mesure plus de 35 µg/m³ n'est
pas forcément faux : les épisodes de poussière sont réels et les valeurs relevées
(jusqu'à 314 µg/m³) sont plausibles. Mais sans station de référence, **rien ne permet
de confirmer le niveau absolu**. D'où deux conséquences, inscrites dans le schéma :
le seuil est relatif au site, et toute alerte issue de ces capteurs porte la mention
« non calibré ».

---

## 2. Types d'alerte (ENUM `type_alerte`, liste fermée)

| Type | Sens | Données admises | Niveau possible |
|---|---|---|---|
| `sanitaire` | Dépassement d'un seuil de santé publique **en valeur absolue**. Peut justifier une consigne au citoyen. | **calibrées seulement** | `vigilance` (≥ 35), `alerte` (≥ 55) |
| `anomalie_locale` | Valeur inhabituelle **par rapport à l'historique du site** (p99 du capteur). Signale l'inhabituel, n'affirme pas le niveau. | non calibrées | `vigilance` au maximum |
| `pic_prevu` | Pic annoncé par le modèle de prévision (1, 2 ou 3 h). | calibrées (zone `los_angeles`) | `vigilance` |
| `panne_capteur` | Silence prolongé ou mesures invraisemblables. Réservé à l'agent de supervision, non encore alimenté. | les deux | `info` |

La base refuse une alerte `sanitaire` posée sur des données non calibrées :

```sql
CONSTRAINT chk_sanitaire_calibree
    CHECK (type <> 'sanitaire' OR donnees_non_calibrees = FALSE)
```

C'est un garde-fou volontaire : l'erreur devient impossible au lieu d'être seulement
déconseillée. Une fonction de `src/tools/` qui tenterait de l'écrire échouera.

**Niveaux** (ENUM `niveau_alerte`) : `info` < `vigilance` < `alerte`.
**Statut** de suivi (texte) : `emise`, `acquittee`, `annulee`.

---

## 3. Fiabilité des capteurs (ENUM `fiabilite_capteur`)

Calculée par `qualifier_capteurs()` à partir de la part d'heures manquantes :

| Valeur | Règle | Usage attendu |
|---|---|---|
| `fiable` | trous < 50 % | alimente les agents sans réserve |
| `peu_fiable` | 50 % ≤ trous < 80 % | utilisable, à mentionner dans la sortie de l'agent |
| `exclu` | trous ≥ 80 % | **écarté des anomalies et des alertes** ; les mesures restent en base pour la traçabilité |

État au 11 décembre 2026 :

| Capteur | Trous | p99 du site | Fiabilité | Calibré |
|---|---|---|---|---|
| `pm25_ref` | 4,98 % | 33,6 | `fiable` | oui |
| `pm25_air_park` | 17,07 % | 51,7 | `fiable` | oui |
| `pm25_air_main` | 21,48 % | 34,3 | `fiable` | oui |
| `pm25_air_solano` | 21,50 % | 35,0 | `fiable` | oui |
| `marrakech_mima` | 27,63 % | 61,7 | `fiable` | **non** |
| `benguerir_arc` | 41,15 % | 54,6 | `fiable` | **non** |
| `benguerir_um6p2` | 72,83 % | 66,2 | `peu_fiable` | **non** |
| `benguerir_um6p1` | 87,35 % | 47,6 | **`exclu`** | **non** |

À Los Angeles, le p99 de chaque capteur tourne autour de 34 µg/m³, soit presque
exactement le seuil absolu de 35 : les deux approches y coïncident, ce qui conforte
le choix du p99 comme équivalent local du seuil. Au Maroc, le p99 est 1,5 à 2 fois
plus haut (47 à 66), et c'est précisément cet écart qui faisait saturer l'alerte.

`benguerir_um6p1` est écarté par la règle, pas par une décision manuelle : 87 % de
trous, et plus aucune mesure depuis le 26 mars 2025. Ses mesures brutes et nettoyées
restent chargées, afin que le rapport puisse expliquer pourquoi il a été écarté.

---

## 4. Tables et colonnes qui engagent les agents

Seules les colonnes porteuses de sens pour les agents sont listées ici ; le détail
complet est commenté dans `db/schema.sql`.

### `capteurs` — catalogue
`code` (clé courte des CSV, ex. `pm25_air_main`), `nom`, `ville`, `pays`,
`type` (`reference` | `bas_cout`), `location_id` / `sensor_id` (OpenAQ),
`geom GEOGRAPHY(POINT, 4326)` + `latitude` / `longitude`,
`calibrable`, `fiabilite`, `trous_pct`, `seuil_local`, `seuil_local_methode`,
`date_premiere_mesure` / `date_derniere_mesure` (déduites des mesures réellement
chargées, car OpenAQ ne les renvoie pas), `licence` (à citer : AirNow *US Public
Domain*, Clarity *CC0 1.0*, AirGradient *CC BY 4.0*).

### `mesures_brutes` — ce qu'OpenAQ a renvoyé
`capteur_id`, `ts` (UTC), `valeur`. Unicité `(capteur_id, ts)`. Jamais modifiée :
c'est la trace d'origine.

### `mesures_nettoyees` — après les règles d'ETL
`valeur` (**`NULL` = trou, jamais imputé**), `hors_bornes` (valeur hors [0, 500]
écartée), `pic_isole` (pic d'une heure retiré par médiane glissante centrée sur 5 h,
écart > 15 µg/m³ et rapport > 3), `regle_nettoyage`.

> **Aucune imputation nulle part dans le projet.** Un trou reste un trou. Toute
> fonction qui lit cette table doit gérer les `NULL` explicitement.

### `mesures_fusionnees` — sortie de la fusion pondérée
`zone`, `ts`, `methode` (`moyenne_simple` | `poids_fixes` | `poids_adaptatifs`),
`valeur`, `poids JSONB` (contribution de chaque capteur), `n_capteurs`.
Unicité `(zone, ts, methode)`.

### `previsions`
`zone`, `ts_emission`, `horizon_h` (1, 2 ou 3), `modele`, `valeur_prevue`,
`valeur_observee`, `seuil_pic`, `pic_annonce`. Unicité
`(zone, ts_emission, horizon_h, modele)`.

> **Limite à ne pas masquer** : à 1 h la persistance reste meilleure que les modèles
> appris (RMSE 1,128 contre 1,176, soit −4,3 %). Le gain n'apparaît qu'à 2 h (+5,6 %)
> et 3 h (+11,1 %). Un agent qui prévoit à 1 h doit donc utiliser la persistance.

### `anomalies`
`capteur_id` **ou** `zone` (l'autre est `NULL`, d'où `UNIQUE NULLS NOT DISTINCT`),
`ts`, `valeur`, `score` (Isolation Forest), `anomalie_iforest`, `depasse_seuil`,
`seuil`, **`seuil_origine`** (`absolu_35` | `p99_site`), `methode`, `version_modele`.

> `seuil_origine` est la colonne à lire en premier : elle dit contre quoi le
> dépassement a été évalué. Sans elle, deux anomalies de sens très différent
> seraient indistinguables.

> **Le détecteur Isolation Forest entraîné sur Los Angeles ne se transfère pas au
> Maroc** : appliqué tel quel, il signalait 11 à 18 % des heures. Son drapeau est
> conservé comme information, mais il ne déclenche plus rien hors de Los Angeles.

### `alertes`
`ts_emission`, `zone`, `ville`, `capteur_id`, `niveau`, `type`, `message`
(texte citoyen), `recommandation`, `valeur`, `seuil`, `horizon_h`,
`anomalie_id` / `prevision_id` (origine), `statut`,
**`donnees_non_calibrees`** (obligatoirement `TRUE` pour les capteurs marocains).

### `decisions_agents` — la mémoire
`run_id` (UUID d'un passage complet du graphe), `parent_id` (chaînage),
`ts`, `agent`, `action`, `outil`, `entree JSONB`, `sortie JSONB`,
`justification`, `statut` (`succes` | `echec` | `ignore`), `duree_ms`, `zone`, `ville`.

Toute fonction de `src/tools/` appelée par un agent écrit une ligne ici : c'est ce qui
rendra le pipeline explicable à la soutenance. Le run de référence chargé par
`load_data.py` a un `run_id` fixe et est remplacé à chaque rechargement, pas dupliqué.

---

## 5. Conventions communes

- **Temps** : tout est en `TIMESTAMPTZ` UTC, pas une seule heure locale en base.
  Les heures locales ne servent qu'à l'affichage et aux variables de modèle
  (`Africa/Casablanca`, `America/Los_Angeles`).
- **Unité** : µg/m³, PM2.5 horaire.
- **Découpage temporel du projet**, à ne jamais remplacer par un tirage aléatoire :
  entraînement ≤ 2026‑03‑31 23:00 UTC, validation ≤ 2026‑07‑31 23:00 UTC, test ensuite.
- **Idempotence** : chaque table a une contrainte d'unicité et les insertions utilisent
  `ON CONFLICT`. `python db/load_data.py` peut être relancé sans créer de doublons.
