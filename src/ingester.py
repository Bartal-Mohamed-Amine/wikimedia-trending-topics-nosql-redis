"""
Ingestion chronologique des dumps horaires RÉELS Wikimedia dans Redis.

Un fichier = une heure. Les fichiers sont chargés dans l'ordre des horodatages (extraits du nom de fichier)
pour rejouer le flux heure par heure. Pour chaque heure on écrit :
  - STRING  wiki:views:{lang}:<heure>:<article>      (vues exactes, TTL 48 h)
  - ZSET    wiki:zset:hourly:{lang}:<heure>          (classement horaire par langue, TTL 48 h)
  - ZSET    wiki:zset:hourly:global:<heure>          (classement multi-langues, TTL 48 h)
  - HLL     wiki:hll:unique:{lang}:<heure>           (articles distincts, TTL 48 h)
  - STRING  wiki:stats:total_views:{lang}:<heure>    (total de vues de la langue, TTL 7 j)
  - ZSET    wiki:zset:rolling24h:{lang}:<heure>      (ZUNIONSTORE des 24 dernières heures, TTL 7 j)
  - métadonnées : dernière heure, liste des heures ingérées, langues.

Seules les pages ayant au moins `min_views` vues dans l'heure sont stockées individuellement
(un dump réel contient plusieurs millions de lignes). Les totaux par langue et la cardinalité HLL
portent sur toutes les pages nettoyées.
"""
import gzip
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional

import redis
from data.cleaner import WikimediaCleaner
from src.config import (
    DEFAULT_LANGUAGES,
    HOURLY_RAW_TTL_SECONDS,
    DAILY_AGGREGATE_TTL_SECONDS,
    ROLLING_WINDOW_HOURS,
    RAW_DATA_DIR,
    MIN_VIEWS_PER_HOUR,
)
from src.models import RedisKeys
from src.redis_client import get_redis_connection

logger = logging.getLogger("ingester")

_FILENAME_RE = re.compile(r"pageviews-(\d{4})(\d{2})(\d{2})-(\d{2})\d{4}")
ZADD_CHUNK = 500   # membres par commande ZADD
PFADD_CHUNK = 1000  # éléments par commande PFADD


class WikimediaIngester:
    """Ingesteur des dumps Wikimedia Pageviews vers Redis."""

    def __init__(self, redis_client: Optional[redis.Redis] = None, languages: Optional[List[str]] = None):
        self.redis = redis_client or get_redis_connection()
        self.languages = languages or DEFAULT_LANGUAGES
        self.cleaner = WikimediaCleaner(target_languages=self.languages)

    @staticmethod
    def extract_timestamp_from_filename(filename: str) -> Optional[datetime]:
        """pageviews-20261117-140000.gz -> datetime(2026, 11, 17, 14, 0) (UTC)."""
        match = _FILENAME_RE.search(filename)
        if match:
            year, month, day, hour = map(int, match.groups())
            return datetime(year, month, day, hour, 0)
        return None

    # ------------------------------------------------------------------
    def ingest_hour_file(
        self,
        file_path: Path,
        use_pipeline: bool = True,
        batch_size: int = 1000,
        compute_rolling_24h: bool = True,
        min_views: int = MIN_VIEWS_PER_HOUR,
    ) -> Dict[str, float]:
        """
        Charge UN dump horaire réel. Retourne des métriques mesurées (durées, débit, rejets).
        use_pipeline=False envoie exactement les mêmes commandes, une par aller-retour réseau.
        """
        file_path = Path(file_path)
        dt = self.extract_timestamp_from_filename(file_path.name)
        if not dt:
            raise ValueError(
                f"Nom de fichier inattendu : {file_path.name}. "
                "Attendu : pageviews-AAAAMMJJ-HH0000.gz (dump officiel Wikimedia)."
            )
        hour_str = dt.strftime("%Y-%m-%dT%H")
        start_time = time.perf_counter()

        # 1. Lecture + nettoyage + agrégation (desktop + mobile fusionnés)
        with gzip.open(file_path, "rt", encoding="utf-8", errors="replace") as handle:
            aggregated = self.cleaner.aggregate_hourly_records(handle)
        clean_stats = dict(self.cleaner.stats)
        read_and_clean_time = time.perf_counter() - start_time

        # 2. Regroupement par langue ; totaux et HLL sur TOUTES les pages nettoyées
        lang_totals: Dict[str, int] = {lang: 0 for lang in self.languages}
        names_by_lang: Dict[str, List[str]] = {lang: [] for lang in self.languages}
        kept: List[tuple] = []
        for (lang, article), views in aggregated.items():
            lang_totals[lang] += views
            names_by_lang[lang].append(article)
            if views >= min_views:
                kept.append((lang, article, views))

        # 3. Écriture dans Redis
        redis_start = time.perf_counter()
        target = self.redis.pipeline(transaction=False) if use_pipeline else self.redis
        commands = 0
        pending = 0

        def flush(force: bool = False) -> None:
            nonlocal pending
            if use_pipeline and pending and (force or pending >= batch_size):
                target.execute()
                pending = 0

        def emit() -> None:
            nonlocal commands, pending
            commands += 1
            pending += 1
            flush()

        zset_buffers: Dict[str, Dict[str, int]] = {}
        global_key = RedisKeys.hourly_global_zset_key(hour_str)

        def zadd_buffered(key: str, member: str, score: int) -> None:
            buf = zset_buffers.setdefault(key, {})
            buf[member] = score
            if len(buf) >= ZADD_CHUNK:
                target.zadd(key, buf)
                emit()
                zset_buffers[key] = {}

        for lang, article, views in kept:
            target.set(RedisKeys.article_views_key(lang, hour_str, article), views, ex=HOURLY_RAW_TTL_SECONDS)
            emit()
            zadd_buffered(RedisKeys.hourly_zset_key(lang, hour_str), article, views)
            zadd_buffered(global_key, f"{lang}:{article}", views)

        for key, buffer in zset_buffers.items():
            if buffer:
                target.zadd(key, buffer)
                emit()

        for lang in self.languages:
            names = names_by_lang[lang]
            hll_key = RedisKeys.hll_unique_articles_key(lang, hour_str)
            for i in range(0, len(names), PFADD_CHUNK):
                target.pfadd(hll_key, *names[i:i + PFADD_CHUNK])
                emit()

        ttl_targets = []
        for lang in self.languages:
            ttl_targets.append(RedisKeys.hourly_zset_key(lang, hour_str))
            ttl_targets.append(RedisKeys.hll_unique_articles_key(lang, hour_str))
        ttl_targets.append(global_key)
        for key in ttl_targets:
            target.expire(key, HOURLY_RAW_TTL_SECONDS)
            emit()
        for lang in self.languages:
            target.set(RedisKeys.lang_total_views_key(lang, hour_str), lang_totals[lang], ex=DAILY_AGGREGATE_TTL_SECONDS)
            emit()
        flush(force=True)

        # 4. Métadonnées
        self.redis.set(RedisKeys.latest_hour_key(), hour_str)
        self.redis.sadd(RedisKeys.languages_key(), *self.languages)
        if hour_str not in self.redis.lrange(RedisKeys.ingested_hours_key(), 0, -1):
            self.redis.rpush(RedisKeys.ingested_hours_key(), hour_str)

        # 5. Agrégat glissant 24 h
        if compute_rolling_24h:
            self._compute_rolling_24h(dt)

        redis_time = time.perf_counter() - redis_start
        total_time = time.perf_counter() - start_time

        return {
            "hour": hour_str,
            "file": file_path.name,
            "file_size_bytes": file_path.stat().st_size,
            "lines_total": clean_stats.get("lines_total", 0),
            "lines_kept": clean_stats.get("lines_kept", 0),
            "records_count": len(kept),
            "distinct_articles_cleaned": len(aggregated),
            "commands_count": commands,
            "clean_time_sec": read_and_clean_time,
            "redis_time_sec": redis_time,
            "total_time_sec": total_time,
            "records_per_sec": len(kept) / redis_time if redis_time > 0 else 0.0,
            "commands_per_sec": commands / redis_time if redis_time > 0 else 0.0,
            "pipelined": use_pipeline,
            "cleaning": clean_stats,
        }

    def _compute_rolling_24h(self, current_dt: datetime) -> None:
        """Agrège les 24 dernières heures présentes en Redis avec ZUNIONSTORE (une clé par langue)."""
        current_hour_str = current_dt.strftime("%Y-%m-%dT%H")
        past_hours = [
            (current_dt - timedelta(hours=i)).strftime("%Y-%m-%dT%H")
            for i in range(ROLLING_WINDOW_HOURS)
        ]

        check = self.redis.pipeline(transaction=False)
        layout = []
        for lang in self.languages:
            for h in past_hours:
                key = RedisKeys.hourly_zset_key(lang, h)
                layout.append((lang, key))
                check.exists(key)
        exists_flags = check.execute()

        existing_by_lang: Dict[str, List[str]] = {lang: [] for lang in self.languages}
        for (lang, key), flag in zip(layout, exists_flags):
            if flag:
                existing_by_lang[lang].append(key)

        pipe = self.redis.pipeline(transaction=False)
        for lang, keys in existing_by_lang.items():
            if keys:
                dest = RedisKeys.rolling_24h_zset_key(lang, current_hour_str)
                pipe.zunionstore(dest, keys)
                pipe.expire(dest, DAILY_AGGREGATE_TTL_SECONDS)
        pipe.execute()

    # ------------------------------------------------------------------
    def ingest_directory_chronologically(
        self,
        dir_path: Path = RAW_DATA_DIR,
        use_pipeline: bool = True,
        max_files: Optional[int] = None,
        files: Optional[List[Path]] = None,
        min_views: int = MIN_VIEWS_PER_HOUR,
    ) -> List[Dict[str, float]]:
        """
        Ingère les dumps réels dans l'ordre chronologique (horodatage du nom de fichier).
        Lève FileNotFoundError, avec la commande à lancer, si aucun dump n'a été téléchargé.
        """
        dir_path = Path(dir_path)
        all_files = list(files) if files is not None else sorted(dir_path.glob("pageviews-*.gz"))
        if not all_files:
            raise FileNotFoundError(
                f"Aucun dump 'pageviews-*.gz' dans {dir_path}.\n"
                "Téléchargez de vrais dumps Wikimedia, par exemple :\n"
                "  python -m src.cli --download --start 2026-11-17T00 --hours 24"
            )

        all_files.sort(key=lambda p: self.extract_timestamp_from_filename(p.name) or datetime.min)
        if max_files:
            all_files = all_files[:max_files]

        stamps = [self.extract_timestamp_from_filename(p.name) for p in all_files]
        for previous, current in zip(stamps, stamps[1:]):
            if previous and current and current - previous != timedelta(hours=1):
                logger.warning("Trou dans les dumps entre %s et %s (heures manquantes).", previous, current)

        logger.info("Ingestion chronologique de %d fichiers horaires...", len(all_files))
        results = []
        for idx, file_path in enumerate(all_files, start=1):
            stats = self.ingest_hour_file(file_path, use_pipeline=use_pipeline, min_views=min_views)
            results.append(stats)
            logger.info(
                "[%d/%d] %s | pages stockées : %d | %.0f pages/s | %s",
                idx, len(all_files), stats["hour"], stats["records_count"],
                stats["records_per_sec"], "pipeline" if use_pipeline else "unitaire",
            )
        return results
