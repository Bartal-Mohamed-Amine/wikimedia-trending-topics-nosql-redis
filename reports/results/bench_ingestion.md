# Benchmark d'ingestion (dumps Wikimedia réels)

_Mesures réelles générées automatiquement par le benchmark. Ne pas modifier à la main._

- **date_utc** : 2026-12-01 10:26:00
- **python** : 3.14.7
- **platform** : Windows-11-10.0.26300-SP0
- **cpu_count** : 16
- **redis_version** : 7.4.12
- **redis_mode** : standalone
- **redis_host_os** : Linux 6.6.87.2-microsoft-standard-WSL2 x86_64
- **dumps** : pageviews-20261117-000000.gz, pageviews-20261117-010000.gz, pageviews-20261117-020000.gz
- **min_views** : 50
- **redis_db** : 15

| Mode                           |   Pages stockées |   Commandes | Temps Redis   |   Pages/s |   Cmd/s | p50 / fichier   | p95 / fichier   | Δ mémoire Redis   |   Clés |
|--------------------------------|------------------|-------------|---------------|-----------|---------|-----------------|-----------------|-------------------|--------|
| Sans pipelining (unitaire)     |           66,611 |      73,104 | 303.73 s      |       219 |     241 | 99.39 s         | 107.39 s        | 22.4 Mo           | 66,653 |
| Avec pipelining (lots de 1000) |           66,611 |      73,104 | 7.15 s        |     9,316 |  10,224 | 2.39 s          | 2.46 s          | 22.9 Mo           | 66,653 |

**Accélération du pipelining (pages/s) : x42.48**

_Le gain dépend de la latence réseau vers Redis : sur localhost il est plus faible que sur un Redis distant. p95 sur peu de fichiers = valeur proche du maximum._
