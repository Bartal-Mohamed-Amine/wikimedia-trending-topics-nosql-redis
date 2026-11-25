# Rapport A — Données et Ingestion
## Trending-Topics Engine — Wikimedia Pageviews + Redis

> **Provenance.** Toutes les données de ce projet sont les dumps horaires **officiels** Wikimedia Pageviews
> (<https://dumps.wikimedia.org/other/pageviews/>), téléchargés en local par `data/downloader.py`.
> Aucune donnée n'est générée ni simulée. Les chiffres de ce rapport proviennent de
> `reports/results/ingestion_summary.md` (écrit par `python -m src.cli --ingest`) ; là où une valeur dépend de votre
> téléchargement, ce rapport donne l'emplacement du chiffre mesuré et non une valeur recopiée.

---

## 1. Description du jeu de données

### Source et format
Un fichier par heure UTC : `https://dumps.wikimedia.org/other/pageviews/AAAA/AAAA-MM/pageviews-AAAAMMJJ-HH0000.gz`.
Chaque ligne, séparée par des espaces :

```
<code_domaine> <titre_de_page> <nombre_de_vues> <octets_transférés>
```
Exemples de codes de domaine : `en` (en.wikipedia), `en.m` (en.wikipedia mobile), `en.b` (Wikibooks), `commons.m`.
Les titres utilisent `_` à la place des espaces et peuvent être encodés en pourcentage (`Caf%C3%A9`).
Le dernier champ n'est pas exploité par le projet.

### Sous-ensemble retenu
| Paramètre | Valeur |
|---|---|
| Langues | 4 Wikipédias : `en`, `fr`, `es`, `de` (`DEFAULT_LANGUAGES`, `src/config.py`) |
| Durée | 3 à 7 jours consécutifs demandés par le sujet ; à fixer avec `--start` et `--hours` (72 à 168 h) |
| Période réellement téléchargée | **à renseigner** : première et dernière heure de `data/raw/` (visibles dans `reports/results/ingestion_summary.md`) |
| Volume | nombre de fichiers, taille et nombre de lignes : colonnes « Taille .gz » et « Lignes lues » de `ingestion_summary.md` |

### Pourquoi ce sous-ensemble
Un dump horaire contient les vues de **tous** les projets Wikimedia ; filtrer 4 langues réduit fortement le volume
tout en gardant des langues à fuseaux horaires et tailles d'audience différents. Plusieurs jours consécutifs sont
nécessaires pour avoir un historique 24 h (Top-24 h, baseline des pics).

### Récupération des données
`python -m src.cli --download --start AAAA-MM-JJTHH --hours N` :
- cache local dans `data/raw/` (les fichiers présents sont réutilisés) ;
- écriture dans un fichier `.part`, vérification de la taille annoncée (`Content-Length`) puis lecture complète gzip
  (contrôle du CRC) avant renommage : un fichier tronqué ou une page d'erreur de proxy n'entre jamais dans `data/raw/` ;
- 3 tentatives sur les erreurs réseau et 5xx ; HTTP 404 → erreur immédiate expliquant que l'heure n'est
  peut-être pas encore publiée ;
- en cas d'échec : `DumpUnavailableError` avec l'URL, la cause et la marche à suivre. **Aucun repli.**

---

## 2. Qualité des données — nettoyage appliqué (`data/cleaner.py`)

| Problème rencontré dans un vrai dump | Traitement |
|---|---|
| Autres projets que Wikipédia (`en.b`, `fr.wikt`, `commons.m`, `en.m.d`…) | Rejet : seuls les codes exacts `xx` et `xx.m` des langues ciblées sont conservés |
| Autres langues (`ja`, `ru`, …) | Rejet |
| Versions mobiles (`en.m`) | Conservées et **additionnées** à la version desktop du même article |
| Titres encodés en pourcentage | Décodage `urllib.parse.unquote` (`Caf%C3%A9` → `Café`) |
| Pages d'accueil (`Main_Page`, `Accueil`, `Portada`, `Hauptseite`…) | Rejet (`DISCARD_TITLES`) |
| Espaces de noms techniques (`Special:`, `Spécial:`, `Talk:`, `User:`, `File:`, `Wikipedia:`, `Category:`, `Template:`, `Help:`…) en 4 langues | Rejet par préfixe insensible à la casse (`SPECIAL_PREFIXES`) |
| Ressources web (`*.php`, `*.png`, `*.css`, `*.ico`…) | Rejet. `.js` est volontairement **non** rejeté : `Node.js`, `Vue.js` sont de vrais articles |
| Lignes mal formées (moins de 3 champs, nombre de vues non entier ou ≤ 0, titre vide) | Rejet, comptées dans « Lignes malformées » |

**Quantification (mesurée).** Pour chaque heure, le nettoyeur compte les lignes lues, conservées et rejetées par
catégorie (`WikimediaCleaner.stats`). Le tableau est écrit par `--ingest` dans `reports/results/ingestion_summary.md`
et doit être recopié dans la version finale du rapport.

**Limites connues.**
- Les titres identiques à une redirection ou une variante de casse restent des clés distinctes (comme chez Wikimedia).
- Des pages non encyclopédiques sans préfixe d'espace de noms (spam, requêtes inexistantes) peuvent subsister.

---

## 3. Pipeline d'ingestion (`src/ingester.py`)

```
data/raw/pageviews-*.gz  →  tri chronologique (horodatage du nom de fichier)
   → lecture gzip en flux + nettoyage + agrégation (langue, article) → vues
   → totaux par langue et HyperLogLog sur TOUTES les pages nettoyées
   → pages avec vues ≥ MIN_VIEWS_PER_HOUR : STRING + ZSET (langue et global)
   → TTL, métadonnées, ZUNIONSTORE de l'agrégat 24 h
```

### Rejeu « temps réel »
Les fichiers sont triés par l'horodatage extrait du nom (`pageviews-AAAAMMJJ-HH0000.gz`) puis ingérés un par un :
la base évolue heure par heure. Un trou entre deux fichiers (heure manquante chez Wikimedia) est signalé par un
avertissement ; il n'est jamais comblé. Un nom de fichier inattendu lève une erreur (aucune heure inventée).

### Écritures par heure
| Clé | Commande | TTL |
|---|---|---|
| `wiki:views:{lang}:<heure>:<article>` | `SET … EX` (une par page stockée) | 48 h |
| `wiki:zset:hourly:{lang}:<heure>` | `ZADD` par lots de 500 membres | 48 h |
| `wiki:zset:hourly:global:<heure>` | `ZADD` par lots de 500 membres | 48 h |
| `wiki:hll:unique:{lang}:<heure>` | `PFADD` par lots de 1000 titres | 48 h |
| `wiki:stats:total_views:{lang}:<heure>` | `SET … EX` | 7 j |
| `wiki:zset:rolling24h:{lang}:<heure>` | `ZUNIONSTORE` des 24 dernières heures présentes | 7 j |
| `wiki:meta:latest_hour`, `wiki:meta:ingested_hours` (LIST sans doublon), `wiki:meta:languages` (SET) | `SET`, `RPUSH`, `SADD` | aucun |

La ré-ingestion d'un même fichier est idempotente (mêmes valeurs écrasées, pas de doublon dans la liste des heures).

### Seuil de stockage
`MIN_VIEWS_PER_HOUR` (défaut 5) : un dump réel contient des millions de lignes ; stocker chaque page avec ses clés
`STRING` et `ZSET` n'est pas raisonnable en mémoire. Les totaux par langue et le HyperLogLog restent calculés sur toutes
les pages nettoyées. Ce seuil est un choix de conception, modifiable (`--min-views`, variable d'environnement).

### Mesure de la vitesse d'ingestion
`python -m src.benchmark.bench_ingestion --hours 3` ingère les mêmes dumps réels deux fois, avec **exactement les mêmes
commandes** : une par aller-retour réseau (sans pipelining) puis par lots de 1000 commandes (`pipeline(transaction=False)`).
Il mesure pages/s, commandes/s, durée par fichier (p50, p95) et variation de la mémoire Redis, dans la base n° 15.
Résultats : `reports/results/bench_ingestion.md`. Le gain du pipelining dépend de la latence réseau : il est
plus faible sur `localhost` que vers un Redis distant.

---

## 4. Ce qui reste à renseigner après vos téléchargements
1. Période, nombre de fichiers et volume : copier depuis `ingestion_summary.md`.
2. Tableau de qualité (lignes rejetées par catégorie) : copier depuis `ingestion_summary.md`.
3. Débit d'ingestion et gain du pipelining : copier depuis `bench_ingestion.md`.
