# Analyse des pics sur la période ingérée (dumps Wikimedia réels)

_Mesures réelles générées automatiquement par le benchmark. Ne pas modifier à la main._

- **date_utc** : 2026-11-29 15:48:17
- **python** : 3.14.7
- **platform** : Windows-11-10.0.26300-SP0
- **cpu_count** : 16
- **redis_version** : 7.4.12
- **redis_mode** : standalone
- **redis_host_os** : Linux 6.6.87.2-microsoft-standard-WSL2 x86_64
- **heures_analysées** : 168
- **première_heure** : 2026-11-17T00
- **dernière_heure** : 2026-11-23T23
- **langues** : en, fr, es, de
- **seuil_ratio** : 3.0
- **seuil_z** : 3.0
- **vues_min_pic** : 100
- **historique_min_h** : 6
- **heures_sans_verdict** : 6
- **durée_analyse_s** : 27.5

## Pics par langue et sensibilité au seuil de ratio

| Langue   |   Pics (ratio≥3, z≥3) |   Pics / heure |   ratio≥3 |   ratio≥5 |   ratio≥10 | Baseline stockée < 1   |
|----------|-----------------------|----------------|-----------|-----------|------------|------------------------|
| en       |                  1260 |           7.5  |      1260 |      1114 |        884 | 62 (5 %)               |
| fr       |                  2246 |          13.37 |      2246 |      2095 |       1814 | 556 (25 %)             |
| es       |                  1847 |          10.99 |      1847 |      1691 |       1451 | 437 (24 %)             |
| de       |                  2533 |          15.08 |      2533 |      2368 |       2037 | 555 (22 %)             |

## Répartition des sévérités

|   Sévérité |   Pics | Part   |
|------------|--------|--------|
|          1 |    347 | 4.4 %  |
|          2 |    970 | 12.3 % |
|          3 |   1454 | 18.4 % |
|          4 |   1551 | 19.7 % |
|          5 |   3564 | 45.2 % |

## Articles le plus souvent en pic (top 15)

| Langue   | Article                               |   Heures en pic |
|----------|---------------------------------------|-----------------|
| en       | privacy policy                        |              12 |
| es       | María Casado Paredes                  |              10 |
| de       | Olli Dittrich                         |              10 |
| fr       | Givry (Bastogne)                      |               9 |
| en       | XXX (Kendrick Lamar song)             |               9 |
| es       | Carlos Alcaraz                        |               9 |
| fr       | Affaire Michel Zecler                 |               9 |
| es       | Alerta roja                           |               9 |
| fr       | General Sherman (arbre)               |               8 |
| en       | XXX (soundtrack)                      |               8 |
| en       | 2027 AFC U-17 Asian Cup qualification |               8 |
| es       | Oskar Matute                          |               8 |
| fr       | Affaire des Avions renifleurs         |               8 |
| fr       | Hunger Games (série de films)         |               8 |
| en       | John Madden                           |               8 |

## Pic le plus fort de chaque jour

| Heure         | Langue   | Article                                    |   Vues |   Moyenne | Ratio    |        Z |   Sév. |
|---------------|----------|--------------------------------------------|--------|-----------|----------|----------|--------|
| 2026-11-17T18 | de       | Nikita Andrejewitsch Wolodin               |  15849 |       7.9 | x1584.9  |   483.55 |      5 |
| 2026-11-17T13 | en       | Chisako Kakehi                             |   9551 |       6.4 | x955.1   |   431.39 |      5 |
| 2026-11-17T22 | es       | Estopa (banda)                             |   6961 |       5.3 | x696.1   |   287.68 |      5 |
| 2026-11-17T20 | fr       | Régine                                     |   5674 |       7.8 | x567.4   |   166.59 |      5 |
| 2026-11-18T18 | de       | Woolworth Building                         |  21984 |       0   | x2198.4  | 10987    |      5 |
| 2026-11-18T21 | en       | Jeff Stelling                              |  16084 |      32   | x502.62  |   235.9  |      5 |
| 2026-11-18T01 | es       | Mariano Troilo                             |  10638 |       6.4 | x1063.8  |   347.62 |      5 |
| 2026-11-18T20 | fr       | Camille Lellouche                          |   9093 |       3.3 | x909.3   |   568.18 |      5 |
| 2026-11-19T21 | de       | Anton Piëch                                |   8186 |       0   | x818.6   |  4088    |      5 |
| 2026-11-19T02 | en       | Ken McElroy                                |   7986 |       7.4 | x798.6   |   224.24 |      5 |
| 2026-11-19T19 | es       | José María Carrascal                       |   6906 |       4.2 | x690.6   |   338.33 |      5 |
| 2026-11-19T19 | fr       | Cézallier                                  |   3733 |       0   | x373.3   |  1861.5  |      5 |
| 2026-11-20T22 | de       | Andrea Wulf                                |  11728 |       0   | x1172.8  |  5859    |      5 |
| 2026-11-20T04 | en       | V Spehar                                   |   9205 |       0   | x920.5   |  4597.5  |      5 |
| 2026-11-20T20 | es       | Adrián Lastra                              |   5781 |       0   | x578.1   |  2885.5  |      5 |
| 2026-11-20T21 | fr       | Jairo (chanteur)                           |  20660 |      10.6 | x1952.13 |   663.16 |      5 |
| 2026-11-21T21 | de       | Heinz Rudolf Kunze                         |  13293 |       0   | x1329.3  |  6641.5  |      5 |
| 2026-11-21T19 | en       | Abby Cook (television presenter)           |  10834 |       0   | x1083.4  |  5412    |      5 |
| 2026-11-21T21 | es       | Jesús de Miguel Alameda                    |  15639 |      22.4 | x697.65  |   464.4  |      5 |
| 2026-11-21T21 | fr       | Federico Martín Aramburú                   |  19271 |      13.8 | x1397.29 |   345.32 |      5 |
| 2026-11-22T19 | de       | Hutterer                                   |   4770 |       2.6 | x477.0   |   384.2  |      5 |
| 2026-11-22T16 | en       | Tom Jackson (American football, born 1951) |  60847 |       0   | x6084.7  | 30418.5  |      5 |
| 2026-11-22T22 | es       | Elvira Lindo                               |   7977 |       0   | x797.7   |  3983.5  |      5 |
| 2026-11-22T20 | fr       | Clémentine Célarié                         |  26034 |       0   | x2603.4  | 13012    |      5 |
| 2026-11-23T18 | de       | Neume                                      |   6143 |       0   | x614.3   |  3066.5  |      5 |
| 2026-11-23T04 | en       | Daniela Villarreal                         |  10995 |       5.7 | x1099.5  |   401.26 |      5 |
| 2026-11-23T20 | es       | Arancha del Sol                            |   3624 |       0   | x362.4   |  1807    |      5 |
| 2026-11-23T20 | fr       | Sébastien Lecornu                          |   4966 |       8.4 | x496.6   |   217.63 |      5 |

_« Baseline stockée < 1 » : l'article était presque toujours sous le seuil de stockage (--min-views) avant son pic ; ses heures calmes comptent pour 0 et le ratio est calculé contre le plancher de 10 vues. Ces ratios sont donc surévalués._
