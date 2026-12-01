# Rapport A — Données et ingestion
## Trending-Topics Engine — Wikimedia Pageviews + Redis

**Responsable : HAIDALA LAAROUSSI** · Ingestion des 7 jours sur le code final et mesures : **OULA EL-LAABI** ·
Version Word : `reports/Rapport_Partie_A_Donnees_et_Ingestion.docx`

> **Données 100 % réelles.** Tous les chiffres viennent de `reports/results/ingestion_summary.md` (écrit par
> `python -m src.cli --ingest`) et de `reports/results/bench_ingestion.md`, mesurés le 01/12/2026 sur les 168 dumps
> horaires officiels du 17 au 23/11/2026. Aucune donnée n'est générée ni simulée.

---

## 1. Rôle de la partie A

La partie A fournit les données dont dépendent toutes les autres parties :
- **télécharger** les dumps horaires Wikimedia et vérifier qu'ils sont complets ;
- **nettoyer** les lignes (garder les articles Wikipédia des 4 langues, rejeter le reste) et **quantifier** les rejets ;
- **charger** les données dans Redis heure par heure, dans l'ordre chronologique ;
- **mesurer** l'ingestion : temps par heure, mémoire, gain du pipelining.

Le Top-K et le Top-24 h (partie B) et la détection de pics (partie C) lisent ce que la partie A a chargé.

---

## 2. Les données

### 2.1 Source, format et licence

| Élément | Valeur |
|---|---|
| Source | dumps horaires officiels Wikimedia Pageviews : `https://dumps.wikimedia.org/other/pageviews/AAAA/AAAA-MM/pageviews-AAAAMMJJ-HH0000.gz` |
| Licence | données publiées par la Wikimedia Foundation sous **CC0** (domaine public) |
| Fréquence | un fichier compressé par heure UTC, toutes les éditions de tous les projets Wikimedia |
| Format d'une ligne | `<code_domaine> <titre> <vues> <octets>` séparés par des espaces |

![Lignes brutes d'un dump](figures/captures/02_lignes_brutes.png)

Lecture de ces lignes (dump du 17/11/2026 à 00h) :
- `en` = Wikipédia anglaise sur ordinateur, `en.m` = la même sur mobile, `en.b` = Wikibooks (un autre projet) ;
- *Grand_Theft_Auto_VI* a 1 499 vues sur ordinateur et 3 341 sur mobile : le nettoyage les **additionne** (4 840) ;
- `Main_Page` est la page d'accueil, `Spécial:Recherche` une page technique : elles sont **rejetées** ;
- *Café* (fr) n'a que 8 vues : gardé dans les totaux, mais **pas stocké** individuellement (seuil de 50, section 6).

Les titres utilisent `_` à la place des espaces et peuvent être encodés en pourcentage (`Caf%C3%A9`). Le dernier champ
(octets) n'est pas utilisé.

### 2.2 Sous-ensemble retenu et pourquoi

| Paramètre | Valeur |
|---|---|
| Période | **17/11/2026 00h → 23/11/2026 23h UTC** : 7 jours, le maximum demandé par le sujet |
| Fichiers | **168** (aucune heure manquante) |
| Volume | **7,8 Go** compressés (7,3 Gio affichés par Windows), de 3,9 à 6,4 millions de lignes par heure |
| Langues | **4 Wikipédias** : anglais (`en`), français (`fr`), espagnol (`es`), allemand (`de`), ordinateur et mobile |

![Les 168 dumps téléchargés](figures/captures/01_dumps_7jours.png)

**Pourquoi ce sous-ensemble.**
- **7 jours consécutifs** : le Top-24 h demande 24 heures d'historique et la détection de pics compare chaque heure aux
  24 précédentes. Avec 7 jours, on observe aussi les cycles jour/nuit et les différences entre jours.
- **4 langues** : des audiences de tailles très différentes (l'anglais pèse de 75 à 87 % du trafic selon l'heure) et des
  fuseaux horaires différents, ce qui teste le modèle sur des cas variés.
- **Taille raisonnable** : un dump contient tous les projets Wikimedia ; garder 4 Wikipédias divise le volume par deux et
  permet de tout charger en environ une heure sur un ordinateur portable.

---

## 3. Téléchargement (`data/downloader.py`)

`python -m src.cli --download --start 2026-11-17T00 --hours 168`

- **Cache local** dans `data/raw/` : un fichier déjà présent n'est pas retéléchargé.
- **Fichier complet ou rien** : écriture dans un fichier `.part`, contrôle de la taille annoncée (`Content-Length`),
  puis lecture complète en gzip (contrôle du CRC) avant renommage. Un fichier tronqué n'entre jamais dans `data/raw/`.
- **Erreurs explicites** : 3 tentatives sur les erreurs réseau et 5xx ; une erreur 404 s'arrête tout de suite en
  expliquant que l'heure n'est peut-être pas encore publiée (`DumpUnavailableError`). **Aucun repli** sur des données
  inventées.

---

## 4. Qualité des données et nettoyage (`data/cleaner.py`)

### 4.1 Problèmes rencontrés et traitement

| Problème dans un vrai dump | Traitement |
|---|---|
| Autres projets (`en.b`, `fr.wikt`, `commons.m`…) et autres langues (`ja`, `ru`…) | Rejet : seuls les codes exacts `xx` et `xx.m` des 4 langues sont gardés |
| Versions mobiles (`en.m`) | Conservées et **additionnées** à la version ordinateur du même article |
| Titres encodés en pourcentage | Décodage (`Caf%C3%A9` → `Café`) |
| Pages d'accueil (`Main_Page`, `Accueil`, `Portada`, `Hauptseite`) | Rejet |
| Pages techniques (`Special:`, `Spécial:`, `Spezial:`, `Especial:`, `Talk:`, `Benutzer:`, `File:`, `Catégorie:`…) | Rejet par préfixe, **dans les 4 langues**, sans tenir compte de la casse |
| Ressources web (`.php`, `.png`, `.css`, `.ico`…) | Rejet. `.js` est gardé exprès : *Node.js* est un vrai article |
| Lignes mal formées (moins de 3 champs, vues non entières ou ≤ 0) | Rejet et comptage |

### 4.2 Résultat mesuré sur les 168 heures

| Catégorie | Lignes | Part |
|---|---:|---:|
| **Lignes lues** | **883 225 147** | 100 % |
| Rejet : autre projet ou autre langue | 419 318 177 | 47,5 % |
| Rejet : page technique (espace de noms) | 17 609 401 | 2,0 % |
| Rejet : ressource web | 14 275 | 0,002 % |
| Rejet : page d'accueil | 5 570 | 0,0006 % |
| Rejet : ligne mal formée | 13 | ≈ 0 % |
| **Lignes conservées** | **446 277 711** | **50,5 %** |
| … dont lignes mobiles | 245 706 328 | 55,1 % des lignes conservées |

Constats :
- **La moitié du dump ne concerne pas nos 4 Wikipédias** : c'est le premier filtre, et de loin le plus important.
- **Les données sont propres** : 13 lignes mal formées sur 883 millions.
- **Le mobile domine** : 55 % des lignes conservées viennent du mobile. Sans la fusion, un même article apparaîtrait deux
  fois dans les classements.
- **Une heure ne ressemble pas à une autre** : la part conservée varie de 42,5 % à 57,5 % selon l'heure. Un test sur
  une seule heure ne suffit pas à décrire les données.
- Après nettoyage, une heure compte environ **2,1 millions d'articles distincts** (de 1,6 à 2,6 millions).

**Limites connues.** Les redirections et les variantes de casse restent des titres distincts, comme chez Wikimedia. Le
trafic automatisé n'est pas filtré : *Privacy policy* apparaît en pic 12 heures de suite (voir rapport C).

---

## 5. Pipeline d'ingestion (`src/ingester.py`)

```
data/raw/pageviews-*.gz → tri par horodatage du nom de fichier
  → lecture gzip en flux + nettoyage + fusion (langue, article) → vues
  → totaux par langue et HyperLogLog sur TOUTES les pages nettoyées
  → pages ≥ 50 vues : compteur STRING + classements ZSET (langue et global)
  → TTL, métadonnées, ZUNIONSTORE du Top-24 h
```

- **Rejeu chronologique** : les fichiers sont triés par l'heure inscrite dans leur nom puis chargés un par un ; la base
  évolue heure par heure comme en production. Une heure manquante est signalée, jamais inventée. Un nom de fichier
  inattendu arrête l'ingestion.
- **Pipelining** : les commandes partent par lots de 1 000 (`pipeline(transaction=False)`), les `ZADD` par paquets de
  500 membres et les `PFADD` par paquets de 1 000 titres.
- **Idempotence** : recharger une heure écrase les mêmes valeurs, sans doublon dans la liste des heures.

| Clé écrite à chaque heure | Commande | TTL |
|---|---|---|
| `wiki:views:{lang}:<heure>:<article>` | `SET … EX` | 48 h |
| `wiki:zset:hourly:{lang}:<heure>` | `ZADD` | 48 h |
| `wiki:zset:hourly:global:<heure>` | `ZADD` | 48 h |
| `wiki:hll:unique:{lang}:<heure>` | `PFADD` | 48 h |
| `wiki:stats:total_views:{lang}:<heure>` | `SET … EX` | 7 j |
| `wiki:zset:rolling24h:{lang}:<heure>` | `ZUNIONSTORE` des 24 dernières heures | 7 j |
| `wiki:meta:latest_hour`, `wiki:meta:ingested_hours`, `wiki:meta:languages` | `SET`, `RPUSH`, `SADD` | aucun |

---

## 6. Seuil de stockage et budget mémoire

### 6.1 Pourquoi 50 vues
Redis garde tout en mémoire. Avec le seuil par défaut de 5 vues, une heure occupe environ 145 Mo : 7 jours
demanderaient environ 22 Go. Avec la configuration d'origine (2 Go, `volatile-ttl`), Redis effaçait des clés sans
prévenir dès la 13e heure, ce qui faussait le Top-24 h et les pics.

Avec **50 vues**, on stocke en moyenne **19 606 articles par heure** (de 11 085 le 20/11 à 9h à 31 810 le 22/11 à 21h),
soit **moins de 1 %** des 2,1 millions d'articles distincts. Les articles du Top-K ont des milliers de vues : ils sont
tous gardés. Les **totaux par langue** et le **HyperLogLog** comptent toujours **toutes** les pages nettoyées.

### 6.2 Configuration Redis
Redis **7.4.12** (conteneur Docker `wiki-redis-nosql`), `maxmemory 3gb`, `maxmemory-policy noeviction`, persistance
désactivée pendant le chargement. `noeviction` fait **refuser** une écriture quand la mémoire est pleine, au lieu
d'effacer des données en silence : on préfère une erreur visible à un résultat faux.

### 6.3 État de Redis après les 168 heures

![État de Redis après le chargement](figures/captures/04_redis_apres_chargement.png)

| Mesure | Valeur |
|---|---|
| Mémoire utilisée | **1,86 Go** (pic 2,08 Go), sous la limite de 3 Go |
| Clés | **3 296 621** |
| Clés évincées | **0** |
| Heures chargées | **168** |
| TTL d'une clé horaire | environ 172 000 s (48 h qui décomptent) ; métadonnées : `-1` (pas d'expiration) |

Soit environ **11 Mo par heure** de données. Ce sont exactement les chiffres utilisés par les rapports B et C.

---

## 7. Mesures d'ingestion

### 7.1 Ingestion complète des 7 jours

![Début de l'ingestion](figures/captures/03a_debut_ingestion.png)

![Fin de l'ingestion](figures/captures/03b_fin_ingestion.png)

| Mesure par heure de dump (médiane sur 168 heures) | Valeur |
|---|---:|
| Nettoyage (décompression + lecture de 5,4 millions de lignes en Python) | **12,0 s** |
| Écriture dans Redis (en pipeline) | **3,1 s** |
| Commandes Redis envoyées | 21 817 en moyenne |

Le **nettoyage côté Python** prend environ 80 % du temps : le goulot d'étranglement est le client, pas Redis.

### 7.2 Benchmark : sans contre avec pipelining

`python -m src.benchmark.bench_ingestion --hours 3 --min-views 50` charge les 3 premiers dumps (17/11, 0h à 2h) deux fois,
dans la base de test n° 15, avec **exactement les mêmes commandes** ; seul le mode d'envoi change.

![Benchmark d'ingestion](figures/captures/05_bench_ingestion.png)

| Mode | Temps Redis | Pages/s | Commandes/s | Temps par fichier (p50) | Mémoire ajoutée | Clés |
|---|---:|---:|---:|---:|---:|---:|
| Sans pipelining | 303,7 s | 219 | 241 | 99,4 s | 22,4 Mo | 66 653 |
| Avec pipelining | 7,2 s | 9 316 | 10 224 | 2,4 s | 22,9 Mo | 66 653 |

Sans pipelining, chaque commande fait un aller-retour ; avec, les commandes partent par lots de 1 000. **Le pipelining rend l'écriture 42,5 fois plus rapide**, pour des données identiques (66 611 pages, 73 104 commandes,
66 653 clés dans les deux cas).

**Interprétation.** Sans pipelining, chaque commande attend la réponse de Redis avant d'envoyer la suivante : environ
**4,2 ms par aller-retour** (303,7 s ÷ 73 104 commandes). Ici, Python tourne sous Windows et Redis dans Docker sous
WSL : chaque commande traverse les deux, ce qui rend l'aller-retour coûteux. Avec le pipelining, 1 000 commandes partent
d'un coup et ce délai n'est payé qu'une fois par lot. Le gain serait plus faible sur une même machine Linux et plus fort
vers un Redis distant ; dans tous les cas, sans pipelining, les 168 heures prendraient plus de 4 heures d'écriture.

---

## 8. Limites et améliorations

- **Le nettoyage est le goulot d'étranglement** (12 s par heure contre 3 s d'écriture). On pourrait nettoyer plusieurs
  fichiers en parallèle (un processus par fichier) tout en gardant l'écriture dans l'ordre chronologique.
- **Le seuil de 50 vues cache les petits articles** : ils sont comptés dans les totaux mais n'ont pas de compteur
  individuel. C'est ce qui crée de faux pics sur les petits articles (rapport C).
- **TTL relatifs au chargement** : pendant un rejeu de 7 jours, rien n'expire. En production, chaque heure arriverait au
  fil de l'eau et les heures anciennes disparaîtraient d'elles-mêmes.
- **Trafic automatisé non filtré** et redirections non regroupées.
- **Benchmark sur 3 fichiers et une seule exécution** : il faudrait le répéter pour estimer la variance.

---

## 9. Reproduire

```
docker compose -f docker/docker-compose.yml up -d redis
docker exec wiki-redis-nosql redis-cli config set maxmemory 3gb
docker exec wiki-redis-nosql redis-cli config set maxmemory-policy noeviction
python -m pip install -r requirements.txt
python -m src.cli --download --start 2026-11-17T00 --hours 168
python -m src.cli --ingest --min-views 50
python -m src.benchmark.bench_ingestion --hours 3 --min-views 50
```
Sous Windows avec Docker dans WSL, préfixer les commandes `docker` par `wsl -e`.

---

**Contributions.** Haidala Laaroussi : première version du pipeline de téléchargement et de nettoyage, et rapport
initial. Oula El-Laabi : ingestion des 7 jours sur le code final, mesures, captures et rédaction de cette version.
