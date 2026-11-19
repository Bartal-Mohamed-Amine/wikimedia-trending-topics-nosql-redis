# Rapport B — Modèle de Données et Requêtes
## Trending-Topics Engine — Encyclopédie en ligne (Redis Key-Value NoSQL)

---

## 1. Besoins Fonctionnels

| Besoin | Description |
|---|---|
| **N1** | Calculer le Top-10 des articles les plus vus sur la **dernière heure** par langue |
| **N2** | Calculer le Top-10 sur une **fenêtre glissante de 24 heures** |
| **N3** | Accéder en **O(1)** au nombre exact de vues d'un article donné |
| **N4** | Obtenir le **rang** d'un article dans son classement horaire |
| **N5** | Visualiser l'**évolution temporelle** (série chronologique) d'un article |
| **N6** | **Comparer** plusieurs articles sur une même fenêtre temporelle |
| **N7** | Mesurer la **répartition du trafic** entre les 4 langues |
| **N8** | Estimer la **cardinalité** d'articles distincts (sans tout stocker) |
| **N9** | Trouver les articles dans une **plage de popularité** donnée |
| **N10** | Identifier les articles **les plus volatils** (forte variance de vues) |
| **N11** | Détecter automatiquement les **tendances virales** (spikes) |
| **N12** | Nettoyage automatique des données obsolètes via **TTL** |

---

## 2. Modèle de Données Redis — Conventions de Clés

> [!IMPORTANT]
> Tous les préfixes suivent la convention `wiki:<type>:<{lang}>:<heure>:<article>`.
> Les `{lang}` entre accolades sont des **hash tags Redis Cluster** : ils garantissent que toutes les clés d'une même langue sont sur le même shard.

### 2.1 Compteurs scalaires de vues (STRING)
```
wiki:views:{lang}:{YYYY-MM-DDTHH}:{Titre_Article}  → <int>
```
**Exemple :**
```redis
SET wiki:views:{en}:2026-03-01T14:Artificial_intelligence 4520 EX 172800
GET wiki:views:{en}:2026-03-01T14:Artificial_intelligence
→ "4520"
```
- Complexité : **O(1)** lecture/écriture
- TTL : **48 heures** (expire automatiquement)

---

### 2.2 Sorted Sets horaires par langue (SORTED SET)
```
wiki:zset:hourly:{lang}:{YYYY-MM-DDTHH}
  membre: "Titre_Article"   score: <nb_vues>
```
**Exemple :**
```redis
ZADD wiki:zset:hourly:{en}:2026-03-01T14 12450 "James_Webb_Space_Telescope"
ZADD wiki:zset:hourly:{en}:2026-03-01T14 4520  "Artificial_intelligence"
ZRANGE wiki:zset:hourly:{en}:2026-03-01T14 0 9 REV WITHSCORES
```
- Complexité insertion : **O(log N)**
- Complexité Top-K : **O(log N + K)**
- TTL : **48 heures**

---

### 2.3 Sorted Set global multi-langues (SORTED SET)
```
wiki:zset:hourly:global:{YYYY-MM-DDTHH}
  membre: "lang:Titre_Article"   score: <nb_vues>
```
**Exemple :**
```redis
ZADD wiki:zset:hourly:global:2026-03-01T14 12450 "en:James_Webb_Space_Telescope"
ZADD wiki:zset:hourly:global:2026-03-01T14 5410  "fr:Kylian_Mbappé"
ZRANGE wiki:zset:hourly:global:2026-03-01T14 0 9 REV WITHSCORES
```

---

### 2.4 Agrégat glissant 24 heures (SORTED SET calculé)
```
wiki:zset:rolling24h:{lang}:{YYYY-MM-DDTHH}
```
Produit par `ZUNIONSTORE` sur les 24 derniers Sorted Sets horaires :
```redis
ZUNIONSTORE wiki:zset:rolling24h:{en}:2026-03-01T14 24 \
  wiki:zset:hourly:{en}:2026-03-01T13 \
  wiki:zset:hourly:{en}:2026-03-01T12 \
  ... (22 clés supplémentaires)
EXPIRE wiki:zset:rolling24h:{en}:2026-03-01T14 604800
```
- TTL : **7 jours**

---

### 2.5 HyperLogLog pour cardinalité (HYPERLOGLOG)
```
wiki:hll:unique:{lang}:{YYYY-MM-DDTHH}
```
```redis
PFADD wiki:hll:unique:{en}:2026-03-01T14 "Artificial_intelligence"
PFCOUNT wiki:hll:unique:{en}:2026-03-01T14
→ 1024   (estimation ±0.81%)
```
- Empreinte mémoire : **12 Ko constant** (peu importe le nombre d'articles)

---

## 3. Les 12 Requêtes Implémentées

| # | Nom | Commandes Redis | Complexité |
|---|---|---|---|
| **R1** | Top-K dernière heure (par langue) | `ZRANGE ... REV WITHSCORES` | O(log N + K) |
| **R2** | Top-K 24h glissantes | `ZUNIONSTORE` + `ZRANGE REV` | O(N log N) puis O(K) |
| **R3** | Top-K global toutes langues | `ZRANGE global_key REV` | O(log N + K) |
| **R4** | Vues exactes d'un article | `GET wiki:views:{lang}:{h}:{art}` | O(1) |
| **R5** | Historique temporel (série chronologique) | Pipeline de 24× `GET` | O(H) pipeline |
| **R6** | Comparaison multi-articles | Pipelines `GET` multiples | O(H × A) |
| **R7** | Volume total par langue | Pipeline `GET` × 4 langues | O(1) |
| **R8** | Part de marché des langues (%) | `GET` × 4 + calcul | O(1) |
| **R9** | Rang d'un article dans le classement | `ZREVRANK` | O(log N) |
| **R10** | Cardinalité d'articles distincts | `PFCOUNT` | O(1) |
| **R11** | Articles les plus volatils (variance) | `ZRANGE` + pipeline `GET` | O(K × H) |
| **R12** | Articles dans une plage de vues | `ZRANGEBYSCORE min max` | O(log N + M) |

### Exemples de requêtes redis-cli

```redis
# R1 — Top-5 dernière heure pour l'anglais
ZRANGE wiki:zset:hourly:{en}:2026-03-01T14 0 4 REV WITHSCORES

# R2 — Top-5 sur 24h glissantes
ZRANGE wiki:zset:rolling24h:{en}:2026-03-01T14 0 4 REV WITHSCORES

# R4 — Vues exactes (O(1))
GET wiki:views:{en}:2026-03-01T14:Artificial_intelligence

# R9 — Rang d'un article (1-based)
ZREVRANK wiki:zset:hourly:{en}:2026-03-01T14 "ChatGPT"

# R10 — Cardinalité HyperLogLog
PFCOUNT wiki:hll:unique:{en}:2026-03-01T14

# R12 — Articles entre 4000 et 15000 vues
ZRANGEBYSCORE wiki:zset:hourly:{en}:2026-03-01T14 4000 15000 WITHSCORES
```

---

## 4. Nettoyage Automatique par TTL

Redis permet une **expiration automatique sans tâche planifiée** :

| Clé | TTL | Raison |
|---|---|---|
| `wiki:views:{lang}:{hour}:{art}` | 48h | Données brutes à court terme |
| `wiki:zset:hourly:{lang}:{hour}` | 48h | Classement horaire périmé après 2j |
| `wiki:zset:hourly:global:{hour}` | 48h | Idem |
| `wiki:hll:unique:{lang}:{hour}` | 48h | HLL non nécessaire après 2j |
| `wiki:zset:rolling24h:{lang}:{hour}` | 7j | Agrégat 24h conservé 1 semaine |
| `wiki:stats:total_views:{lang}:{hour}` | 7j | Stats de langue conservées |

Commande Redis pour vérifier le TTL restant :
```redis
TTL wiki:zset:hourly:{en}:2026-03-01T14
→ 143872   (secondes restantes)
```

---

## 5. Alternatives Rejetées

| Alternative | Raison du rejet |
|---|---|
| **MongoDB** | Requêtes Top-K nécessitent `$sort` + `$limit` sur agrégations — pas de Sorted Set natif, latence ×3-5 vs Redis |
| **Cassandra** | Pas de structure d'ordre intégrée ; simuler un Top-K demande des lectures de partitions entières |
| **Hash unique par heure** (HSET) | HGETALL pour construire le Top-K en mémoire applicative : O(N) au lieu de O(log N + K) ; pas de ZRANGE natif |
| **Un seul Sorted Set global** (sans découpage horaire) | Impossible de faire du TTL par heure, pas de fenêtre glissante sans ZINCRBY + ZREMRANGEBYSCORE complexes |
| **Compteurs incrémentiels (INCR)** seuls | Donne les totaux cumulés mais pas le classement en temps O(log N + K) ; nécessite un tri applicatif |
