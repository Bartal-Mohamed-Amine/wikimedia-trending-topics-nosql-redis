"""
Benchmark de latence/débit des 12 requêtes sur les données RÉELLES déjà ingérées dans Redis.
Les articles testés sont lus dans le Top-K réel de la dernière heure (rien n'est codé en dur).

    python -m src.cli --download --start 2026-11-17T00 --hours 26
    python -m src.cli --ingest
    python -m src.benchmark.bench_queries --lang en --iterations 200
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

from src.benchmark.common import environment_metadata, write_results
from src.queries import QueryEngine
from src.spike_detector import SpikeDetector
from src.redis_client import get_redis_connection


def run_queries_benchmark(iterations: int = 200, lang: str = "en"):
    redis_client = get_redis_connection()
    query_engine = QueryEngine(redis_client)
    latest = query_engine.get_latest_hour()
    if not latest:
        raise FileNotFoundError(
            "Redis ne contient aucune donnée ingérée.\n"
            "  python -m src.cli --download --start 2026-11-17T00 --hours 26\n"
            "  python -m src.cli --ingest"
        )
    top = query_engine.get_top_k_last_hour(lang, k=3)
    if len(top) < 3:
        raise FileNotFoundError(f"Moins de 3 articles pour la langue '{lang}' à {latest} : données insuffisantes.")
    arts = [a for a, _ in top]
    top_views = top[0][1]
    spike_detector = SpikeDetector(redis_client, query_engine)

    queries = [
        ("R1 Top-10 dernière heure", lambda: query_engine.get_top_k_last_hour(lang, k=10)),
        ("R2 Top-10 24 h glissantes", lambda: query_engine.get_top_k_24h(lang, k=10)),
        ("R3 Top-10 global", lambda: query_engine.get_global_top_k_last_hour(k=10)),
        ("R4 Vues exactes (GET)", lambda: query_engine.get_article_views(lang, arts[0])),
        ("R5 Historique 24 h", lambda: query_engine.get_article_history(lang, arts[0], hours_back=24)),
        ("R6 Comparaison de 3 articles", lambda: query_engine.compare_articles(lang, arts, hours_back=12)),
        ("R7 Volume par langue", lambda: query_engine.get_total_views_by_language()),
        ("R8 Part de trafic par langue", lambda: query_engine.get_language_market_share()),
        ("R9 Rang (ZREVRANK)", lambda: query_engine.get_article_rank(lang, arts[0])),
        ("R10 Cardinalité (PFCOUNT)", lambda: query_engine.get_cardinality_unique_articles(lang)),
        ("R11 Articles volatils", lambda: query_engine.get_most_volatile_articles(lang)),
        ("R12 Plage de vues (ZRANGEBYSCORE)", lambda: query_engine.get_articles_in_view_range(lang, top_views // 2, top_views)),
        ("Détection de pics", lambda: spike_detector.detect_spikes_for_language(lang)),
    ]

    print(f"\n=== BENCHMARK DES REQUÊTES (données réelles, heure {latest}, langue {lang}) ===\n")
    rows, data = [], {}
    for name, fn in queries:
        for _ in range(5):
            fn()
        latencies = []
        t_start = time.perf_counter()
        for _ in range(iterations):
            t0 = time.perf_counter()
            fn()
            latencies.append((time.perf_counter() - t0) * 1000.0)
        total = time.perf_counter() - t_start
        stats = {"qps": iterations / total, "p50_ms": float(np.percentile(latencies, 50)),
                 "p95_ms": float(np.percentile(latencies, 95)), "p99_ms": float(np.percentile(latencies, 99))}
        data[name] = stats
        rows.append([name, f"{stats['qps']:,.0f}", f"{stats['p50_ms']:.3f}", f"{stats['p95_ms']:.3f}", f"{stats['p99_ms']:.3f}"])

    table = tabulate(rows, headers=["Requête", "Débit (req/s)", "p50 (ms)", "p95 (ms)", "p99 (ms)"], tablefmt="github")
    print(table)
    meta = environment_metadata(redis_client)
    meta.update({"latest_hour": latest, "lang": lang, "iterations": iterations,
                 "ingested_hours": len(query_engine.get_ingested_hours()), "articles_testés": ", ".join(arts)})
    out = write_results("bench_queries", "Benchmark des requêtes (données Wikimedia réelles)", table,
                        {"meta": meta, "results": data})
    print(f"\nRésultats enregistrés dans {out}")
    return data


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=200)
    parser.add_argument("--lang", default="en")
    args = parser.parse_args()
    run_queries_benchmark(args.iterations, args.lang)
