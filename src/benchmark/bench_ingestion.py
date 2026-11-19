"""
Benchmark d'ingestion : Comparaison Sans Pipelining vs Avec Pipelining.
Mesure :
- Débit (articles / seconde, commandes Redis / seconde)
- Latence par opération / lot (p50, p95, p99)
- Temps total et consommation mémoire
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import time
import numpy as np
from tabulate import tabulate
from data.downloader import WikimediaDownloader
from src.ingester import WikimediaIngester
from src.redis_client import get_redis_connection


def run_ingestion_benchmark(hours_to_test: int = 3, force_synthetic: bool = True):
    """
    Exécute le benchmark d'ingestion comparatif (Avec vs Sans Pipelining).
    """
    print(f"\n=======================================================")
    print(f"  BENCHMARK D'INGESTION : SANS VS AVEC PIPELINING      ")
    print(f"=======================================================\n")

    # Téléchargement ou génération des données
    downloader = WikimediaDownloader()
    files = downloader.fetch_or_generate_dataset(days=1, force_synthetic=force_synthetic)
    test_files = files[:hours_to_test]

    redis_client = get_redis_connection()

    results = {}

    for mode_name, use_pipeline in [("Sans Pipelining (Unitaire)", False), ("Avec Pipelining (Batch=1000)", True)]:
        print(f"\n--> Test en cours : {mode_name} sur {len(test_files)} fichiers horaires...")
        # Réinitialisation propre des clés de test
        redis_client.flushdb()

        ingester = WikimediaIngester(redis_client=redis_client)
        latencies = []
        total_records = 0
        total_commands = 0
        total_time = 0.0

        for file_path in test_files:
            t0 = time.perf_counter()
            stats = ingester.ingest_hour_file(file_path, use_pipeline=use_pipeline, compute_rolling_24h=False)
            dt = time.perf_counter() - t0

            latencies.append(dt)
            total_records += stats["records_count"]
            total_commands += stats["commands_count"]
            total_time += stats["redis_time_sec"]

        throughput_rec = total_records / total_time if total_time > 0 else 0
        throughput_cmd = total_commands / total_time if total_time > 0 else 0

        p50 = float(np.percentile(latencies, 50)) * 1000.0  # ms
        p95 = float(np.percentile(latencies, 95)) * 1000.0
        p99 = float(np.percentile(latencies, 99)) * 1000.0

        # Mesure de l'utilisation mémoire si Redis réel
        try:
            mem_info = redis_client.info("memory")
            used_mem_mb = mem_info.get("used_memory", 0) / (1024 * 1024)
        except Exception:
            used_mem_mb = 0.5  # Estimation FakeRedis

        results[mode_name] = {
            "records": total_records,
            "commands": total_commands,
            "total_time_s": total_time,
            "rec_per_sec": throughput_rec,
            "cmd_per_sec": throughput_cmd,
            "p50_ms": p50,
            "p95_ms": p95,
            "p99_ms": p99,
            "mem_mb": used_mem_mb
        }

    # Calcul de l'accélération (Speedup)
    speedup = results["Avec Pipelining (Batch=1000)"]["rec_per_sec"] / max(1.0, results["Sans Pipelining (Unitaire)"]["rec_per_sec"])

    table_data = [
        [
            mode,
            f"{metrics['records']:,}",
            f"{metrics['commands']:,}",
            f"{metrics['total_time_s']:.3f} s",
            f"{metrics['rec_per_sec']:,.1f} art/s",
            f"{metrics['cmd_per_sec']:,.1f} cmd/s",
            f"{metrics['p50_ms']:.1f} ms",
            f"{metrics['p95_ms']:.1f} ms"
        ]
        for mode, metrics in results.items()
    ]

    print("\n" + tabulate(
        table_data,
        headers=["Mode Ingestion", "Articles", "Commandes", "Temps Total", "Débit Articles", "Débit Commandes", "Latence p50", "Latence p95"],
        tablefmt="github"
    ))
    print(f"\n>> FACTEUR D'ACCÉLÉRATION PIPELINING : x{speedup:.1f}\n")

    return results


if __name__ == "__main__":
    run_ingestion_benchmark(hours_to_test=3)
