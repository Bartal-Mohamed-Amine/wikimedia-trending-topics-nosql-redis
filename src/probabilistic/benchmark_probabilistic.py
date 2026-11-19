"""
Benchmark comparatif rigoureux entre Compteurs Exacts et Structures Probabilistes :
- Exact vs HyperLogLog (Cardinalité)
- Exact vs Count-Min Sketch (Fréquence)
- Exact vs Space-Saving (Top-K Heavy Hitters)
- Exact vs Bloom Filter (Appartenance / Faux Positifs)
Évalue : Empreinte mémoire (octets), Précision / Erreur relative, Vitesse d'exécution.
"""
import sys
from pathlib import Path

# Assure l'accès au namespace racine
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import random
import time
import math
import numpy as np
from typing import Dict, Any, List
from tabulate import tabulate

from src.probabilistic.hyperloglog import LocalHyperLogLog
from src.probabilistic.count_min_sketch import CountMinSketch
from src.probabilistic.bloom_filter import BloomFilter
from src.probabilistic.space_saving import SpaceSavingTopK


def run_probabilistic_benchmark(num_items: int = 50000, zipf_param: float = 1.2) -> Dict[str, Any]:
    """
    Exécute un protocole d'évaluation complet sur une distribution de Zipf réaliste.
    """
    print(f"\n[BENCHMARK] Génération de {num_items} consultations selon une loi de Zipf (s={zipf_param})...")

    # 1. Génération de flux synthétique réaliste
    unique_articles = [f"Article_{i:05d}" for i in range(1, 10001)]
    # Poids de Zipf
    weights = [1.0 / (i ** zipf_param) for i in range(1, len(unique_articles) + 1)]
    total_w = sum(weights)
    probabilities = [w / total_w for w in weights]

    stream = random.choices(unique_articles, weights=probabilities, k=num_items)

    # -------------------------------------------------------------
    # 1. CARDINALITÉ : Exact Set vs HyperLogLog
    # -------------------------------------------------------------
    print("--> Test 1 : Cardinalité (Exact Set vs HyperLogLog)...")
    exact_set = set()
    hll = LocalHyperLogLog(p=14)

    t0 = time.perf_counter()
    for item in stream:
        exact_set.add(item)
    exact_card_time = time.perf_counter() - t0

    t0 = time.perf_counter()
    for item in stream:
        hll.add(item)
    hll_time = time.perf_counter() - t0

    exact_card = len(exact_set)
    hll_estimate = hll.count()
    hll_error_pct = abs(hll_estimate - exact_card) / exact_card * 100.0
    exact_card_mem = sum(len(x.encode("utf-8")) + 56 for x in exact_set) + 1024  # Estimation mémoire Set Python
    hll_mem = hll.memory_bytes()  # 16384 octets (16 Ko)

    # -------------------------------------------------------------
    # 2. FRÉQUENCE : Exact Dict vs Count-Min Sketch
    # -------------------------------------------------------------
    print("--> Test 2 : Fréquence (Exact Dict vs Count-Min Sketch)...")
    exact_freqs: Dict[str, int] = {}
    cms = CountMinSketch(epsilon=0.002, delta=0.01)

    t0 = time.perf_counter()
    for item in stream:
        exact_freqs[item] = exact_freqs.get(item, 0) + 1
    exact_freq_time = time.perf_counter() - t0

    t0 = time.perf_counter()
    for item in stream:
        cms.add(item, 1)
    cms_time = time.perf_counter() - t0

    # Mesure des erreurs d'estimation sur l'ensemble des articles distincts
    errors = []
    rel_errors = []
    for art, true_count in exact_freqs.items():
        est = cms.estimate(art)
        err = est - true_count
        errors.append(err)
        rel_errors.append(err / true_count)

    mae = float(np.mean(errors))
    rmse = float(np.sqrt(np.mean([e ** 2 for e in errors])))
    mean_rel_error_pct = float(np.mean(rel_errors)) * 100.0

    exact_freq_mem = len(exact_freqs) * 80 + 2048
    cms_mem = cms.memory_bytes()

    # -------------------------------------------------------------
    # 3. TOP-K : Exact Sorting vs Space-Saving
    # -------------------------------------------------------------
    print("--> Test 3 : Top-K Heavy Hitters (Exact vs Space-Saving)...")
    k = 20
    t0 = time.perf_counter()
    exact_top_k = sorted(exact_freqs.items(), key=lambda x: x[1], reverse=True)[:k]
    exact_top_k_set = {x[0] for x in exact_top_k}
    exact_topk_time = time.perf_counter() - t0

    ss = SpaceSavingTopK(capacity=60)
    t0 = time.perf_counter()
    for item in stream:
        ss.add(item, 1)
    ss_time = time.perf_counter() - t0

    ss_top_k = ss.get_top_k(k)
    ss_top_k_set = {x[0] for x in ss_top_k}

    # Calcul du recouvrement (Recall / Précision du Top-K)
    overlap = len(exact_top_k_set.intersection(ss_top_k_set))
    precision_top_k_pct = (overlap / k) * 100.0
    ss_mem = ss.memory_bytes()

    # -------------------------------------------------------------
    # 4. APPARTENANCE : Exact Set vs Bloom Filter
    # -------------------------------------------------------------
    print("--> Test 4 : Appartenance (Exact Set vs Bloom Filter)...")
    bf = BloomFilter(expected_elements=len(exact_set), false_positive_rate=0.01)
    for item in exact_set:
        bf.add(item)

    # Test avec 5 000 éléments absents pour mesurer le taux réel de faux positifs
    absent_queries = [f"Article_ABSENT_{j:05d}" for j in range(5000)]
    false_positives = sum(1 for q in absent_queries if bf.contains(q))
    empirical_fpr_pct = (false_positives / len(absent_queries)) * 100.0
    bf_mem = bf.memory_bytes()

    # -------------------------------------------------------------
    # SYNTHÈSE DES RÉSULTATS
    # -------------------------------------------------------------
    summary = {
        "cardinality": {
            "exact_count": exact_card,
            "hll_estimate": hll_estimate,
            "error_pct": round(hll_error_pct, 2),
            "exact_mem_bytes": exact_card_mem,
            "hll_mem_bytes": hll_mem,
            "mem_reduction_factor": round(exact_card_mem / hll_mem, 1)
        },
        "frequency": {
            "mae": round(mae, 2),
            "rmse": round(rmse, 2),
            "mean_rel_error_pct": round(mean_rel_error_pct, 2),
            "exact_mem_bytes": exact_freq_mem,
            "cms_mem_bytes": cms_mem,
            "mem_reduction_factor": round(exact_freq_mem / cms_mem, 1)
        },
        "top_k": {
            "k": k,
            "overlap_count": overlap,
            "precision_pct": round(precision_top_k_pct, 1),
            "exact_mem_bytes": exact_freq_mem,
            "ss_mem_bytes": ss_mem,
            "mem_reduction_factor": round(exact_freq_mem / ss_mem, 1)
        },
        "bloom_filter": {
            "expected_fpr_pct": 1.0,
            "empirical_fpr_pct": round(empirical_fpr_pct, 2),
            "exact_mem_bytes": exact_card_mem,
            "bf_mem_bytes": bf_mem,
            "mem_reduction_factor": round(exact_card_mem / bf_mem, 1)
        }
    }

    # Affichage du tableau comparatif
    table_data = [
        ["HyperLogLog (Cardinalité)", f"{exact_card_mem / 1024:.1f} Ko", f"{hll_mem / 1024:.1f} Ko", f"{hll_error_pct:.2f}% erreur", f"÷{summary['cardinality']['mem_reduction_factor']}"],
        ["Count-Min Sketch (Fréquence)", f"{exact_freq_mem / 1024:.1f} Ko", f"{cms_mem / 1024:.1f} Ko", f"MAE: {mae:.1f} vues", f"÷{summary['frequency']['mem_reduction_factor']}"],
        ["Space-Saving (Top-20)", f"{exact_freq_mem / 1024:.1f} Ko", f"{ss_mem / 1024:.1f} Ko", f"{precision_top_k_pct:.1f}% précision", f"÷{summary['top_k']['mem_reduction_factor']}"],
        ["Bloom Filter (Appartenance)", f"{exact_card_mem / 1024:.1f} Ko", f"{bf_mem / 1024:.1f} Ko", f"FPR: {empirical_fpr_pct:.2f}%", f"÷{summary['bloom_filter']['mem_reduction_factor']}"]
    ]
    print("\n" + tabulate(
        table_data,
        headers=["Structure", "Mémoire Exacte", "Mémoire Probabiliste", "Précision / Erreur", "Gain Mémoire"],
        tablefmt="github"
    ))

    return summary


if __name__ == "__main__":
    run_probabilistic_benchmark()
