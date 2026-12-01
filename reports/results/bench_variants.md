# Comparaison des variantes de conception (dump Wikimedia réel)

_Mesures réelles générées automatiquement par le benchmark. Ne pas modifier à la main._

- **date_utc** : 2026-12-01 11:13:27
- **python** : 3.14.7
- **platform** : Windows-11-10.0.26300-SP0
- **cpu_count** : 16
- **redis_version** : 7.4.12
- **redis_mode** : standalone
- **redis_host_os** : Linux 6.6.87.2-microsoft-standard-WSL2 x86_64
- **dump** : pageviews-20261117-000000.gz
- **enregistrements** : 22586
- **min_views** : 50
- **lectures_mesurées** : 2000
- **seed_tirage_des_clés_lues** : 20261124
- **redis_db** : 15

| Variante                       |   Écriture (ops/s) |   Lecture p50 (ms) |   p95 (ms) |   p99 (ms) |   Clés |   Mémoire Redis (Mo) |
|--------------------------------|--------------------|--------------------|------------|------------|--------|----------------------|
| V1 - STRING par article + ZSET |            150,533 |              0.255 |      0.363 |      0.484 | 22,590 |                  4.2 |
| V2 - HASH par heure + ZSET     |            184,763 |              0.264 |      0.378 |      0.505 |      8 |                  4   |
