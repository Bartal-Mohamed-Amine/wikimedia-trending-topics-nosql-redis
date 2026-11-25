"""
Connexion Redis.

Par défaut on se connecte à un VRAI serveur Redis. Il n'y a plus de bascule silencieuse
vers un émulateur : les mesures de latence/débit/mémoire n'auraient aucun sens dessus.
`fakeredis` n'est utilisable que de façon explicite (force_fake=True) et uniquement
pour les tests unitaires de la logique.
"""
import logging
import redis
from src.config import REDIS_HOST, REDIS_PORT, REDIS_DB, REDIS_PASSWORD, REDIS_BENCH_DB

logger = logging.getLogger("redis_client")

_fake_redis_instance = None


class RedisUnavailableError(RuntimeError):
    """Levée quand aucun serveur Redis réel n'est joignable."""


def get_redis_connection(
    force_fake: bool = False,
    decode_responses: bool = True,
    db: int = None,
) -> redis.Redis:
    """
    Retourne une connexion vers un serveur Redis réel (ou FakeRedis si force_fake=True, tests seulement).
    Lève RedisUnavailableError avec les commandes de démarrage si le serveur est injoignable.
    """
    global _fake_redis_instance

    if force_fake:
        if _fake_redis_instance is None:
            import fakeredis
            _fake_redis_instance = fakeredis.FakeRedis(decode_responses=decode_responses)
        return _fake_redis_instance

    target_db = REDIS_DB if db is None else db
    try:
        client = redis.Redis(
            host=REDIS_HOST,
            port=REDIS_PORT,
            db=target_db,
            password=REDIS_PASSWORD,
            decode_responses=decode_responses,
            socket_connect_timeout=2.0,
            socket_timeout=30.0,
        )
        client.ping()
    except (redis.ConnectionError, redis.TimeoutError) as exc:
        raise RedisUnavailableError(
            f"Redis est injoignable sur {REDIS_HOST}:{REDIS_PORT} ({exc}).\n"
            "Démarrez-le, par exemple :\n"
            "  docker compose -f docker/docker-compose.yml up -d redis\n"
            "ou changez REDIS_HOST / REDIS_PORT (variables d'environnement)."
        ) from exc
    logger.info("Connecté à Redis %s:%s (db=%s)", REDIS_HOST, REDIS_PORT, target_db)
    return client


def get_benchmark_connection() -> redis.Redis:
    """Connexion vers la base dédiée aux benchmarks (REDIS_BENCH_DB, 15 par défaut)."""
    return get_redis_connection(db=REDIS_BENCH_DB)


def is_real_redis(client: redis.Redis) -> bool:
    """Vérifie si le client connecté est un vrai serveur Redis."""
    try:
        import fakeredis
        return not isinstance(client, (fakeredis.FakeRedis, fakeredis.FakeStrictRedis))
    except ImportError:
        return True
