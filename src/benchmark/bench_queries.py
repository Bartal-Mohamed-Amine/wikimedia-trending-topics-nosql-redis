"""
Benchmark de performance des requêtes analytiques (Latence et QPS).
Mesure les temps de réponse p50, p95, p99 pour chaque type de requête.
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import time
import numpy as np
from tabulate import tabulate
from src.queries import QueryEngine
from src.spike_detector import SpikeDetector
from src.redis_client import get_redis_connection
from data.dataset_generator import generate_wikimedia_dumps
from src.ingester import WikimediaIngester


def run_queries_benchmark(iterations: int = 200):
    """
    Exécute les tests de charge sur les requêtes typiques du moteur.
    """
    print(f"\n=======================================================")
    print(f"  BENCHMARK DE PERFORMANCE DES REQUÊTES (LATENCE & QPS)")
    print(f"=======================================================\n")

    redis_client = get_redis_connection()
    # Si la base est vide, ingérer un jeu de données de test
    if not redis_client.get("wiki:meta:latest_hour"):
        print("--> Base vide : génération et ingestion préalable de 24h de données...")
        files = generate_wikimedia_dumps(days=1)
        ingester = WikimediaIngester(redis_client=redis_client)
        ingester.ingest_directory_chronologically(max_files=12)

    query_engine = QueryEngine(redis_client)
    spike_detector = SpikeDetector(redis_client, query_engine)

    queries_to_test = [
        ("Top-10 Dernière Heure (Langue)", lambda: query_engine.get_top_k_last_hour("en", k=10)),
        ("Top-10 24h Glissantes (Union)", lambda: query_engine.get_top_k_24h("en", k=10)),
        ("Top-10 Global Multi-langues", lambda: query_engine.get_global_top_k_last_hour(k=10)),
        ("Vues Exactes d'un Article", lambda: query_engine.get_article_views("en", "Artificial_intelligence")),
        ("Historique Temporel (24h)", lambda: query_engine.get_article_history("en", "Artificial_intelligence", hours_back=24)),
        ("Comparaison de 3 Articles", lambda: query_engine.compare_articles("en", ["Artificial_intelligence", "ChatGPT", "Elon_Musk"], hours_back=12)),
        ("Part de Marché des Langues", lambda: query_engine.get_language_market_share()),
        ("Détection de Pics (Spikes)", lambda: spike_detector.detect_spikes_for_language("en"))
    ]

    bench_results = []

    for name, query_fn in queries_to_test:
        latencies_ms = []
        # Warmup
        for _ in range(5):
            query_fn()

        t_start = time.perf_counter()
        for _ in range(iterations):
            t0 = time.perf_counter()
            query_fn()
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        total_time = time.perf_counter() - t_start

        qps = iterations / total_time if total_time > 0 else 0
        p50 = float(np.percentile(latencies_ms, 50))
        p95 = float(np.percentile(latencies_ms, 95))
        p99 = float(np.percentile(latencies_ms, 99))

        bench_results.append([name, f"{qps:,.1f} req/s", f"{p50:.2f} ms", f"{p95:.2f} ms", f"{p99:.2f} ms"])

    print("\n" + tabulate(
        bench_results,
        headers=["Type de Requête", "Débit (QPS)", "Latence p50", "Latence p95", "Latence p99"],
        tablefmt="github"
    ))


if __name__ == "__main__":
    run_queries_benchmark()
