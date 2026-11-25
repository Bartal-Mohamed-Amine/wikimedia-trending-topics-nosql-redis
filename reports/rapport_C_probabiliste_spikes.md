# Rapport C — Détection de pics et structures probabilistes
## Trending-Topics Engine — Wikimedia Pageviews + Redis

> Données : dumps horaires officiels Wikimedia (rapport A). **Aucun pic n'est injecté ni simulé** : les pics
> détectés sont ceux qui existent dans les données téléchargées. Les mesures du budget mémoire sont dans
> `reports/results/bench_probabilistic.md`.

---

## 1. Détection de pics (`src/spike_detector.py`)

### Algorithme
Pour une langue et une heure cible H :
1. **Candidats** : les 50 premiers articles du classement horaire de H (`ZRANGE … REV`).
2. **Volume minimal** : on écarte les candidats avec moins de `SPIKE_MIN_VIEWS` = 100 vues.
3. **Baseline** : les vues de l'article sur les 24 heures précédant H, **limitées aux heures réellement ingérées**
   (une heure absente des dumps n'est pas comptée comme 0). Si moins de `SPIKE_MIN_BASELINE_HOURS` = 6 heures
   sont disponibles, **aucun verdict** n'est rendu. Un article absent d'une heure ingérée y compte pour 0
   (il était sous le seuil de stockage).
4. `μ` = moyenne et `σ` = écart-type de la baseline ; `ratio = vues / max(μ, 10)` ; `z = (vues − max(μ, 10)) / max(σ, 2)`.
5. **Pic** si `ratio ≥ 3.0` **et** `z ≥ 3.0` (seuils de `src/config.py`, modifiables par l'appelant).
6. **Sévérité** = `min(5, max(1, ⌊log₂(ratio)⌋))` :

| Ratio | 3 à < 4 | 4 à < 8 | 8 à < 16 | 16 à < 32 | ≥ 32 |
|---|---|---|---|---|---|
| Sévérité | 1 | 2 | 3 | 4 | 5 |

La sévérité maximale n'est donc atteinte qu'avec une multiplication par 32 ou plus.

### Choix et limites
- `max(μ, 10)` et `max(σ, 2)` évitent les divisions par zéro et le bruit sur les petits articles.
- Seuls les candidats du Top-50 horaire sont examinés : un pic qui n'atteint pas ce Top-50 n'est pas vu.
- Un pic qui dure plusieurs heures contamine la baseline des heures suivantes : le détecteur repère surtout le début
  d'un pic.
- Aucune correction de saisonnalité (cycle jour/nuit, week-end) : l'article est comparé à sa propre moyenne sur 24 h.
- Les seuils sont des choix empiriques, non calibrés sur une vérité terrain.

### Évaluation
Il n'existe pas d'événements injectés pour « prouver » la détection. Pour évaluer sérieusement :
1. lancer `python -m src.cli --spikes --lang <langue>` sur plusieurs heures de la période ingérée ;
2. relever les pics détectés (article, ratio, z-score) et les **rapprocher de l'actualité de la période**
   (événements, décès, sorties, matchs) pour estimer à la main la précision ;
3. faire varier les seuils via l'API (`/api/spikes/{lang}?ratio=…&min_views=…`) et noter l'effet sur le
   nombre de détections.

*Tableau des pics réellement détectés : à compléter avec la sortie de la commande ci-dessus.*

---

## 2. Structures probabilistes (`src/probabilistic/`)

Implémentations **locales en Python** (SHA-256 pour HyperLogLog, MD5 pour Count-Min Sketch et Bloom) ; elles ne
reproduisent pas bit à bit les structures internes de Redis. Le HyperLogLog **natif** de Redis est mesuré séparément
dans le même benchmark (`MEMORY USAGE`).

| Structure | Question traitée | Paramètres | Garantie théorique |
|---|---|---|---|
| HyperLogLog | Combien d'articles distincts ? | p = 14 → m = 16 384 registres | erreur standard ≈ 1,04 / √m ≈ 0,81 % |
| Count-Min Sketch | Combien de vues cumulées pour un article ? | ε = 0,0001, δ = 0,01 → largeur ⌈e/ε⌉ = 27 183, profondeur ⌈ln(1/δ)⌉ = 5 | jamais sous-estimé ; surestimation ≤ ε·N avec probabilité ≥ 1 − δ (N = total des vues) |
| Space-Saving | Quels sont les K articles les plus vus ? | capacité (défaut 1000), éviction par tas min | surestimation ≤ N / capacité ; l'erreur de chaque compteur est suivie |
| Filtre de Bloom | Cet article a-t-il déjà été vu ? | n = nb d'éléments, taux de faux positifs visé 1 % → ≈ 9,6 bits/élément, k = 6 | aucun faux négatif ; faux positifs ≈ taux visé |

### Protocole du benchmark (`python -m src.probabilistic.benchmark_probabilistic --hours 3 --lang en`)
- Flux = enregistrements (article, vues) **réels** des dumps nettoyés, heures d'entraînement = toutes sauf la dernière.
  Les mises à jour de CMS et Space-Saving sont pondérées par le nombre de vues (aucun tirage aléatoire).
- Référence exacte : `set` et `dict` Python.
- **Bloom** : les requêtes « absentes » sont de vrais titres apparus dans la dernière heure et jamais vus avant ;
  on mesure le taux de faux positifs observé et on vérifie l'absence de faux négatifs.
- **Mémoire** : empreinte Python mesurée récursivement (`sys.getsizeof`, chaînes et entiers inclus), à côté de la
  taille théorique annoncée par chaque classe (`memory_bytes()`).
- **Redis natif** : `SADD` (ensemble exact) vs `PFADD` des mêmes titres, puis `MEMORY USAGE` et `PFCOUNT`.
- Métriques : erreur relative HLL ; erreur CMS (moyenne, maximum, sur tous les articles et sur le Top-K) ; recouvrement
  Top-K exact / Space-Saving ; taux de faux positifs Bloom ; mémoire exacte vs structure ; temps d'insertion.

### Lecture des résultats
Les chiffres sont dans `reports/results/bench_probabilistic.md`. Points à discuter dans la version finale :
- Le gain mémoire dépend de la **taille réelle** des données : sur un petit ensemble, une structure à taille fixe
  (CMS, HyperLogLog) peut être plus grosse que la structure exacte ; seule la mesure tranche.
- En Python, la matrice du CMS est une liste de listes d'entiers : sa taille mesurée dépasse la taille théorique
  « 4 octets par cellule ». Le gain réel serait plus net avec un tableau compact (`array`/numpy) ou en C.
- Pour les pics, une erreur de CMS ou de HLL relative de l'ordre du pourcent est sans conséquence sur un seuil
  « ×3 » ; Space-Saving est adapté à un Top-K en flux à mémoire bornée.

---

## 3. Lien avec le moteur Redis
Le moteur de production n'utilise que le HyperLogLog natif (`PFADD`/`PFCOUNT`, requête R10). Les trois autres
structures sont des implémentations pédagogiques évaluées hors Redis ; elles ne sont pas branchées dans l'ingestion.
