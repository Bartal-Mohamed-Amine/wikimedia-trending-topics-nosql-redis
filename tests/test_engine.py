"""
Suite de tests unitaires et d'intégration pour le moteur NoSQL Redis Wikimedia.
"""
import pytest
from datetime import datetime
from data.cleaner import WikimediaCleaner
from src.redis_client import get_redis_connection
from src.models import RedisKeys
from src.ingester import WikimediaIngester
from src.queries import QueryEngine
from src.spike_detector import SpikeDetector
from src.probabilistic.hyperloglog import LocalHyperLogLog
from src.probabilistic.count_min_sketch import CountMinSketch
from src.probabilistic.bloom_filter import BloomFilter
from src.probabilistic.space_saving import SpaceSavingTopK


@pytest.fixture
def clean_redis():
    """Fournit une base Redis propre pour chaque test."""
    client = get_redis_connection(force_fake=True)
    client.flushdb()
    return client


def test_cleaner_mobile_and_special():
    cleaner = WikimediaCleaner(target_languages=["en", "fr", "es", "de"])

    # Test 1 : Rejet des pages spéciales et Main_Page
    assert cleaner.parse_line("en Main_Page 1500 0") is None
    assert cleaner.parse_line("fr Sp%C3%A9cial:Recherche 320 0") is None
    assert cleaner.parse_line("en Special:Search 1000 0") is None

    # Test 2 : Décodage URL et normalisation mobile .m
    parsed_mobile = cleaner.parse_line("fr.m Caf%C3%A9 840 0")
    assert parsed_mobile is not None
    lang, title, views = parsed_mobile
    assert lang == "fr"
    assert title == "Café"
    assert views == 840

    # Test 3 : Rejet langue non ciblée
    assert cleaner.parse_line("ja Tokyo 500 0") is None


def test_probabilistic_hll():
    hll = LocalHyperLogLog(p=12)
    items = [f"Article_{i}" for i in range(1000)]
    for it in items:
        hll.add(it)
    # Erreur attendue < 3%
    est = hll.count()
    err_pct = abs(est - 1000) / 1000 * 100.0
    assert err_pct < 5.0
    assert hll.memory_bytes() == 4096


def test_probabilistic_cms():
    cms = CountMinSketch(epsilon=0.005, delta=0.01)
    cms.add("Popular_Article", count=50)
    cms.add("Other_Article", count=5)
    est = cms.estimate("Popular_Article")
    assert est >= 50
    assert est <= 60


def test_probabilistic_bloom_filter():
    bf = BloomFilter(expected_elements=100, false_positive_rate=0.01)
    bf.add("Existing_Page")
    assert bf.contains("Existing_Page") is True
    # Zéro faux négatif garanti
    assert bf.contains("Non_Existent_Page_XYZ123") is False


def test_probabilistic_space_saving():
    ss = SpaceSavingTopK(capacity=10)
    for _ in range(100):
        ss.add("Viral_Article")
    for _ in range(20):
        ss.add("Second_Article")
    top_k = ss.get_top_k(k=2)
    assert top_k[0][0] == "Viral_Article"
    assert top_k[0][1] >= 100


def test_redis_queries_and_spikes(clean_redis):
    # Insertion de données de test dans Redis
    r = clean_redis
    hour_str = "2026-03-01T14"
    r.set(RedisKeys.latest_hour_key(), hour_str)

    # 1. Compteurs scalaires et Sorted Set
    r.set(RedisKeys.article_views_key("en", hour_str, "Artificial_Intelligence"), 12000)
    r.set(RedisKeys.article_views_key("en", hour_str, "Quantum_Computing"), 3000)
    r.zadd(RedisKeys.hourly_zset_key("en", hour_str), {"Artificial_Intelligence": 12000, "Quantum_Computing": 3000})
    r.zadd(RedisKeys.hourly_global_zset_key(hour_str), {"en:Artificial_Intelligence": 12000, "en:Quantum_Computing": 3000})

    query_engine = QueryEngine(r)

    # Test Top-K dernière heure
    top_en = query_engine.get_top_k_last_hour("en", k=2)
    assert len(top_en) == 2
    assert top_en[0][0] == "Artificial_Intelligence"
    assert top_en[0][1] == 12000

    # Test vues exactes
    assert query_engine.get_article_views("en", "Artificial_Intelligence", hour=hour_str) == 12000

    # Test rang (ZREVRANK)
    assert query_engine.get_article_rank("en", "Artificial_Intelligence", hour=hour_str) == 1
    assert query_engine.get_article_rank("en", "Quantum_Computing", hour=hour_str) == 2

    # Test Spike Detection
    # Simuler un historique faible (100 vues/h) pour les 24h précédentes
    for h_idx in range(1, 24):
        past_h = f"2026-03-01T{h_idx:02d}"
        r.set(RedisKeys.article_views_key("en", past_h, "Artificial_Intelligence"), 150)

    detector = SpikeDetector(r, query_engine)
    spikes = detector.detect_spikes_for_language("en", hour=hour_str, ratio_threshold=3.0, min_views=500)
    assert len(spikes) >= 1
    spike_articles = [s["article"] for s in spikes]
    assert "Artificial_Intelligence" in spike_articles
    # The article with 12000 views vs ~150 baseline must be the biggest spike
    ai_spike = next(s for s in spikes if s["article"] == "Artificial_Intelligence")
    assert ai_spike["growth_ratio"] > 10.0
