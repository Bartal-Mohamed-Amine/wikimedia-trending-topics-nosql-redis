"""
Démonstration de bout en bout sur de VRAIS dumps Wikimedia déjà téléchargés dans data/raw/.

Prérequis :
    1. un serveur Redis (docker compose -f docker/docker-compose.yml up -d redis)
    2. des dumps réels :  python -m src.cli --download --start 2026-11-17T00 --hours 26

Puis :  python demo.py            (ingère les dumps présents, puis exécute les requêtes)
        python demo.py --no-ingest (réutilise ce qui est déjà dans Redis)
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from rich.console import Console
from rich.panel import Panel
from rich.rule import Rule
from rich.table import Table

from src.config import RAW_DATA_DIR, MIN_VIEWS_PER_HOUR, SPIKE_MIN_BASELINE_HOURS
from src.ingester import WikimediaIngester
from src.queries import QueryEngine
from src.redis_client import get_redis_connection, RedisUnavailableError
from src.spike_detector import SpikeDetector

console = Console()


def ranking_table(title, rows, value_label, extra_col=None):
    table = Table(title=title, show_lines=True)
    table.add_column("Rang", justify="center", style="cyan")
    if extra_col:
        table.add_column(extra_col, style="bold yellow")
    table.add_column("Article", style="magenta")
    table.add_column(value_label, justify="right", style="green")
    for i, row in enumerate(rows, 1):
        if extra_col:
            lang, art, v = row
            table.add_row(str(i), lang.upper(), art.replace("_", " "), f"{v:,}")
        else:
            art, v = row
            table.add_row(str(i), art.replace("_", " "), f"{v:,}")
    console.print(table)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-ingest", action="store_true", help="Ne pas relire data/raw/, utiliser Redis tel quel")
    parser.add_argument("--min-views", type=int, default=MIN_VIEWS_PER_HOUR)
    args = parser.parse_args()

    console.print(Rule("[bold cyan]TRENDING-TOPICS ENGINE - dumps Wikimedia réels + Redis[/bold cyan]"))
    try:
        r = get_redis_connection()
        if not args.no_ingest:
            files = sorted(RAW_DATA_DIR.glob("pageviews-*.gz"))
            console.print(f"Ingestion de {len(files)} dump(s) réel(s) depuis {RAW_DATA_DIR} ...")
            stats = WikimediaIngester(redis_client=r).ingest_directory_chronologically(min_views=args.min_views)
            stored = sum(s["records_count"] for s in stats)
            seconds = sum(s["redis_time_sec"] for s in stats)
            console.print(f"{len(stats)} heure(s) ingérée(s) | {stored:,} pages stockées | {stored / seconds:,.0f} pages/s (écriture Redis)\n")
    except (RedisUnavailableError, FileNotFoundError, ValueError) as exc:
        console.print(Panel(str(exc), title="Erreur", style="red"))
        sys.exit(1)

    qe = QueryEngine(r)
    sd = SpikeDetector(r, qe)
    latest = qe.get_latest_hour()
    if not latest:
        console.print(Panel("Redis est vide. Lancez d'abord l'ingestion (sans --no-ingest).", style="red"))
        sys.exit(1)
    lang = qe.get_languages()[0]
    console.print(f"Dernière heure dans Redis : [bold]{latest}[/bold] | langues : {', '.join(qe.get_languages())}\n")

    console.print(Rule(f"R1 - Top-10 dernière heure [{lang.upper()}]"))
    top = qe.get_top_k_last_hour(lang, k=10)
    ranking_table(f"Top-10 {lang.upper()} - {latest}", top, "Vues (ZRANGE REV WITHSCORES)")

    console.print(Rule(f"R2 - Top-10 sur 24 h glissantes [{lang.upper()}]"))
    ranking_table("Vues cumulées (ZUNIONSTORE)", qe.get_top_k_24h(lang, k=10), "Vues cumulées")

    console.print(Rule("R3 - Top-5 global, toutes langues"))
    ranking_table("Global", qe.get_global_top_k_last_hour(k=5), "Vues", extra_col="Langue")

    if top:
        art = top[0][0]
        console.print(Rule(f"R4/R9/R10 - Détail de « {art.replace('_', ' ')} »"))
        console.print(Panel(
            f"Vues (GET) : {qe.get_article_views(lang, art):,}\n"
            f"Rang (ZREVRANK) : #{qe.get_article_rank(lang, art)}\n"
            f"Articles distincts estimés (PFCOUNT) : {qe.get_cardinality_unique_articles(lang):,}",
            title="Détail Redis"))

    console.print(Rule("R7/R8 - Volume et part de trafic par langue"))
    totals, shares = qe.get_total_views_by_language(), qe.get_language_market_share()
    t = Table(show_lines=True)
    for col in ("Langue", "Vues totales (pages nettoyées)", "Part"):
        t.add_column(col)
    for code in totals:
        t.add_row(code.upper(), f"{totals[code]:,}", f"{shares.get(code, 0):.1f} %")
    console.print(t)

    console.print(Rule("Détection de pics"))
    available = sd.count_baseline_hours(latest)
    if available < SPIKE_MIN_BASELINE_HOURS:
        console.print(Panel(f"Historique insuffisant ({available} h < {SPIKE_MIN_BASELINE_HOURS} h). "
                            "Ingérez plus d'heures consécutives.", style="yellow"))
    else:
        spikes = sd.detect_spikes_for_language(lang)
        if not spikes:
            console.print(Panel(f"Aucun pic détecté sur {latest} avec les seuils par défaut.", style="green"))
        else:
            st = Table(show_lines=True)
            for col in ("Article", "Vues", "Moyenne hist.", "Ratio", "Z-score", "Sévérité"):
                st.add_column(col)
            for s in spikes[:10]:
                st.add_row(s["article"].replace("_", " "), f"{s['current_views']:,}", f"{s['baseline_mean']:,.1f}",
                           f"x{s['growth_ratio']:.1f}", f"+{s['z_score']:.1f}", str(s["severity"]))
            console.print(st)

    console.print(Rule("[bold green]Terminé[/bold green]"))


if __name__ == "__main__":
    main()
