# Trending-Topics Engine — Wikimedia Pageviews + Redis (NoSQL clé-valeur)

Moteur de classement et de détection de tendances sur les **dumps horaires officiels Wikimedia Pageviews**
(<https://dumps.wikimedia.org/other/pageviews/>), stockés dans **Redis**.

> **Toutes les données sont réelles.** Le projet ne génère, ne simule et n'injecte aucune donnée.
> Si un dump est introuvable ou injoignable, le téléchargeur s'arrête avec une erreur explicite : il ne
> bascule jamais sur des données fabriquées.

---

## ⚠️ Les dumps ne sont PAS dans le dépôt (ni sur le Drive)

Chaque fichier horaire (`pageviews-AAAAMMJJ-HH0000.gz`) pèse typiquement plusieurs dizaines de Mo ; quelques jours
de données représentent plusieurs Go. Ils sont exclus de Git (`.gitignore` : `*.gz`, `data/raw/`, `data/processed/`)
et de l'image Docker (`.dockerignore`). **Ne les déposez pas sur le Drive partagé** : chaque membre de l'équipe
les télécharge en local avec la commande de l'étape 3.

---

## Architecture

```
dumps.wikimedia.org (.gz horaires)
  → data/downloader.py   téléchargement + vérification gzip + cache dans data/raw/
  → data/cleaner.py      projets ciblés (en/fr/es/de + .m), décodage des titres, rejet des pages techniques, fusion desktop+mobile
  → src/ingester.py      écriture Redis heure par heure, dans l'ordre chronologique (pipelining)
  → Redis                STRING / ZSET / HYPERLOGLOG / LIST / SET avec TTL
  → src/queries.py       12 requêtes ; src/spike_detector.py : détection de pics
  → CLI (src/cli.py)  +  API REST (src/api.py)
```

| Structure Redis | Commandes | Usage |
|---|---|---|
| `STRING` | `SET … EX` / `GET` | Vues exactes par article, langue et heure (TTL 48 h) ; totaux par langue (TTL 7 j) |
| `ZSET` | `ZADD` / `ZRANGE … REV` / `ZREVRANK` / `ZRANGEBYSCORE` | Classement horaire par langue et global (TTL 48 h) |
| `ZSET` | `ZUNIONSTORE` | Agrégat glissant 24 h par langue (TTL 7 j) |
| `HYPERLOGLOG` | `PFADD` / `PFCOUNT` | Nombre d'articles distincts de l'heure (TTL 48 h) |
| `LIST` / `SET` | `RPUSH` / `SADD` | Métadonnées : heures ingérées, langues |

Détail des clés : `src/models.py` et `reports/rapport_B_modele_requetes.md`.

---

## Prérequis

- Python 3.11+
- Un **vrai serveur Redis** (Docker Desktop recommandé). Il n'y a plus de repli silencieux sur un émulateur :
  les mesures de latence/débit/mémoire n'auraient aucun sens dessus.
- Accès Internet à `dumps.wikimedia.org` et de l'espace disque pour les dumps.

---

## Installation et lancement

### 1. Démarrer Redis

```bash
docker compose -f docker/docker-compose.yml up -d redis redis-commander
```
Redis Commander (interface web) : <http://localhost:8081>

### 2. Installer les dépendances Python

```bash
pip install -r requirements.txt
```

### 3. Télécharger de vrais dumps Wikimedia (en local)

```bash
python -m src.cli --download --start AAAA-MM-JJTHH --hours N
# exemple : 26 heures consécutives à partir du 17 novembre 2026 à 00h UTC
python -m src.cli --download --start 2026-11-17T00 --hours 26
```
- `--start` est une heure **UTC**. Choisissez une période **déjà publiée** : un dump récent peut ne pas
  encore être disponible (erreur HTTP 404 explicite dans ce cas).
- Pour les benchmarks et la détection de pics, prévoyez **au moins 26 heures consécutives**
  (le détecteur exige 6 h d'historique ; le Top-24 h et les benchmarks sont plus parlants avec ≥ 24 h).
  Le sujet demande 3 à 7 jours : `--hours 72` à `--hours 168`.
- Les fichiers déjà téléchargés sont réutilisés : relancer la même commande reprend là où elle s'est arrêtée.
- Un fichier n'est enregistré dans `data/raw/` qu'après téléchargement complet **et** lecture gzip réussie.

### 4. Ingérer dans Redis

```bash
python -m src.cli --ingest
```
Écrit aussi `reports/results/ingestion_summary.md` (lignes lues, rejetées par catégorie, débit : **mesures réelles**
pour le rapport A). Seuil de stockage par page : `--min-views` (défaut : 50 vues dans l'heure, voir *Choix de conception*).

### 5. Interroger

```bash
python -m src.cli --top 10 --lang en        # Top-10 de la dernière heure
python -m src.cli --top24h 10 --lang fr     # Top-10 sur 24 h glissantes
python -m src.cli --spikes --lang en        # pics de trafic
python -m src.cli --market-share            # répartition du trafic par langue
python -m src.cli --article Python_(programming_language) --lang en
python demo.py --no-ingest                  # démonstration complète sur ce qui est dans Redis
```

### 6. API REST

```bash
uvicorn src.api:app --reload      # documentation : http://localhost:8000/docs
```
`GET /api/top-k/{lang}` · `/api/top-k-24h/{lang}` · `/api/top-k-global` · `/api/article/{lang}/{article}` ·
`/api/spikes/{lang}` · `/api/market-share` · `/api/health`

### 7. Requêtes `redis-cli` (lecture seule)

Voir `scripts/redis_demo_commands.redis` : il ne contient que des lectures sur les données déjà ingérées
(instructions d'utilisation en tête de fichier).

---

## Benchmarks (dumps réels + vrai Redis requis)

Chaque benchmark écrit ses mesures dans `reports/results/*.md|json` (avec version de Redis, machine, fichiers utilisés).
Ils utilisent la **base Redis n° 15** (`REDIS_BENCH_DB`) : leur `FLUSHDB` ne touche pas vos données (base 0).

```bash
python -m src.benchmark.bench_ingestion --hours 3          # sans vs avec pipelining
python -m src.benchmark.bench_variants --max-records 50000 # STRING par article vs HASH par heure
python -m src.benchmark.bench_queries --lang en            # latence des 12 requêtes (après --ingest)
python -m src.probabilistic.benchmark_probabilistic --hours 3 --lang en
```
Les durées dépendent du volume réel des dumps (millions de lignes par heure) ; réduisez `--hours` / `--max-records` au besoin.

---

## Tests

```bash
python -m pytest tests/ -v
```
- Les tests unitaires utilisent de **minuscules fixtures écrites à la main au format exact d'un dump**
  (`<domaine> <titre> <vues> <octets>`) et `fakeredis` comme double de test. Ce ne sont pas des données de trafic
  et elles ne servent jamais à produire des résultats de rapport.
- Deux tests d'intégration lisent de **vrais dumps** s'ils sont présents dans `data/raw/` ; sinon ils sont ignorés
  (« skipped »), jamais simulés.
- Un test vérifie qu'aucun code de génération de données ne subsiste (`dataset_generator`, `force_synthetic`, …).

---

## Configuration (variables d'environnement)

| Variable | Défaut | Rôle |
|---|---|---|
| `REDIS_HOST` / `REDIS_PORT` / `REDIS_DB` / `REDIS_PASSWORD` | `localhost` / `6379` / `0` / — | Connexion Redis |
| `REDIS_BENCH_DB` | `15` | Base dédiée aux benchmarks (effacée à chaque benchmark) |
| `MIN_VIEWS_PER_HOUR` | `50` | Vues minimales dans l'heure pour stocker une page |
| `WIKIMEDIA_DUMPS_URL` | `https://dumps.wikimedia.org/other/pageviews` | Racine des dumps |
| `WIKIMEDIA_USER_AGENT` | identifie le projet | User-Agent des téléchargements |
| `WIKIMEDIA_TIMEOUT` | `60` | Délai réseau (s) |

Seuils de détection de pics, TTL et langues : `src/config.py`.

---

## Choix de conception à connaître

- **Seuil `MIN_VIEWS_PER_HOUR`** : un dump horaire réel contient des millions de lignes ; seules les pages atteignant
  le seuil ont leurs clés (`STRING`, `ZSET`). Les **totaux par langue** et le **HyperLogLog** couvrent *toutes* les pages
  nettoyées. Un Top-K est donc exact tant que K reste au-dessus du seuil.
- **Nettoyage** : seuls les codes de domaine `xx` et `xx.m` des langues ciblées sont conservés (les autres projets,
  p. ex. Wikibooks `en.b`, sont rejetés) ; desktop et mobile sont additionnés.
- **Détecteur de pics** : la baseline n'utilise que les heures réellement ingérées (une heure absente n'est pas comptée
  comme 0) et exige 6 h d'historique ; sinon il ne rend aucun verdict. Les pics affichés sont ceux des données.
- **Mémoire Redis** (`docker-compose.yml`) : Redis 7.4.12, `--maxmemory 3gb`, `--maxmemory-policy noeviction`, persistance
  désactivée. 7 jours avec le seuil de 50 vues occupent 1,86 Go. `noeviction` refuse les écritures quand la mémoire est
  pleine au lieu d'effacer des clés en silence (`volatile-ttl` en 2 Go perdait des heures entières). Un redémarrage du
  conteneur vide Redis : relancer `--ingest`.

---

## Structure du projet

```
├── data/
│   ├── downloader.py            # téléchargement des dumps réels (cache, vérification gzip, erreurs explicites)
│   ├── cleaner.py               # nettoyage des lignes de dump + compteurs de rejet
│   ├── raw/                     # dumps .gz téléchargés (ignoré par Git)
│   └── processed/               # réservé (ignoré par Git)
├── src/
│   ├── config.py · models.py · redis_client.py
│   ├── ingester.py · queries.py · spike_detector.py
│   ├── cli.py · api.py
│   ├── benchmark/               # bench_ingestion · bench_queries · bench_variants · common
│   └── probabilistic/           # HyperLogLog · Count-Min Sketch · Bloom · Space-Saving · benchmark
├── scripts/redis_demo_commands.redis   # requêtes redis-cli en lecture seule
├── reports/                     # rapports A à D + rapport complet ; results/ = mesures générées par les benchmarks
├── tests/test_engine.py
├── docker/ (Dockerfile, docker-compose.yml) · .dockerignore · .gitignore
├── demo.py · lancer.bat (menu Windows) · requirements.txt
```

## Résultats

Aucun résultat chiffré n'est écrit à la main dans ce dépôt. Les mesures proviennent de `reports/results/`, générées par
les commandes ci-dessus sur vos dumps réels ; les rapports expliquent la méthode et renvoient vers ces fichiers.
