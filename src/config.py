"""
Configuration centrale pour le Trending-Topics Engine (Key-Value Redis).
"""
import os
from pathlib import Path

# Chemins de base
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
RAW_DATA_DIR = DATA_DIR / "raw"
PROCESSED_DATA_DIR = DATA_DIR / "processed"
REPORTS_DIR = BASE_DIR / "reports"

# Création automatique des répertoires requis
RAW_DATA_DIR.mkdir(parents=True, exist_ok=True)
PROCESSED_DATA_DIR.mkdir(parents=True, exist_ok=True)
REPORTS_DIR.mkdir(parents=True, exist_ok=True)

# Configuration Redis
REDIS_HOST = os.getenv("REDIS_HOST", "localhost")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_DB = int(os.getenv("REDIS_DB", "0"))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", None)

# Paramètres du sous-ensemble Wikimedia
DEFAULT_LANGUAGES = ["en", "fr", "es", "de"]
DEFAULT_DAYS = 3  # 3 à 7 jours recommandés
HOURS_PER_DAY = 24
TOTAL_HOURS = DEFAULT_DAYS * HOURS_PER_DAY  # ex: 72 heures

# Paramètres de cycle de vie des données (TTL)
HOURLY_RAW_TTL_SECONDS = 48 * 3600  # 48 heures de rétention pour les vues brutes horaires
DAILY_AGGREGATE_TTL_SECONDS = 7 * 24 * 3600  # 7 jours pour les agrégations journalières
ROLLING_WINDOW_HOURS = 24  # Fenêtre glissante pour le Top-24h

# Paramètres de détection de pics (Spikes)
SPIKE_THRESHOLD_RATIO = 3.0  # Vues heure actuelle >= 3x la moyenne historique
SPIKE_MIN_VIEWS = 100  # Seuil minimal de vues pour éviter le bruit sur les petits articles
SPIKE_ZSCORE_THRESHOLD = 3.0  # Seuil Z-score statistique (views - mean) / std > 3

# Filtres de nettoyage des données Wikimedia
SPECIAL_PREFIXES = (
    "special:", "spécial:", "spezial:", "especial:",
    "talk:", "discussion:", "discusión:",
    "user:", "utilisateur:", "usuario:", "benutzer:",
    "file:", "fichier:", "archivo:", "datei:",
    "help:", "aide:", "ayuda:", "hilfe:",
    "template:", "modèle:", "plantilla:", "vorlage:",
    "category:", "catégorie:", "categoría:", "kategorie:",
    "wikipedia:", "wikipédia:", "portal:", "portail:"
)

DISCARD_TITLES = {
    "main_page", "accueil", "accueil_principal", "portada", "hauptseite",
    "index.php", "404.php", "-", "null", "undefined"
}
