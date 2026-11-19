"""
API REST FastAPI pour interroger le moteur NoSQL Redis en temps réel.
Expose les classements Top-K, la détection de pics et l'analytique Wikimedia.
Documentation OpenAPI interactive disponible sur http://localhost:8000/docs
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from typing import List, Optional
from fastapi import FastAPI, Query, HTTPException
from pydantic import BaseModel

from src.redis_client import get_redis_connection, is_real_redis
from src.queries import QueryEngine
from src.spike_detector import SpikeDetector

app = FastAPI(
    title="Wikimedia Trending-Topics Engine (Key-Value NoSQL Redis)",
    description="API REST analytique connectée à une base de données NoSQL Redis en mémoire.",
    version="1.0.0"
)

redis_client = get_redis_connection()
query_engine = QueryEngine(redis_client)
spike_detector = SpikeDetector(redis_client, query_engine)


class ArticleRanking(BaseModel):
    rank: int
    article: str
    views: int


class SpikeInfo(BaseModel):
    article: str
    lang: str
    hour: str
    current_views: int
    baseline_mean: float
    growth_ratio: float
    z_score: float
    severity: int
    status: str


@app.get("/")
def root():
    return {
        "engine": "Wikimedia Trending-Topics Engine",
        "database": "Redis Key-Value NoSQL",
        "mode": "Real Redis" if is_real_redis(redis_client) else "FakeRedis",
        "latest_hour": query_engine.get_latest_hour(),
        "docs_url": "/docs"
    }


@app.get("/api/top-k/{lang}", response_model=List[ArticleRanking])
def get_top_k(lang: str, k: int = 10, hour: Optional[str] = None):
    """Récupère les K articles les plus vus durant la dernière heure dans la base NoSQL Redis."""
    results = query_engine.get_top_k_last_hour(lang=lang, k=k, hour=hour)
    return [{"rank": idx, "article": item, "views": score} for idx, (item, score) in enumerate(results, start=1)]


@app.get("/api/top-k-24h/{lang}", response_model=List[ArticleRanking])
def get_top_k_24h(lang: str, k: int = 10, end_hour: Optional[str] = None):
    """Récupère les K articles les plus vus sur une fenêtre glissante de 24 heures (ZUNIONSTORE Redis)."""
    results = query_engine.get_top_k_24h(lang=lang, k=k, end_hour=end_hour)
    return [{"rank": idx, "article": item, "views": score} for idx, (item, score) in enumerate(results, start=1)]


@app.get("/api/top-k-global")
def get_global_top_k(k: int = 10, hour: Optional[str] = None):
    """Top-K articles toutes langues confondues extrait du Sorted Set global Redis."""
    results = query_engine.get_global_top_k_last_hour(k=k, hour=hour)
    return [{"rank": idx, "lang": lang, "article": art, "views": score} for idx, (lang, art, score) in enumerate(results, start=1)]


@app.get("/api/article/{lang}/{article}")
def get_article_details(lang: str, article: str, hours_back: int = 24):
    """Consulte les statistiques exactes d'un article : vues actuelles, rang horaire et historique 24h."""
    views = query_engine.get_article_views(lang=lang, article=article)
    rank = query_engine.get_article_rank(lang=lang, article=article)
    history = query_engine.get_article_history(lang=lang, article=article, hours_back=hours_back)
    return {
        "lang": lang,
        "article": article,
        "current_views": views,
        "hourly_rank": rank,
        "timeline_views": history
    }


@app.get("/api/spikes/{lang}", response_model=List[SpikeInfo])
def get_trending_spikes(lang: str, hour: Optional[str] = None, ratio: float = 3.0, min_views: int = 100):
    """Détecte les tendances virales (pics anormaux de trafic) via Z-Score et ratio d'accroissement."""
    spikes = spike_detector.detect_spikes_for_language(
        lang=lang, hour=hour, ratio_threshold=ratio, min_views=min_views
    )
    return spikes


@app.get("/api/market-share")
def get_market_share(hour: Optional[str] = None):
    """Répartition en pourcentage du trafic total entre les langues suivies."""
    return query_engine.get_language_market_share(hour=hour)


@app.get("/api/health")
def health_check():
    """Vérification de l'état de santé de la connexion Redis NoSQL."""
    try:
        redis_client.ping()
        return {"status": "healthy", "redis": "connected"}
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"Redis disconnected: {e}")
