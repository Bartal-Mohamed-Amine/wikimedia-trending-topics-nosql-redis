# Projet NoSQL — Trending Topics sur Wikimedia Pageviews avec Redis
## Rapport complet (synthèse des étapes A, B, C, D)

> **Provenance des données.** Le projet traite uniquement les dumps horaires officiels Wikimedia Pageviews
> (<https://dumps.wikimedia.org/other/pageviews/>), téléchargés en local. Il ne génère ni ne simule aucune donnée.
> Les mesures citées viennent de `reports/results/` (générées par les benchmarks et par `--ingest`).
> Les dumps pèsent plusieurs Go : ils ne sont ni dans Git ni sur le Drive.

---

## 1. Objectif et architecture
Classer en quasi temps réel les articles les plus consultés (par langue, sur 1 h et 24 h glissantes), interroger
l'historique d'un article et repérer les pics de trafic, en s'appuyant sur les structures natives de Redis
(STRING, ZSET, HyperLogLog, TTL, pipelining).

```
dumps Wikimedia .gz → downloader → cleaner → ingester → Redis → queries / spike_detector → CLI + API REST
```

## 2. Répartition du travail
| Rôle | Contenu | Rapport |
|---|---|---|
| A — Données et ingestion | téléchargement, nettoyage, rejeu heure par heure, vitesse d'ingestion | `rapport_A_donnees_ingestion.md` |
| B — Modèle et requêtes | clés Redis, Top-K 1 h / 24 h, 12 requêtes, CLI et API, TTL | `rapport_B_modele_requetes.md` |
| C — Pics et probabilistes | détecteur de pics, HLL / Count-Min / Space-Saving / Bloom, budget mémoire | `rapport_C_probabiliste_spikes.md` |
| D — Performance et distribution | protocole de benchmark, variantes, Docker, Git, cluster, CAP | `rapport_D_performance_distribution.md` |

## 3. Étape A — Données et ingestion (résumé)
- Source unique : dumps horaires `pageviews-AAAAMMJJ-HH0000.gz` ; téléchargement avec cache, vérification gzip et
  erreurs explicites, sans repli.
- Nettoyage strict : domaines `xx` / `xx.m` des 4 langues (`en`, `fr`, `es`, `de`), décodage des titres, rejet des pages
  d'accueil, espaces de noms techniques et ressources web, fusion desktop + mobile ; chaque rejet est compté.
- Ingestion chronologique en pipelining ; seuil de stockage `MIN_VIEWS_PER_HOUR` (les totaux et le HyperLogLog portent
  sur toutes les pages nettoyées). Mesures : `ingestion_summary.md`, `bench_ingestion.md`.

## 4. Étape B — Modèle et requêtes (résumé)
- Un classement ZSET par langue et par heure, un ZSET global, un agrégat 24 h par `ZUNIONSTORE`, des compteurs STRING avec
  TTL de 48 h, un HyperLogLog par langue et par heure.
- 12 requêtes (Top-K, vues exactes, historique, comparaison, répartition par langue, rang, cardinalité, volatilité,
  plage de vues) ; CLI et API REST. Mesures : `bench_queries.md`.
- Alternatives écartées : HASH seul, ZSET sans découpage horaire, `INCR` seul, bases documentaires/colonnes (analyse
  qualitative ; seule la variante HASH a été mesurée : `bench_variants.md`).

## 5. Étape C — Pics et structures probabilistes (résumé)
- Détecteur : ratio ≥ 3 et z-score ≥ 3 par rapport à la moyenne des heures réellement ingérées (≥ 6 h requises),
  vues ≥ 100 ; sévérité `⌊log₂(ratio)⌋` bornée à 1–5 (5 à partir d'un facteur 32). Aucun pic n'est injecté.
- Structures évaluées sur les vrais enregistrements : HyperLogLog, Count-Min Sketch, Space-Saving, filtre de Bloom,
  plus HyperLogLog natif Redis. Mesures : `bench_probabilistic.md`.

## 6. Étape D — Performance et distribution (résumé)
- Benchmarks sur un vrai Redis, base dédiée n° 15, résultats horodatés avec la version de Redis et la machine.
- Docker : Redis 7.4.12 + Redis Commander + API ; `maxmemory 3gb`, `noeviction`, persistance désactivée (données
  reconstruites depuis les dumps).
- Cluster : les slots de `{en}`, `{fr}`, `{es}`, `{de}` (14 775, 16 217, 14 891, 15 341, vérifiés avec `CLUSTER KEYSLOT`)
  tombent tous dans la dernière plage d'un cluster à 3 maîtres : le hash tag par langue ne répartit pas la charge.
- Réplication asynchrone : Redis Cluster ne garantit pas de cohérence forte ; acceptable ici car les données se
  reconstruisent depuis les dumps.

## 7. Limites et honnêteté des résultats
- Les tests unitaires utilisent de minuscules fixtures au format de dump (et `fakeredis`) ; elles ne servent jamais de
  résultat. Les benchmarks exigent de vrais dumps et un vrai Redis.
- Le seuil de stockage rend le Top-K exact seulement au-dessus de ce seuil.
- Les seuils de détection de pics sont empiriques ; la qualité des détections se juge à la main face à l'actualité.
- Les structures probabilistes sont des implémentations Python pédagogiques (hors HyperLogLog natif).
- Le cluster n'a pas été déployé à plusieurs nœuds ; l'analyse de distribution est théorique et vérifiée sur les slots.

## 8. Reproduire
```bash
docker compose -f docker/docker-compose.yml up -d redis redis-commander
pip install -r requirements.txt
python -m src.cli --download --start AAAA-MM-JJTHH --hours N
python -m src.cli --ingest
python -m src.benchmark.bench_ingestion && python -m src.benchmark.bench_variants \
  && python -m src.benchmark.bench_queries && python -m src.probabilistic.benchmark_probabilistic
python -m pytest tests/ -v
```
