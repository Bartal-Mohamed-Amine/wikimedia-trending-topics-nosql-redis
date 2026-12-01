# Rapport D — Performance, distribution et intégration
## Trending-Topics Engine — Wikimedia Pageviews + Redis

**Responsable : DINA EL KETTANI** · Mise à jour de la configuration et des chiffres mesurés : **OULA EL-LAABI**

> Données : dumps horaires officiels Wikimedia du 17 au 23/11/2026, 4 langues, seuil de 50 vues (rapport A). Les mesures
> sont produites par les benchmarks sur un **vrai serveur Redis 7.4.12** et écrites dans `reports/results/`.

---

## 1. Protocole de benchmark

| Élément | Choix |
|---|---|
| Données | dumps réels déjà téléchargés (`data/raw/`), nettoyés comme à l'ingestion |
| Serveur | Redis 7.4.12 réel (Docker sous WSL2) ; **pas d'émulateur** : `fakeredis` ne sert qu'aux tests unitaires |
| Configuration | `maxmemory 3gb`, `maxmemory-policy noeviction`, persistance désactivée (section 4) |
| Isolation | base n° 15 (`REDIS_BENCH_DB`) pour tout benchmark qui fait `FLUSHDB` : les 7 jours chargés en base 0 ne sont jamais effacés |
| Latence | `time.perf_counter()` autour de chaque opération ; p50, p95, p99 |
| Débit | opérations (ou pages) / temps mesuré |
| Mémoire | `INFO memory → used_memory` (différence avant/après) et `MEMORY USAGE` par clé |
| Reproductibilité | chaque fichier de résultats contient la date, les versions de Python et de Redis, le système, les dumps utilisés et les paramètres |

![Configuration du Redis utilisé pour toutes les mesures](figures/captures/06_config_redis.png)

Limites à citer : client Python sous Windows et Redis dans Docker sous WSL sur la même machine ; une seule exécution par
benchmark (la variance n'est pas estimée) ; p95/p99 peu significatifs avec peu de fichiers.

| Benchmark | Commande | Résultats | Rapport |
|---|---|---|---|
| Ingestion sans/avec pipelining | `python -m src.benchmark.bench_ingestion --hours 3 --min-views 50` | `bench_ingestion.md` | A |
| Variantes de conception | `python -m src.benchmark.bench_variants --min-views 50` | `bench_variants.md` | B, D |
| Requêtes (12 + pics) | `python -m src.benchmark.bench_queries --lang en --iterations 200` | `bench_queries.md` | B |
| Structures probabilistes | `python -m src.probabilistic.benchmark_probabilistic --hours 168 --lang en --min-views 50` | `bench_probabilistic.md` | C |

---

## 2. Ingestion : sans vs avec pipelining

Mêmes 3 dumps (17/11, 0h à 2h), mêmes 73 104 commandes ; seul le mode d'envoi change. Les deux modes écrivent des données
identiques (66 611 pages, 66 653 clés ; un test automatique compare aussi toutes les clés, valeurs et TTL).

| Mode | Temps Redis | Pages/s | Commandes/s | Mémoire ajoutée |
|---|---:|---:|---:|---:|
| Sans pipelining | 303,7 s | 219 | 241 | 22,4 Mo |
| Avec pipelining | 7,2 s | 9 316 | 10 224 | 22,9 Mo |

![Benchmark d'ingestion sans et avec pipelining](figures/captures/05_bench_ingestion.png)

**Gain : ×42,5.** Sans pipelining, chaque commande attend la réponse avant d'envoyer la suivante, soit environ 4,2 ms par
aller-retour (Python sous Windows → WSL → Docker). Le pipelining ne paie ce délai qu'une fois par lot de 1 000. Le gain
croît avec la latence : il serait plus faible avec client et serveur sur la même machine Linux, plus fort vers un Redis
distant. Sur l'ingestion complète des 7 jours, une heure de dump demande en médiane 12,0 s de nettoyage Python et
seulement 3,1 s d'écriture Redis : une fois le pipelining en place, **le goulot d'étranglement est le client, pas Redis**.

---

## 3. Deux variantes de conception

| | V1 — STRING par article + ZSET (retenue) | V2 — HASH par (langue, heure) + ZSET |
|---|---|---|
| Écriture | `SET` + `ZADD` par article | `HSET` + `ZADD` par article |
| Lecture d'un article | `GET` | `HGET` |
| TTL | par article | par hash entier (par champ avec `HEXPIRE`, disponible en Redis 7.4) |
| Top-K | ZSET (identique) | ZSET (identique) |

Mesures sur un dump réel complet (`pageviews-20261117-000000.gz`, 22 586 enregistrements au-dessus de 50 vues),
dans la base de test n° 15, 2 000 lectures tirées au hasard (graine fixe) :

![Benchmark des deux variantes](figures/captures/07_bench_variantes.png)

| Critère | V1 | V2 |
|---|---:|---:|
| Débit d'écriture (ops/s) | 150 533 | 184 763 |
| Lecture p50 / p95 / p99 (ms) | 0,255 / 0,363 / 0,484 | 0,264 / 0,378 / 0,505 |
| Nombre de clés | 22 590 | 8 |
| Mémoire Redis | 4,2 Mo | 4,0 Mo |

**Deux exécutions, deux conclusions sur la vitesse.** Le rapport B avait mesuré, sur le même dump, une écriture identique
(148 948 contre 147 413 ops/s) et une lecture V2 nettement plus lente au p95 (0,832 contre 0,454 ms). Ici, V2 écrit
23 % plus vite et les lectures sont équivalentes. Avec une seule exécution par variante, **les écarts de vitesse sont
dans le bruit de mesure** (latence Windows → WSL → Docker, charge de la machine). Seuls deux résultats sont stables
d'une exécution à l'autre : **V2 divise le nombre de clés par environ 2 800** et consomme un peu moins de mémoire.

**Décision.** La vitesse ne départage pas les variantes ; le choix se fait sur le modèle. V1 est retenue parce qu'elle
donne **une clé, donc un TTL et une adresse, par article** : lecture directe par `GET`, expiration native sans gestion
par champ, et chaque compteur peut être inspecté ou supprimé seul. V2 deviendrait préférable si le nombre de clés
devenait le facteur limitant (par exemple avec un seuil bas, des centaines de milliers d'articles par heure) ;
`HEXPIRE`, disponible depuis Redis 7.4, lèverait alors l'inconvénient du TTL par hash. Pour départager la vitesse, il
faudrait répéter le benchmark (au moins 5 exécutions) et comparer les moyennes.

---

## 4. Intégration : Docker, Git, reproduction

### Docker (`docker/docker-compose.yml`)
| Service | Image | Rôle |
|---|---|---|
| `redis` | `redis:7.4.12-alpine` (version figée) | Redis, `--maxmemory 3gb`, `--maxmemory-policy noeviction`, `--save ""`, `--appendonly no` |
| `redis-commander` | `rediscommander/redis-commander` | Visualisation des clés (port 8081) |
| `api` | construit depuis `docker/Dockerfile` | API REST (port 8000), `REDIS_HOST=redis` |

**Pourquoi 3 Go et noeviction.** La configuration d'origine (2 Go, `volatile-ttl`) laissait Redis **effacer des clés
sans prévenir** dès la 13e heure d'ingestion avec le seuil de 5 vues : le Top-24 h et les moyennes des pics lisaient alors
des heures disparues comme des zéros. Avec le seuil de 50 vues, les 7 jours occupent **1,86 Go** (pic 2,08 Go,
3 296 621 clés, 0 éviction). `noeviction` fait **refuser** l'écriture quand la mémoire est pleine : une erreur visible
plutôt qu'un résultat faux.

**Pourquoi pas de persistance.** Les données se reconstruisent depuis les dumps en cache (`data/raw/`) en environ une
heure, et les instantanés RDB d'un jeu de près de 2 Go ralentissent l'ingestion. Contrepartie : un redémarrage du
conteneur vide Redis. En production temps réel, on activerait l'AOF (`appendfsync everysec`, environ 1 s de perte
maximale).

- Aucun module Redis Stack n'est nécessaire : le HyperLogLog est natif, les autres structures probabilistes sont en Python.
- L'API ne lit que les données déjà ingérées ; l'ingestion se lance depuis l'hôte (`python -m src.cli --ingest`).
- Sous Windows avec Docker installé dans WSL, préfixer les commandes `docker` par `wsl -e`.

### Git et données
`.gitignore` exclut `*.gz`, `data/raw/`, `data/processed/` ; `.dockerignore` les exclut de l'image. Les dumps ne sont ni
versionnés ni partagés : chacun les télécharge (`--download`). Les résultats de benchmark (`reports/results/`) et les
captures (`reports/figures/captures/`) sont versionnés.

### Reproduction
README : Redis → dépendances → `--download` → `--ingest` (seuil par défaut : 50) → requêtes et benchmarks.
`python -m pytest tests/ -v` : 27 tests (fixtures au format des dumps + `fakeredis`, plus des tests sur dumps réels s'ils
sont présents), tous réussis avec la configuration finale :

![Tests unitaires](figures/captures/09_tests.png)

---

## 5. Fonctionnement en cluster Redis

### 5.1 Sharding
Redis Cluster répartit les clés sur **16 384 slots** : `slot = CRC16(clé ou hash tag) mod 16384`. Nos clés contiennent
`{lang}` : toutes les clés d'une langue ont le même slot, ce qui permet `ZUNIONSTORE` et les pipelines multi-clés sur une
langue sans erreur `CROSSSLOT`. Slots **vérifiés avec CLUSTER KEYSLOT** :

| Langue | Slot de `{lang}` |
|---|---|
| `en` | 14 775 |
| `fr` | 16 217 |
| `es` | 14 891 |
| `de` | 15 341 |
| ZSET global (`wiki:zset:hourly:global:<HEURE>`, sans hash tag) | dépend de l'heure (ex. 3 234 pour `2026-11-17T14`) |

![CLUSTER KEYSLOT sur un nœud Redis 7.4.12 en mode cluster](figures/captures/08_cluster_keyslot.png)

Les deux dernières lignes de la figure montrent qu'une clé de classement et une clé de compteur anglaises tombent sur le
**même slot que {en}** (14 775) : seul le texte entre accolades compte.

**Conséquence importante.** Avec 3 maîtres à plages égales (0–5460, 5461–10922, 10923–16383), les quatre langues tombent
dans la **dernière plage** : elles sont sur le même maître, et les deux autres ne portent que les clés globales et méta.
De plus, l'anglais pèse **75 à 87 % du trafic** selon l'heure : même avec des slots mieux répartis, le maître qui porte
`{en}` recevrait l'essentiel des écritures. C'est un **point chaud**. Pistes : hash tag par `(langue, heure)` (le
`ZUNIONSTORE` 24 h devient alors multi-slot et doit être fait côté client), ou découper l'anglais en sous-groupes.
Non testé sur un vrai cluster multi-nœuds (un seul nœud en mode cluster a servi à vérifier les slots).

### 5.2 Réplication
Réplication **asynchrone** maître → réplicas ; un réplica est promu si son maître est jugé en panne. Le délai de
détection dépend de `cluster-node-timeout` (15 000 ms par défaut). Configuration minimale usuelle : 3 maîtres
+ 3 réplicas. Aucun cluster de ce type n'est déployé par `docker-compose.yml` (une seule instance).

### 5.3 Persistance
| Mode | Garantie | Dans ce projet |
|---|---|---|
| RDB (`--save <s> <n>`) | instantané périodique ; perte possible depuis le dernier instantané | désactivé |
| AOF (`--appendonly yes --appendfsync everysec`) | perte maximale d'environ 1 s d'écritures en cas de crash | désactivé |

Les deux sont désactivés : la source de vérité est le jeu de dumps Wikimedia, pas Redis. Redis sert ici de **cache de
calcul reconstructible**.

### 5.4 Cohérence et théorème CAP
Redis Cluster **n'offre pas de cohérence forte** : la réplication étant asynchrone, une écriture acquittée peut être perdue
si le maître tombe avant de l'avoir transmise à un réplica. En cas de partition, le côté qui ne contient pas la majorité
des maîtres cesse d'accepter des écritures après `cluster-node-timeout` (comportement de type CP côté minoritaire), mais
des écritures acquittées peuvent malgré tout être perdues côté majoritaire lors d'un basculement : on ne peut donc pas le
classer simplement « CP ». Pour ce projet (compteurs recalculables depuis les dumps, avec TTL), cette cohérence éventuelle
est acceptable.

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
primitives. Contrepartie : tout est en mémoire, d'où le seuil de 50 vues, les TTL et la limite de 3 Go en `noeviction`.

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
