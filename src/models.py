"""
Modèle de données et conventions de clés Redis pour le Trending-Topics Engine.
"""
from typing import Optional


class RedisKeys:
    """
    Namespace centralisé pour la génération de clés Redis standardisées.
    Conformité aux bonnes pratiques Redis : séparateurs deux-points (:),
    préfixe projet (wiki:), hash-tags optionnels pour Redis Cluster.
    """
    PREFIX = "wiki"

    @classmethod
    def article_views_key(cls, lang: str, hour: str, article: str) -> str:
        """
        Clé compteur scalaire de vues par article, par langue et par heure.
        Ex: wiki:views:fr:2026-03-01T14:Tour_Eiffel
        """
        # Utilisation d'un hash-tag {lang} pour garantir la colocation en Redis Cluster
        return f"{cls.PREFIX}:views:{{{lang}}}:{hour}:{article}"

    @classmethod
    def hourly_hash_key(cls, lang: str, hour: str) -> str:
        """
        Variante B : Hash regroupant tous les articles d'une langue pour une heure donnée.
        Ex: wiki:hash:views:fr:2026-03-01T14
        """
        return f"{cls.PREFIX}:hash:views:{{{lang}}}:{hour}"

    @classmethod
    def hourly_zset_key(cls, lang: str, hour: str) -> str:
        """
        Sorted Set contenant les articles ordonnés par vues pour une langue et heure données.
        Membre: article (str), Score: vues (int)
        Ex: wiki:zset:hourly:fr:2026-03-01T14
        """
        return f"{cls.PREFIX}:zset:hourly:{{{lang}}}:{hour}"

    @classmethod
    def hourly_global_zset_key(cls, hour: str) -> str:
        """
        Sorted Set global multi-langues pour une heure donnée.
        Membre: f"{lang}:{article}", Score: vues (int)
        Ex: wiki:zset:hourly:global:2026-03-01T14
        """
        return f"{cls.PREFIX}:zset:hourly:global:{hour}"

    @classmethod
    def rolling_24h_zset_key(cls, lang: str, end_hour: str) -> str:
        """
        Sorted Set résultant de l'agrégation glissante sur 24 heures.
        Ex: wiki:zset:rolling24h:fr:2026-03-01T23
        """
        return f"{cls.PREFIX}:zset:rolling24h:{{{lang}}}:{end_hour}"

    @classmethod
    def daily_zset_key(cls, lang: str, date_str: str) -> str:
        """
        Sorted Set pour une journée complète (YYYY-MM-DD).
        Ex: wiki:zset:daily:fr:2026-03-01
        """
        return f"{cls.PREFIX}:zset:daily:{{{lang}}}:{date_str}"

    @classmethod
    def lang_total_views_key(cls, lang: str, hour: str) -> str:
        """
        Compteur du volume total de vues pour une langue et une heure.
        Ex: wiki:stats:total_views:fr:2026-03-01T14
        """
        return f"{cls.PREFIX}:stats:total_views:{{{lang}}}:{hour}"

    @classmethod
    def latest_hour_key(cls) -> str:
        """Dernière heure ingérée dans le moteur."""
        return f"{cls.PREFIX}:meta:latest_hour"

    @classmethod
    def ingested_hours_key(cls) -> str:
        """Liste ordonnée ou Set des heures actuellement chargées."""
        return f"{cls.PREFIX}:meta:ingested_hours"

    @classmethod
    def hll_unique_articles_key(cls, lang: str, hour: str) -> str:
        """Structure HyperLogLog pour l'estimation de cardinalité des articles actifs."""
        return f"{cls.PREFIX}:hll:unique:{{{lang}}}:{hour}"
