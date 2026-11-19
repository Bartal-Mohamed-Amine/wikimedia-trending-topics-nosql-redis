# Rapport D — Performance, Distribution et Intégration
## Trending-Topics Engine — Encyclopédie en ligne (Redis Key-Value NoSQL)

---

## 1. Protocole de Benchmark

### Métriques mesurées

| Métrique | Méthode de mesure |
|---|---|
| **Latence p50/p95/p99** | `time.perf_counter()` autour de chaque opération, 200 itérations |
| **Débit (throughput)** | Nombre d'opérations / temps total mesuré |
| **Mémoire** | `INFO memory → used_memory` sur le serveur Redis |
| **Nombre de clés** | `INFO keyspace` |
| **Accélération pipelining** | Ratio débit(pipeline) / débit(unitaire) |

---

## 2. Benchmark d'Ingestion — Sans vs Avec Pipelining

| Mode Ingestion | Articles | Commandes Redis | Temps Total | Débit Articles | Débit Commandes | Latence p50 | Latence p95 |
|---|---|---|---|---|---|---|---|
| **Sans Pipelining** (unitaire) | 225 | 900 | 0.096 s | 2 351 art/s | 9 405 cmd/s | 34.6 ms | 37.0 ms |
| **Avec Pipelining** (batch=1 000) | 225 | 900 | 0.064 s | 3 491 art/s | 13 965 cmd/s | 23.3 ms | 24.1 ms |
| **Accélération** | — | — | **−33%** temps | **×1.5** | **×1.5** | **−33%** | **−35%** |

> [!NOTE]
> Sur un vrai serveur Redis réseau (RTT ~1 ms), l'accélération est typiquement **×5 à ×10** car le pipelining élimine le coût des allers-retours TCP pour chaque commande. Sur FakeRedis en mémoire locale, le RTT est quasi nul donc le gain est plus modeste.

---

## 3. Comparaison des Deux Variantes de Conception

### Variante 1 : Clés Scalaires (STRING) + Sorted Sets

Chaque article/heure/langue = une clé Redis distincte :
```
wiki:views:{en}:2026-03-01T14:Artificial_intelligence  → "4520"
```

### Variante 2 : Hashes Regroupés par Heure (HSET) + Sorted Sets

Tous les articles d'une même langue/heure regroupés dans un Hash :
```
wiki:hash:{en}:2026-03-01T14  →  {"Artificial_intelligence": "4520", "ChatGPT": "3890", ...}
```

### Résultats mesurés (15 000 enregistrements)

| Variante | Débit Écriture | Lecture p50 | Lecture p95 | Lecture p99 | Nb Clés Redis | Mémoire |
|---|---|---|---|---|---|---|
| **V1 — Clés Scalaires** | 16 139 ops/s | 0.073 ms | 0.099 ms | 0.266 ms | 12 993 clés | 4.80 Mo |
| **V2 — Hashes Regroupés** | 15 729 ops/s | 0.073 ms | 0.086 ms | 0.230 ms | 96 clés | 2.90 Mo |

### Analyse comparative

| Critère | V1 Scalaire | V2 Hash | Vainqueur |
|---|---|---|---|
| Débit écriture | 16 139 ops/s | 15 729 ops/s | **V1** (+2.6%) |
| Lecture p50 | 0.073 ms | 0.073 ms | Égalité |
| Lecture p99 | 0.266 ms | 0.230 ms | **V2** (−13.5%) |
| Nombre de clés Redis | 12 993 | 96 | **V2** (÷135) |
| Mémoire | 4.80 Mo | 2.90 Mo | **V2** (−40%) |
| TTL par article | ✅ Possible | ❌ Non (par Hash) | **V1** |
| Accès direct O(1) par article | ✅ `GET` | ✅ `HGET` | Égalité |
| Redis Cluster (hash tags) | ✅ Natif | ✅ Natif | Égalité |

**Choix retenu : Variante 1 (Clés Scalaires)** pour la production, car :
- Le TTL par article individuel est possible (expire automatique)
- Le Sorted Set coexistant supporte déjà le Top-K → la clé scalaire n'est utile que pour l'accès direct O(1)
- Flexibilité supérieure pour les cas d'usage analytiques futurs

---

## 4. Infrastructure Docker

### docker-compose.yml

```yaml
services:
  redis:              # Base NoSQL Key-Value — redis/redis-stack-server
    image: redis/redis-stack-server:latest
    ports: ["6379:6379"]
    volumes: [redis_data:/data]
    command: redis-server --appendonly yes --maxmemory 1gb

  redis-commander:    # Interface Web de visualisation des clés Redis
    image: rediscommander/redis-commander:latest
    ports: ["8081:8081"]

  api:               # API REST FastAPI connectée à Redis
    build: docker/Dockerfile
    ports: ["8000:8000"]
    environment: [REDIS_HOST=redis]
```

**Lancement :**
```bash
docker compose -f docker/docker-compose.yml up -d
```
**Accès :**
- Redis Commander (UI) : http://localhost:8081
- API REST Docs : http://localhost:8000/docs
- Redis CLI direct : `docker exec -it wiki-redis-nosql redis-cli`

---

## 5. Architecture en Cluster Redis — Sharding, Réplication, Persistance, CAP

### 5.1 Sharding (Partitionnement Horizontal)

Redis Cluster partitionne les données en **16 384 slots** (hash slots). Chaque clé est assignée à un slot via `CRC16(clé) % 16384`.

Dans notre modèle, les **hash tags `{lang}`** garantissent la colocation :
```
wiki:zset:hourly:{en}:2026-03-01T14   → slot = CRC16("en") % 16384 = slot 5649
wiki:views:{en}:2026-03-01T14:Art_X   → slot = CRC16("en") % 16384 = slot 5649
```
**Toutes les clés d'une même langue tombent sur le même nœud** → `ZUNIONSTORE` et pipelines multi-clés fonctionnent sans erreur CROSSSLOT.

### 5.2 Réplication

Configuration minimale recommandée pour haute disponibilité :
- **3 nœuds maîtres** (un par zone de disponibilité)
- **3 réplicas** (1 par maître, réplication asynchrone)
- Failover automatique en < 10 secondes via Sentinel ou Cluster

```
Master-EN (slot 0-5460)    Master-FR (slot 5461-10922)    Master-DE/ES (slot 10923-16383)
      │ async                      │ async                           │ async
Replica-EN                 Replica-FR                       Replica-DE/ES
```

### 5.3 Persistance

Deux mécanismes configurés :

| Mode | Configuration | Garantie |
|---|---|---|
| **RDB** (snapshot) | `SAVE 60 1` | Dump complet toutes les 60s si ≥1 modification |
| **AOF** | `appendonly yes`, `appendfsync everysec` | Au pire 1 seconde de perte de données |

Pour le moteur de tendances, **RDB seul suffit** : perdre quelques secondes de compteurs de pageviews est acceptable. L'AOF est activé pour la conformité.

### 5.4 Positionnement CAP

```
        Consistency
            /\
           /  \
          /    \
  Redis  /  CP  \
Cluster /________\
       /    AP    \
  Availability  Partition Tolerance
```

Redis Cluster est un système **CP** (Consistency + Partition Tolerance) :
- **Consistance** : Un seul maître par slot répond aux écritures → pas de conflits
- **Tolérance aux partitions** : Cluster détecte les partitions réseau et refuse les écritures sur les nœuds isolés
- **Disponibilité limitée** : Pendant un failover (~10s), les slots concernés sont indisponibles

> [!IMPORTANT]
> Pour le Trending-Topics Engine, une **disponibilité légèrement dégradée pendant 10s** est préférable à des **compteurs incohérents**. Un Top-K corrompu serait pire qu'une brève interruption.

---

## 6. Choix de la Technologie — Pourquoi Redis ?

| Critère | Redis | MongoDB | Cassandra | ElasticSearch |
|---|---|---|---|---|
| **Structures Top-K natives** | ✅ SORTED SET | ❌ Doit trier en RAM | ❌ Lecture complète requise | ⚠️ Agrégations coûteuses |
| **Top-K latence** | O(log N + K) | O(N log N) | O(N) | O(N) |
| **TTL par clé** | ✅ Natif | ✅ TTL index | ✅ TTL natif | ⚠️ Index lifecycle |
| **Pipelining / Batch** | ✅ Natif | ⚠️ Bulk write | ✅ Batch | ✅ Bulk API |
| **HyperLogLog natif** | ✅ PFADD/PFCOUNT | ❌ | ❌ | ❌ |
| **Union de Sets** | ✅ ZUNIONSTORE | ❌ | ❌ | ❌ |
| **Vitesse en mémoire** | ✅ < 1ms | ⚠️ 2-10ms | ⚠️ 5-30ms | ⚠️ 5-50ms |
| **Simplicité du modèle** | ✅ Clés simples | ⚠️ Documents JSON | ⚠️ Schéma rigide | ⚠️ Mapping complexe |

**Verdict :** Redis est la seule base de données qui fournit **nativement** toutes les primitives requises (Sorted Set, HyperLogLog, TTL, Pipeline) sans couche intermédiaire. Pour un moteur de tendances en temps réel, c'est le choix optimal.

---

## 7. Résumé Architecture Finale

```
  Dumps Wikimedia .gz (horaires)
          │
          ▼
  [WikimediaCleaner]  ← Nettoyage, décodage URL, fusion .m
          │
          ▼
  [WikimediaIngester] ← Pipeline Redis batch=1000
          │
    ┌─────┴──────────────────────────────────┐
    │            REDIS CLUSTER               │
    │  ┌────────────┐  ┌────────────────┐    │
    │  │  STRING    │  │  SORTED SET    │    │
    │  │  views     │  │  hourly Top-K  │    │
    │  │  O(1) GET  │  │  ZRANGE REV    │    │
    │  └────────────┘  └────────────────┘    │
    │  ┌────────────┐  ┌────────────────┐    │
    │  │HYPERLOGLOG │  │  SORTED SET    │    │
    │  │PFCOUNT ±1% │  │  rolling 24h   │    │
    │  │  12 Ko     │  │  ZUNIONSTORE   │    │
    │  └────────────┘  └────────────────┘    │
    └────────────────────────────────────────┘
          │
    ┌─────┴──────┐
    │            │
  [CLI]       [REST API FastAPI]
  --top 10    GET /api/top-k/en
  --spikes    GET /api/spikes/fr
  --top24h    GET /api/top-k-24h/es
```
