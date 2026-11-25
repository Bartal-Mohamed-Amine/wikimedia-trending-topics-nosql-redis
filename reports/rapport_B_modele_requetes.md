# Rapport B — Modèle de données et requêtes
## Trending-Topics Engine — Wikimedia Pageviews + Redis

> Données : dumps horaires officiels Wikimedia (voir rapport A). Les exemples ci-dessous utilisent des
> **espaces réservés** (`<HEURE>`, `<ARTICLE>`, `<vues>`) : aucune valeur de trafic n'est inventée.
> Les mesures de latence sont dans `reports/results/bench_queries.md` et `bench_variants.md`.

---

## 1. Besoins

| N° | Besoin |
|---|---|
| N1 | Top-K des articles les plus vus sur la **dernière heure**, par langue |
| N2 | Top-K sur une **fenêtre glissante de 24 h** |
| N3 | Nombre exact de vues d'un article pour une heure, en O(1) |
| N4 | **Rang** d'un article dans le classement horaire |
| N5 | **Série temporelle** d'un article |
| N6 | **Comparaison** de plusieurs articles |
| N7 | **Répartition du trafic** entre les langues |
| N8 | **Cardinalité** estimée des articles distincts |
| N9 | Articles dans une **plage de vues** |
| N10 | Articles les plus **volatils** |
| N11 | Détection de **pics** (rapport C) |
| N12 | **Nettoyage automatique** des données anciennes (TTL) |

---

## 2. Modèle de données Redis (`src/models.py`)

Convention : `wiki:<type>:<…>`. L'accolade `{lang}` est un **hash tag** Redis Cluster : le calcul du slot ne porte
que sur le texte entre accolades, donc toutes les clés d'une même langue vont sur le même slot (voir rapport D).
Heure au format `AAAA-MM-JJTHH` (UTC).

| Clé | Type | Contenu | TTL |
|---|---|---|---|
| `wiki:views:{lang}:<HEURE>:<ARTICLE>` | STRING | vues exactes (desktop + mobile) | 48 h |
| `wiki:zset:hourly:{lang}:<HEURE>` | ZSET | membre = article, score = vues | 48 h |
| `wiki:zset:hourly:global:<HEURE>` | ZSET | membre = `lang:article`, score = vues | 48 h |
| `wiki:zset:rolling24h:{lang}:<HEURE>` | ZSET | somme des 24 dernières heures présentes (`ZUNIONSTORE`) | 7 j |
| `wiki:hll:unique:{lang}:<HEURE>` | HYPERLOGLOG | articles distincts de l'heure | 48 h |
| `wiki:stats:total_views:{lang}:<HEURE>` | STRING | total de vues de la langue (toutes pages nettoyées) | 7 j |
| `wiki:meta:latest_hour` | STRING | dernière heure ingérée | — |
| `wiki:meta:ingested_hours` | LIST | heures ingérées (sans doublon) | — |
| `wiki:meta:languages` | SET | langues ingérées | — |

Remarques de conception :
- Seules les pages avec au moins `MIN_VIEWS_PER_HOUR` vues dans l'heure ont une clé `STRING` et un membre de ZSET ;
  totaux et HyperLogLog couvrent toutes les pages nettoyées.
- Le ZSET global n'a pas de hash tag : il vit sur son propre slot.
- La variante « HASH par heure » (`wiki:hash:views:{lang}:<HEURE>`) est décrite dans `RedisKeys` mais **n'est pas utilisée**
  par l'ingestion ; elle est comparée dans `src/benchmark/bench_variants.py`.

---

## 3. Les 12 requêtes (`src/queries.py`)

| # | Requête | Commandes Redis | Complexité |
|---|---|---|---|
| R1 | Top-K dernière heure | `ZRANGE … REV WITHSCORES` | O(log N + K) |
| R2 | Top-K 24 h glissantes | lecture de `rolling24h` (créée par `ZUNIONSTORE` à l'ingestion, ou à la demande si absente) | lecture O(log N + K) ; union O(Σ tailles + M log M) |
| R3 | Top-K global multi-langues | `ZRANGE` sur le ZSET global | O(log N + K) |
| R4 | Vues exactes d'un article | `GET` | O(1) |
| R5 | Historique sur H heures | H × `GET` en pipeline | O(H) commandes, 1 aller-retour |
| R6 | Comparaison de plusieurs articles | R5 pour chaque article | O(A × H) |
| R7 | Volume total par langue | `GET` par langue en pipeline | O(L) |
| R8 | Part de trafic par langue | R7 + calcul applicatif | O(L) |
| R9 | Rang d'un article | `ZREVRANK` | O(log N) |
| R10 | Articles distincts estimés | `PFCOUNT` | O(1) |
| R11 | Articles volatils (coefficient de variation) | Top-K + R5 par candidat + écart-type (numpy) | O(C × H) |
| R12 | Articles dans une plage de vues | `ZRANGEBYSCORE` | O(log N + M) |

N = taille du ZSET, K = résultats demandés, H = heures, L = langues, A = articles, C = candidats, M = résultats.

Interfaces : `python -m src.cli` (`--top`, `--top24h`, `--article`, `--spikes`, `--market-share`) et l'API REST
(`/api/top-k/{lang}`, `/api/top-k-24h/{lang}`, `/api/top-k-global`, `/api/article/{lang}/{article}`,
`/api/spikes/{lang}`, `/api/market-share`). Les requêtes `redis-cli` équivalentes (lecture seule) sont dans
`scripts/redis_demo_commands.redis`.

Performances mesurées : `reports/results/bench_queries.md` (p50/p95/p99 et débit de chacune des 12 requêtes
+ détection de pics, sur les données réelles ingérées).

---

## 4. Nettoyage par TTL

Redis supprime les clés expirées sans tâche planifiée : 48 h pour les compteurs et classements horaires, 7 j pour les
agrégats et totaux (`HOURLY_RAW_TTL_SECONDS`, `DAILY_AGGREGATE_TTL_SECONDS`). Les TTL sont **relatifs à l'horloge de
Redis**, pas à l'heure des données : si on ingère d'un coup des dumps vieux de plusieurs jours, ils vivent 48 h à
partir de l'ingestion. Les clés `wiki:meta:*` n'expirent pas. `TTL <clé>` permet de vérifier.

---

## 5. Alternatives étudiées et écartées

| Alternative | Raison |
|---|---|
| **Un seul HASH par (langue, heure)** | Accès O(1) par champ et très peu de clés, mais pas d'ordre : le Top-K impose `HGETALL` + tri côté application, ou un ZSET en plus (c'est la variante V2 de `bench_variants`). TTL par champ seulement avec les versions récentes de Redis (`HEXPIRE`, Redis ≥ 7.4) ; sinon la granularité du TTL est le hash entier. |
| **Un ZSET global sans découpage horaire** | Pas de TTL par heure ; une fenêtre glissante exigerait des `ZINCRBY` et des `ZREMRANGEBYSCORE` à maintenir. |
| **Compteurs `INCR` seuls** | Totaux cumulés sans classement : tri applicatif nécessaire. |
| **Base documentaire (MongoDB)** | Possible (index sur heure, langue et vues), mais pas de structure ordonnée ni de HyperLogLog natifs ; le Top-K passe par une requête triée plutôt qu'une lecture directe de ZSET. Aucune mesure comparative n'a été faite dans ce projet. |
| **Base colonnes larges (Cassandra)** | Le classement n'est pas natif : il faudrait modéliser le tri dans la clé de clustering. Aucune mesure comparative n'a été faite. |

Variante retenue : **V1 (STRING par article + ZSET)**, pour le TTL individuel et la lecture O(1). Les mesures
de la comparaison V1/V2 (écriture, lecture, nombre de clés, mémoire) sont dans `reports/results/bench_variants.md` ;
la décision doit être confrontée à ces chiffres (la V2 utilise typiquement beaucoup moins de clés).

---

## 6. Limites
- Top-K exact seulement au-dessus du seuil `MIN_VIEWS_PER_HOUR`.
- R7/R8 comptent toutes les pages nettoyées (y compris sous le seuil).
- Les titres sont ceux de Wikimedia (redirections et variantes de casse comprises).
