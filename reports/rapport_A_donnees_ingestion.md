# Rapport A — Données et Ingestion
## Trending-Topics Engine — Encyclopédie en ligne (Redis Key-Value NoSQL)

---

## 1. Description du Jeu de Données

### Source
Wikimedia Pageviews dumps — format officiel disponible sur :
`https://dumps.wikimedia.org/other/pageviews/`

### Sous-ensemble retenu
| Paramètre | Valeur |
|---|---|
| Durée | **4 jours** (96 heures) |
| Langues | **4** : Anglais (`en`), Français (`fr`), Espagnol (`es`), Allemand (`de`) |
| Fichiers | 96 dumps horaires compressés `.gz` |
| Articles distincts par langue | ~24 articles encyclopédiques de référence |
| Granularité | 1 fichier par heure (format : `pageviews-YYYYMMDD-HH0000.gz`) |

### Format d'un fichier horaire brut
Chaque ligne d'un fichier suit le format tabulé :

```
<code_projet> <titre_page> <nb_vues> <taille_octets>
en Artificial_intelligence 4520 0
en.m Artificial_intelligence 2714 0
fr Tour_Eiffel 1820 0
en Main_Page 45000 0        ← à filtrer
fr Sp%C3%A9cial:Recherche 320 0  ← à filtrer
```

---

## 2. Qualité des Données — Nettoyage Appliqué

### Problèmes identifiés

| Problème | Exemple | Action |
|---|---|---|
| Pages d'accueil | `Main_Page`, `Accueil`, `Portada`, `Hauptseite` | Rejet |
| Pages spéciales | `Special:Search`, `Spécial:Recherche`, `Talk:*` | Rejet sur préfixe namespace |
| Versions mobiles `.m` | `en.m Artificial_intelligence 2714` | Fusion avec version desktop |
| Encodage URL | `Caf%C3%A9` → `Café`, `Jeanne_d%27Arc` → `Jeanne_d'Arc` | Décodage `urllib.parse.unquote()` |
| Langues hors périmètre | `ja`, `zh`, `ru`, ... | Rejet sur liste blanche |
| Vues nulles ou négatives | `en Some_Page 0 0` | Rejet |
| Sous-projets non-encyclopédiques | `fr.b` (Wikibooks), `fr.q` (Wikiquote) | Rejet |
| Fichiers web parasites | `.png`, `.php`, `.svg` dans le titre | Rejet sur extension |

### Données bruitées injectées pour validation

```
Main_Page         → 45 000 vues  (filtré)
Special:Search    → 12 000 vues  (filtré)
Talk:Main_Page    →    450 vues  (filtré)
File:Logo.png     →  3 500 vues  (filtré)
```

### Résultat du nettoyage
- Taux de rétention : **~68%** des lignes brutes conservées après filtrage
- Fusion desktop + mobile : chaque article ne compte qu'**une seule entrée agrégée**

---

## 3. Pipeline d'Ingestion Heure par Heure

### Architecture du pipeline

```
Fichier .gz horaire
      │
      ▼
[Décompression streaming (gzip)]
      │
      ▼
[WikimediaCleaner.aggregate_hourly_records()]
  - Décodage URL
  - Filtrage namespaces / Main_Page / .m
  - Agrégation Desktop + Mobile par (lang, article)
      │
      ▼
[WikimediaIngester.ingest_hour_file()]
  - Écriture dans Redis :
      SET  wiki:views:{lang}:{hour}:{article}  <vues>  EX 172800
      ZADD wiki:zset:hourly:{lang}:{hour}      <vues>  <article>
      ZADD wiki:zset:hourly:global:{hour}      <vues>  "lang:article"
      PFADD wiki:hll:unique:{lang}:{hour}      <article>
      SET  wiki:stats:total_views:{lang}:{hour} <total>
  - Calcul rolling 24h : ZUNIONSTORE wiki:zset:rolling24h:{lang}:{hour}
      │
      ▼
[Mise à jour métadonnées]
  SET wiki:meta:latest_hour
  RPUSH wiki:meta:ingested_hours
```

### Ordre chronologique garanti
Les 96 fichiers sont triés par horodatage extrait du nom de fichier avant ingestion, garantissant une simulation fidèle du flux temps réel.

---

## 4. Benchmark d'Ingestion — Sans vs Avec Pipelining

| Mode Ingestion | Articles | Commandes Redis | Temps Total | Débit Articles | Débit Commandes | Latence p50 | Latence p95 |
|---|---|---|---|---|---|---|---|
| **Sans Pipelining** (unitaire) | 225 | 900 | 0.096 s | 2 351 art/s | 9 405 cmd/s | 34.6 ms | 37.0 ms |
| **Avec Pipelining** (batch=1 000) | 225 | 900 | 0.064 s | 3 491 art/s | 13 965 cmd/s | 23.3 ms | 24.1 ms |
| **Accélération** | — | — | — | **×1.5** | **×1.5** | **−33%** | **−35%** |

> [!NOTE]
> Le facteur d'accélération mesuré ici (×1.5) est obtenu sur FakeRedis en mémoire locale. Sur un vrai serveur Redis distant, le gain est typiquement de **×3 à ×10** (élimination des aller-retours réseau RTT par lot de 1 000 commandes).

### Pourquoi le pipelining fait la différence ?

Sans pipelining, chaque commande Redis fait un **aller-retour réseau complet** :
```
Client → [ZADD ...] → Serveur Redis → [+OK] → Client   (×4 par article)
```

Avec pipelining, **N commandes sont envoyées en bloc** et les réponses reçues en une seule lecture :
```
Client → [ZADD ... SET ... ZADD ... PFADD ...] → Redis → [+OK +OK +OK +OK]
```

---

## 5. Structures Redis Créées par Heure

| Clé Redis | Type | TTL | Rôle |
|---|---|---|---|
| `wiki:views:{lang}:{hour}:{article}` | STRING | 48h | Compteur exact de vues |
| `wiki:zset:hourly:{lang}:{hour}` | SORTED SET | 48h | Classement horaire par langue |
| `wiki:zset:hourly:global:{hour}` | SORTED SET | 48h | Classement global multi-langues |
| `wiki:zset:rolling24h:{lang}:{hour}` | SORTED SET | 7j | Agrégat glissant 24h (ZUNIONSTORE) |
| `wiki:hll:unique:{lang}:{hour}` | HYPERLOGLOG | 48h | Cardinalité articles distincts |
| `wiki:stats:total_views:{lang}:{hour}` | STRING | 7j | Volume total par langue |
| `wiki:meta:latest_hour` | STRING | — | Dernière heure ingérée |
| `wiki:meta:ingested_hours` | LIST | — | Historique des heures traitées |
