"""
Module de détection de pics (Trending Spikes / Anomaly Detection).
Combine seuillage par ratio multiplicatif et Z-score statistique sur fenêtre glissante.
"""
import math
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
import numpy as np
import redis

from src.config import (
    SPIKE_THRESHOLD_RATIO,
    SPIKE_MIN_VIEWS,
    SPIKE_ZSCORE_THRESHOLD,
    SPIKE_MIN_BASELINE_HOURS,
    ROLLING_WINDOW_HOURS
)
from src.queries import QueryEngine
from src.redis_client import get_redis_connection

logger = logging.getLogger("spike_detector")


class SpikeDetector:
    """
    Détecteur d'anomalies sur les pageviews horaires ingérés depuis les dumps réels.
    Les pics détectés sont ceux présents dans les données : rien n'est injecté ni simulé.
    """

    def __init__(self, redis_client: Optional[redis.Redis] = None, query_engine: Optional[QueryEngine] = None):
        self.redis = redis_client or get_redis_connection()
        self.query_engine = query_engine or QueryEngine(self.redis)

    def count_baseline_hours(self, target_hour: str) -> int:
        """Nombre d'heures réellement ingérées dans les 24 h précédant `target_hour`."""
        dt = datetime.strptime(target_hour, "%Y-%m-%dT%H")
        window = {
            (dt - timedelta(hours=i)).strftime("%Y-%m-%dT%H")
            for i in range(1, ROLLING_WINDOW_HOURS + 1)
        }
        return len(window & set(self.query_engine.get_ingested_hours()))

    def detect_spikes_for_language(
        self,
        lang: str,
        hour: Optional[str] = None,
        ratio_threshold: float = SPIKE_THRESHOLD_RATIO,
        min_views: int = SPIKE_MIN_VIEWS,
        z_threshold: float = SPIKE_ZSCORE_THRESHOLD,
        top_candidates: int = 50,
        min_baseline_hours: int = SPIKE_MIN_BASELINE_HOURS
    ) -> List[Dict[str, Any]]:
        """
        Détecte les articles en pic pour une langue donnée à une heure précise.
        Critères :
          1. Volume minimal : vues_actuelles >= min_views (élimination du bruit)
          2. Ratio de croissance : vues_actuelles >= ratio_threshold * moyenne_historique
          3. Z-score significatif : (vues_actuelles - moyenne) / std >= z_threshold
        La baseline n'utilise que les heures réellement ingérées (une heure absente n'est pas comptée
        comme 0 vue) et exige au moins `min_baseline_hours` heures d'historique : sinon aucun verdict.
        Un article absent d'une heure ingérée y compte pour 0 (il était sous le seuil de stockage).
        """
        target_hour = hour or self.query_engine.get_latest_hour()
        if not target_hour:
            return []

        # 1. Candidats potentiels : Top N de l'heure courante
        candidates = self.query_engine.get_top_k_last_hour(lang, k=top_candidates, hour=target_hour)
        spikes = []
        ingested_hours = set(self.query_engine.get_ingested_hours())

        for article, current_views in candidates:
            if current_views < min_views:
                continue

            # 2. Récupération de l'historique de l'article sur les 24h précédentes (excluant l'heure courante)
            hist = self.query_engine.get_article_history(
                lang, article, hours_back=ROLLING_WINDOW_HOURS + 1, end_hour=target_hour
            )

            # Baseline = heures précédentes réellement ingérées (l'heure courante est en dernière position)
            baseline_views = [item["views"] for item in hist[:-1] if item["hour"] in ingested_hours]

            if len(baseline_views) < min_baseline_hours:
                continue

            mean = float(np.mean(baseline_views))
            std = float(np.std(baseline_views))

            # Si l'article était inconnu ou inactif, affecter une moyenne minimale lissée
            effective_mean = max(mean, 10.0)
            ratio = current_views / effective_mean

            # Calcul du Z-score avec régularisation contre std = 0
            effective_std = max(std, 2.0)
            z_score = (current_views - effective_mean) / effective_std

            # Vérification des conditions de pic
            if ratio >= ratio_threshold and z_score >= z_threshold:
                # Calcul de la sévérité du pic (1 à 5 étoiles)
                severity = min(5, max(1, int(math.log2(ratio))))

                spikes.append({
                    "article": article,
                    "lang": lang,
                    "hour": target_hour,
                    "current_views": current_views,
                    "baseline_mean": round(mean, 1),
                    "baseline_std": round(std, 1),
                    "growth_ratio": round(ratio, 2),
                    "z_score": round(z_score, 2),
                    "severity": severity,
                    "status": "VIRAL_SPIKE"
                })

        # Tri décroissant par ratio de croissance
        spikes.sort(key=lambda s: s["growth_ratio"], reverse=True)
        return spikes

    def detect_all_spikes(
        self,
        hour: Optional[str] = None,
        ratio_threshold: float = SPIKE_THRESHOLD_RATIO,
        min_views: int = SPIKE_MIN_VIEWS
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Détecte les tendances en pic sur toutes les langues surveillées."""
        target_hour = hour or self.query_engine.get_latest_hour()
        results = {}
        for lang in self.query_engine.get_languages():
            results[lang] = self.detect_spikes_for_language(
                lang=lang,
                hour=target_hour,
                ratio_threshold=ratio_threshold,
                min_views=min_views
            )
        return results
