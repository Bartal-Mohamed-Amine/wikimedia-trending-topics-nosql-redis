"""
Configuration centrale pour le Trending-Topics Engine (Key-Value Redis).

Toutes les données traitées par ce projet proviennent des dumps horaires officiels
Wikimedia Pageviews : https://dumps.wikimedia.org/other/pageviews/
Aucune donnée n'est générée localement.
"""
import os
from pathlib import Path

# Chemins de base
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
RAW_DATA_DIR = DATA_DIR / "raw"              # dumps .gz téléchargés (ignorés par Git)
PROCESSED_DATA_DIR = DATA_DIR / "processed"  # réservé aux fichiers dérivés (ignoré par Git)
REPORTS_DIR = BASE_DIR / "reports"
RESULTS_DIR = REPORTS_DIR / "results"        # sorties des benchmarks (suivies par Git)

# Création automatique des répertoires requis
RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)
PROCESSED_DATA_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# Source officielle des données
DUMPS_BASE_URL = os.getenv("WIKIMEDIA_DUMPS_URL", "https://dumps.wikimedia.org/other/pageviews")
DOWNLOAD_USER_AGENT = os.getenv(
    "WIKIMEDIA_USER_AGENT",
    "TrendingTopicsRedisStudentProject/1.0 (university NoSQL course project)",
)
DOWNLOAD_TIMEOUT_SEC = int(os.getenv("WIKIMEDIA_TIMEOUT", "60"))

# Configuration Redis
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_DB = int(os.getenv("REDIS_DB", "0"))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", None)
# Base dédiée aux benchmarks : ils font un FLUSHDB, ils ne doivent jamais toucher REDIS_DB.
REDIS_BENCH_DB = int(os.getenv("REDIS_BENCH_DB", "15"))

# Paramètres du sous-ensemble Wikimedia
DEFAULT_LANGUAGES = ["en", "fr", "es", "de"]
DEFAULT_DAYS = 3  # 3 à 7 jours recommandés
HOURS_PER_DAY = 24
TOTAL_HOURS = DEFAULT_DAYS * HOURS_PER_DAY

# Un dump horaire réel contient plusieurs millions de lignes (une par page vue).
# On ne stocke dans Redis que les pages ayant au moins ce nombre de vues dans l'heure.
# Les totaux par langue et la cardinalité HyperLogLog restent calculés sur TOUTES les pages nettoyées.
# 50 : plus petit seuil qui fait tenir 7 jours (168 h, 4 langues) dans 3 Go (1,86 Go mesurés) ; avec 5, ~145 Mo/heure.
MIN_VIEWS_PER_HOUR = int(os.getenv("MIN_VIEWS_PER_HOUR", "50"))

# Paramètres de cycle de vie des données (TTL)
HOURLY_RAW_TTL_SECONDS = 48 * 3600  # 48 heures de rétention pour les vues brutes horaires
DAILY_AGGREGATE_TTL_SECONDS = 7 * 24 * 3600  # 7 jours pour les agrégations journalières
ROLLING_WINDOW_HOURS = 24  # Fenêtre glissante pour le Top-24h

# Paramètres de détection de pics (Spikes)
SPIKE_THRESHOLD_RATIO = 3.0  # Vues heure actuelle >= 3x la moyenne historique
SPIKE_MIN_VIEWS = 100  # Seuil minimal de vues pour éviter le bruit sur les petits articles
SPIKE_ZSCORE_THRESHOLD = 3.0  # Seuil Z-score statistique (views - mean) / std > 3
SPIKE_MIN_BASELINE_HOURS = 6  # Pas de verdict si moins de N heures d'historique réellement ingérées

# Filtres de nettoyage des données Wikimedia
SPECIAL_PREFIXES = (
    "special:", "spécial:", "spezial:", "especial:",
    "talk:", "discussion:", "discusión:", "diskussion:",
    "user:", "utilisateur:", "usuario:", "benutzer:",
    "user_talk:", "discussion_utilisateur:", "benutzer_diskussion:",
    "file:", "fichier:", "archivo:", "datei:",
    "help:", "aide:", "ayuda:", "hilfe:",
    "template:", "modèle:", "plantilla:", "vorlage:",
    "category:", "catégorie:", "categoría:", "kategorie:",
    "wikipedia:", "wikipédia:", "portal:", "portail:",
    "mediawiki:", "module:", "draft:",
)

DISCARD_TITLES = {
    "main_page", "accueil", "accueil_principal", "portada", "hauptseite",
    "index.php", "404.php", "-", "null", "undefined",
}
