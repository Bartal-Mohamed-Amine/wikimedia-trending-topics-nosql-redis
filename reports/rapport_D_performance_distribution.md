# Rapport D — Performance, distribution et intégration
## Trending-Topics Engine — Wikimedia Pageviews + Redis

> Données : dumps horaires officiels Wikimedia (rapport A). Les mesures sont produites par les benchmarks sur un
> **vrai serveur Redis** et écrites dans `reports/results/`. Ce rapport décrit la méthode et l'analyse ; il ne
> contient aucun chiffre de performance recopié ou estimé.

---

## 1. Protocole de benchmark

| Élément | Choix |
|---|---|
| Données | dumps réels déjà téléchargés (`data/raw/`), nettoyés comme à l'ingestion |
| Serveur | Redis réel (Docker ou local) ; **pas d'émulateur** : `fakeredis` n'est utilisé que par les tests unitaires |
| Isolation | base n° 15 (`REDIS_BENCH_DB`) pour tout benchmark qui fait `FLUSHDB` |
| Latence | `time.perf_counter()` autour de chaque opération ; p50, p95, p99 |
| Débit | opérations (ou pages) / temps mesuré |
| Mémoire | `INFO memory → used_memory` (différence avant/après) et `MEMORY USAGE` par clé |
| Reproductibilité | chaque fichier de résultats contient la date, la version de Python et de Redis, le système, les dumps utilisés et les paramètres |

Limites à citer : machine et Redis sur le même hôte (latence réseau quasi nulle), une seule exécution par défaut
(répéter pour estimer la variance), p95/p99 peu significatifs avec peu de fichiers.

| Benchmark | Commande | Résultats |
|---|---|---|
| Ingestion sans/avec pipelining | `python -m src.benchmark.bench_ingestion --hours 3` | `reports/results/bench_ingestion.md` |
| Variantes de conception | `python -m src.benchmark.bench_variants` | `reports/results/bench_variants.md` |
| Requêtes (12 + pics) | `python -m src.benchmark.bench_queries` | `reports/results/bench_queries.md` |
| Structures probabilistes | `python -m src.probabilistic.benchmark_probabilistic` | `reports/results/bench_probabilistic.md` |

---

## 2. Ingestion : sans vs avec pipelining
Mêmes dumps, mêmes commandes ; seul le mode d'envoi change : un aller-retour par commande, ou des lots de 1000 en
`pipeline(transaction=False)`. Les deux modes écrivent des données identiques (vérifié par un test automatique qui
compare toutes les clés, valeurs et TTL). Le gain attendu vient de la suppression des allers-retours réseau : il croît
avec la latence vers Redis. **Analyse à rédiger à partir de `bench_ingestion.md`.**

---

## 3. Deux variantes de conception

| | V1 — STRING par article + ZSET | V2 — HASH par (langue, heure) + ZSET |
|---|---|---|
| Écriture | `SET` + `ZADD` par article | `HSET` + `ZADD` par article |
| Lecture d'un article | `GET` | `HGET` |
| Nombre de clés | ≈ une par article et par heure | quelques clés par heure |
| TTL | par article | par hash entier (par champ avec Redis ≥ 7.4) |
| Top-K | ZSET (identique) | ZSET (identique) |

Mesures (écriture, lecture p50/p95/p99, nombre de clés, mémoire) : `bench_variants.md`, calculées sur les
enregistrements d'**un dump réel**. **Décision** : V1 est la variante implémentée par l'ingestion. Justification à
confronter aux chiffres : TTL fin et lecture O(1) directe contre un nombre de clés (et une mémoire) vraisemblablement
plus élevés qu'avec V2.

---

## 4. Intégration : Docker, Git, reproduction

### Docker (`docker/docker-compose.yml`)
| Service | Image | Rôle |
|---|---|---|
| `redis` | `redis:7-alpine` | Redis, volume `redis_data`, `--save 60 1`, `--appendonly yes --appendfsync everysec`, `--maxmemory 2gb`, `--maxmemory-policy volatile-ttl` |
| `redis-commander` | `rediscommander/redis-commander` | Visualisation des clés (port 8081) |
| `api` | construit depuis `docker/Dockerfile` | API REST (port 8000), `REDIS_HOST=redis` |

- Aucun module Redis Stack n'est nécessaire : le HyperLogLog est natif, les autres structures probabilistes sont en Python.
- `volatile-ttl` : en cas de manque de mémoire, seules les clés avec TTL (les plus proches de l'expiration) sont évincées ;
  les clés `wiki:meta:*` sont protégées. `--maxmemory` est à adapter à la RAM de la machine : un dump horaire réel contient
  des millions de lignes.
- L'API ne lit que les données déjà ingérées ; l'ingestion se lance depuis l'hôte (`python -m src.cli --ingest`).

### Git et données
`.gitignore` exclut `*.gz`, `data/raw/`, `data/processed/` ; `.dockerignore` les exclut de l'image. Les dumps ne
sont ni versionnés ni partagés sur le Drive : chacun les télécharge (`--download`). Les résultats de benchmark
(`reports/results/`) sont, eux, versionnés.

### Reproduction
README : Redis → dépendances → `--download` → `--ingest` → requêtes/benchmarks. `python -m pytest tests/ -v` pour les
tests (fixtures de format + `fakeredis`, plus deux tests sur dumps réels s'ils sont présents).

---

## 5. Fonctionnement en cluster Redis

### 5.1 Sharding
Redis Cluster répartit les clés sur **16 384 slots** : `slot = CRC16(clé ou hash tag) mod 16384`. Nos clés contiennent
`{lang}` : toutes les clés d'une langue ont le même slot, ce qui permet `ZUNIONSTORE` et les pipelines multi-clés
sur une langue sans erreur `CROSSSLOT`. Slots calculés et **vérifiés avec `CLUSTER KEYSLOT` sur Redis 7.0** :

| Langue | Slot de `{lang}` |
|---|---|
| `en` | 14 775 |
| `fr` | 16 217 |
| `es` | 14 891 |
| `de` | 15 341 |
| ZSET global (`wiki:zset:hourly:global:<HEURE>`, sans hash tag) | dépend de l'heure (ex. 3 234 pour `2026-11-17T14`) |

**Conséquence importante.** Avec 3 maîtres à plages égales (0–5460, 5461–10922, 10923–16383), les quatre langues
tombent dans la **dernière plage** : elles sont sur le même maître, et les deux autres ne portent que les clés globales
et méta. Le hash tag par langue ne répartit donc pas la charge sur 3 nœuds. Pistes : hash tag par `(langue, heure)`
(les `ZUNIONSTORE` 24 h nécessitent alors des clés du même slot, à repenser), ou accepter la colocation par langue
avec plus de langues. Non testé sur un vrai cluster multi-nœuds dans ce projet (un seul nœud en mode cluster a servi à
vérifier les slots).

### 5.2 Réplication
Réplication **asynchrone** maître → réplicas ; un réplica est promu si son maître est jugé en panne. Le délai de détection
dépend de `cluster-node-timeout` (15 000 ms par défaut, valeur lue sur Redis 7.0). Configuration minimale usuelle : 3 maîtres
+ 3 réplicas. Aucun cluster de ce type n'est déployé par `docker-compose.yml` (une seule instance).

### 5.3 Persistance
| Mode | Configuration du projet | Garantie |
|---|---|---|
| RDB | `--save 60 1` | instantané si au moins 1 modification en 60 s ; perte possible depuis le dernier instantané |
| AOF | `--appendonly yes --appendfsync everysec` | perte maximale d'environ 1 s d'écritures en cas de crash |

Ici les deux sont activés. Les données se reconstruisent en ré-ingérant les dumps (cache local), donc la durabilité
est peu critique ; l'AOF réduit surtout le temps de ré-ingestion.

### 5.4 Cohérence et théorème CAP
Redis Cluster **n'offre pas de cohérence forte** : la réplication étant asynchrone, une écriture acquittée peut être perdue
si le maître tombe avant de l'avoir transmise à un réplica. En cas de partition, le côté qui ne contient pas la majorité des
maîtres cesse d'accepter des écritures après le délai de `cluster-node-timeout` (comportement de type CP côté minoritaire),
mais des écritures acquittées peuvent malgré tout être perdues côté majoritaire lors d'un basculement : on ne peut donc pas
le classer simplement « CP ». Pour ce projet (compteurs recalculables depuis les dumps, avec TTL), cette cohérence
éventuelle est acceptable.

---

## 6. Choix de la technologie
Comparaison qualitative des primitives utiles au projet (aucune mesure comparative entre bases n'a été réalisée) :

| Besoin | Redis | MongoDB | Cassandra | Elasticsearch |
|---|---|---|---|---|
| Classement Top-K | `ZSET` natif (lecture par rang) | requête triée sur index | tri via clé de clustering | agrégation / tri |
| Cardinalité approchée | `HyperLogLog` natif | pas d'équivalent natif | pas d'équivalent natif | agrégation `cardinality` (HyperLogLog++) |
| Expiration automatique | TTL par clé | index TTL | TTL natif | gestion du cycle de vie des index |
| Union de classements sur 24 h | `ZUNIONSTORE` | pipeline d'agrégation | calcul applicatif | agrégations |
| Écriture en lot | pipelining | écritures en masse | batch | API bulk |
| Modèle | clés simples, tout en mémoire | documents JSON | schéma de colonnes | index et mappings |

Redis est retenu parce que les structures du besoin (classement, cardinalité, expiration, union) existent comme
primitives. Contrepartie : tout est en mémoire, d'où le seuil `MIN_VIEWS_PER_HOUR`, les TTL et la politique d'éviction.

---

## 7. Architecture finale

```
dumps.wikimedia.org (.gz horaires)
        │  data/downloader.py (cache, vérification gzip)
        ▼
 data/raw/*.gz ──► data/cleaner.py ──► src/ingester.py (pipelining)
                                            │
                  ┌─────────────────────────▼──────────────────────────┐
                  │ Redis : STRING views · ZSET hourly/global/rolling24h │
                  │         HYPERLOGLOG · LIST/SET meta (TTL)            │
                  └─────────────────────────┬──────────────────────────┘
                                            │
                       src/queries.py · src/spike_detector.py
                            │                        │
                        CLI (src/cli.py)       API REST (src/api.py)
```
