# `src/flux/` — flux simulé (étape 11)

**TITRE** — Rejeu de l'historique heure par heure à travers les quatre agents.
**BUT** — Faire tourner la chaîne complète comme si les mesures arrivaient en
direct, et mesurer la qualité réelle des prévisions sur une période connue.
**MÉTHODE** — `rejouer_flux` (déjà dans `src/tools/collecte.py`) livre une heure
à la fois ; à chaque pas, un cycle complet du graphe d'agents est lancé avec `ts`
fixé à cette heure. Les prévisions émises sont mises en attente, puis confrontées
à la mesure réelle dès que l'heure visée arrive dans le rejeu.
**POURQUOI** — C'est la seule façon d'évaluer la chaîne entière sans attendre le
temps réel, et la démonstration de la soutenance en dépend. À l'heure *t*, la
fenêtre s'arrête à *t* : une prévision ne peut pas voir le futur, et c'est
vérifié par un test.

## Fichiers

| Fichier | Rôle |
|---|---|
| `simulateur.py` | `simuler()` (générateur, un dict par pas), `resumer()`, `texte_resume()` |
| `__main__.py` | la ligne de commande |

## Lancer

```bash
python -m src.flux --zone los_angeles --pas-max 24
python -m src.flux --code marrakech_mima --pas-max 12 --referentiel oms
python -m src.flux --zone los_angeles --debut 2026-12-05 --pas-max 8 --vitesse 1
```

| Option | Effet |
|---|---|
| `--zone` / `--code` | la cible, exactement l'une des deux |
| `--debut`, `--fin` | bornes du rejeu, en UTC |
| `--pas-max` | **200 par défaut.** Un rejeu complet de Los Angeles ferait 13 656 cycles d'agents, soit plusieurs heures |
| `--pas-h` | heures livrées par pas |
| `--vitesse` | secondes d'attente entre deux pas, pour une démonstration lisible |
| `--publier` | écrit réellement les alertes. **Désactivé par défaut** |
| `--silencieux` | n'affiche que le compte rendu final |

### Pourquoi `--publier` est désactivé par défaut

Rejouer le passé en publiant écrirait des alertes datées d'il y a six mois comme
si elles venaient d'être émises. La mémoire des agents (`decisions_agents`), elle,
est toujours écrite : c'est la trace de la démonstration, et tous les pas
partagent un même `run_id`, donc `relire_run(run_id)` et
`GET /agents/log/{run_id}` rendent la simulation entière d'un bloc.

## Ce qu'un pas renvoie

`indice`, `reste`, `ts`, `valeur_reelle`, `statut_final`, `motif_final`,
`coherence`, `n_anomalies`, `taux_pct`, `seuil_origine`, `previsions`,
`bulletin`, `n_alertes`, `verifications`, `duree_s`, `run_id`.

`verifications` est le seul apport de la simulation par rapport à une exécution
ponctuelle : pour chaque prévision arrivée à échéance, `horizon_h`,
`ts_emission`, `valeur_prevue`, `valeur_reelle`, `erreur`, `modele`. La liste est
vide aux premiers pas, le temps que les échéances tombent.

## Mesures relevées le 11 décembre 2026

Los Angeles, 48 pas, du 20 novembre 2026 00:00 au 21 novembre 2026 23:00 UTC,
169,6 s de calcul (environ 3,5 s par cycle des quatre agents) :

| Horizon | n | MAE | Biais |
|---|---|---|---|
| +1 h | 47 | 0,458 µg/m³ | −0,018 |
| +2 h | 46 | 0,822 µg/m³ | +0,504 |
| +3 h | 45 | 0,782 µg/m³ | +0,610 |

48 pas sur 48 terminés, aucune heure sans mesure, un bulletin `sanitaire` à
chaque pas.

**Un avertissement sur la lecture de ces chiffres.** Un premier rejeu de 8 pas
seulement (5 décembre 2026) donnait des MAE de 0,39 / 1,98 / 2,79 avec un biais
*exactement égal* à la MAE aux horizons 2 et 3 : toutes les erreurs allaient dans
le même sens, pendant un épisode de baisse de la concentration. Sur 48 pas le
biais retombe à presque rien. **Un rejeu court ne mesure pas la qualité d'un
modèle, il mesure un épisode.** Pour le rapport, annoncer le nombre de pas en
même temps que la MAE, et ne pas conclure sur moins d'une journée.

## Tests

```bash
python -m pytest tests/test_flux.py -q      # 11 tests
```

Chaque test rejoue deux à quatre pas : un cycle complet coûte environ 3,5 s, donc
un rejeu de 24 h en test dépasserait deux minutes. Les propriétés vérifiées ne
dépendent pas de la longueur du rejeu :

- le rejeu avance d'une heure par pas, sans saut ni retour ;
- une prévision est confrontée à la mesure de l'heure qu'elle visait, et son
  horodatage d'émission est toujours antérieur — **le futur reste invisible** ;
- rien n'est publié par défaut ;
- sur un capteur marocain, aucun bulletin `sanitaire`, aucun conseil, seuil
  `p99_site` ;
- les trous sont rejoués tels quels, sans imputation ;
- une période vide ne produit aucun pas ;
- `pas_max` borne bien le rejeu.

### Le cas du capteur exclu

`benguerir_um6p1` (87,4 % de trous, fiabilité `exclu`) **n'est pas refusé** par le
flux simulé, contrairement à la route `/anomalies` de l'API qui renvoie 409. Le
rejeu sert justement à montrer ce que les agents en font : le superviseur tente
3 collectes, conclut à la panne, et le motif cite l'exclusion. Aucune anomalie,
aucune alerte, aucun conseil : le contrat est respecté. Refuser d'entrée
priverait la démonstration de ce scénario.
