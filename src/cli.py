"""
Interface en ligne de commande (CLI) interactive pour interroger la base NoSQL Redis.
Permet d'exécuter en direct les requêtes NoSQL (Top-K, timeline, spikes, etc.).
"""
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import argparse
from tabulate import tabulate
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from src.redis_client import get_redis_connection, is_real_redis
from src.queries import QueryEngine
from src.spike_detector import SpikeDetector
from src.ingester import WikimediaIngester
from data.downloader import WikimediaDownloader
from data.dataset_generator import generate_wikimedia_dumps

console = Console()


def display_top_k(query_engine: QueryEngine, lang: str, k: int = 10, rolling_24h: bool = False):
    """Affiche le classement Top-K issu de Redis."""
    latest = query_engine.get_latest_hour()
    if rolling_24h:
        title = f"🏆 Top-{k} Wikimedia [{lang.upper()}] - Fenêtre glissante 24h ({latest})"
        results = query_engine.get_top_k_24h(lang, k=k)
    else:
        title = f"⚡ Top-{k} Wikimedia [{lang.upper()}] - Dernière heure ({latest})"
        results = query_engine.get_top_k_last_hour(lang, k=k)

    table = Table(title=title, show_lines=True)
    table.add_column("Rang", style="cyan", justify="center")
    table.add_column("Article", style="magenta")
    table.add_column("Vues (Score Redis ZSet)", style="green", justify="right")

    for rank, (article, views) in enumerate(results, start=1):
        table.add_row(str(rank), article.replace("_", " "), f"{views:,}")

    console.print(table)


def display_spikes(spike_detector: SpikeDetector, lang: str = "en"):
    """Affiche les pics de trafic (trending topics viraux) détectés dans Redis."""
    spikes = spike_detector.detect_spikes_for_language(lang)
    latest = spike_detector.query_engine.get_latest_hour()

    table = Table(title=f"🚨 Tendances Virales Détectées (Spikes) [{lang.upper()}] - {latest}", show_lines=True)
    table.add_column("Article", style="bold yellow")
    table.add_column("Vues Actuelles", style="green", justify="right")
    table.add_column("Moyenne 24h", style="cyan", justify="right")
    table.add_column("Multiplicateur", style="bold red", justify="center")
    table.add_column("Z-Score", style="magenta", justify="center")
    table.add_column("Sévérité", justify="center")

    if not spikes:
        console.print(Panel(f"Aucun pic anormal détecté sur la dernière heure pour '{lang}'. Trafic nominal.", style="green"))
        return

    for s in spikes:
        stars = "🔥" * s["severity"]
        table.add_row(
            s["article"].replace("_", " "),
            f"{s['current_views']:,}",
            f"{s['baseline_mean']:,}",
            f"x{s['growth_ratio']:.1f}",
            f"+{s['z_score']:.1f}σ",
            stars
        )

    console.print(table)


def main():
    parser = argparse.ArgumentParser(description="Trending-Topics Engine - CLI Client NoSQL Redis")
    parser.add_argument("--top", type=int, help="Afficher le Top-K de la dernière heure")
    parser.add_argument("--top24h", type=int, help="Afficher le Top-K sur 24 heures glissantes")
    parser.add_argument("--lang", type=str, default="en", help="Code langue (en, fr, es, de)")
    parser.add_argument("--article", type=str, help="Consulter les statistiques d'un article spécifique")
    parser.add_argument("--spikes", action="store_true", help="Détecter les pics viraux (Trending Topics)")
    parser.add_argument("--market-share", action="store_true", help="Afficher la part de marché par langue")
    parser.add_argument("--ingest", action="store_true", help="Lancer l'ingestion chronologique du jeu de données")
    parser.add_argument("--generate", action="store_true", help="Générer 3 jours de dumps Wikimedia réalistes")

    args = parser.parse_args()
    redis_client = get_redis_connection()
    query_engine = QueryEngine(redis_client)
    spike_detector = SpikeDetector(redis_client, query_engine)

    mode_info = "Serveur Redis Réel" if is_real_redis(redis_client) else "FakeRedis (In-Memory Fallback)"
    console.print(f"[bold blue]Base de Données Clé-Valeur NoSQL :[/bold blue] {mode_info}")

    if args.generate:
        generate_wikimedia_dumps(days=3)
        return

    if args.ingest:
        console.print("[yellow]Ingestion chronologique en cours...[/yellow]")
        ingester = WikimediaIngester(redis_client)
        ingester.ingest_directory_chronologically()
        console.print("[green]Ingestion terminée avec succès dans Redis NoSQL ![/green]")
        return

    if args.top:
        display_top_k(query_engine, lang=args.lang, k=args.top, rolling_24h=False)
    elif args.top24h:
        display_top_k(query_engine, lang=args.lang, k=args.top24h, rolling_24h=True)
    elif args.spikes:
        display_spikes(spike_detector, lang=args.lang)
    elif args.market_share:
        shares = query_engine.get_language_market_share()
        console.print(Panel(str(shares), title="Parts de Marché par Langue (%)"))
    elif args.article:
        views = query_engine.get_article_views(args.lang, args.article)
        rank = query_engine.get_article_rank(args.lang, args.article)
        console.print(Panel(f"Article : {args.article}\nLangue : {args.lang}\nVues : {views:,}\nRang horaire : #{rank}", title="Détail Article NoSQL"))
    else:
        # Affichage par défaut : Top-10 et Spikes
        display_top_k(query_engine, lang="en", k=10)
        display_spikes(spike_detector, lang="en")


if __name__ == "__main__":
    main()
