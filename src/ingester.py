"""
Moteur d'ingestion chronologique simulant le flux temps réel heure par heure.
Gère :
- L'ingestion unitaire vs pipelinée (benchmark de débit et latence)
- Les compteurs de vues avec TTL
- Les Sorted Sets horaires et globaux
- L'agrégation glissante Top-K 24h via ZUNIONSTORE
- Le suivi des métadonnées d'ingestion
"""
import gzip
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import redis
from data.cleaner import WikimediaCleaner
from src.config import (
    DEFAULT_LANGUAGES,
    HOURLY_RAW_TTL_SECONDS,
    DAILY_AGGREGATE_TTL_SECONDS,
    ROLLING_WINDOW_HOURS,
    RAW_DATA_DIR
)
from src.models import RedisKeys
from src.redis_client import get_redis_connection

logger = logging.getLogger("ingester")


class WikimediaIngester:
    """Ingesteur temps réel pour flux de pageviews Wikimedia."""

    def __init__(self, redis_client: Optional[redis.Redis] = None, languages: Optional[List[str]] = None):
        self.redis = redis_client or get_redis_connection()
        self.languages = languages or DEFAULT_LANGUAGES
        self.cleaner = WikimediaCleaner(target_languages=self.languages)

    @staticmethod
    def extract_timestamp_from_filename(filename: str) -> Optional[datetime]:
        """
        Extrait l'horodatage UTC depuis le nom de fichier.
        Ex: pageviews-20260301-140000.gz -> datetime(2026, 3, 1, 14, 0)
        """
        match = re.search(r"pageviews-(\d{4})(\d{2})(\d{2})-(\d{2})\d{4}", filename)
        if match:
            year, month, day, hour = map(int, match.groups())
            return datetime(year, month, day, hour, 0)
        return None

    def ingest_hour_file(
        self,
        file_path: Path,
        use_pipeline: bool = True,
        batch_size: int = 1000,
        compute_rolling_24h: bool = True
    ) -> Dict[str, float]:
        """
        Charge un fichier horaire complet dans Redis dans l'ordre chronologique.
        Retourne des métriques d'ingestion détaillées (débit, durée, volume).
        """
        file_path = Path(file_path)
        dt = self.extract_timestamp_from_filename(file_path.name)
        if not dt:
            dt = datetime.utcnow().replace(minute=0, second=0, microsecond=0)

        hour_str = dt.strftime("%Y-%m-%dT%H")
        start_time = time.perf_counter()

        # 1. Lecture et nettoyage / agrégation des données du fichier
        opener = gzip.open if file_path.suffix == ".gz" else open
        with opener(file_path, "rt", encoding="utf-8", errors="ignore") as f:
            aggregated_records = self.cleaner.aggregate_hourly_records(f)

        read_and_clean_time = time.perf_counter() - start_time
        num_records = len(aggregated_records)

        # 2. Ingestion dans Redis (Sans vs Avec Pipelining)
        redis_start = time.perf_counter()
        commands_count = 0

        # Totaux par langue pour l'heure
        lang_totals: Dict[str, int] = {lang: 0 for lang in self.languages}

        if use_pipeline:
            pipe = self.redis.pipeline(transaction=False)
            current_batch = 0

            for (lang, article), views in aggregated_records.items():
                lang_totals[lang] = lang_totals.get(lang, 0) + views

                # A. Compteur scalaire par article
                view_key = RedisKeys.article_views_key(lang, hour_str, article)
                pipe.set(view_key, views, ex=HOURLY_RAW_TTL_SECONDS)
                commands_count += 1

                # B. Sorted Set par langue pour l'heure
                zset_lang_key = RedisKeys.hourly_zset_key(lang, hour_str)
                pipe.zadd(zset_lang_key, {article: views})
                commands_count += 1

                # C. Sorted Set global multi-langue
                zset_global_key = RedisKeys.hourly_global_zset_key(hour_str)
                pipe.zadd(zset_global_key, {f"{lang}:{article}": views})
                commands_count += 1

                # D. HyperLogLog pour cardinalité d'articles actifs
                hll_key = RedisKeys.hll_unique_articles_key(lang, hour_str)
                pipe.pfadd(hll_key, article)
                commands_count += 1

                current_batch += 4
                if current_batch >= batch_size:
                    pipe.execute()
                    current_batch = 0

            # Exécution du reliquat
            if current_batch > 0:
                pipe.execute()

            # Fixation des TTL sur les Sorted Sets horaires
            pipe_ttl = self.redis.pipeline(transaction=False)
            for lang in self.languages:
                zset_lang_key = RedisKeys.hourly_zset_key(lang, hour_str)
                pipe_ttl.expire(zset_lang_key, HOURLY_RAW_TTL_SECONDS)

                # Compteur total par langue
                tot_key = RedisKeys.lang_total_views_key(lang, hour_str)
                pipe_ttl.set(tot_key, lang_totals.get(lang, 0), ex=DAILY_AGGREGATE_TTL_SECONDS)

                hll_key = RedisKeys.hll_unique_articles_key(lang, hour_str)
                pipe_ttl.expire(hll_key, HOURLY_RAW_TTL_SECONDS)

            pipe_ttl.expire(RedisKeys.hourly_global_zset_key(hour_str), HOURLY_RAW_TTL_SECONDS)
            pipe_ttl.execute()

        else:
            # Mode standard (sans pipelining) : chaque appel fait un aller-retour réseau
            for (lang, article), views in aggregated_records.items():
                lang_totals[lang] = lang_totals.get(lang, 0) + views

                view_key = RedisKeys.article_views_key(lang, hour_str, article)
                self.redis.set(view_key, views, ex=HOURLY_RAW_TTL_SECONDS)
                commands_count += 1

                zset_lang_key = RedisKeys.hourly_zset_key(lang, hour_str)
                self.redis.zadd(zset_lang_key, {article: views})
                commands_count += 1

                zset_global_key = RedisKeys.hourly_global_zset_key(hour_str)
                self.redis.zadd(zset_global_key, {f"{lang}:{article}": views})
                commands_count += 1

                hll_key = RedisKeys.hll_unique_articles_key(lang, hour_str)
                self.redis.pfadd(hll_key, article)
                commands_count += 1

            for lang in self.languages:
                zset_lang_key = RedisKeys.hourly_zset_key(lang, hour_str)
                self.redis.expire(zset_lang_key, HOURLY_RAW_TTL_SECONDS)
                tot_key = RedisKeys.lang_total_views_key(lang, hour_str)
                self.redis.set(tot_key, lang_totals.get(lang, 0), ex=DAILY_AGGREGATE_TTL_SECONDS)

            self.redis.expire(RedisKeys.hourly_global_zset_key(hour_str), HOURLY_RAW_TTL_SECONDS)

        # 3. Mise à jour des métadonnées d'ingestion
        self.redis.set(RedisKeys.latest_hour_key(), hour_str)
        self.redis.rpush(RedisKeys.ingested_hours_key(), hour_str)

        # 4. Calcul automatique de l'agrégation glissante Top-K 24h
        if compute_rolling_24h:
            self._compute_rolling_24h(dt)

        redis_time = time.perf_counter() - redis_start
        total_time = time.perf_counter() - start_time

        throughput_records = num_records / redis_time if redis_time > 0 else 0
        throughput_commands = commands_count / redis_time if redis_time > 0 else 0

        return {
            "hour": hour_str,
            "records_count": num_records,
            "commands_count": commands_count,
            "clean_time_sec": read_and_clean_time,
            "redis_time_sec": redis_time,
            "total_time_sec": total_time,
            "records_per_sec": throughput_records,
            "commands_per_sec": throughput_commands,
            "pipelined": use_pipeline
        }

    def _compute_rolling_24h(self, current_dt: datetime) -> None:
        """
        Agrège les 24 dernières tranches horaires en un Sorted Set glissant 24h
        en utilisant l'opération atomique optimisée ZUNIONSTORE.
        """
        current_hour_str = current_dt.strftime("%Y-%m-%dT%H")
        past_hours = [
            (current_dt - timedelta(hours=i)).strftime("%Y-%m-%dT%H")
            for i in range(ROLLING_WINDOW_HOURS)
        ]

        pipe = self.redis.pipeline(transaction=False)
        for lang in self.languages:
            keys_to_union = [RedisKeys.hourly_zset_key(lang, h) for h in past_hours]
            dest_key = RedisKeys.rolling_24h_zset_key(lang, current_hour_str)

            # Ne conserver que les clés existantes
            existing_keys = [k for k in keys_to_union if self.redis.exists(k)]
            if existing_keys:
                pipe.zunionstore(dest_key, existing_keys)
                pipe.expire(dest_key, DAILY_AGGREGATE_TTL_SECONDS)

        pipe.execute()

    def ingest_directory_chronologically(
        self,
        dir_path: Path = RAW_DATA_DIR,
        use_pipeline: bool = True,
        max_files: Optional[int] = None
    ) -> List[Dict[str, float]]:
        """
        Ordonne tous les fichiers de dumps par horodatage croissant et les ingère
        séquentiellement pour reproduire fidèlement l'arrivée de données temps réel.
        """
        dir_path = Path(dir_path)
        all_files = sorted(list(dir_path.glob("pageviews-*.gz")) + list(dir_path.glob("pageviews-*.txt")))

        # Tri chronologique garanti par nom et timestamp extrait
        all_files.sort(key=lambda p: self.extract_timestamp_from_filename(p.name) or datetime.min)

        if max_files:
            all_files = all_files[:max_files]

        logger.info(f"Démarrage de l'ingestion chronologique de {len(all_files)} fichiers horaires...")
        results = []

        for idx, file_path in enumerate(all_files, start=1):
            stats = self.ingest_hour_file(file_path, use_pipeline=use_pipeline)
            results.append(stats)
            logger.info(
                f"[{idx}/{len(all_files)}] {stats['hour']} | "
                f"Articles: {stats['records_count']} | "
                f"Débit: {stats['records_per_sec']:.1f} art/s | "
                f"Mode: {'Pipeline' if use_pipeline else 'Unitaire'}"
            )

        return results
