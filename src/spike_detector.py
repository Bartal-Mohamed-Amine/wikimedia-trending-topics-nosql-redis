"""
Module de détection de pics (Trending Spikes / Anomaly Detection).
Combine seuillage par ratio multiplicatif et Z-score statistique sur fenêtre glissante.
"""
import math
import logging
from typing import Dict, List, Optional, Any
import numpy as np
import redis

from src.config import (
    DEFAULT_LANGUAGES,
    SPIKE_THRESHOLD_RATIO,
    SPIKE_MIN_VIEWS,
    SPIKE_ZSCORE_THRESHOLD,
    ROLLING_WINDOW_HOURS
)
from src.queries import QueryEngine
from src.redis_client import get_redis_connection

logger = logging.getLogger("spike_detector")


class SpikeDetector:
    """Détecteur d'anomalies et de tendances virales en temps réel."""

    def __init__(self, redis_client: Optional[redis.Redis] = None, query_engine: Optional[QueryEngine] = None):
        self.redis = redis_client or get_redis_connection()
        self.query_engine = query_engine or QueryEngine(self.redis)

    def detect_spikes_for_language(
        self,
        lang: str,
        hour: Optional[str] = None,
        ratio_threshold: float = SPIKE_THRESHOLD_RATIO,
        min_views: int = SPIKE_MIN_VIEWS,
        z_threshold: float = SPIKE_ZSCORE_THRESHOLD,
        top_candidates: int = 50
    ) -> List[Dict[str, Any]]:
        """
        Détecte les articles en pic pour une langue donnée à une heure précise.
        Critères :
          1. Volume minimal : vues_actuelles >= min_views (élimination du bruit)
          2. Ratio de croissance : vues_actuelles >= ratio_threshold * moyenne_historique
          3. Z-score significatif : (vues_actuelles - moyenne) / std >= z_threshold
        """
        target_hour = hour or self.query_engine.get_latest_hour()
        if not target_hour:
            return []

        # 1. Candidats potentiels : Top N de l'heure courante
        candidates = self.query_engine.get_top_k_last_hour(lang, k=top_candidates, hour=target_hour)
        spikes = []

        for article, current_views in candidates:
            if current_views < min_views:
                continue

            # 2. Récupération de l'historique de l'article sur les 24h précédentes (excluant l'heure courante)
            hist = self.query_engine.get_article_history(
                lang, article, hours_back=ROLLING_WINDOW_HOURS + 1, end_hour=target_hour
            )

            # Extraire les vues de la baseline (excluant l'heure courante dernière position)
            baseline_views = [item["views"] for item in hist[:-1]] if len(hist) > 1 else [item["views"] for item in hist]

            if not baseline_views:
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
        for lang in DEFAULT_LANGUAGES:
            results[lang] = self.detect_spikes_for_language(
                lang=lang,
                hour=target_hour,
                ratio_threshold=ratio_threshold,
                min_views=min_views
            )
        return results
