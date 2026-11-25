"""
Tests du moteur Trending-Topics.

Deux familles de tests :

1. Tests unitaires de la LOGIQUE, avec de minuscules fixtures écrites à la main au format exact d'un dump
   Wikimedia ("<code_domaine> <titre> <vues> <octets>"). Ce sont des fixtures de FORMAT : elles ne
   représentent pas du trafic réel et ne sont jamais utilisées pour produire des résultats de rapport.
   Redis est émulé par fakeredis (double de test) ; les benchmarks, eux, exigent un vrai Redis.

2. Tests d'intégration sur de VRAIS dumps Wikimedia : ils s'exécutent seulement si des fichiers
   data/raw/pageviews-*.gz ont été téléchargés (sinon ils sont ignorés, jamais simulés).
"""
import gzip
import http.server
import socket
import threading
from datetime import datetime, timedelta
from pathlib import Path

import fakeredis
import pytest

from data.cleaner import WikimediaCleaner
from data import downloader as downloader_module
from data.downloader import WikimediaDownloader, DumpUnavailableError, parse_hour
from src import redis_client as redis_client_module
from src.config import RAW_DATA_DIR
from src.ingester import WikimediaIngester
from src.models import RedisKeys
from src.probabilistic.bloom_filter import BloomFilter
from src.probabilistic.count_min_sketch import CountMinSketch
from src.probabilistic.hyperloglog import LocalHyperLogLog
from src.probabilistic.space_saving import SpaceSavingTopK
from src.queries import QueryEngine
from src.redis_client import RedisUnavailableError, get_redis_connection
from src.spike_detector import SpikeDetector

LANGS = ["en", "fr", "es", "de"]


# ----------------------------------------------------------------------------
# Aides
# ----------------------------------------------------------------------------
def fresh_redis():
    return fakeredis.FakeRedis(server=fakeredis.FakeServer(), decode_responses=True)


def dump_name(dt: datetime) -> str:
    return f"pageviews-{dt.strftime('%Y%m%d-%H')}0000.gz"


def write_dump(directory: Path, dt: datetime, lines) -> Path:
    path = Path(directory) / dump_name(dt)
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    return path


def format_fixture(dt: datetime, en_views: dict, extra=()):
    """Lignes au format dump ; chaque article est écrit en desktop 'en' avec les vues données."""
    lines = [f"en {title} {views} 0" for title, views in en_views.items()]
    lines.extend(extra)
    return lines


@pytest.fixture
def base_hour():
    return datetime(2026, 11, 17, 0, 0)


# ----------------------------------------------------------------------------
# Nettoyage (format réel des lignes de dump)
# ----------------------------------------------------------------------------
def test_cleaner_rejects_technical_pages():
    cleaner = WikimediaCleaner(LANGS)
    assert cleaner.parse_line("en Main_Page 1500 0") is None
    assert cleaner.parse_line("fr Sp%C3%A9cial:Recherche 320 0") is None
    assert cleaner.parse_line("en Special:Search 1000 0") is None
    assert cleaner.parse_line("de Wikipedia:Hauptseite 10 0") is None
    assert cleaner.parse_line("en Favicon.ico 99 0") is None


def test_cleaner_merges_mobile_and_decodes_titles():
    cleaner = WikimediaCleaner(LANGS)
    agg = cleaner.aggregate_hourly_records([
        "fr Caf%C3%A9 100 0",
        "fr.m Caf%C3%A9 840 0",
    ])
    assert agg == {("fr", "Café"): 940}
    assert cleaner.stats["lines_kept_mobile"] == 1


def test_cleaner_keeps_only_wikipedia_domains_of_target_languages():
    cleaner = WikimediaCleaner(LANGS)
    assert cleaner.parse_line("ja Tokyo 500 0") is None            # langue non ciblée
    assert cleaner.parse_line("en.b Python 50 0") is None          # Wikibooks
    assert cleaner.parse_line("en.m.d Word 50 0") is None          # Wiktionnaire mobile
    assert cleaner.parse_line("commons.m Cat 50 0") is None        # autre projet
    assert cleaner.parse_line("en.m Python 50 0") == ("en", "Python", 50)


def test_cleaner_keeps_real_articles_ending_with_js():
    cleaner = WikimediaCleaner(LANGS)
    assert cleaner.parse_line("en Node.js 700 0") == ("en", "Node.js", 700)


def test_cleaner_rejects_malformed_lines_and_counts_reasons():
    cleaner = WikimediaCleaner(LANGS)
    agg = cleaner.aggregate_hourly_records(["en OnlyTwoFields", "en Page abc 0", "en Page 0 0", "en Good 7 0"])
    assert agg == {("en", "Good"): 7}
    assert cleaner.stats["rejected_malformed"] == 3
    assert cleaner.stats["lines_total"] == 4


# ----------------------------------------------------------------------------
# Téléchargeur : réseau local contrôlé, aucun repli synthétique
# ----------------------------------------------------------------------------
class _Handler(http.server.BaseHTTPRequestHandler):
    routes = {}
    hits = []

    def do_GET(self):
        type(self).hits.append(self.path)
        body = type(self).routes.get(self.path)
        if body is None:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def local_server(monkeypatch):
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    monkeypatch.setattr(downloader_module.time, "sleep", lambda s: None)
    _Handler.routes, _Handler.hits = {}, []
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server, f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def test_downloader_url_and_filename():
    dl = WikimediaDownloader(output_dir=Path("."), base_url="https://dumps.wikimedia.org/other/pageviews")
    dt = datetime(2026, 11, 17, 14)
    assert dl.dump_filename(dt) == "pageviews-20261117-140000.gz"
    assert dl.build_dump_url(dt) == "https://dumps.wikimedia.org/other/pageviews/2026/2026-11/pageviews-20261117-140000.gz"
    assert parse_hour("2026-11-17T14") == dt


def test_downloader_downloads_verifies_and_caches(tmp_path, local_server):
    server, url = local_server
    dt = datetime(2026, 11, 17, 0)
    body = gzip.compress(b"en Some_Page 10 0\n")
    _Handler.routes["/2026/2026-11/pageviews-20261117-000000.gz"] = body

    dl = WikimediaDownloader(output_dir=tmp_path, base_url=url)
    path = dl.download_hourly_dump(dt)
    assert path.read_bytes() == body
    assert list(tmp_path.glob("*.part")) == []
    dl.download_hourly_dump(dt)  # deuxième appel : cache
    assert len(_Handler.hits) == 1


def test_downloader_fails_clearly_on_missing_dump_without_creating_files(tmp_path, local_server):
    _, url = local_server
    dl = WikimediaDownloader(output_dir=tmp_path, base_url=url)
    with pytest.raises(DumpUnavailableError) as err:
        dl.download_hourly_dump(datetime(2026, 11, 17, 0))
    assert "404" in str(err.value) and "--start" in str(err.value)
    assert list(tmp_path.iterdir()) == []


def test_downloader_rejects_corrupt_gzip(tmp_path, local_server):
    _, url = local_server
    _Handler.routes["/2026/2026-11/pageviews-20261117-000000.gz"] = b"<html>proxy error page</html>"
    dl = WikimediaDownloader(output_dir=tmp_path, base_url=url)
    with pytest.raises(DumpUnavailableError) as err:
        dl.download_hourly_dump(datetime(2026, 11, 17, 0))
    assert "gzip" in str(err.value)
    assert list(tmp_path.iterdir()) == []


def test_downloader_unreachable_host_raises_actionable_error(tmp_path, monkeypatch):
    monkeypatch.setattr(downloader_module.time, "sleep", lambda s: None)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    with socket.socket() as sock:  # port libre puis fermé : connexion refusée
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    dl = WikimediaDownloader(output_dir=tmp_path, base_url=f"http://127.0.0.1:{port}", timeout_sec=2)
    with pytest.raises(DumpUnavailableError) as err:
        dl.download_hourly_dump(datetime(2026, 11, 17, 0))
    assert "relancez" in str(err.value)
    assert list(tmp_path.iterdir()) == []


def test_download_range_stops_at_first_failure(tmp_path, local_server):
    _, url = local_server
    _Handler.routes["/2026/2026-11/pageviews-20261117-000000.gz"] = gzip.compress(b"en A 5 0\n")
    dl = WikimediaDownloader(output_dir=tmp_path, base_url=url)
    with pytest.raises(DumpUnavailableError) as err:
        dl.download_range(datetime(2026, 11, 17, 0), 3)
    assert "1/3" in str(err.value)
    assert [p.name for p in tmp_path.iterdir()] == ["pageviews-20261117-000000.gz"]


def test_no_synthetic_generator_left_in_code():
    root = Path(__file__).resolve().parent.parent
    with pytest.raises(ImportError):
        __import__("data.dataset_generator")
    banned = ["dataset_generator", "force_synthetic", "generate_wikimedia_dumps", "VIRAL_SPIKE_EVENTS",
              "SAMPLE_ARTICLES", "DIRTY_ARTIFACTS", "random.uniform", "random.choices", "fetch_or_generate"]
    offenders = []
    for folder in ("data", "src", "demo.py"):
        target = root / folder
        files = [target] if target.is_file() else list(target.rglob("*.py"))
        for path in files:
            text = path.read_text(encoding="utf-8")
            offenders += [f"{path.name}: {word}" for word in banned if word in text]
    assert offenders == []


def test_redis_connection_never_falls_back_silently(monkeypatch):
    monkeypatch.setattr(redis_client_module, "REDIS_PORT", 1)
    with pytest.raises(RedisUnavailableError) as err:
        get_redis_connection()
    assert "docker compose" in str(err.value)


# ----------------------------------------------------------------------------
# Ingestion + requêtes (fixtures de format, Redis émulé)
# ----------------------------------------------------------------------------
def ingest_hours(tmp_path, r, start, per_hour_views, min_views=5, extra_lines=(), use_pipeline=True):
    ingester = WikimediaIngester(redis_client=r, languages=LANGS)
    files = []
    for i, views_map in enumerate(per_hour_views):
        dt = start + timedelta(hours=i)
        files.append(write_dump(tmp_path, dt, format_fixture(dt, views_map, extra_lines)))
    return ingester, ingester.ingest_directory_chronologically(
        dir_path=tmp_path, files=files, min_views=min_views, use_pipeline=use_pipeline)


def test_ingestion_stores_expected_keys(tmp_path, base_hour):
    r = fresh_redis()
    extra = ["en.m Alpha 30 0", "fr Beta 40 0", "en Main_Page 99999 0", "en Tiny 2 0", "en.b Wikibook 500 0"]
    ingest_hours(tmp_path, r, base_hour, [{"Alpha": 70, "Gamma": 10}], extra_lines=extra)
    h = base_hour.strftime("%Y-%m-%dT%H")
    qe = QueryEngine(r)

    assert qe.get_latest_hour() == h
    assert qe.get_top_k_last_hour("en", k=5) == [("Alpha", 100), ("Gamma", 10)]   # 70 desktop + 30 mobile
    assert qe.get_article_views("en", "Alpha", hour=h) == 100
    assert qe.get_article_views("en", "Main_Page", hour=h) == 0
    assert qe.get_article_views("en", "Tiny", hour=h) == 0                          # sous min_views : non stocké
    assert qe.get_total_views_by_language(h)["en"] == 70 + 10 + 30 + 2              # mais compté dans le total
    assert qe.get_cardinality_unique_articles("en", h) == 3                         # Alpha, Gamma, Tiny (Main_Page et en.b rejetés)
    assert r.ttl(RedisKeys.hourly_zset_key("en", h)) > 0
    assert r.ttl(RedisKeys.article_views_key("en", h, "Alpha")) > 0
    assert qe.get_languages() == LANGS


def test_pipeline_and_unitary_modes_write_identical_data(tmp_path, base_hour):
    extra = ["en.m Alpha 30 0", "fr Beta 40 0", "de Gamma 12 0"]
    snapshots = []
    for pipelined in (True, False):
        r = fresh_redis()
        sub = tmp_path / ("p" if pipelined else "u")
        sub.mkdir()
        ingest_hours(sub, r, base_hour, [{"Alpha": 70, "Gamma": 10}], extra_lines=extra, use_pipeline=pipelined)
        snap = {}
        for key in r.scan_iter("*"):
            kind = r.type(key)
            if ":hll:" in key:  # HyperLogLog : stocké comme string binaire, on compare PFCOUNT
                snap[key] = (r.pfcount(key), r.ttl(key) > 0)
            elif kind == "string":
                snap[key] = (r.get(key), r.ttl(key) > 0)
            elif kind == "zset":
                snap[key] = (sorted(r.zrange(key, 0, -1, withscores=True)), r.ttl(key) > 0)
            elif kind == "list":
                snap[key] = r.lrange(key, 0, -1)
            elif kind == "set":
                snap[key] = sorted(r.smembers(key))
        snapshots.append(snap)
    assert snapshots[0].keys() == snapshots[1].keys()
    assert snapshots[0] == snapshots[1]


def test_reingesting_same_hour_is_idempotent(tmp_path, base_hour):
    r = fresh_redis()
    ingester, _ = ingest_hours(tmp_path, r, base_hour, [{"Alpha": 50}])
    ingester.ingest_directory_chronologically(dir_path=tmp_path, min_views=5)
    assert r.llen(RedisKeys.ingested_hours_key()) == 1
    assert QueryEngine(r).get_article_views("en", "Alpha") == 50


def test_ingester_rejects_unknown_filename_and_empty_directory(tmp_path):
    ingester = WikimediaIngester(redis_client=fresh_redis(), languages=LANGS)
    bad = tmp_path / "not_a_dump.gz"
    with gzip.open(bad, "wt") as handle:
        handle.write("en A 5 0\n")
    with pytest.raises(ValueError):
        ingester.ingest_hour_file(bad)
    with pytest.raises(FileNotFoundError) as err:
        ingester.ingest_directory_chronologically(dir_path=tmp_path / "vide")
    assert "--download" in str(err.value)


def test_queries_over_several_hours(tmp_path, base_hour):
    r = fresh_redis()
    hours = [{"Alpha": 100 + i, "Beta": 50, "Gamma": 10 + 5 * i} for i in range(6)]
    ingest_hours(tmp_path, r, base_hour, hours)
    qe = QueryEngine(r)
    last = (base_hour + timedelta(hours=5)).strftime("%Y-%m-%dT%H")

    assert qe.get_latest_hour() == last
    assert qe.get_top_k_last_hour("en", k=1) == [("Alpha", 105)]
    cumulative = dict(qe.get_top_k_24h("en", k=3))
    assert cumulative["Alpha"] == sum(100 + i for i in range(6))
    assert qe.get_article_rank("en", "Beta", hour=last) == 2
    history = qe.get_article_history("en", "Alpha", hours_back=6)
    assert [item["views"] for item in history] == [100 + i for i in range(6)]
    cmp = qe.compare_articles("en", ["Alpha", "Beta"], hours_back=6)
    assert cmp["Beta"]["total_views"] == 300 and cmp["Alpha"]["peak_views"] == 105
    assert qe.get_articles_in_view_range("en", 30, 60) == [("Beta", 50), ("Gamma", 35)]
    assert qe.get_global_top_k_last_hour(k=1) == [("en", "Alpha", 105)]
    assert qe.get_language_market_share()["en"] == 100.0
    volatile = qe.get_most_volatile_articles("en", hours_back=6)
    assert volatile[0]["article"] == "Gamma"                                    # plus forte variation relative


# ----------------------------------------------------------------------------
# Détection de pics
# ----------------------------------------------------------------------------
def test_spike_detected_with_enough_real_history(tmp_path, base_hour):
    r = fresh_redis()
    steady = [{"Steady": 200, "Rising": 200} for _ in range(10)]
    steady.append({"Steady": 205, "Rising": 4000})
    ingest_hours(tmp_path, r, base_hour, steady)
    detector = SpikeDetector(r)
    spikes = detector.detect_spikes_for_language("en")
    assert [s["article"] for s in spikes] == ["Rising"]
    assert spikes[0]["growth_ratio"] > 10
    assert spikes[0]["severity"] == 4        # floor(log2(20)) = 4 : la sévérité n'est PAS toujours 5


def test_spike_detector_refuses_verdict_without_history(tmp_path, base_hour):
    r = fresh_redis()
    ingest_hours(tmp_path, r, base_hour, [{"Rising": 200}, {"Rising": 5000}])
    detector = SpikeDetector(r)
    assert detector.count_baseline_hours(QueryEngine(r).get_latest_hour()) == 1
    assert detector.detect_spikes_for_language("en") == []


def test_missing_hours_are_not_counted_as_zero_views(tmp_path, base_hour):
    r = fresh_redis()
    ingester = WikimediaIngester(redis_client=r, languages=LANGS)
    files = []
    for i in range(8):  # 8 heures consécutives à 1000 vues
        dt = base_hour + timedelta(hours=i)
        files.append(write_dump(tmp_path, dt, ["en Steady 1000 0"]))
    dt_gap = base_hour + timedelta(hours=20)   # trou de 12 h dans les dumps
    files.append(write_dump(tmp_path, dt_gap, ["en Steady 1500 0"]))
    ingester.ingest_directory_chronologically(dir_path=tmp_path, files=files, min_views=5)
    detector = SpikeDetector(r)
    spikes = detector.detect_spikes_for_language("en", ratio_threshold=1.4, z_threshold=0.0)
    # Les 12 heures absentes des dumps ne doivent pas compter pour 0 : la moyenne reste 1000 (et non 8000/24).
    assert spikes and spikes[0]["baseline_mean"] == 1000.0


# ----------------------------------------------------------------------------
# Structures probabilistes (tests d'algorithmes sur de petits ensembles déterministes)
# ----------------------------------------------------------------------------
def test_probabilistic_hll():
    hll = LocalHyperLogLog(p=12)
    for i in range(1000):
        hll.add(f"Article_{i}")
    assert abs(hll.count() - 1000) / 1000 * 100.0 < 5.0
    assert hll.memory_bytes() == 4096


def test_probabilistic_cms_never_underestimates():
    cms = CountMinSketch(epsilon=0.005, delta=0.01)
    cms.add("Popular_Article", count=50)
    cms.add("Other_Article", count=5)
    assert 50 <= cms.estimate("Popular_Article") <= 55 + 5


def test_probabilistic_bloom_filter_no_false_negatives():
    bf = BloomFilter(expected_elements=100, false_positive_rate=0.01)
    for i in range(100):
        bf.add(f"Page_{i}")
    assert all(bf.contains(f"Page_{i}") for i in range(100))


def test_space_saving_matches_reference_guarantees():
    import random
    rng = random.Random(7)
    stream = [(f"k{rng.randint(0, 40)}", rng.randint(1, 9)) for _ in range(3000)]
    exact = {}
    ss = SpaceSavingTopK(capacity=15)
    for item, weight in stream:
        exact[item] = exact.get(item, 0) + weight
        ss.add(item, weight)
    assert len(ss.counters) <= 15
    for item, estimate, error in ss.get_top_k(15):
        assert estimate >= exact[item]                  # sur-estimation seulement
        assert estimate - error <= exact[item]          # l'erreur annoncée borne l'écart
    assert sum(c for c, _ in ss.counters.values()) == sum(w for _, w in stream)  # conservation du poids total


# ----------------------------------------------------------------------------
# Intégration sur de VRAIS dumps (ignorée s'ils ne sont pas téléchargés)
# ----------------------------------------------------------------------------
REAL_DUMPS = sorted(RAW_DATA_DIR.glob("pageviews-*.gz"))


@pytest.mark.skipif(not REAL_DUMPS, reason="aucun dump réel dans data/raw/ (python -m src.cli --download ...)")
def test_real_dump_is_parsable_by_cleaner():
    cleaner = WikimediaCleaner(LANGS)
    parsed = 0
    with gzip.open(REAL_DUMPS[0], "rt", encoding="utf-8", errors="replace") as handle:
        for i, line in enumerate(handle):
            if i >= 300_000:
                break
            result = cleaner.parse_line(line)
            if result:
                parsed += 1
                assert result[2] > 0 and result[0] in LANGS
    assert parsed > 0
    assert cleaner.stats["lines_total"] > parsed   # un vrai dump contient du bruit à filtrer


@pytest.mark.skipif(not REAL_DUMPS, reason="aucun dump réel dans data/raw/ (python -m src.cli --download ...)")
def test_real_dump_ingestion_and_top_k_consistency():
    r = fresh_redis()
    ingester = WikimediaIngester(redis_client=r, languages=["en"])
    stats = ingester.ingest_hour_file(REAL_DUMPS[0], min_views=200)
    qe = QueryEngine(r)
    top = qe.get_top_k_last_hour("en", k=10)
    assert stats["records_count"] > 0 and top
    assert [v for _, v in top] == sorted((v for _, v in top), reverse=True)
    assert qe.get_article_views("en", top[0][0]) == top[0][1]
