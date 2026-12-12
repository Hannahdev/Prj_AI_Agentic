# Panne simulée de la fusion (étape 14)

**Question posée.** La fusion est défendue dans le rapport pour deux raisons :
elle réduit l'erreur, et elle continue de répondre quand un capteur tombe. La
première était déjà mesurée (notebook 06). La seconde ne l'était pas.

**Méthode.** Sur la **période de test seulement** (1ᵉʳ août → 6 décembre 2026,
3 072 heures dont 2 980 avec référence), on coupe un capteur — ses valeurs
calibrées deviennent `NaN` — on renormalise les poids sur les capteurs restants,
et on compare à la station de référence `pm25_ref`, qui n'est jamais coupée
puisqu'elle est la vérité de terrain. Tous les scénarios sont explicites et
rejouables :

```bash
python etl_08_panne_fusion.py
```

## Résultat 1 — la disponibilité repose entièrement sur un seul capteur

| Scénario | Couverture | Écart |
|---|---|---|
| fusion complète | 99,93 % | — |
| panne de `main` | 99,93 % | 0,00 pt |
| panne de `solano` | 99,93 % | 0,00 pt |
| **panne de `park`** | **77,18 %** | **−22,75 pt** |
| panne des 3 | 0,00 % | −99,93 pt |

Chaque capteur pris seul : `park` 99,87 %, `main` 77,08 %, `solano` 76,48 %.

**Lecture honnête.** Le gain de disponibilité de la fusion est réel — 99,93 %
contre 77 % pour `main` seul — mais il vient presque entièrement de `park`, qui
mesure quasiment toujours. Perdre `main` ou `solano` ne coûte **rien** en
couverture ; perdre `park` en coûte 23 points. Le système n'est donc pas
« robuste grâce à la fusion », il est robuste **tant que `park` fonctionne**.

Et au pire, la fusion ne répond plus du tout : zéro capteur donne `NaN`, pas
0 µg/m³. Aucune imputation, même sous panne totale.

## Résultat 2 — à heures comparables, la fusion ne gagne pas en précision

**Point méthodologique, qui a d'abord été raté.** Les RMSE ci-dessus portent sur
des nombres d'heures différents : un capteur absent 23 % du temps n'est noté que
sur les heures où il fonctionne, souvent les plus faciles. Le comparer tel quel à
la fusion, qui répond presque toujours, **l'avantage mécaniquement**. La
comparaison ci-dessous est donc restreinte aux **2 274 heures où tout est
disponible**.

| Série | MAE | RMSE | Biais |
|---|---|---|---|
| **`main` seul** | 2,254 | **2,914** | +0,010 |
| fusion sans `park` | 2,272 | 2,923 | +0,099 |
| fusion sans `solano` | 2,240 | 2,924 | −0,184 |
| fusion complète | 2,250 | 2,926 | −0,081 |
| fusion sans `main` | 2,353 | 3,073 | −0,163 |
| `park` seul | 2,435 | 3,196 | −0,479 |
| `solano` seul | 2,504 | 3,213 | +0,293 |

**À annoncer tel quel dans le rapport :** sur ces heures, le meilleur estimateur
est **`main` seul** (RMSE 2,914), pas la fusion (2,926, soit +0,4 %). L'écart est
négligeable — 0,012 µg/m³ — mais il ne va pas dans le sens espéré. Toutes les
combinaisons contenant `main` se tiennent entre 2,91 et 2,93 ; dès que `main`
disparaît, la RMSE monte à 3,07 (+5,4 %).

**Conclusion.** L'apport de la fusion ici est la **disponibilité et la tolérance
aux pannes**, pas la précision. Les deux capteurs utiles le sont pour des raisons
différentes : `main` porte la précision, `park` porte la disponibilité. C'est un
résultat plus intéressant à défendre qu'un gain de précision qu'on n'observe pas.

## Résultat 3 — contrôle de cohérence

Avec un seul capteur restant, la fusion doit redonner **exactement** ce capteur,
puisque son poids se renormalise à 1. Vérifié pour les trois combinaisons :
RMSE et nombre d'heures identiques au capteur seul. Si ce n'était pas le cas, le
script s'arrêterait en erreur.

## Ce que cette étape ne prouve pas

Elle simule une panne sur des données passées, avec des modèles entraînés sur la
période complète. Elle ne dit donc rien d'une panne qui durerait des semaines et
qui dégraderait les modèles eux-mêmes, ni d'une panne qui s'accompagnerait d'une
dérive du capteur restant.

## Sorties

`results/` est exclu du dépôt (régénérable) ; ce document, lui, est versionné
dans `docs/`.

| Fichier | Contenu |
|---|---|
| `etl_08_panne_fusion.py` | le script, rejouable |
| `results/panne_fusion.csv` | les 11 scénarios, couverture et erreurs |
| `results/panne_fusion_heures_communes.csv` | la comparaison équitable, 7 lignes |
| `tests/test_panne_fusion.py` | 13 tests : la logique de fusion, et les invariants des résultats |
