"""
Partie C — Analyse de la détection de pics sur TOUTE la période ingérée (ex. 7 jours = 168 heures).

La CLI (`--spikes`) ne juge que la dernière heure. Ce script rejoue le détecteur existant
(src/spike_detector.py, inchangé) sur chaque heure ingérée et chaque langue, en LECTURE SEULE,
puis résume :
  - nombre de pics par heure et par langue (et heures sans verdict, faute de 6 h d'historique) ;
  - répartition des sévérités ;
  - sensibilité au seuil de ratio (3 / 5 / 10, avec le même seuil de z-score) ;
  - part des pics dont la baseline stockée est ~0 (effet du seuil de stockage MIN_VIEWS) ;
  - articles les plus souvent en pic et pic le plus fort de chaque jour.

Aucune donnée n'est générée : seuls les compteurs déjà présents dans Redis sont lus.

    python -m src.benchmark.analyse_pics
    python -m src.benchmark.analyse_pics --langs en fr
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import argparse
import time
from collections import Counter, defaultdict
from typing import Any, Dict, List

from tabulate import tabulate

from src.benchmark.common import environment_metadata, write_results
from src.config import (
    SPIKE_MIN_BASELINE_HOURS,
    SPIKE_MIN_VIEWS,
    SPIKE_THRESHOLD_RATIO,
    SPIKE_ZSCORE_THRESHOLD,
)
from src.queries import QueryEngine
from src.redis_client import get_redis_connection
from src.spike_detector import SpikeDetector

RATIO_LEVELS = (3.0, 5.0, 10.0)
ZERO_BASELINE = 1.0  # baseline stockée < 1 vue/h : l'article était presque toujours sous le seuil de stockage


def run(langs: List[str], top: int) -> Dict[str, Any]:
    client = get_redis_connection()
    engine = QueryEngine(client)
    detector = SpikeDetector(client, engine)

    hours = sorted(engine.get_ingested_hours())
    if not hours:
        raise SystemExit("Redis est vide : lancez d'abord  python -m src.cli --ingest")
    langs = langs or engine.get_languages()

    print(f"\n=== ANALYSE DES PICS : {len(hours)} heures ({hours[0]} -> {hours[-1]}), langues {', '.join(langs)} ===")
    t0 = time.perf_counter()

    all_spikes: List[Dict[str, Any]] = []
    per_hour: Dict[str, Dict[str, int]] = defaultdict(dict)
    no_verdict_hours = 0
    for idx, hour in enumerate(hours):
        if idx < SPIKE_MIN_BASELINE_HOURS:
            no_verdict_hours += 1  # moins de 6 h d'historique ingéré : le détecteur ne rend aucun verdict
        for lang in langs:
            spikes = detector.detect_spikes_for_language(lang, hour=hour)
            per_hour[hour][lang] = len(spikes)
            all_spikes.extend(spikes)
    elapsed = time.perf_counter() - t0

    total = len(all_spikes)
    by_lang = Counter(s["lang"] for s in all_spikes)
    severity = Counter(s["severity"] for s in all_spikes)
    zero_base = [s for s in all_spikes if s["baseline_mean"] < ZERO_BASELINE]
    zero_by_lang = Counter(s["lang"] for s in zero_base)
    sensitivity = {
        r: Counter(s["lang"] for s in all_spikes if s["growth_ratio"] >= r) for r in RATIO_LEVELS
    }
    frequent = Counter((s["lang"], s["article"]) for s in all_spikes).most_common(top)

    best_per_day: Dict[str, Dict[str, Any]] = {}
    for s in all_spikes:
        day = s["hour"][:10]
        key = f"{day}|{s['lang']}"
        if key not in best_per_day or s["growth_ratio"] > best_per_day[key]["growth_ratio"]:
            best_per_day[key] = s

    # ------------------------------------------------------------------ affichage
    rows_lang = []
    for lang in langs:
        n = by_lang.get(lang, 0)
        rows_lang.append([
            lang, n, f"{n / len(hours):.2f}",
            *(sensitivity[r].get(lang, 0) for r in RATIO_LEVELS),
            f"{zero_by_lang.get(lang, 0)} ({(zero_by_lang.get(lang, 0) / n * 100) if n else 0:.0f} %)",
        ])
    t_lang = tabulate(
        rows_lang,
        headers=["Langue", "Pics (ratio≥3, z≥3)", "Pics / heure", "ratio≥3", "ratio≥5", "ratio≥10",
                 f"Baseline stockée < {ZERO_BASELINE:g}"],
        tablefmt="github",
    )
    t_sev = tabulate([[k, severity.get(k, 0), f"{severity.get(k, 0) / total * 100 if total else 0:.1f} %"]
                      for k in range(1, 6)], headers=["Sévérité", "Pics", "Part"], tablefmt="github")
    t_freq = tabulate([[lang, art.replace("_", " "), n] for (lang, art), n in frequent],
                      headers=["Langue", "Article", "Heures en pic"], tablefmt="github")
    t_day = tabulate(
        [[s["hour"], s["lang"], s["article"].replace("_", " "), s["current_views"], s["baseline_mean"],
          f"x{s['growth_ratio']}", s["z_score"], s["severity"]]
         for _, s in sorted(best_per_day.items())],
        headers=["Heure", "Langue", "Article", "Vues", "Moyenne", "Ratio", "Z", "Sév."],
        tablefmt="github",
    )

    print(t_lang, "\n")
    print(t_sev, "\n")
    print(f"Articles le plus souvent en pic (top {top}) :\n{t_freq}\n")
    print(f"Pic le plus fort de chaque jour :\n{t_day}\n")
    print(f"{total} pics sur {len(hours)} heures x {len(langs)} langues ; "
          f"{no_verdict_hours} premières heures sans verdict (< {SPIKE_MIN_BASELINE_HOURS} h d'historique) ; "
          f"analyse en {elapsed:.1f} s")

    meta = environment_metadata(client)
    meta.update({
        "heures_analysées": len(hours), "première_heure": hours[0], "dernière_heure": hours[-1],
        "langues": ", ".join(langs), "seuil_ratio": SPIKE_THRESHOLD_RATIO, "seuil_z": SPIKE_ZSCORE_THRESHOLD,
        "vues_min_pic": SPIKE_MIN_VIEWS, "historique_min_h": SPIKE_MIN_BASELINE_HOURS,
        "heures_sans_verdict": no_verdict_hours, "durée_analyse_s": round(elapsed, 1),
    })
    body = "\n\n".join([
        "## Pics par langue et sensibilité au seuil de ratio\n\n" + t_lang,
        "## Répartition des sévérités\n\n" + t_sev,
        f"## Articles le plus souvent en pic (top {top})\n\n" + t_freq,
        "## Pic le plus fort de chaque jour\n\n" + t_day,
        f"_« Baseline stockée < {ZERO_BASELINE:g} » : l'article était presque toujours sous le seuil de stockage "
        "(--min-views) avant son pic ; ses heures calmes comptent pour 0 et le ratio est calculé contre le plancher "
        "de 10 vues. Ces ratios sont donc surévalués._",
    ])
    out = write_results("analyse_pics", "Analyse des pics sur la période ingérée (dumps Wikimedia réels)", body, {
        "meta": meta,
        "par_langue": {lang: {"pics": by_lang.get(lang, 0), "baseline_quasi_nulle": zero_by_lang.get(lang, 0),
                              **{f"ratio_ge_{r:g}": sensitivity[r].get(lang, 0) for r in RATIO_LEVELS}}
                       for lang in langs},
        "severites": {str(k): severity.get(k, 0) for k in range(1, 6)},
        "pics_par_heure": per_hour,
        "articles_frequents": [{"lang": l, "article": a, "heures": n} for (l, a), n in frequent],
        "pic_max_par_jour": list(dict(sorted(best_per_day.items())).values()),
    })
    print(f"\nRésultats enregistrés dans {out}")
    return {"total": total}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Détection de pics sur toutes les heures ingérées (lecture seule).")
    parser.add_argument("--langs", nargs="*", default=None, help="Langues à analyser (défaut : toutes les langues ingérées)")
    parser.add_argument("--top", type=int, default=15, help="Nombre d'articles fréquents à afficher")
    args = parser.parse_args()
    run(args.langs, args.top)
