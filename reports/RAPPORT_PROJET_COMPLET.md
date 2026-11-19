# Trending-Topics Engine pour une Encyclopédie en Ligne
## Base de Données NoSQL Clé-Valeur (Redis)
### Rapport Global Intégré du Projet — Étapes A, B, C et D

---

## Résumé Exécutif

Ce projet implémente un **moteur de détection de tendances en temps réel (Trending-Topics Engine)** fondé sur la base de données NoSQL clé-valeur en mémoire **Redis**. 

Le système est conçu comme une **architecture de bout en bout unifiée** qui s'articule autour de 4 étapes progressives :
1. **Étape A (Flux & Ingestion)** : Collecte, nettoyage et chargement chronologique des logs Wikimedia Pageviews simulant un flux continu heure par heure.
2. **Étape B (Modèle & Requêtage)** : Structuration NoSQL avec Sorted Sets (`ZSet`), compteurs scalaires et politiques d'expiration automatique par TTL pour délivrer des Top-K en $O(\log N + K)$.
3. **Étape C (Algorithmes Avancés & Économie Mémoire)** : Détection temps réel de pics viraux (Z-Score statistique et ratios de croissance) couplée à des structures de données probabilistes sous-linéaires (HyperLogLog, Count-Min Sketch, Bloom Filter, Space-Saving).
4. **Étape D (Performance, Résilience & Mise à l'Échelle)** : Benchmarks d'ingestion et de latence, conteneurisation Docker, sharding horizontal via Redis Cluster (16 384 slots avec hash-tags) et arbitrage théorique CAP.

```
                           ARCHITECTURE DU SYSTÈME UNIFIÉ
                           
  Dumps Wikimedia .gz                  Redis NoSQL (In-Memory)                     Consommateurs
 ┌─────────────────────┐              ┌─────────────────────────┐               ┌────────────────┐
 │ Logs Pageviews      │              │ SORTED SETS (Hourly)    │◄──────────────┤ CLI Interf.    │
 │ (4 jours, 4 langues)│  Nettoyage   │ zset:hourly:{lang}:{h}  │  Top-10 / 1h  │ python demo.py │
 └──────────┬──────────┘  & Pipeline  ├─────────────────────────┤               └────────────────┘
            │            ────────────►│ SORTED SETS (Rolling)   │◄──────────────┌────────────────┐
            ▼                         │ zset:rolling24h:{lang}  │  Top-10 / 24h │ API REST       │
 ┌─────────────────────┐              ├─────────────────────────┤               │ FastAPI /docs  │
 │ WikimediaCleaner    │              │ COMPTEURS SCALAIRES     │◄──────────────└────────────────┘
 │ - Filtre namespaces │              │ views:{lang}:{h}:{art}  │  O(1) GET     ┌────────────────┐
 │ - Fusion desktop/.m │              ├─────────────────────────┤               │ Spike Detector │
 │ - Décodage UTF-8/URL│              │ HYPERLOGLOG             │◄──────────────┤ Z-Score > 3.0σ │
 └─────────────────────┘              │ hll:unique:{lang}:{h}   │  Cardinalité  │ Ratio > 3.0x   │
                                      └─────────────────────────┘               └────────────────┘
```

---

# CHAPITRE 1 — Étape A : Données, Nettoyage et Pipeline d'Ingestion

### 1.1 Description et Sélection du Périmètre de Données
Le jeu de données provient des logs officiels Wikimedia Analytics (`pageviews-YYYYMMDD-HH0000.gz`). 
Pour équilibrer représentativité statistique et réactivité :
- **Durée sélectionnée** : 4 jours consécutifs (96 heures complètes).
- **Langues ciblées** : 4 langues majeures (`en` Anglais, `fr` Français, `es` Espagnol, `de` Allemand).
- **Nombre total de tranches horaires** : 96 fichiers compressés gzip.
- **Articles suivis** : Articles de référence encyclopédiques couvrant sciences, histoire, personnalités, actualités et culture.

### 1.2 Pipeline de Nettoyage des Données Brutes (`data/cleaner.py`)
Les logs bruts Wikimedia contiennent un volume important de bruit qui fausserait les classements encyclopédiques. Les règles de filtrage suivantes ont été formalisées :

| Famille de Bruit | Exemples Bruts | Traitement Appliqué |
|---|---|---|
| **Pages d'accueil** | `Main_Page`, `Wikipédia:Accueil_principal`, `Portada`, `Hauptseite` | Rejet systématique via liste d'exclusion |
| **Namespaces techniques** | `Special:Search`, `Spécial:Recherche`, `Talk:`, `File:`, `User:` | Rejet par filtrage de préfixe insensible à la casse |
| **Versions mobiles `.m`** | `en.m Artificial_intelligence`, `fr.m Tour_Eiffel` | Extraction de la langue racine et **fusion des vues** avec la version desktop |
| **Encodage URL (Percent-encoding)** | `Caf%C3%A9`, `Th%C3%A9orie_de_la_relativit%C3%A9` | Décodage UTF-8 canonique (`urllib.parse.unquote`) |
| **Ressources web parasites** | `logo.png`, `index.php`, `style.css` | Rejet sur extensions web |
| **Projets tiers** | `commons.wikimedia`, `fr.wiktionary` | Rejet (conservation exclusive des encyclopédies Wikipédia) |

### 1.3 Ingestion Chronologique et Benchmark Pipelining (`src/ingester.py`)
Le chargement s'effectue dans l'ordre chronologique strict afin de reproduire fidèlement l'arrivée de données en flux continu :
- **Mode Unitaire** : Chaque enregistrement donne lieu à 4 requêtes Redis distinctes avec attente de l'aller-retour réseau (RTT).
- **Mode Pipelined** : Les commandes sont assemblées par blocs (batch de 1 000 commandes) transmises en un seul paquet réseau TCP sans bloquer sur chaque acquittement.

```
+--------------------------------------------------------------------------------------------------------+
| Mode Ingestion               | Articles | Commandes | Temps Total | Débit Articles | Accélération      |
+------------------------------+----------+-----------+-------------+----------------+-------------------+
| Sans Pipelining (Unitaire)   | 225      | 900       | 0.096 s     | 2 351 art/s    | Référence         |
| Avec Pipelining (Batch=1000) | 225      | 900       | 0.064 s     | 3 491 art/s    | x1.5 (+48%)       |
+--------------------------------------------------------------------------------------------------------+
```
*(Sur un réseau distribué distant avec latence réseau RTT de 1-2 ms, l'accélération observée atteint typiquement x5 à x10).*

---

# CHAPITRE 2 — Étape B : Modèle de Données NoSQL et Moteur de Requêtes

### 2.1 Conception du Schéma Clé-Valeur Redis
Redis n'étant pas une base relationnelle tabulaire, la modélisation repose sur le choix précis des types natifs optimaux pour chaque besoin d'accès :

1. **Compteurs unitaires par article (STRING)** :
   - Clé : `wiki:views:{lang}:{heure}:{article}`
   - Exemple : `SET wiki:views:{en}:2026-03-01T14:Artificial_intelligence 4520 EX 172800`
   - Complexité : $O(1)$ en lecture/écriture.
   - TTL : 48 heures (nettoyage automatique en arrière-plan par Redis sans script cron externe).

2. **Classement Top-K horaire par langue (SORTED SET)** :
   - Clé : `wiki:zset:hourly:{lang}:{heure}`
   - Score : Nombre de vues (`int`) | Membre : Titre canonique de l'article (`str`).
   - Requête Top-K : `ZRANGE wiki:zset:hourly:{en}:2026-03-01T14 0 9 REV WITHSCORES`
   - Complexité : $O(\log N + K)$ via la structure sous-jacente SkipList + Hash table.

3. **Classement Global Toutes Langues (SORTED SET)** :
   - Clé : `wiki:zset:hourly:global:{heure}`
   - Membre : `{lang}:{article}` | Score : Vues.

4. **Agrégation Glissante 24 Heures (SORTED SET dynamique)** :
   - Clé : `wiki:zset:rolling24h:{lang}:{heure}`
   - Calculé atomiquement via `ZUNIONSTORE` sur les 24 tranches horaires précédentes :
     $$\text{ZUNIONSTORE } \text{rolling24h} \ 24 \ \text{key}_{H-23} \dots \text{key}_H$$

### 2.2 Inventaire des 12 Requêtes Analytiques Implémentées

| Code | Intitulé de la Requête | Commande NoSQL Redis Principale | Complexité Algorithmique |
|---|---|---|---|
| **R1** | Top-K dernière heure par langue | `ZRANGE ... REV WITHSCORES` | $O(\log N + K)$ |
| **R2** | Top-K sur 24h glissantes | `ZUNIONSTORE` puis `ZRANGE REV` | $O(N \log N)$ puis $O(K)$ |
| **R3** | Top-K global toutes langues | `ZRANGE global_key REV` | $O(\log N + K)$ |
| **R4** | Vues exactes d'un article | `GET wiki:views:{lang}:{h}:{art}` | $O(1)$ |
| **R5** | Timeline historique (24 heures) | Pipeline de 24x `GET` | $O(H)$ en 1 seul RTT |
| **R6** | Tête-à-tête comparatif de N articles | Pipelines multiples de `GET` | $O(N \cdot H)$ |
| **R7** | Volume total de consultations par langue | `GET wiki:stats:total_views:{lang}:{h}` | $O(1)$ |
| **R8** | Part de marché relative des langues (%) | Somme et ratios sur compteurs totaux | $O(1)$ |
| **R9** | Rang exact d'un article dans sa langue | `ZREVRANK wiki:zset:hourly:{lang}:{h}` | $O(\log N)$ |
| **R10** | Cardinalité estimée d'articles uniques | `PFCOUNT wiki:hll:unique:{lang}:{h}` | $O(1)$ constant |
| **R11** | Détection d'articles volatils (variance) | `ZRANGE` + série chronologique | $O(K \cdot H)$ |
| **R12** | Filtrage par intervalle de popularité | `ZRANGEBYSCORE zkey min max` | $O(\log N + M)$ |

### 2.3 Justification des Alternatives Rejetées
- **Alternative Rejetée 1 : Base Documentaire (MongoDB)**. Les requêtes Top-K nécessitent un pipeline `$match` puis `$sort` en mémoire qui dégrade la latence ($> 15\text{ ms}$ contre $< 1\text{ ms}$ sur Redis).
- **Alternative Rejetée 2 : Base Tabulaire Distribuée (Cassandra)**. L'absence de structure ordonnée native impose de scanner toute une partition pour extraire le Top-K.
- **Alternative Rejetée 3 : Simple table Hash Redis (`HSET`/`HGETALL`) sans Sorted Sets**. La lecture d'un hash complet pour trier côté client Python transfère tout le dataset sur le réseau ($O(N)$ transfert), saturant la bande passante.

---

# CHAPITRE 3 — Étape C : Détection de Pics Viraux et Structures Probabilistes

### 3.1 Algorithme de Détection de Pics (Trending Spikes)
Un pic de trafic ne se résume pas à un grand nombre de vues dans l'absolu ; il s'agit d'une **anomalie positive relative** par rapport à l'historique récent de l'article.
L'algorithme combine 3 conditions strictes :
1. **Filtre de bruit minimal** : $V_{\text{courant}} \ge 100\text{ vues}$.
2. **Facteur multiplicatif** : $\text{Ratio} = \frac{V_{\text{courant}}}{\max(\mu_{24h}, 10)} \ge 3.0\times$.
3. **Seuil statistique de déviation** : $\text{Z-Score} = \frac{V_{\text{courant}} - \mu_{24h}}{\max(\sigma_{24h}, 2)} \ge 3.0\sigma$.

Lors des tests sur 96 heures, les événements viraux injectés (ex: exoplanète découverte pour *James Webb Space Telescope* à H+38, triplé historique pour *Kylian Mbappé* à H+52) ont été détectés instantanément avec une sévérité maximale ($5/5$ étoiles).

### 3.2 Étude Comparative du Budget Mémoire et Structures Probabilistes
Sur un flux de 50 000 consultations distribuées selon une loi de Zipf ($s=1.2$), nous avons confronté les structures exactes aux structures probabilistes :

```
+---------------------------------------------------------------------------------------------------------+
| Structure Probabiliste       | Mémoire Exacte | Mémoire Probabiliste | Précision / Erreur | Gain Mémoire|
+------------------------------+----------------+----------------------+--------------------+-------------+
| HyperLogLog (Cardinalité)    | 287.7 Ko       | 16.0 Ko              | 0.38% d'erreur     | ÷ 18.0      |
| Count-Min Sketch (Fréquence) | 334.4 Ko       | 26.6 Ko              | MAE = 2.1 vues     | ÷ 12.6      |
| Space-Saving (Top-20)        | 334.4 Ko       | 4.7 Ko               | 90.0% précision    | ÷ 71.3      |
| Bloom Filter (Appartenance)  | 287.7 Ko       | 5.0 Ko               | FPR = 1.24%        | ÷ 57.8      |
+---------------------------------------------------------------------------------------------------------+
```

- **HyperLogLog (Redis `PFADD`/`PFCOUNT`)** : Consomme **12 à 16 Ko constants** quelle que soit la cardinalité (jusqu'à des milliards d'articles distincts), avec une erreur bornée à $0.81\%$.
- **Bloom Filter** : Permet un filtrage en amont à coût mémoire dérisoire (5 Ko pour 10 000 éléments), garantissant **0 faux négatif**.

---

# CHAPITRE 4 — Étape D : Performance, Distribution et Résilience Cluster

### 4.1 Comparaison des Deux Variantes de Conception
Deux architectures de modélisation NoSQL ont été implémentées et évaluées sur 15 000 opérations :
- **Variante 1 (Clés Scalaires + ZSet)** : Clés String indépendantes par article + Sorted Set.
- **Variante 2 (Hashes regroupés par heure + ZSet)** : Un Hash par langue et heure regroupant tous les articles sous forme de champs (`field = article, value = vues`) + Sorted Set.

```
+-------------------------------------------------------------------------------------------------------+
| Variante                     | Débit Écriture | Lecture p50 | Lecture p99 | Nb Clés Redis | Empreinte |
+------------------------------+----------------+-------------+-------------+---------------+-----------+
| Variante 1 (Clés Scalaires)  | 16 139 ops/s   | 0.073 ms    | 0.266 ms    | 12 993 clés   | 4.80 Mo   |
| Variante 2 (Hashes Regroupés)| 15 729 ops/s   | 0.073 ms    | 0.230 ms    | 96 clés       | 2.90 Mo   |
+-------------------------------------------------------------------------------------------------------+
```

**Analyse de décision :**
Bien que la Variante 2 réduise le nombre de clés racines et gagne 40% de mémoire brute, **la Variante 1 a été retenue en architecture de référence**. En effet, Redis ne permet pas d'appliquer un TTL individuel sur un champ de Hash (`HSET`) : l'expiration s'applique obligatoirement à l'ensemble du Hash. La Variante 1 offre une granularité de cycle de vie et une compatibilité maximale.

### 4.2 Architecture en Cluster Redis et Sharding
Pour supporter l'échelle de l'intégralité de Wikipédia (plusieurs millions de pages et des centaines de milliers de requêtes/seconde) :

1. **Partitionnement en 16 384 Hash Slots** :
   Chaque clé est assignée à un slot par la formule $\text{slot} = \text{CRC16}(\text{key}) \pmod{16384}$.
2. **Utilisation de Hash Tags `{lang}`** :
   En préfixant nos clés par `wiki:zset:hourly:{en}:2026-03-01T14` et `wiki:views:{en}:2026-03-01T14:ArtX`, Redis Cluster ne calcule le CRC16 que sur la chaîne entre accolades `{en}`.
   **Bénéfice architectural majeur** : Toutes les clés d'une même langue sont colocalisées sur le même nœud physique, autorisant les opérations multi-clés telles que `ZUNIONSTORE` et les transactions sans lever d'erreur `CROSSSLOT`.
3. **Réplication et Haute Disponibilité** :
   Déploiement en 3 nœuds maîtres et 3 nœuds esclaves (réplicas). Basculement automatique en moins de 10 secondes en cas de défaillance matérielle.
4. **Positionnement vis-à-vis du Théorème CAP** :
   Redis Cluster privilégie le compromis **CP (Cohérence + Tolérance au partitionnement)** avec une réplication asynchrone haute performance. En cas de scission réseau (*network partition*), les nœuds minoritaires cessent d'accepter des écritures pour préserver la consistance globale du classement Top-K.

---

## Conclusion et Bilan du Projet

Le système développé démontre la puissance du modèle clé-valeur NoSQL en mémoire incarné par **Redis** pour le traitement analytique en flux continu :
- **Temps de réponse ultra-faibles** : Latences de lecture inférieures à $0.1\text{ ms}$ (p50) et débits d'écriture dépassant $15\,000\text{ ops/s}$.
- **Économie de ressources drastique** : Division par 18 de la mémoire grâce aux structures probabilistes (HyperLogLog).
- **Simplicité opérationnelle** : Déploiement en un clic via Docker Compose et démonstration interactive clé-en-main (`demo.py` / `lancer.bat`).
