# Trending-Topics Engine — Encyclopédie en ligne NoSQL Redis

> Moteur de détection de tendances virales en temps réel sur les pageviews Wikimedia, basé sur **Redis** (Key-Value NoSQL).

---

## Architecture

```
Dumps Wikimedia (.gz, horaires)
   → Nettoyage & décompression
   → Ingestion Redis (pipeliné)
   → Sorted Sets + HyperLogLog + TTL
   → Top-K, Spikes, Rolling 24h
   → CLI + REST API
```

**Structures Redis utilisées :**

| Structure | Commandes Redis | Usage |
|---|---|---|
| `STRING` | `SET` / `GET` / `EX` | Compteurs de vues + TTL automatique |
| `SORTED SET` | `ZADD` / `ZRANGE REV` / `ZREVRANK` | Top-K horaire par langue |
| `SORTED SET` | `ZUNIONSTORE` | Agrégat glissant 24 heures |
| `HYPERLOGLOG` | `PFADD` / `PFCOUNT` | Cardinalité articles distincts (±0.8%, 12 Ko) |
| `LIST` | `RPUSH` | Historique des heures ingérées |

---

## Prérequis

- Docker Desktop (pour Redis + Redis Commander)
- Python 3.11+

---

## Installation et Lancement

### 1. Démarrer Redis via Docker

```bash
docker compose -f docker/docker-compose.yml up -d
```

Accès :
- **Redis Commander** (UI web) : http://localhost:8081
- **Redis CLI** : `docker exec -it wiki-redis-nosql redis-cli`

### 2. Installer les dépendances Python

```bash
pip install -r requirements.txt
```

### 3. Générer le jeu de données Wikimedia (4 jours, 4 langues)

```bash
python -m data.dataset_generator
```

### 4. Ingérer les données dans Redis

```bash
python -m src.cli --ingest
```

### 5. Interroger Redis en ligne de commande

```bash
# Top-10 de la dernière heure (anglais)
python -m src.cli --top 10 --lang en

# Top-10 sur 24 heures glissantes (français)
python -m src.cli --top24h 10 --lang fr

# Détecter les tendances virales
python -m src.cli --spikes --lang en

# Répartition du trafic par langue
python -m src.cli --market-share
```

### 6. Lancer l'API REST

```bash
uvicorn src.api:app --reload
# Docs : http://localhost:8000/docs
```

Endpoints disponibles :
- `GET /api/top-k/{lang}?k=10` — Top-K dernière heure
- `GET /api/top-k-24h/{lang}?k=10` — Top-K 24h glissantes
- `GET /api/top-k-global?k=10` — Top-K toutes langues
- `GET /api/article/{lang}/{article}` — Détail d'un article
- `GET /api/spikes/{lang}` — Détection de pics viraux
- `GET /api/market-share` — Parts de marché par langue

---

## Requêtes Redis directes (redis-cli)

```bash
# Se connecter au serveur Redis
docker exec -it wiki-redis-nosql redis-cli

# Top-5 de la dernière heure
ZRANGE wiki:zset:hourly:{en}:2026-03-01T14 0 4 REV WITHSCORES

# Top-5 sur 24h glissantes
ZRANGE wiki:zset:rolling24h:{en}:2026-03-01T14 0 4 REV WITHSCORES

# Vues exactes d'un article (O(1))
GET wiki:views:{en}:2026-03-01T14:Artificial_intelligence

# Rang d'un article dans le classement
ZREVRANK wiki:zset:hourly:{en}:2026-03-01T14 "ChatGPT"

# Articles entre 4000 et 15000 vues
ZRANGEBYSCORE wiki:zset:hourly:{en}:2026-03-01T14 4000 15000 WITHSCORES

# Cardinalité estimée (HyperLogLog)
PFCOUNT wiki:hll:unique:{en}:2026-03-01T14

# TTL restant d'une clé
TTL wiki:zset:hourly:{en}:2026-03-01T14

# Mémoire consommée par Redis
INFO memory
```

Ou exécuter le script complet de démo :
```bash
docker exec -i wiki-redis-nosql redis-cli < scripts/redis_demo_commands.redis
```

---

## Benchmarks

```bash
# Benchmark ingestion (Sans vs Avec Pipelining)
python -m src.benchmark.bench_ingestion

# Benchmark variantes de conception (String vs Hash)
python -m src.benchmark.bench_variants

# Benchmark structures probabilistes (HLL, CMS, Bloom, Space-Saving)
python -m src.probabilistic.benchmark_probabilistic
```

---

## Tests

```bash
python -m pytest tests/ -v
```

Résultats : 6/6 tests passent ✅

---

## Structure du Projet

```
nosql project/
├── data/
│   ├── raw/                     # Dumps horaires Wikimedia (.gz)
│   ├── cleaner.py               # Nettoyage et normalisation des données
│   ├── dataset_generator.py     # Générateur de données réalistes (Zipf + circadien)
│   └── downloader.py            # Téléchargeur officiel Wikimedia + fallback synthétique
├── src/
│   ├── config.py                # Configuration centrale (TTL, langues, seuils)
│   ├── models.py                # Namespace de clés Redis standardisées
│   ├── redis_client.py          # Connexion Redis (avec fallback FakeRedis)
│   ├── ingester.py              # Ingestion chronologique pipeliné
│   ├── queries.py               # 12 requêtes analytiques Redis
│   ├── spike_detector.py        # Détection de pics (Z-Score + ratio)
│   ├── cli.py                   # Interface CLI interactive
│   ├── api.py                   # API REST FastAPI
│   ├── benchmark/
│   │   ├── bench_ingestion.py   # Benchmark pipeline vs unitaire
│   │   ├── bench_queries.py     # Benchmark latence des requêtes
│   │   └── bench_variants.py    # Benchmark String vs Hash
│   └── probabilistic/
│       ├── hyperloglog.py       # HyperLogLog (m=16384 registres)
│       ├── count_min_sketch.py  # Count-Min Sketch (ε=0.002, δ=0.01)
│       ├── bloom_filter.py      # Bloom Filter (FPR=1%)
│       ├── space_saving.py      # Space-Saving Top-K Heavy Hitters
│       └── benchmark_probabilistic.py  # Benchmark comparatif
├── scripts/
│   └── redis_demo_commands.redis  # Commandes redis-cli pures (démo)
├── reports/
│   ├── rapport_A_donnees_ingestion.md
│   ├── rapport_B_modele_requetes.md
│   ├── rapport_C_probabiliste_spikes.md
│   └── rapport_D_performance_distribution.md
├── tests/
│   └── test_engine.py           # Suite de tests (6 tests)
├── docker/
│   ├── Dockerfile
│   └── docker-compose.yml       # Redis + Redis Commander + API
├── requirements.txt
└── README.md
```

---

## Résultats des Benchmarks

### Pipelining Redis
| Mode | Débit | Latence p50 | Accélération |
|---|---|---|---|
| Sans pipelining | 2 351 art/s | 34.6 ms | — |
| Avec pipelining (batch=1000) | 3 491 art/s | 23.3 ms | **×1.5** |

### Structures Probabilistes vs Exactes
| Structure | Gain Mémoire | Précision |
|---|---|---|
| HyperLogLog | ÷18× | 0.38% erreur |
| Count-Min Sketch | ÷12.6× | MAE: 2.1 vues |
| Space-Saving (Top-20) | ÷71× | 90% précision |
| Bloom Filter | ÷57.8× | FPR: 1.24% |
