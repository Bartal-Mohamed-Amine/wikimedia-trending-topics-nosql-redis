"""
Moteur de requêtes pour le Trending-Topics Engine.
Implémente 12 requêtes analytiques optimisées pour Redis, sur les dumps horaires réels Wikimedia ingérés.
"""
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple, Any
import redis
import numpy as np
from src.config import DEFAULT_LANGUAGES, ROLLING_WINDOW_HOURS
from src.models import RedisKeys
from src.redis_client import get_redis_connection


class QueryEngine:
    """Moteur d'exécution des requêtes analytiques sur les données Redis."""

    def __init__(self, redis_client: Optional[redis.Redis] = None):
        self.redis = redis_client or get_redis_connection()

    def get_latest_hour(self) -> Optional[str]:
        """Récupère l'horodatage de la dernière tranche horaire ingérée."""
        val = self.redis.get(RedisKeys.latest_hour_key())
        return val if val else None

    def get_languages(self) -> List[str]:
        """Langues réellement ingérées (SET wiki:meta:languages), sinon langues par défaut."""
        langs = self.redis.smembers(RedisKeys.languages_key())
        ordered = [lang for lang in DEFAULT_LANGUAGES if lang in langs]
        ordered += sorted(l for l in langs if l not in DEFAULT_LANGUAGES)
        return ordered or list(DEFAULT_LANGUAGES)

    def get_ingested_hours(self) -> List[str]:
        """Heures présentes dans la liste de métadonnées (ordre d'ingestion)."""
        return list(self.redis.lrange(RedisKeys.ingested_hours_key(), 0, -1))

    # -------------------------------------------------------------
    # Requête 1 : Top-K articles sur la dernière heure (par langue)
    # -------------------------------------------------------------
    def get_top_k_last_hour(self, lang: str, k: int = 10, hour: Optional[str] = None) -> List[Tuple[str, int]]:
        """
        Retourne les K articles les plus vus durant la dernière heure (ou heure spécifiée) pour une langue.
        Utilise ZRANGE / ZREVRANGE sur le Sorted Set horaire.
        Complexité : O(log(N) + K)
        """
        target_hour = hour or self.get_latest_hour()
        if not target_hour:
            return []

        zkey = RedisKeys.hourly_zset_key(lang, target_hour)
        # Compatible redis-py v4+ (zrange avec desc=True) et versions antérieures (zrevrange)
        try:
            results = self.redis.zrange(zkey, 0, k - 1, desc=True, withscores=True)
        except TypeError:
            results = self.redis.zrevrange(zkey, 0, k - 1, withscores=True)

        return [(item, int(score)) for item, score in results]

    # -------------------------------------------------------------
    # Requête 2 : Top-K articles sur 24 heures glissantes (par langue)
    # -------------------------------------------------------------
    def get_top_k_24h(self, lang: str, k: int = 10, end_hour: Optional[str] = None) -> List[Tuple[str, int]]:
        """
        Retourne le classement Top-K sur 24 heures glissantes.
        Lit la clé rolling24h précalculée ou effectue un ZUNIONSTORE à la volée.
        Complexité : O(K) en lecture directe, O(N * log(N)) lors de l'union.
        """
        target_hour = end_hour or self.get_latest_hour()
        if not target_hour:
            return []

        rolling_key = RedisKeys.rolling_24h_zset_key(lang, target_hour)

        # Si la clé rolling n'existe pas, on la calcule dynamiquement
        if not self.redis.exists(rolling_key):
            dt = datetime.strptime(target_hour, "%Y-%m-%dT%H")
            past_keys = [
                RedisKeys.hourly_zset_key(lang, (dt - timedelta(hours=i)).strftime("%Y-%m-%dT%H"))
                for i in range(ROLLING_WINDOW_HOURS)
            ]
            existing_keys = [k_item for k_item in past_keys if self.redis.exists(k_item)]
            if existing_keys:
                self.redis.zunionstore(rolling_key, existing_keys)
                self.redis.expire(rolling_key, 86400)

        try:
            results = self.redis.zrange(rolling_key, 0, k - 1, desc=True, withscores=True)
        except TypeError:
            results = self.redis.zrevrange(rolling_key, 0, k - 1, withscores=True)

        return [(item, int(score)) for item, score in results]

    # -------------------------------------------------------------
    # Requête 3 : Top-K global toutes langues confondues (dernière heure)
    # -------------------------------------------------------------
    def get_global_top_k_last_hour(self, k: int = 10, hour: Optional[str] = None) -> List[Tuple[str, str, int]]:
        """
        Retourne les K articles les plus populaires globalement (toutes langues confondues).
        Format retour : [(lang, article, vues), ...]
        """
        target_hour = hour or self.get_latest_hour()
        if not target_hour:
            return []

        global_key = RedisKeys.hourly_global_zset_key(target_hour)
        try:
            results = self.redis.zrange(global_key, 0, k - 1, desc=True, withscores=True)
        except TypeError:
            results = self.redis.zrevrange(global_key, 0, k - 1, withscores=True)

        parsed = []
        for member, score in results:
            if ":" in member:
                lang, art = member.split(":", 1)
            else:
                lang, art = "unknown", member
            parsed.append((lang, art, int(score)))
        return parsed

    # -------------------------------------------------------------
    # Requête 4 : Vues exactes d'un article à une heure donnée
    # -------------------------------------------------------------
    def get_article_views(self, lang: str, article: str, hour: Optional[str] = None) -> int:
        """
        Retourne le nombre exact de vues d'un article pour une heure donnée.
        Complexité : O(1) via clé scalaire GET.
        """
        target_hour = hour or self.get_latest_hour()
        if not target_hour:
            return 0

        vkey = RedisKeys.article_views_key(lang, target_hour, article)
        val = self.redis.get(vkey)
        return int(val) if val is not None else 0

    # -------------------------------------------------------------
    # Requête 5 : Historique temporel d'un article sur N heures
    # -------------------------------------------------------------
    def get_article_history(
        self,
        lang: str,
        article: str,
        hours_back: int = 24,
        end_hour: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Construit la série temporelle des consultations d'un article sur les N dernières heures.
        Utilise un pipeline de GET pour minimiser les allers-retours réseau.
        """
        target_hour = end_hour or self.get_latest_hour()
        if not target_hour:
            return []

        dt = datetime.strptime(target_hour, "%Y-%m-%dT%H")
        timeline_hours = [
            (dt - timedelta(hours=i)).strftime("%Y-%m-%dT%H")
            for i in reversed(range(hours_back))
        ]

        pipe = self.redis.pipeline(transaction=False)
        for h in timeline_hours:
            pipe.get(RedisKeys.article_views_key(lang, h, article))

        counts = pipe.execute()
        return [
            {"hour": h, "views": int(c) if c is not None else 0}
            for h, c in zip(timeline_hours, counts)
        ]

    # -------------------------------------------------------------
    # Requête 6 : Comparaison directe de plusieurs articles
    # -------------------------------------------------------------
    def compare_articles(
        self,
        lang: str,
        articles: List[str],
        hours_back: int = 12,
        end_hour: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Compare l'évolution de plusieurs articles en parallèle sur une fenêtre d'heures.
        """
        target_hour = end_hour or self.get_latest_hour()
        comparison = {}
        for art in articles:
            hist = self.get_article_history(lang, art, hours_back=hours_back, end_hour=target_hour)
            total = sum(item["views"] for item in hist)
            max_v = max((item["views"] for item in hist), default=0)
            comparison[art] = {
                "timeline": hist,
                "total_views": total,
                "peak_views": max_v
            }
        return comparison

    # -------------------------------------------------------------
    # Requête 7 : Volume total de vues par langue sur une heure
    # -------------------------------------------------------------
    def get_total_views_by_language(self, hour: Optional[str] = None) -> Dict[str, int]:
        """
        Retourne la distribution du trafic total par langue pour une heure donnée.
        """
        target_hour = hour or self.get_latest_hour()
        if not target_hour:
            return {}

        languages = self.get_languages()
        pipe = self.redis.pipeline(transaction=False)
        for lang in languages:
            pipe.get(RedisKeys.lang_total_views_key(lang, target_hour))

        values = pipe.execute()
        return {
            lang: int(v) if v is not None else 0
            for lang, v in zip(languages, values)
        }

    # -------------------------------------------------------------
    # Requête 8 : Part de marché des langues (% trafic)
    # -------------------------------------------------------------
    def get_language_market_share(self, hour: Optional[str] = None) -> Dict[str, float]:
        """
        Calcule la part relative (%) de chaque langue dans le trafic total de l'encyclopédie.
        """
        totals = self.get_total_views_by_language(hour)
        grand_total = sum(totals.values())
        if grand_total == 0:
            return {lang: 0.0 for lang in totals}

        return {
            lang: round((views / grand_total) * 100.0, 2)
            for lang, views in totals.items()
        }

    # -------------------------------------------------------------
    # Requête 9 : Rang exact d'un article dans sa langue (ZREVRANK)
    # -------------------------------------------------------------
    def get_article_rank(self, lang: str, article: str, hour: Optional[str] = None) -> Optional[int]:
        """
        Retourne la position d'un article dans le classement horaire (1 = 1er).
        Complexité : O(log(N))
        """
        target_hour = hour or self.get_latest_hour()
        if not target_hour:
            return None

        zkey = RedisKeys.hourly_zset_key(lang, target_hour)
        rank = self.redis.zrevrank(zkey, article)
        return (rank + 1) if rank is not None else None

    # -------------------------------------------------------------
    # Requête 10 : Cardinalité estimée d'articles uniques (HyperLogLog)
    # -------------------------------------------------------------
    def get_cardinality_unique_articles(self, lang: str, hour: Optional[str] = None) -> int:
        """
        Estime le nombre d'articles uniques consultés durant l'heure via HyperLogLog (PFCOUNT).
        Complexité : O(1), empreinte mémoire ~12 Ko.
        """
        target_hour = hour or self.get_latest_hour()
        if not target_hour:
            return 0

        hll_key = RedisKeys.hll_unique_articles_key(lang, target_hour)
        return self.redis.pfcount(hll_key)

    # -------------------------------------------------------------
    # Requête 11 : Articles les plus volatils (plus forte variance de vues)
    # -------------------------------------------------------------
    def get_most_volatile_articles(
        self,
        lang: str,
        hours_back: int = 12,
        top_candidates: int = 20
    ) -> List[Dict[str, Any]]:
        """
        Identifie les articles présentant la plus forte instabilité de consultations
        sur les dernières heures (écart-type / coefficient de variation).
        """
        top_arts = self.get_top_k_last_hour(lang, k=top_candidates)
        volatilities = []

        for art, current_views in top_arts:
            hist = self.get_article_history(lang, art, hours_back=hours_back)
            views_series = [item["views"] for item in hist]
            if len(views_series) > 1 and np.mean(views_series) > 10:
                std = float(np.std(views_series))
                mean = float(np.mean(views_series))
                cv = (std / mean) if mean > 0 else 0.0
                volatilities.append({
                    "article": art,
                    "mean_views": round(mean, 1),
                    "std_views": round(std, 1),
                    "coefficient_variation": round(cv, 3),
                    "current_views": current_views
                })

        volatilities.sort(key=lambda x: x["coefficient_variation"], reverse=True)
        return volatilities

    # -------------------------------------------------------------
    # Requête 12 : Filtrage d'articles par plage de vues (ZRANGEBYSCORE)
    # -------------------------------------------------------------
    def get_articles_in_view_range(
        self,
        lang: str,
        min_views: int,
        max_views: int,
        hour: Optional[str] = None
    ) -> List[Tuple[str, int]]:
        """
        Récupère tous les articles dont les vues se situent dans un intervalle spécifique.
        Complexité : O(log(N) + M) avec M le nombre d'éléments retournés.
        """
        target_hour = hour or self.get_latest_hour()
        if not target_hour:
            return []

        zkey = RedisKeys.hourly_zset_key(lang, target_hour)
        results = self.redis.zrangebyscore(zkey, min_views, max_views, withscores=True)
        return [(item, int(score)) for item, score in reversed(results)]
