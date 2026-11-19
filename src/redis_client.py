"""
Gestionnaire de connexion Redis avec support automatique de FakeRedis en fallback.
"""
import logging
import redis
from src.config import REDIS_HOST, REDIS_PORT, REDIS_DB, REDIS_PASSWORD

logger = logging.getLogger("redis_client")

# Instance singleton partagée en cas de fallback FakeRedis
_fake_redis_instance = None


def get_redis_connection(force_fake: bool = False, decode_responses: bool = True) -> redis.Redis:
    """
    Obtient une connexion Redis opérationnelle.
    Si le serveur Redis réel n'est pas joignable (ou force_fake=True),
    utilise FakeRedis de façon transparente.
    """
    global _fake_redis_instance

    if force_fake:
        if _fake_redis_instance is None:
            import fakeredis
            _fake_redis_instance = fakeredis.FakeRedis(decode_responses=decode_responses)
        return _fake_redis_instance

    try:
        client = redis.Redis(
            host=REDIS_HOST,
            port=REDIS_PORT,
            db=REDIS_DB,
            password=REDIS_PASSWORD,
            decode_responses=decode_responses,
            socket_connect_timeout=1.0,
            socket_timeout=2.0
        )
        client.ping()
        logger.info(f"Connecté avec succès au serveur Redis réel ({REDIS_HOST}:{REDIS_PORT})")
        return client
    except (redis.ConnectionError, redis.TimeoutError, Exception) as exc:
        logger.warning(
            f"Impossible de joindre Redis sur {REDIS_HOST}:{REDIS_PORT} ({exc}). "
            f"Basculement automatique sur FakeRedis (émulation mémoire)."
        )
        if _fake_redis_instance is None:
            import fakeredis
            _fake_redis_instance = fakeredis.FakeRedis(decode_responses=decode_responses)
        return _fake_redis_instance


def is_real_redis(client: redis.Redis) -> bool:
    """Vérifie si le client connecté est un vrai serveur Redis."""
    try:
        import fakeredis
        return not isinstance(client, (fakeredis.FakeRedis, fakeredis.FakeStrictRedis))
    except ImportError:
        return True
