"""
Benchmark : compteurs EXACTS vs structures probabilistes, sur de VRAIS dumps Wikimedia.

Aucun flux n'est généré. Les mises à jour sont les enregistrements (article, vues) des dumps horaires
téléchargés, nettoyés comme dans l'ingestion :
  - Cardinalité : ensemble exact des articles distincts vs HyperLogLog (+ HLL natif de Redis si disponible)
  - Fréquence   : dictionnaire exact des vues cumulées vs Count-Min Sketch (mises à jour pondérées par les vues)
  - Top-K       : tri exact vs Space-Saving (poids = vues)
  - Appartenance: ensemble exact vs filtre de Bloom ; les requêtes « absentes » sont de vrais titres
                  apparus dans la DERNIÈRE heure et jamais vus dans les heures précédentes.

Mémoire : empreinte Python mesurée récursivement avec sys.getsizeof (chaînes et entiers inclus),
à côté de la taille théorique annoncée par chaque structure.

    python -m src.probabilistic.benchmark_probabilistic --hours 3 --lang en
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import argparse
import gzip
import time
from typing import Any, Dict, List, Tuple

from tabulate import tabulate

from data.cleaner import WikimediaCleaner
from src.benchmark.common import pick_real_dumps, environment_metadata, write_results
from src.config import MIN_VIEWS_PER_HOUR
from src.probabilistic.hyperloglog import LocalHyperLogLog
from src.probabilistic.count_min_sketch import CountMinSketch
from src.probabilistic.bloom_filter import BloomFilter
from src.probabilistic.space_saving import SpaceSavingTopK


def deep_getsizeof(obj: Any, seen: set = None) -> int:
    """Taille Python récursive (conteneurs, chaînes, entiers) sans compter deux fois un même objet."""
    seen = set() if seen is None else seen
    if id(obj) in seen:
        return 0
    seen.add(id(obj))
    size = sys.getsizeof(obj)
    if isinstance(obj, dict):
        size += sum(deep_getsizeof(k, seen) + deep_getsizeof(v, seen) for k, v in obj.items())
    elif isinstance(obj, (list, tuple, set, frozenset)):
        size += sum(deep_getsizeof(i, seen) for i in obj)
    return size


def load_hours(files: List[Path], lang: str, min_views: int) -> List[Dict[str, int]]:
    """Un dict {article: vues} par heure, pour la langue demandée (données réelles nettoyées)."""
    cleaner = WikimediaCleaner(target_languages=[lang])
    hours = []
    for path in files:
        with gzip.open(path, "rt", encoding="utf-8", errors="replace") as handle:
            aggregated = cleaner.aggregate_hourly_records(handle)
        hours.append({art: v for (_, art), v in aggregated.items() if v >= min_views})
    return hours


def run_probabilistic_benchmark(hours: int = 3, lang: str = "en", min_views: int = MIN_VIEWS_PER_HOUR,
                                top_k: int = 20, cms_epsilon: float = 0.0001, ss_capacity: int = 1000,
                                bloom_fpr: float = 0.01) -> Dict[str, Any]:
    if hours < 2:
        raise ValueError("--hours doit valoir au moins 2 : les titres de la dernière heure servent de requêtes absentes.")
    files = pick_real_dumps(hours)
    print(f"\n=== STRUCTURES PROBABILISTES vs EXACT (dumps réels : {files[0].name} -> {files[-1].name}, langue {lang}) ===")
    hour_data = load_hours(files, lang, min_views)
    train, probe = hour_data[:-1], hour_data[-1]
    stream = [(art, v) for hour in train for art, v in hour.items()]
    total_updates = len(stream)
    print(f"{total_updates:,} mises à jour (article, vues) sur {len(train)} heure(s) d'entraînement\n")

    results: Dict[str, Any] = {}

    # --- Cardinalité ---------------------------------------------------------
    t0 = time.perf_counter()
    exact_set = set(art for art, _ in stream)
    t_exact = time.perf_counter() - t0
    hll = LocalHyperLogLog(p=14)
    t0 = time.perf_counter()
    for art, _ in stream:
        hll.add(art)
    t_hll = time.perf_counter() - t0
    exact_card, hll_est = len(exact_set), hll.count()
    results["cardinality"] = {
        "exact": exact_card, "hll_estimate": hll_est,
        "error_pct": abs(hll_est - exact_card) / exact_card * 100.0,
        "exact_mem_bytes": deep_getsizeof(exact_set), "hll_mem_bytes": deep_getsizeof(hll.registers),
        "exact_time_s": t_exact, "hll_time_s": t_hll,
    }

    # --- Fréquence -----------------------------------------------------------
    exact_freq: Dict[str, int] = {}
    t0 = time.perf_counter()
    for art, v in stream:
        exact_freq[art] = exact_freq.get(art, 0) + v
    t_exact_f = time.perf_counter() - t0
    cms = CountMinSketch(epsilon=cms_epsilon, delta=0.01)
    t0 = time.perf_counter()
    for art, v in stream:
        cms.add(art, v)
    t_cms = time.perf_counter() - t0

    errors = [(cms.estimate(a) - c, c) for a, c in exact_freq.items()]
    heavy = sorted(exact_freq.items(), key=lambda x: x[1], reverse=True)[:top_k]
    heavy_rel = [(cms.estimate(a) - c) / c * 100.0 for a, c in heavy]
    results["frequency"] = {
        "total_views": cms.total_count, "epsilon": cms_epsilon, "width": cms.width, "depth": cms.depth,
        "max_theoretical_overestimate": cms_epsilon * cms.total_count,
        "mean_abs_error_views": sum(abs(e) for e, _ in errors) / len(errors),
        "max_abs_error_views": max(e for e, _ in errors),
        "mean_rel_error_pct_all_articles": sum(e / c for e, c in errors) / len(errors) * 100.0,
        "mean_rel_error_pct_top_k": sum(heavy_rel) / len(heavy_rel),
        "never_underestimates": all(e >= 0 for e, _ in errors),
        "exact_mem_bytes": deep_getsizeof(exact_freq), "cms_mem_bytes_python": deep_getsizeof(cms.table),
        "cms_mem_bytes_theoretical_32bit": cms.memory_bytes(),
        "exact_time_s": t_exact_f, "cms_time_s": t_cms,
    }

    # --- Top-K ---------------------------------------------------------------
    ss = SpaceSavingTopK(capacity=ss_capacity)
    t0 = time.perf_counter()
    for art, v in stream:
        ss.add(art, v)
    t_ss = time.perf_counter() - t0
    exact_top = [a for a, _ in heavy]
    ss_top = [a for a, _, _ in ss.get_top_k(top_k)]
    overlap = len(set(exact_top) & set(ss_top))
    results["top_k"] = {
        "k": top_k, "capacity": ss_capacity, "overlap": overlap, "precision_pct": overlap / top_k * 100.0,
        "exact_mem_bytes": deep_getsizeof(exact_freq), "ss_mem_bytes_python": deep_getsizeof(ss.counters),
        "ss_mem_bytes_theoretical": ss.memory_bytes(), "ss_time_s": t_ss,
    }

    # --- Appartenance --------------------------------------------------------
    bloom = BloomFilter(expected_elements=len(exact_set), false_positive_rate=bloom_fpr)
    for art in exact_set:
        bloom.add(art)
    false_negatives = sum(1 for art in exact_set if not bloom.contains(art))
    absent = [art for art in probe if art not in exact_set][:50000]
    false_positives = sum(1 for art in absent if bloom.contains(art))
    results["bloom"] = {
        "elements": len(exact_set), "target_fpr_pct": bloom_fpr * 100.0, "absent_queries": len(absent),
        "false_positives": false_positives,
        "empirical_fpr_pct": (false_positives / len(absent) * 100.0) if absent else None,
        "false_negatives": false_negatives,
        "exact_mem_bytes": deep_getsizeof(exact_set), "bloom_mem_bytes": bloom.memory_bytes(),
    }

    # --- HLL natif Redis vs ensemble exact Redis (mémoire serveur réelle) -----
    redis_note = "non mesuré (Redis injoignable)"
    try:
        from src.redis_client import get_benchmark_connection
        client = get_benchmark_connection()
        client.flushdb()
        names = list(exact_set)
        pipe = client.pipeline(transaction=False)
        for i in range(0, len(names), 1000):
            pipe.sadd("bench:exact_set", *names[i:i + 1000])
            pipe.pfadd("bench:hll", *names[i:i + 1000])
        pipe.execute()
        results["redis_native"] = {
            "exact_set_bytes": client.memory_usage("bench:exact_set"),
            "hll_bytes": client.memory_usage("bench:hll"),
            "hll_estimate": client.pfcount("bench:hll"),
            "exact": client.scard("bench:exact_set"),
        }
        r = results["redis_native"]
        r["hll_error_pct"] = abs(r["hll_estimate"] - r["exact"]) / r["exact"] * 100.0
        client.flushdb()
        redis_note = "mesuré sur le serveur Redis (MEMORY USAGE)"
    except Exception as exc:  # Redis facultatif pour ce benchmark
        redis_note = f"non mesuré ({type(exc).__name__}: {exc})"

    # --- Affichage -------------------------------------------------------------
    c, f, t, b = results["cardinality"], results["frequency"], results["top_k"], results["bloom"]
    kb = lambda n: f"{n / 1024:,.1f} Ko"
    rows = [
        ["HyperLogLog (p=14) - cardinalité", kb(c["exact_mem_bytes"]), kb(c["hll_mem_bytes"]),
         f"erreur {c['error_pct']:.2f} %", f"÷{c['exact_mem_bytes'] / c['hll_mem_bytes']:.1f}"],
        [f"Count-Min Sketch (ε={cms_epsilon}) - fréquence", kb(f["exact_mem_bytes"]), kb(f["cms_mem_bytes_python"]),
         f"erreur relative moy. top-{top_k} : {f['mean_rel_error_pct_top_k']:.3f} %", f"÷{f['exact_mem_bytes'] / f['cms_mem_bytes_python']:.1f}"],
        [f"Space-Saving (capacité {ss_capacity}) - top-{top_k}", kb(t["exact_mem_bytes"]), kb(t["ss_mem_bytes_python"]),
         f"{t['overlap']}/{top_k} articles communs", f"÷{t['exact_mem_bytes'] / t['ss_mem_bytes_python']:.1f}"],
        ["Bloom (FPR cible 1 %) - appartenance", kb(b["exact_mem_bytes"]), kb(b["bloom_mem_bytes"]),
         f"FPR mesuré {b['empirical_fpr_pct']:.2f} % ; faux négatifs {b['false_negatives']}" if b["empirical_fpr_pct"] is not None else "pas de titres absents",
         f"÷{b['exact_mem_bytes'] / b['bloom_mem_bytes']:.1f}"],
    ]
    table = tabulate(rows, headers=["Structure", "Mémoire exacte (Python)", "Mémoire structure", "Précision / erreur", "Gain"], tablefmt="github")
    print(table)
    extra = ""
    if "redis_native" in results:
        r = results["redis_native"]
        extra = (f"\n\n**Redis natif** ({redis_note}) : SET exact = {kb(r['exact_set_bytes'])}, "
                 f"HyperLogLog = {kb(r['hll_bytes'])}, erreur PFCOUNT = {r['hll_error_pct']:.2f} %.")
    else:
        extra = f"\n\n**Redis natif** : {redis_note}."
    print(extra)

    meta = environment_metadata()
    meta.update({"dumps": ", ".join(f.name for f in files), "langue": lang, "min_views": min_views,
                 "mises_à_jour_entraînement": total_updates, "articles_distincts": exact_card})
    out = write_results("bench_probabilistic", "Structures probabilistes vs exact (dumps Wikimedia réels)",
                        table + extra + "\n\n_Mémoire Python = sys.getsizeof récursif (chaînes et entiers inclus)._",
                        {"meta": meta, "results": results})
    print(f"\nRésultats enregistrés dans {out}")
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=int, default=3, help="Heures de dumps lues (la dernière sert de sonde pour Bloom)")
    parser.add_argument("--lang", default="en")
    parser.add_argument("--min-views", type=int, default=MIN_VIEWS_PER_HOUR)
    parser.add_argument("--top-k", type=int, default=20)
    parser.add_argument("--epsilon", type=float, default=0.0001, help="Précision du Count-Min Sketch")
    parser.add_argument("--ss-capacity", type=int, default=1000)
    args = parser.parse_args()
    run_probabilistic_benchmark(args.hours, args.lang, args.min_views, args.top_k, args.epsilon, args.ss_capacity)
