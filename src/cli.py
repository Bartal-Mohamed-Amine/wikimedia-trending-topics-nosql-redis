"""
Interface en ligne de commande pour télécharger les dumps Wikimedia réels, les ingérer dans Redis
et interroger le moteur (Top-K, pics, parts de marché...).

Exemples :
    python -m src.cli --download --start 2026-11-17T00 --hours 24
    python -m src.cli --ingest
    python -m src.cli --top 10 --lang en
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import argparse
import logging
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.config import MIN_VIEWS_PER_HOUR, SPIKE_MIN_BASELINE_HOURS
from src.benchmark.common import environment_metadata, write_results
from src.redis_client import get_redis_connection, RedisUnavailableError
from src.queries import QueryEngine
from src.spike_detector import SpikeDetector
from src.ingester import WikimediaIngester
from data.downloader import WikimediaDownloader, DumpUnavailableError, parse_hour

console = Console()


def display_top_k(query_engine: QueryEngine, lang: str, k: int = 10, rolling_24h: bool = False):
    """Affiche le classement Top-K issu de Redis."""
    latest = query_engine.get_latest_hour()
    if not latest:
        console.print(Panel("Redis ne contient aucune donnée. Lancez d'abord --download puis --ingest.", style="red"))
        return
    if rolling_24h:
        title = f"Top-{k} Wikimedia [{lang.upper()}] - Fenêtre glissante 24h (jusqu'à {latest})"
        results = query_engine.get_top_k_24h(lang, k=k)
    else:
        title = f"Top-{k} Wikimedia [{lang.upper()}] - Dernière heure ({latest})"
        results = query_engine.get_top_k_last_hour(lang, k=k)

    table = Table(title=title, show_lines=True)
    table.add_column("Rang", style="cyan", justify="center")
    table.add_column("Article", style="magenta")
    table.add_column("Vues (score du ZSET)", style="green", justify="right")

    for rank, (article, views) in enumerate(results, start=1):
        table.add_row(str(rank), article.replace("_", " "), f"{views:,}")

    console.print(table)


def display_spikes(spike_detector: SpikeDetector, lang: str = "en"):
    """Affiche les pics de trafic détectés dans les données réelles ingérées."""
    latest = spike_detector.query_engine.get_latest_hour()
    if not latest:
        console.print(Panel("Redis ne contient aucune donnée. Lancez d'abord --download puis --ingest.", style="red"))
        return

    available = spike_detector.count_baseline_hours(latest)
    if available < SPIKE_MIN_BASELINE_HOURS:
        console.print(Panel(
            f"Historique insuffisant : {available} heure(s) ingérée(s) avant {latest}, "
            f"{SPIKE_MIN_BASELINE_HOURS} minimum requises. Ingérez plus d'heures consécutives.",
            style="yellow"))
        return

    spikes = spike_detector.detect_spikes_for_language(lang)
    table = Table(title=f"Pics détectés [{lang.upper()}] - {latest}", show_lines=True)
    table.add_column("Article", style="bold yellow")
    table.add_column("Vues Actuelles", style="green", justify="right")
    table.add_column("Moyenne historique", style="cyan", justify="right")
    table.add_column("Multiplicateur", style="bold red", justify="center")
    table.add_column("Z-Score", style="magenta", justify="center")
    table.add_column("Sévérité (1-5)", justify="center")

    if not spikes:
        console.print(Panel(f"Aucun pic détecté sur {latest} pour '{lang}' avec les seuils actuels.", style="green"))
        return

    for s in spikes:
        table.add_row(
            s["article"].replace("_", " "),
            f"{s['current_views']:,}",
            f"{s['baseline_mean']:,}",
            f"x{s['growth_ratio']:.1f}",
            f"+{s['z_score']:.1f}σ",
            str(s["severity"]),
        )
    console.print(table)


def write_ingestion_summary(results, min_views, redis_client):
    """Écrit reports/results/ingestion_summary.md|json : chiffres MESURÉS sur les dumps réels ingérés."""
    rows = []
    for r in results:
        c = r["cleaning"]
        rows.append(
            f"| {r['hour']} | {r['file_size_bytes'] / 1e6:,.1f} | {r['lines_total']:,} | {r['lines_kept']:,} "
            f"({r['lines_kept'] / max(r['lines_total'], 1) * 100:.1f} %) | {c.get('rejected_other_project_or_language', 0):,} "
            f"| {c.get('rejected_namespace', 0) + c.get('rejected_main_page_or_junk', 0) + c.get('rejected_web_resource', 0):,} "
            f"| {c.get('rejected_malformed', 0) + c.get('rejected_empty_title', 0):,} "
            f"| {r['distinct_articles_cleaned']:,} | {r['records_count']:,} | {r['clean_time_sec']:.1f} | "
            f"{r['redis_time_sec']:.1f} | {r['records_per_sec']:,.0f} |"
        )
    header = ("| Heure (UTC) | Taille .gz (Mo) | Lignes lues | Lignes conservées | Autres projets/langues | "
              "Pages techniques / accueil / ressources | Lignes malformées | Articles distincts | Articles stockés "
              "(≥ seuil) | Nettoyage (s) | Écriture Redis (s) | Articles/s |\n"
              "|---|---|---|---|---|---|---|---|---|---|---|---|")
    meta = environment_metadata(redis_client)
    meta.update({"min_views": min_views, "heures_ingérées": len(results)})
    return write_results("ingestion_summary", "Résumé d'ingestion (dumps Wikimedia réels)",
                         header + "\n" + "\n".join(rows), {"meta": meta, "per_hour": results})


def main():
    parser = argparse.ArgumentParser(description="Trending-Topics Engine - dumps Wikimedia réels + Redis")
    parser.add_argument("--download", action="store_true", help="Télécharger de vrais dumps horaires Wikimedia")
    parser.add_argument("--start", type=str, help="Première heure UTC à télécharger, ex. 2026-11-17T00")
    parser.add_argument("--hours", type=int, default=24, help="Nombre d'heures consécutives à télécharger (défaut 24)")
    parser.add_argument("--ingest", action="store_true", help="Ingérer dans Redis les dumps présents dans data/raw/")
    parser.add_argument("--min-views", type=int, default=MIN_VIEWS_PER_HOUR,
                        help="Vues minimales par heure pour stocker une page (défaut %(default)s)")
    parser.add_argument("--top", type=int, help="Afficher le Top-K de la dernière heure")
    parser.add_argument("--top24h", type=int, help="Afficher le Top-K sur 24 heures glissantes")
    parser.add_argument("--lang", type=str, default="en", help="Code langue (en, fr, es, de)")
    parser.add_argument("--article", type=str, help="Consulter les statistiques d'un article")
    parser.add_argument("--spikes", action="store_true", help="Détecter les pics de trafic")
    parser.add_argument("--market-share", action="store_true", help="Afficher la part de marché par langue")
    parser.add_argument("-v", "--verbose", action="store_true", help="Journal détaillé")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO if args.verbose or args.download or args.ingest else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")

    try:
        if args.download:
            if not args.start:
                parser.error("--download nécessite --start AAAA-MM-JJTHH (UTC), ex. --start 2026-11-17T00")
            downloader = WikimediaDownloader()
            files = downloader.download_range(parse_hour(args.start), args.hours)
            console.print(f"[green]{len(files)} dump(s) réels Wikimedia disponibles dans data/raw/[/green]")
            return

        redis_client = get_redis_connection()
        query_engine = QueryEngine(redis_client)
        spike_detector = SpikeDetector(redis_client, query_engine)

        if args.ingest:
            console.print("[yellow]Ingestion chronologique des dumps réels...[/yellow]")
            ingester = WikimediaIngester(redis_client)
            results = ingester.ingest_directory_chronologically(min_views=args.min_views)
            console.print(f"[green]{len(results)} heure(s) ingérée(s) dans Redis.[/green]")
            out = write_ingestion_summary(results, args.min_views, redis_client)
            console.print(f"Résumé mesuré (qualité des données, débit) : {out}")
            return

        if args.top:
            display_top_k(query_engine, lang=args.lang, k=args.top, rolling_24h=False)
        elif args.top24h:
            display_top_k(query_engine, lang=args.lang, k=args.top24h, rolling_24h=True)
        elif args.spikes:
            display_spikes(spike_detector, lang=args.lang)
        elif args.market_share:
            shares = query_engine.get_language_market_share()
            console.print(Panel(str(shares), title="Parts de trafic par langue (%)"))
        elif args.article:
            views = query_engine.get_article_views(args.lang, args.article)
            rank = query_engine.get_article_rank(args.lang, args.article)
            console.print(Panel(
                f"Article : {args.article}\nLangue : {args.lang}\nVues : {views:,}\nRang horaire : #{rank}",
                title="Détail article"))
        else:
            display_top_k(query_engine, lang=args.lang, k=10)
            display_spikes(spike_detector, lang=args.lang)

    except (DumpUnavailableError, RedisUnavailableError, FileNotFoundError, ValueError) as exc:
        console.print(Panel(str(exc), title="Erreur", style="red"))
        sys.exit(1)


if __name__ == "__main__":
    main()
