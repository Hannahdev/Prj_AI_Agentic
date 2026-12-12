# Dossier Datasets — Calibration croisée PM2.5

## 1. Décision retenue et justification

Le jeu de données principal retenu pour entraîner et valider le modèle de calibration croisée porte sur la **paire co-localisée de Los Angeles (États-Unis)** pour le polluant **PM2.5** au pas de temps **horaire (`1h`)**.

| Paramètre | Station de référence | Capteur bas coût |
| :--- | :--- | :--- |
| **Identifiant OpenAQ (`location_id`)** | `7936` | `2945078` |
| **Nom de la station** | Los Angeles - N. Main Street | N. Main Street Collocation |
| **Type de localisation (API v3)** | Station de référence (`isMonitor = True`) | Capteur bas coût (`isMonitor = False`) |
| **Fournisseur / Instrument** | Réseau réglementaire de référence *(détail fournisseur/instrument indisponible via l'API lors de l'audit — erreur serveur HTTP 500)* | Capteur bas coût co-localisé *(modèle exact et fournisseur à confirmer au téléchargement complet)* |
| **Polluant ciblé** | PM2.5 (`parameters_id = 2`) | PM2.5 (`parameters_id = 2`) |
| **Résolution temporelle** | Moyenne horaire (`/hours`) | Moyenne horaire (`/hours`) |

### Critères de sélection validés
* **Proximité spatiale (`0,01 km`) :** Les deux appareils sont distants de 10 mètres seulement sur un site de co-localisation, garantissant qu'ils échantillonnent la même masse d'air.
* **Critère de durée retenu (`1 an` minimum) :** Le filtrage automatique impose un chevauchement minimal de **365 jours (1 an complet)** afin de couvrir les variations saisonnières. La paire retenue présente une **période commune théorique de 861 jours** (du `2024-07-29` au `2026-12-07`, selon les dates de début et de fin déclarées par l'API). Seul un échantillon d'un mois a été audité à ce stade ; le taux de complétude réel sur l'intégralité de la période sera mesuré lors de la collecte complète.
* **Cohérence du signal (`r = 0,7623` brut ; `r = 0,8851` hors pic isolé) :** Sur l'échantillon d'octobre 2025 ($n = 608$ heures simultanées), la corrélation linéaire brute est de **$r = 0,7623$**. Après retrait d'un pic aberrant isolé sur la station de référence ($113,0\ \mu\text{g/m}^3$ le 28 octobre soir heure locale / 29 octobre `03:00 UTC`, $n = 607$), la corrélation atteint **$r = 0,8851$**.

---

## 2. Source, reproductibilité et dictionnaire des variables

* **Source des données :** Plateforme **OpenAQ** via l'API REST **v3** (`https://api.openaq.org/v3/sensors/{sensor_id}/hours`).
* **Date d'extraction de référence :** `2026-12-07`.
* **Licence et attribution :** Données issues de la plateforme ouverte OpenAQ (attribution requise de OpenAQ et des fournisseurs sources ; les champs de licence spécifiques de chaque station n'ont pas pu être affichés en raison d'une indisponibilité temporaire de l'endpoint `/v3/locations` le `2026-12-07`).

### Dictionnaire des variables

| Variable | Type | Unité / Format | Description |
| :--- | :--- | :--- | :--- |
| `datetime_utc` | `datetime` | ISO 8601 (`YYYY-MM-DDTHH:MM:SSZ`) | Horodatage de début de l'heure en temps universel (clé de fusion) |
| `datetime_local` | `datetime` | ISO 8601 avec décalage (`-07:00` / `-08:00`) | Horodatage local (`America/Los_Angeles`) |
| `pm25_ref` | `float` | `µg/m³` | Concentration horaire PM2.5 de la station de référence (`7936`) |
| `pm25_air` | `float` | `µg/m³` | Concentration horaire PM2.5 du capteur bas coût (`2945078`) |
| `unit` | `string` | `µg/m³` | Unité de mesure harmonisée entre les deux sources |
| `location_id` / `sensor_id` | `integer` | Identifiant numérique | Identifiants uniques de la station et du capteur dans OpenAQ v3 |

### Variables météorologiques (température et humidité)
La température et l'humidité relative influencent fortement la réponse des capteurs optiques bas coût. Seul le paramètre `PM2.5` (`parameters_id = 2`) a été extrait lors de cet audit ; la disponibilité éventuelle de capteurs météo associés sur OpenAQ étant non confirmée à ce stade, ces variables explicatives seront fournies par la réanalyse **CAMS** si elles sont absentes des flux OpenAQ.

---

## 3. Audit de qualité des données (échantillon d'octobre 2025)

L'audit initial porte uniquement sur **1 mois complet (octobre 2025, soit 744 heures)** :

* **Taux de valeurs manquantes sur l'échantillon :**
  * Station de référence (`7936`) : **0,67 %** (5 heures manquantes sur 744).
  * Capteur bas coût (`2945078`) : **17,61 %** (131 heures manquantes sur 744).
  * Paires simultanées utilisables : **81,72 %** (**608 heures** complètes alignées).
  * *Note :* la complétude effective sur l'ensemble des 861 jours théoriques sera calculée après le téléchargement intégral.
* **Valeurs aberrantes :**
  * Aucune valeur négative (`< 0 µg/m³`) ni saturation extrême (`> 500 µg/m³`) détectée sur les deux séries.
  * **Anomalie ponctuelle du 28 octobre :** Un pic horaire isolé à **`113,0 µg/m³`** apparaît sur la station de référence le **28 octobre 2025 à 20h00 heure locale** (`2025-10-29 03:00 UTC`), encadré par des valeurs normales (`12,9` et `20,9 µg/m³`), tandis que le capteur bas coût affiche `16,4 µg/m³`. Un saut isolé côté capteur bas coût (`30,3 µg/m³` contre `6,8 µg/m³` en référence) est également relevé le `2025-10-15 06:00 UTC`.
* **Gestion des fuseaux horaires :**
  * Les deux stations partagent le fuseau `America/Los_Angeles`. Toutes les jointures temporelles sont réalisées sur **`datetime_utc`** afin d'éviter tout décalage lors du passage à l'heure d'hiver.

---

## 4. Sources secondaires et complémentaires

* **Capteurs OpenAQ de Benguerir et Marrakech (Maroc) :** Utilisés pour ancrer la dimension marocaine du projet. En l'absence de station de référence co-localisée au Maroc sur OpenAQ, ces séries servent à l'analyse exploratoire des niveaux locaux de PM2.5, à la comparaison inter-sites et à l'étude critique de la transférabilité du modèle calibré.
* **Jeu de données UCI (*Air Quality* / *Beijing Multi-Site Air-Quality*) :** Utilisé comme benchmark méthodologique secondaire disposant de mesures co-localisées complètes (polluants + température, humidité, pression et vent) pour tester la robustesse des algorithmes de calibration.
* **CAMS (*Copernicus Atmosphere Monitoring Service*) :** Utilisé comme source de réanalyse atmosphérique et météorologique horaire pour fournir les variables météo manquantes (température, humidité) et contextualiser le fond régional de pollution.
* **PurpleAir *(statut : optionnel)* :** Conservé uniquement comme source complémentaire éventuelle si des séries haute fréquence intégrant température et humidité internes sont nécessaires.

---

## 5. Limites identifiées

1. **Interruptions de transmission du capteur bas coût (`17,61 %` de trous) :** Les coupures intermittentes du capteur réduisent le volume de paires simultanées. Seules les observations horaires valides seront conservées pour l'entraînement, sans imputation sur la variable cible.
2. **Pics horaires isolés (artefact du 28 octobre) :** Un saut ponctuel d'une heure (`113,0 µg/m³`) dégrade la corrélation brute (`0,7623` au lieu de `0,8851`) et gonfle le RMSE. Un filtrage des anomalies d'une heure sera appliqué avant la modélisation.
3. **Audit limité à 1 mois et métadonnées API partielles :** Les statistiques de qualité portent sur octobre 2025, et l'indisponibilité ponctuelle de l'endpoint `/v3/locations` (`HTTP 500`) a empêché la lecture automatique de la licence exacte et des éventuels capteurs météo associés.
4. **Transposition géographique (Los Angeles vs Maroc) :** Le modèle étant entraîné sur des données californiennes, son application aux capteurs de Benguerir et Marrakech est soumise à un biais de domaine (climat aride/semi-aride, poussières désertiques) qui sera discuté comme limite principale lors du déploiement.