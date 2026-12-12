# `dashboard/` — tableau de bord Streamlit (étape 12)

**TITRE** — Interface de lecture et de démonstration du projet.
**BUT** — Rendre lisible tout ce que la chaîne produit : capteurs, séries,
fusion, prévisions, alertes, journal des agents, flux simulé.
**MÉTHODE** — Streamlit, six pages en navigation latérale, graphiques Plotly, et
un client HTTP qui ne parle qu'à l'API.
**POURQUOI** — L'étape 12 demande une interface *connectée à l'API*. Si le
tableau de bord ouvrait la base directement, il pourrait afficher un chiffre que
l'API refuserait de donner, et le contrat de données ne serait plus vérifiable en
un seul endroit. Aucun `import src.tools` ici, aucune requête SQL.

## Langue

**L'interface est en anglais**, comme demandé. Tout le reste du projet reste en
français : commentaires, docstrings, documentation, et les bulletins citoyens
eux-mêmes, qui viennent de la base et s'affichent tels quels.

## Lancer

```bash
docker compose up -d db                                  # la base
python -m uvicorn src.api.main:app --port 8000           # l'API
streamlit run dashboard/app.py                           # le tableau de bord
```

Ou tout en conteneurs, en une commande (étape 13, voir [DOCKER.md](../DOCKER.md)) :

```bash
docker compose up -d --build
```

Dans ce cas l'adresse de l'API vient de la variable `API_URL`
(`http://api:8000`, le nom du service), et non de la valeur locale par défaut.

Puis <http://localhost:8501>. L'URL de l'API est modifiable dans la barre
latérale, sans relancer quoi que ce soit.

L'URL accepte un paramètre de page : `http://localhost:8501/?page=Alerts` ouvre
directement les alertes.

`.streamlit/config.toml` impose un **thème sombre** et une écoute **sur 127.0.0.1
seulement**. Les deux sont des choix, pas des réglages par défaut : la palette a
été validée contre la surface sombre exacte (#0f1b2d), et sans la seconde ligne
Streamlit annonce une « External URL » joignable par tout le réseau local.

## Fichiers

| Fichier | Rôle |
|---|---|
| `app.py` | la coquille : barre latérale, navigation, périmètre |
| `theme.py` | la palette validée, la feuille de style, les cartes et pastilles |
| `charts.py` | les constructeurs de figures Plotly |
| `commun.py` | client mémorisé, affichage d'erreur, mise en cadre des séries |
| `api_client.py` | le seul fichier qui connaît les routes de l'API |
| `vues/*.py` | une page par sujet |

## Deux publics, deux groupes de pages

Un citoyen veut une réponse en cinq secondes. Un jury veut voir le système
fonctionner. Les plateformes du domaine séparent les deux ; le tableau de bord
fait pareil.

### Vue citoyen — 2 pages

| Page | Ce qu'on y voit |
|---|---|
| **Home** | une grande carte par zone (valeur, niveau, tendance, heure de la dernière mesure), les trois prochaines heures, les alertes en cours, la carte des capteurs |
| **Alerts** | alertes sanitaires et anomalies locales, dans des onglets **séparés** |

### Vue experte — 4 pages

| Page | Ce qu'on y voit |
|---|---|
| **Fusion** | référence, capteurs bruts et valeur fusionnée **sur un seul graphique**, écart moyen de chacun à la référence, poids horaires et couverture |
| **Quality** | heures manquantes et fiabilité, ce que la calibration change, prévision **contre persistance** |
| **Agents** | le **graphe LangGraph dessiné**, un bouton pour lancer un cycle, le journal des décisions, et le diagnostic technique replié |
| **Simulation** | le rejeu heure par heure, sous un bandeau **SIMULATION** permanent |

## Les quatre règles d'affichage qui ne se négocient pas

1. **Aucune échelle de couleur sanitaire pour le Maroc.** Une zone non calibrée
   sort en **gris**, avec la mention *NOT CALIBRATED*, et sans conseil. Lui
   peindre un bandeau vert ou rouge publierait un avis de santé que les données
   ne permettent pas de tenir. Test :
   `test_vue_citoyen_sans_echelle_sanitaire_pour_le_maroc`.
2. **Jamais une valeur ancienne présentée comme actuelle.** Chaque carte écrit
   l'heure de sa dernière mesure et son âge — « measured 5 days ago; nothing
   since ». Le jeu de données est historique et toutes les zones ne s'arrêtent
   pas le même jour.
3. **Les capteurs exclus ne paraissent pas dans les vues de lecture.** Au-delà
   de 80 % d'heures manquantes, un capteur ne nourrit ni anomalie ni alerte : il
   est documenté dans *Quality*, et nulle part ailleurs. Test :
   `test_vue_citoyen_cache_les_capteurs_exclus`.
4. **Une prévision absente est annoncée en toutes lettres** — « not available
   for this zone » — jamais laissée vide. Test :
   `test_prevision_absente_est_annoncee`.

Et la règle qui les tient toutes : **aucun chiffre sans sa mention de
fiabilité**. C'est ce qui rend le projet défendable.

### Ce qui n'est PAS affiché par défaut

Identifiants de run, charges JSON, variables d'état internes, tableaux bruts.
Rien n'est supprimé — un projet qui trace chaque décision doit pouvoir la
montrer — mais tout cela est replié dans *Agents*, ou derrière un dépliant
« Show the data as a table » sous chaque graphique, qui reste la contrepartie
d'accessibilité exigée par les règles de visualisation.

## Deux délais, et pourquoi ils valent ce qu'ils valent

`/forecast` relit toute la série fusionnée à chaque appel. **Mesuré** : 0,2 s
depuis la machine, mais 6 s, 13 s puis 36 s depuis le conteneur du tableau de
bord, par le réseau de compose. Deux conséquences, toutes deux dans
`dashboard/` :

- le délai du client est passé de 20 s à **60 s** (`DELAI`, dans
  `api_client.py`) : à 20 s, une API parfaitement saine affichait un bloc
  « timeout » ;
- la prévision de la page d'accueil est **mise en cache 5 minutes**
  (`previsions_cachees`, dans `commun.py`). Le cache ne masque rien : une
  prévision ne change qu'à l'heure. Il évite seulement que la première page que
  le citoyen ouvre dépende d'un appel dont le temps de réponse varie d'un
  facteur cent.

## Le client HTTP ne lève jamais

Chaque appel rend `(donnees, erreur)`. L'erreur est le corps normalisé de l'API —
`erreur`, `detail`, `aide` — plus le code HTTP. Une API éteinte produit donc à
l'écran la commande pour la lancer, et non une trace Python. Un tableau de bord
qui plante n'explique rien.

## Le garde-fou de calibration est un élément d'interface

Partout où une valeur de capteur non calibré apparaît, le bandeau **NOT
CALIBRATED** l'accompagne, et il dit pourquoi : pas de station de référence, donc
aucune confirmation possible, seuil d'anomalie pris sur le p99 du site, et
**aucune consigne sanitaire**. Un capteur `exclu` porte son propre bandeau.

L'API garantit déjà qu'aucun conseil ne sort sur ces capteurs. Le rôle du tableau
de bord est de rendre cette limite visible, pas de la masquer derrière un joli
graphique. Un test le vérifie à l'écran (`test_appli_annonce_la_non_calibration`).

## Règles de visualisation appliquées

- **Palette à ordre fixe, jamais cyclée.** L'ordre des huit teintes est le
  mécanisme de sécurité pour les daltonismes, pas une question de goût : la
  séparation minimale entre teintes adjacentes a été mesurée par
  `validate_palette.js` contre la surface sombre #0f1b2d : bande de clarté,
  plancher de chroma, séparation daltonisme (pire paire 14,4 en deutéranopie),
  plancher en vision normale (19,7) et contraste — **tout passe**. Un test fige
  l'ordre.
- **Une couleur suit l'entité, jamais son rang.** Masquer un capteur ne repeint
  pas les autres. Test : `test_courbes_series_une_couleur_par_entite_pas_par_rang`.
- **Jamais deux axes y.** Prévision et mesure sont des µg/m³ : une seule échelle.
  Les erreurs moyennes vont dans leur propre graphique.
- **Couleurs d'état réservées.** Les niveaux `info` / `vigilance` / `alerte`
  utilisent la palette d'état, jamais une couleur de série, et viennent toujours
  avec une icône et un libellé.
- **Compensation.** Chaque courbe porte une **étiquette directe** en bout quand
  les séries sont peu nombreuses, et chaque graphique garde une **vue tableau**
  dépliable.
- **L'échelle AQI est une exception assumée.** Les six teintes de l'EPA (vert,
  jaune, orange, rouge, violet, marron) échouent au contrôle « rampe ordinale » :
  leur clarté n'est pas monotone, le jaune étant plus clair que le vert. On garde
  quand même l'échelle officielle, parce qu'un public habitué la reconnaît, et on
  applique la compensation prévue : **icône + libellé + valeur chiffrée toujours
  affichés**, jamais la couleur seule. Test :
  `test_niveau_aqi_sort_toujours_une_icone_et_un_libelle`.
- **Les trous restent des trous.** Aucune courbe n'est interpolée ; une série sans
  aucune mesure sur la période est annoncée en clair au lieu d'être supprimée en
  silence.
- **Le titre dit ce qui est montré, pas ce qu'il faut en conclure**, et la réserve
  voyage avec le graphique — par exemple : « un rejeu court mesure un épisode, pas
  un modèle ».

## La carte

La carte est un `Scattermap` Plotly, avec le fond `carto-darkmatter`. Les tuiles
sont servies en ligne : **sans réseau, les marqueurs s'affichent quand même**, sur
un fond vide. Un interrupteur *Base map* bascule vers un nuage longitude /
latitude sans tuiles, qui reste lisible dans tous les cas.

La couleur du statut est toujours doublée : **forme** du marqueur (cercle =
calibré, carré = non calibré, croix = exclu) et **étiquette** au survol.

Une remarque qui compte pour la soutenance : les capteurs de Los Angeles sont à
moins d'un kilomètre les uns des autres, les marocains à environ 9 700 km. Une
seule carte montrerait deux points. D'où le filtre par ville dans la barre
latérale.

## Tests

```bash
python -m pytest tests/test_dashboard.py -q      # 34 tests
```

Deux familles, et c'est voulu :

- **21 tests sans dépendance** sur `theme.py`, `charts.py` et `api_client.py` :
  palette, ordre fixe, séparation des couleurs d'état, bornes AQI 2024,
  échappement du HTML, trous jamais reliés, une seule échelle de valeur, erreurs
  réseau. Ils tournent toujours.
- **13 tests sur `app.py`** avec `AppTest`, le banc d'essai de Streamlit, qui
  exécute vraiment le script, **page par page** : aucune exception nulle part,
  six entrées de navigation, interface en anglais, bandeau de non-calibration
  présent, alertes sanitaires séparées des anomalies, graphiques et tableaux
  rendus, technique rangé dans *Agents*, bandeau *SIMULATION* toujours là,
  graphe LangGraph dessiné, capteur exclu absent de la vue citoyen.
  Comme le tableau de bord ne parle qu'à l'API, **ils sont ignorés avec un message
  explicite si aucun serveur n'écoute** sur le port 8000, au lieu de faire échouer
  la suite sur une dépendance externe.
