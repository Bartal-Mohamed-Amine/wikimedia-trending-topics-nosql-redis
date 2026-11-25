"""
Comparaison de deux variantes de modèle Redis sur les enregistrements d'UN dump Wikimedia RÉEL :
  - V1 : une clé STRING par (langue, heure, article) + ZSET horaire   (variante retenue par l'ingester)
  - V2 : un HASH par (langue, heure) + ZSET horaire
Mesure : débit d'écriture (pipeline), latence de lecture unitaire, nombre de clés, mémoire Redis.
Base dédiée REDIS_BENCH_DB (FLUSHDB). Aucune donnée générée : les enregistrements viennent du dump.

    python -m src.benchmark.bench_variants --max-records 50000
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import argparse
import gzip
import random
import time
import numpy as np
from tabulate import tabulate

from data.cleaner import WikimediaCleaner
from src.benchmark.common import pick_real_dumps, environment_metadata, write_results, used_memory_bytes
from src.config import MIN_VIEWS_PER_HOUR, DEFAULT_LANGUAGES, REDIS_BENCH_DB
from src.redis_client import get_benchmark_connection

READ_SAMPLE = 2000
SEED = 20261124  # seed fixe : seul le choix des clés lues est tiré au sort


def load_real_records(path: Path, max_records: int, min_views: int):
    """Premiers `max_records` (langue, article, vues) du dump réel, après nettoyage et seuil."""
    cleaner = WikimediaCleaner(target_languages=DEFAULT_LANGUAGES)
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
        aggregated = cleaner.aggregate_hourly_records(handle)
    records = [(lang, art, views) for (lang, art), views in aggregated.items() if views >= min_views]
    return records[:max_records]


def run_variants_benchmark(max_records: int = 50000, min_views: int = MIN_VIEWS_PER_HOUR):
    dump = pick_real_dumps(1)[0]
    hour = dump.name.split("-")[1] + "T" + dump.name.split("-")[2][:2]
    records = load_real_records(dump, max_records, min_views)
    if not records:
        raise RuntimeError(f"Aucun enregistrement exploitable dans {dump.name} (min_views={min_views}).")

    redis_client = get_benchmark_connection()
    rng = random.Random(SEED)
    sample = rng.sample(records, min(READ_SAMPLE, len(records)))
    print(f"\n=== BENCHMARK DES VARIANTES (dump réel {dump.name}, {len(records):,} enregistrements) ===\n")

    def run_variant(name, write_fn, read_fn):
        redis_client.flushdb()
        mem_before = used_memory_bytes(redis_client)
        t0 = time.perf_counter()
        pipe = redis_client.pipeline(transaction=False)
        for i, rec in enumerate(records, 1):
            write_fn(pipe, *rec)
            if i % 2000 == 0:
                pipe.execute()
        pipe.execute()
        write_time = time.perf_counter() - t0
        latencies = []
        for lang, art, _ in sample:
            t_read = time.perf_counter()
            read_fn(redis_client, lang, art)
            latencies.append((time.perf_counter() - t_read) * 1000.0)
        return {
            "write_ops_per_s": (len(records) * 2) / write_time,
            "read_p50_ms": float(np.percentile(latencies, 50)),
            "read_p95_ms": float(np.percentile(latencies, 95)),
            "read_p99_ms": float(np.percentile(latencies, 99)),
            "keys": redis_client.dbsize(),
            "memory_mb": (used_memory_bytes(redis_client) - mem_before) / (1024 * 1024),
        }

    results = {
        "V1 - STRING par article + ZSET": run_variant(
            "v1",
            lambda p, lang, art, v: (p.set(f"v1:views:{{{lang}}}:{hour}:{art}", v),
                                     p.zadd(f"v1:zset:{{{lang}}}:{hour}", {art: v})),
            lambda r, lang, art: r.get(f"v1:views:{{{lang}}}:{hour}:{art}"),
        ),
        "V2 - HASH par heure + ZSET": run_variant(
            "v2",
            lambda p, lang, art, v: (p.hset(f"v2:hash:{{{lang}}}:{hour}", art, v),
                                     p.zadd(f"v2:zset:{{{lang}}}:{hour}", {art: v})),
            lambda r, lang, art: r.hget(f"v2:hash:{{{lang}}}:{hour}", art),
        ),
    }
    redis_client.flushdb()

    rows = [[n, f"{r['write_ops_per_s']:,.0f}", f"{r['read_p50_ms']:.3f}", f"{r['read_p95_ms']:.3f}",
             f"{r['read_p99_ms']:.3f}", f"{r['keys']:,}", f"{r['memory_mb']:.1f}"] for n, r in results.items()]
    table = tabulate(rows, headers=["Variante", "Écriture (ops/s)", "Lecture p50 (ms)", "p95 (ms)", "p99 (ms)",
                                    "Clés", "Mémoire Redis (Mo)"], tablefmt="github")
    print(table)
    meta = environment_metadata(redis_client)
    meta.update({"dump": dump.name, "enregistrements": len(records), "min_views": min_views,
                 "lectures_mesurées": len(sample), "seed_tirage_des_clés_lues": SEED, "redis_db": REDIS_BENCH_DB})
    out = write_results("bench_variants", "Comparaison des variantes de conception (dump Wikimedia réel)", table,
                        {"meta": meta, "results": results})
    print(f"\nRésultats enregistrés dans {out}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--max-records", type=int, default=50000)
    parser.add_argument("--min-views", type=int, default=MIN_VIEWS_PER_HOUR)
    args = parser.parse_args()
    run_variants_benchmark(args.max_records, args.min_views)
