"""
Script de démonstration tout-en-un du Trending-Topics Engine.
Ingère les données ET exécute toutes les requêtes dans le même processus
(nécessaire avec FakeRedis qui est in-memory par processus).
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))

from rich.console import Console
from rich.table import Table
from rich.panel import Panel
from rich.rule import Rule
from rich import print as rprint

from src.redis_client import get_redis_connection, is_real_redis
from src.ingester import WikimediaIngester
from src.queries import QueryEngine
from src.spike_detector import SpikeDetector
from data.dataset_generator import generate_wikimedia_dumps
from src.config import RAW_DATA_DIR

console = Console()

def main():
    console.print(Rule("[bold cyan]TRENDING-TOPICS ENGINE — Redis NoSQL Key-Value[/bold cyan]"))

    # 1. Connexion Redis
    r = get_redis_connection()
    mode = "[green]Serveur Redis Réel[/green]" if is_real_redis(r) else "[yellow]FakeRedis (in-memory)[/yellow]"
    console.print(f"\n🔗 Base de données : {mode}\n")

    # 2. Génération des dumps si absents
    existing = list(RAW_DATA_DIR.glob("pageviews-*.gz"))
    if not existing:
        console.print("📥 Génération du dataset Wikimedia (4 jours, 4 langues)...")
        generate_wikimedia_dumps(days=4)

    # 3. Ingestion chronologique dans Redis
    console.print("⚙️  Ingestion heure par heure dans Redis (pipelining activé)...")
    ingester = WikimediaIngester(redis_client=r)
    stats_list = ingester.ingest_directory_chronologically()
    total_records = sum(s["records_count"] for s in stats_list)
    total_time = sum(s["redis_time_sec"] for s in stats_list)
    console.print(f"✅ {len(stats_list)} heures ingérées | {total_records:,} articles | {total_records/total_time:,.0f} articles/s\n")

    qe = QueryEngine(r)
    sd = SpikeDetector(r, qe)
    latest = qe.get_latest_hour()
    console.print(f"📅 Dernière heure disponible dans Redis : [bold]{latest}[/bold]\n")

    # ─── REQUÊTE 1 : Top-10 dernière heure EN ───────────────────────
    console.print(Rule("R1 — Top-10 Dernière Heure [EN]"))
    top_en = qe.get_top_k_last_hour("en", k=10)
    t = Table(show_lines=True)
    t.add_column("Rang", style="cyan", justify="center", width=6)
    t.add_column("Article", style="magenta")
    t.add_column("Vues (ZRANGE REV WITHSCORES)", style="green", justify="right")
    for i, (art, v) in enumerate(top_en, 1):
        t.add_row(str(i), art.replace("_", " "), f"{v:,}")
    console.print(t)

    # ─── REQUÊTE 2 : Top-10 24h glissantes FR ───────────────────────
    console.print(Rule("R2 — Top-10 sur 24h glissantes [FR] (ZUNIONSTORE)"))
    top_fr_24 = qe.get_top_k_24h("fr", k=10)
    t2 = Table(show_lines=True)
    t2.add_column("Rang", style="cyan", justify="center", width=6)
    t2.add_column("Article", style="magenta")
    t2.add_column("Vues cumulées 24h", style="green", justify="right")
    for i, (art, v) in enumerate(top_fr_24, 1):
        t2.add_row(str(i), art.replace("_", " "), f"{v:,}")
    console.print(t2)

    # ─── REQUÊTE 3 : Top-5 Global multi-langues ─────────────────────
    console.print(Rule("R3 — Top-5 Global Toutes Langues (SORTED SET global)"))
    top_global = qe.get_global_top_k_last_hour(k=5)
    t3 = Table(show_lines=True)
    t3.add_column("Rang", style="cyan", justify="center", width=6)
    t3.add_column("Langue", style="bold yellow", width=8)
    t3.add_column("Article", style="magenta")
    t3.add_column("Vues", style="green", justify="right")
    for i, (lang, art, v) in enumerate(top_global, 1):
        t3.add_row(str(i), lang.upper(), art.replace("_", " "), f"{v:,}")
    console.print(t3)

    # ─── REQUÊTE 4 : Vues exactes O(1) ──────────────────────────────
    console.print(Rule("R4 — Vues Exactes d'un Article (GET — O(1))"))
    art_test = "Artificial_intelligence"
    views = qe.get_article_views("en", art_test)
    rank  = qe.get_article_rank("en", art_test)
    hll   = qe.get_cardinality_unique_articles("en")
    console.print(Panel(
        f"Article       : [bold]{art_test.replace('_',' ')}[/bold]\n"
        f"Vues (GET)    : [green]{views:,}[/green]\n"
        f"Rang (ZREVRANK): [cyan]#{rank}[/cyan]\n"
        f"Articles uniques (PFCOUNT HLL) : [yellow]{hll:,}[/yellow]",
        title="Détail Redis"
    ))

    # ─── REQUÊTE 7 : Répartition par langue ─────────────────────────
    console.print(Rule("R7/R8 — Volume et Part de Marché par Langue"))
    totals = qe.get_total_views_by_language()
    shares = qe.get_language_market_share()
    t7 = Table(show_lines=True)
    t7.add_column("Langue", style="bold yellow")
    t7.add_column("Vues totales", style="green", justify="right")
    t7.add_column("Part de marché", style="cyan", justify="right")
    for lang in ["en", "fr", "es", "de"]:
        t7.add_row(lang.upper(), f"{totals.get(lang,0):,}", f"{shares.get(lang,0):.1f}%")
    console.print(t7)

    # ─── REQUÊTE 11 : Détection de Spikes ───────────────────────────
    console.print(Rule("R11 — Détection de Pics Viraux (Trending Spikes)"))
    spikes = sd.detect_spikes_for_language("en", ratio_threshold=2.5, min_views=50)
    if spikes:
        t11 = Table(show_lines=True)
        t11.add_column("Article", style="bold yellow")
        t11.add_column("Vues actuelles", style="green", justify="right")
        t11.add_column("Moyenne 24h", style="cyan", justify="right")
        t11.add_column("Ratio", style="bold red", justify="center")
        t11.add_column("Z-Score", style="magenta", justify="center")
        t11.add_column("🔥", justify="center")
        for s in spikes[:5]:
            t11.add_row(
                s["article"].replace("_", " "),
                f"{s['current_views']:,}",
                f"{s['baseline_mean']:,.1f}",
                f"×{s['growth_ratio']:.1f}",
                f"+{s['z_score']:.1f}σ",
                "🔥" * s["severity"]
            )
        console.print(t11)
    else:
        console.print(Panel("Aucun pic détecté — trafic nominal.", style="green"))

    console.print(Rule("[bold green]Démonstration terminée[/bold green]"))
    console.print("\n[dim]Clés Redis utilisées : SORTED SET, STRING, HYPERLOGLOG avec TTL automatique[/dim]")


if __name__ == "__main__":
    main()
