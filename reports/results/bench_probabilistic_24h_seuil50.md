# Structures probabilistes vs exact (dumps Wikimedia réels)

_Mesures réelles générées automatiquement par le benchmark. Ne pas modifier à la main._

- **date_utc** : 2026-11-29 15:37:48
- **python** : 3.14.7
- **platform** : Windows-11-10.0.26300-SP0
- **cpu_count** : 16
- **dumps** : pageviews-20261117-000000.gz, pageviews-20261117-010000.gz, pageviews-20261117-020000.gz, pageviews-20261117-030000.gz, pageviews-20261117-040000.gz, pageviews-20261117-050000.gz, pageviews-20261117-060000.gz, pageviews-20261117-070000.gz, pageviews-20261117-080000.gz, pageviews-20261117-090000.gz, pageviews-20261117-100000.gz, pageviews-20261117-110000.gz, pageviews-20261117-120000.gz, pageviews-20261117-130000.gz, pageviews-20261117-140000.gz, pageviews-20261117-150000.gz, pageviews-20261117-160000.gz, pageviews-20261117-170000.gz, pageviews-20261117-180000.gz, pageviews-20261117-190000.gz, pageviews-20261117-200000.gz, pageviews-20261117-210000.gz, pageviews-20261117-220000.gz, pageviews-20261117-230000.gz
- **langue** : en
- **min_views** : 50
- **mises_à_jour_entraînement** : 417670
- **articles_distincts** : 41810

| Structure                               | Mémoire exacte (Python)   | Mémoire structure   | Précision / erreur                    | Gain   |
|-----------------------------------------|---------------------------|---------------------|---------------------------------------|--------|
| HyperLogLog (p=14) - cardinalité        | 4,426.3 Ko                | 16.1 Ko             | erreur 1.26 %                         | ÷275.7 |
| Count-Min Sketch (ε=0.0001) - fréquence | 4,042.7 Ko                | 3,445.0 Ko          | erreur relative moy. top-20 : 0.099 % | ÷1.2   |
| Space-Saving (capacité 1000) - top-20   | 4,042.7 Ko                | 232.6 Ko            | 19/20 articles communs                | ÷17.4  |
| Bloom (FPR cible 1 %) - appartenance    | 4,426.3 Ko                | 48.9 Ko             | FPR mesuré 0.54 % ; faux négatifs 0   | ÷90.5  |

**Redis natif** (mesuré sur le serveur Redis (MEMORY USAGE)) : SET exact = 2,989.3 Ko, HyperLogLog = 14.1 Ko, erreur PFCOUNT = 0.61 %.

_Mémoire Python = sys.getsizeof récursif (chaînes et entiers inclus)._
