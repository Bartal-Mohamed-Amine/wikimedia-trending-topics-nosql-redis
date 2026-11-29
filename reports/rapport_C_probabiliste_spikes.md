# Rapport C — Détection de pics et structures probabilistes
## Trending-Topics Engine — Wikimedia Pageviews + Redis

**Responsable : OULA EL-LAABI** · Résultats sur 7 jours de dumps réels (17 au 23/11/2026) · Version Word :
`reports/Rapport_Partie_C_Pics_et_Budget_Memoire.docx`

> **Aucun pic n'est injecté ni simulé** : les pics détectés sont ceux des dumps téléchargés. Tous les chiffres
> ci-dessous viennent de `reports/results/analyse_pics.md` et `reports/results/bench_probabilistic.md`.

Les structures à taille fixe (HyperLogLog, Bloom) deviennent plus rentables à mesure que les données grossissent,
et le seuil de stockage choisi pour tenir en mémoire fausse la détection de pics des petits articles : les deux
moitiés de la partie C sont liées.

---

## 1. Protocole expérimental

| Paramètre | Valeur |
|---|---|
| Données | dumps horaires officiels Wikimedia Pageviews |
| Période | 17/11/2026 00h → 23/11/2026 23h UTC : 168 fichiers (7 jours, maximum du sujet) |
| Langues | en, fr, es, de (ordinateur et mobile additionnés) |
| Seuil de stockage | `--min-views 50` (compteur individuel seulement si ≥ 50 vues dans l'heure) |
| Redis | 7.4.12 (Docker), `maxmemory 3gb`, `maxmemory-policy noeviction`, persistance désactivée |
| Mémoire finale | 1,86 Go, 3 296 621 clés, `evicted_keys:0` |
| Machine | Windows 11, 16 cœurs logiques, Python 3.14.7 |

**Pourquoi 50 vues.** Avec le seuil par défaut de 5 vues, une heure occupe environ 133 à 155 Mo et 7 jours
demanderaient environ 22 Go. La configuration par défaut (2 Go, `volatile-ttl`) efface même des clés sans prévenir
dès la 13e heure. 50 vues est le plus petit seuil qui tient 168 heures dans 3 Go. Les Top-K ne changent pas ; les
totaux par langue et le HyperLogLog comptent toujours toutes les pages.

---

## 2. Détection de pics (`src/spike_detector.py`)

### 2.1 Algorithme
Pour une langue et une heure H :
1. **Candidats** : les 50 premiers articles du classement horaire de H (`ZRANGE … REV`).
2. **Volume minimal** : au moins `SPIKE_MIN_VIEWS` = 100 vues à H.
3. **Historique** : les vues des 24 heures précédentes, limitées aux heures réellement ingérées ; moins de
   `SPIKE_MIN_BASELINE_HOURS` = 6 heures → aucun verdict.
4. `μ` = moyenne, `σ` = écart-type ; `ratio = vues / max(μ, 10)` ; `z = (vues − max(μ, 10)) / max(σ, 2)`.
5. **Pic** si `ratio ≥ 3.0` **et** `z ≥ 3.0`.
6. **Sévérité** = `min(5, max(1, ⌊log₂(ratio)⌋))` : 1 pour ×3, 2 pour ×4, 3 pour ×8, 4 pour ×16, 5 à partir de ×32.

Le ratio mesure la hausse ; le z-score vérifie qu'elle sort de la variabilité habituelle de l'article. Exemple réel
(en, 23/11 à 23h) : Claire Sweeney passe d'une moyenne de 382,6 vues/h à 16 723, soit ×43,7, z = +30,9, sévérité 5.

### 2.2 Pics de la dernière heure (23/11/2026 à 23h)

![Pics en anglais](figures/captures/18_pics_en_7jours.png)

![Pics en français](figures/captures/19_pics_fr_7jours.png)

- **Anglais : 7 pics**, moyennes réalistes (67 à 1 385 vues/h) : les articles étaient déjà au-dessus du seuil avant
  leur pic.
- **Français : 22 pics**, dont la moitié liée à une même soirée de télévision : *Rubens Paiva*, *Eunice Paiva*,
  *Marcelo Rubens Paiva*, *Fernanda Torres* et *Walter Salles* renvoient au film « Je suis toujours là », à côté
  d'autres films (*Le Coup du parapluie*, *Mon garçon*, *Oro*). À 23h UTC (minuit à Paris), le détecteur capte
  vraisemblablement les programmes du dimanche soir : il repère un groupe d'articles liés à un même événement.

### 2.3 Résultats sur les 168 heures (`src/benchmark/analyse_pics.py`)

La CLI ne juge que la dernière heure. `python -m src.benchmark.analyse_pics` rejoue le détecteur, inchangé et en
lecture seule, sur les 168 heures et les 4 langues (environ 30 s).

| Langue | Pics (ratio ≥ 3, z ≥ 3) | Pics / heure | Ratio ≥ 5 | Ratio ≥ 10 | Moyenne stockée < 1 |
|---|---:|---:|---:|---:|---:|
| en | 1 260 | 7,5 | 1 114 | 884 | 62 (5 %) |
| fr | 2 246 | 13,4 | 2 095 | 1 814 | 556 (25 %) |
| es | 1 847 | 11,0 | 1 691 | 1 451 | 437 (24 %) |
| de | 2 533 | 15,1 | 2 368 | 2 037 | 555 (22 %) |

| Sévérité | 1 | 2 | 3 | 4 | 5 |
|---|---:|---:|---:|---:|---:|
| Pics | 347 | 970 | 1 454 | 1 551 | 3 564 |
| Part | 4,4 % | 12,3 % | 18,4 % | 19,7 % | 45,2 % |

![Analyse des pics sur 7 jours](figures/captures/21_analyse_pics_7jours_1.png)

![Fin de l'analyse](figures/captures/22_analyse_pics_7jours_2.png)

- **7 886 pics en 7 jours** (environ 47 par heure toutes langues confondues), dont **45 % en sévérité 5** : un
  panneau « Tendances » ne peut pas en afficher autant, et la sévérité ne départage plus les pics.
- Durcir le ratio aide peu : avec un ratio ≥ 10, il reste encore 78 % des pics.
- **22 à 25 %** des pics fr, es et de ont une moyenne stockée presque nulle, contre **5 %** en anglais.
- Des tendances durables sont re-signalées chaque heure (*Affaire Michel Zecler* et *Carlos Alcaraz* : 9 heures).
  Le détecteur repère surtout le début d'un pic ; ensuite le pic contamine la moyenne.
- *Privacy policy* est en pic **12 heures** en anglais, presque uniquement sur ordinateur : trafic automatisé, que
  le nettoyage ne filtre pas.

### 2.4 Limite principale : seuil de stockage × plancher × minimum

Un article sous 50 vues dans l'heure n'est pas stocké ; la moyenne est ramenée à au moins 10 ; un pic exige au moins
100 vues. Un article resté sous 50 vues a donc une moyenne stockée de 0, comptée comme 10 : dès qu'il atteint
100 vues, son ratio vaut ×10. **Tout article qui passe de moins de 50 à plus de 100 vues devient automatiquement un
pic.**

Exemple vérifié dans le dump brut, *Fatma Bouvet de la Maisonneuve* (fr, 23/11) :

| Heure (23/11) | 18h | 20h | 22h | 23h |
|---|---:|---:|---:|---:|
| Vues réelles (dump) | 0 | 15 | 27 | 2 244 |
| Valeur dans Redis | non stockée | non stockée | non stockée | 2 244 |

C'est un vrai pic, mais sa moyenne stockée vaut 0 et son ratio affiché est ×224, contre environ ×83 par rapport à
22h. Ce n'est pas un bug : c'est l'effet du budget mémoire sur la détection, plus fort pour les petites langues.

### 2.5 Améliorations proposées
- **Plancher de la moyenne = seuil de stockage** (50 au lieu de 10) : « non stocké » signifierait « moins de 50 ».
- **Compteur approximatif des petits articles** (un Count-Min Sketch par heure) : une moyenne existerait sous le
  seuil ; les structures probabilistes serviraient alors à la détection elle-même.
- **Chercher au-delà du top 50** de l'heure.
- **Filtrer le trafic automatisé** (répartition ordinateur / mobile aberrante) et ne pas re-signaler un pic déjà
  signalé l'heure précédente.

---

## 3. Budget mémoire : exact contre probabiliste (`src/probabilistic/`)

### 3.1 Structures comparées

| Structure | Question traitée | Paramètres | Garantie |
|---|---|---|---|
| HyperLogLog | Combien d'articles distincts ? | p = 14 → 16 384 registres | erreur type ≈ 0,81 %, taille fixe |
| Count-Min Sketch | Combien de vues pour un article ? | ε = 0,0001, δ = 0,01 → 27 183 × 5 | jamais sous-estimé ; surestimation ≤ ε·N |
| Space-Saving | Quels sont les K plus vus ? | capacité 1000 | surestimation ≤ N / capacité |
| Filtre de Bloom | Cet article a-t-il déjà été vu ? | faux positifs visés 1 % → ≈ 9,6 bits/élément, k = 6 | aucun faux négatif |

**Protocole** (`benchmark_probabilistic.py`) : flux = enregistrements réels (article, vues) des dumps nettoyés ;
toutes les heures sauf la dernière servent d'entraînement, la dernière fournit de vrais titres absents pour le Bloom.
Référence exacte : `set` / `dict` Python, mémoire mesurée récursivement (`sys.getsizeof`). Le HyperLogLog natif est
mesuré à part (`SADD` contre `PFADD`, puis `MEMORY USAGE`).

### 3.2 Résultats sur 7 jours (anglais, seuil 50)

`python -m src.probabilistic.benchmark_probabilistic --hours 168 --lang en --min-views 50` : 2 889 096 mises à jour
sur 167 heures d'entraînement, 83 970 articles distincts, 414 489 879 vues.

| Structure | Mémoire exacte | Mémoire structure | Gain | Précision mesurée |
|---|---:|---:|---:|---|
| HyperLogLog natif Redis | 5 472,2 Ko | 14,1 Ko | ÷389 | erreur 0,23 % |
| HyperLogLog (Python) | 8 920,9 Ko | 16,1 Ko | ÷556 | erreur 0,53 % |
| Count-Min Sketch | 8 109,2 Ko | 4 317,3 Ko | ÷1,9 | top-20 : 0,15 % ; tous les articles : +497 % |
| Space-Saving | 8 109,2 Ko | 231,9 Ko | ÷35 | 16/20 articles retrouvés |
| Bloom | 8 920,9 Ko | 98,2 Ko | ÷91 | 1,08 % de faux positifs, 0 faux négatif |

Count-Min Sketch : surestimation maximale mesurée 29 694 vues pour une borne théorique de 41 449 (ε × N) ; aucune
sous-estimation ; erreur moyenne +940 vues par article.

### 3.3 Effet de la taille des données

| Mesure | 3 h, seuil 5 | 24 h, seuil 50 | 7 jours, seuil 50 |
|---|---:|---:|---:|
| Articles distincts | 348 085 | 41 810 | 83 970 |
| HLL Redis : erreur | 0,36 % | 0,61 % | 0,23 % |
| HLL Redis : SET exact → HLL | 17,7 Mo → 14 Ko | 2,99 Mo → 14 Ko | 5,47 Mo → 14 Ko |
| CMS : gain mémoire | ÷7,9 | ÷1,2 | ÷1,9 |
| CMS : erreur top-20 | 1,6 % | 0,10 % | 0,15 % |
| Space-Saving (sur 20) | 14 | 19 | 16 |
| Bloom : faux positifs | 1,08 % | 0,54 % | 1,08 % |

![Benchmark probabiliste sur 24 h](figures/captures/20_bench_probabiliste_24h_seuil50.png)

Le résultat sur 24 h est conservé dans `reports/results/bench_probabilistic_24h_seuil50.md` ; celui sur 3 h (seuil 5)
vient du premier test de 12 h du 28/11.

### 3.4 Interprétation
- **Le HyperLogLog est le grand gagnant** : 14 Ko quelle que soit la durée, alors que l'ensemble exact grossit
  (2,99 Mo sur 24 h, 5,47 Mo sur 7 jours) ; son erreur reste sous la garantie de 0,81 %.
- **Le Count-Min Sketch est excellent pour les gros articles, inutilisable pour les petits** : environ +940 vues par
  article, soit 0,15 % sur le top-20 mais +497 % en moyenne. Sa taille est fixe (5 × 27 183) : sur un ensemble
  filtré, il ne gagne presque rien (÷1,2 à ÷1,9). Il ne doit pas servir à juger les pics des petits articles.
- **Space-Saving se dégrade quand le flux s'allonge** : sa marge d'erreur (N / capacité) vaut environ 414 000 vues sur
  7 jours, plus que l'écart entre les articles proches du 20e rang. Il faudrait augmenter la capacité avec la période.
- **Le Bloom tient sa promesse** (0 faux négatif, environ 1 % de faux positifs, 98 Ko au lieu de 8,9 Mo). Sur 7 jours,
  le taux repose toutefois sur seulement 186 titres absents (2 faux positifs).
- **Les gains « Python » sont environ deux fois trop flatteurs** : le même ensemble pèse 8,9 Mo en Python contre
  5,5 Mo dans Redis. Seule la comparaison native (SET contre HyperLogLog) mesure la mémoire réelle du moteur.
- **Le benchmark mesure un flux filtré** (83 970 articles avec le seuil 50), alors qu'une heure brute compte environ
  2,2 millions d'articles distincts : à cette échelle, les structures à taille fixe gagneraient bien davantage.

**En résumé** : les structures à taille fixe (HyperLogLog, Bloom) deviennent plus rentables quand les données
grossissent ; celles dont l'erreur dépend du volume (Count-Min Sketch, Space-Saving) doivent être agrandies quand la
période s'allonge.

---

## 4. Limites
- Seul le HyperLogLog est natif Redis (`PFADD` / `PFCOUNT`, requête R10). Count-Min Sketch, Space-Saving et Bloom sont
  des implémentations Python pédagogiques, non branchées dans l'ingestion ; Redis 8 fournit `CMS.*`, `TOPK.*`, `BF.*`.
- Un seul réglage par structure : une étude complète ferait varier ε, la capacité et le taux de faux positifs.
- Benchmark probabiliste en anglais seulement (la langue la plus lourde, environ 75 % du trafic).
- Seuils de pics empiriques, non calibrés sur une vérité terrain ; pics rapprochés à la main de l'actualité.
- TTL comptés depuis l'heure du chargement, pas depuis l'heure des données : pendant le rejeu de 7 jours, rien
  n'expire. Garder seulement les 25 dernières heures bornerait la mémoire et permettrait un seuil plus bas.

---

## 5. Reproduire
```
python -m src.cli --download --start 2026-11-17T00 --hours 168
python -m src.cli --ingest --min-views 50          # Redis : maxmemory 3gb, maxmemory-policy noeviction
python -m src.benchmark.analyse_pics
python -m src.probabilistic.benchmark_probabilistic --hours 168 --lang en --min-views 50
```
Les clés horaires expirent 48 h après le chargement : lancer `analyse_pics` dans ce délai.
