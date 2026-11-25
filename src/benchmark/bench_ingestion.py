"""
Benchmark d'ingestion sur de VRAIS dumps Wikimedia : sans pipelining vs avec pipelining.

Même fichiers, mêmes commandes Redis ; seul le mode d'envoi change (un aller-retour par commande
vs lots de 1000). Mesure : débit (pages/s, commandes/s), durée par fichier (p50/p95), mémoire Redis.
Utilise la base dédiée REDIS_BENCH_DB (FLUSHDB) : la base de travail n'est jamais effacée.

    python -m src.benchmark.bench_ingestion --hours 3
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import argparse
import time
import numpy as np
from tabulate import tabulate

from src.benchmark.common import pick_real_dumps, environment_metadata, write_results, used_memory_bytes
from src.config import MIN_VIEWS_PER_HOUR, REDIS_BENCH_DB
from src.ingester import WikimediaIngester
from src.redis_client import get_benchmark_connection


def run_ingestion_benchmark(hours_to_test: int = 3, min_views: int = MIN_VIEWS_PER_HOUR):
    files = pick_real_dumps(hours_to_test)
    redis_client = get_benchmark_connection()

    print("\n=== BENCHMARK D'INGESTION : SANS vs AVEC PIPELINING (dumps réels) ===")
    print(f"Fichiers : {', '.join(f.name for f in files)} | base Redis db={REDIS_BENCH_DB} | min_views={min_views}\n")

    results = {}
    for mode_name, use_pipeline in [("Sans pipelining (unitaire)", False), ("Avec pipelining (lots de 1000)", True)]:
        redis_client.flushdb()
        mem_before = used_memory_bytes(redis_client)
        ingester = WikimediaIngester(redis_client=redis_client)

        durations, records, commands, redis_time = [], 0, 0, 0.0
        for path in files:
            stats = ingester.ingest_hour_file(path, use_pipeline=use_pipeline,
                                              compute_rolling_24h=False, min_views=min_views)
            durations.append(stats["redis_time_sec"])
            records += stats["records_count"]
            commands += stats["commands_count"]
            redis_time += stats["redis_time_sec"]

        results[mode_name] = {
            "files": len(files),
            "pages_stored": records,
            "commands": commands,
            "redis_time_s": redis_time,
            "pages_per_s": records / redis_time if redis_time else 0.0,
            "commands_per_s": commands / redis_time if redis_time else 0.0,
            "per_file_p50_s": float(np.percentile(durations, 50)),
            "per_file_p95_s": float(np.percentile(durations, 95)),
            "redis_memory_delta_mb": (used_memory_bytes(redis_client) - mem_before) / (1024 * 1024),
            "dbsize": redis_client.dbsize(),
        }

    base = results["Sans pipelining (unitaire)"]["pages_per_s"]
    fast = results["Avec pipelining (lots de 1000)"]["pages_per_s"]
    speedup = fast / base if base else float("nan")

    rows = [[
        mode, f"{r['pages_stored']:,}", f"{r['commands']:,}", f"{r['redis_time_s']:.2f} s",
        f"{r['pages_per_s']:,.0f}", f"{r['commands_per_s']:,.0f}",
        f"{r['per_file_p50_s']:.2f} s", f"{r['per_file_p95_s']:.2f} s",
        f"{r['redis_memory_delta_mb']:.1f} Mo", f"{r['dbsize']:,}",
    ] for mode, r in results.items()]
    table = tabulate(rows, headers=["Mode", "Pages stockées", "Commandes", "Temps Redis", "Pages/s", "Cmd/s",
                                    "p50 / fichier", "p95 / fichier", "Δ mémoire Redis", "Clés"], tablefmt="github")
    print(table)
    print(f"\nAccélération du pipelining (pages/s) : x{speedup:.2f}")
    note = ("Le gain dépend de la latence réseau vers Redis : sur localhost il est plus faible que "
            "sur un Redis distant. p95 sur peu de fichiers = valeur proche du maximum.")
    print(note)

    meta = environment_metadata(redis_client)
    meta.update({"dumps": ", ".join(f.name for f in files), "min_views": min_views, "redis_db": REDIS_BENCH_DB})
    out = write_results(
        "bench_ingestion", "Benchmark d'ingestion (dumps Wikimedia réels)",
        table + f"\n\n**Accélération du pipelining (pages/s) : x{speedup:.2f}**\n\n_{note}_",
        {"meta": meta, "results": results, "speedup": speedup},
    )
    print(f"\nRésultats enregistrés dans {out}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=int, default=3, help="Nombre de dumps horaires à ingérer par mode")
    parser.add_argument("--min-views", type=int, default=MIN_VIEWS_PER_HOUR)
    args = parser.parse_args()
    run_ingestion_benchmark(args.hours, args.min_views)
