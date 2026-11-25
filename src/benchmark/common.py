"""
Utilitaires communs aux benchmarks : choix des dumps RÉELS, métadonnées de reproductibilité,
écriture des résultats dans reports/results/ (Markdown + JSON).

Les benchmarks ne génèrent aucune donnée : ils lisent les dumps Wikimedia déjà téléchargés
(python -m src.cli --download ...) et exigent un vrai serveur Redis.
"""
import json
import platform
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from src.config import RAW_DATA_DIR, RESULTS_DIR


def pick_real_dumps(count: int, directory: Path = RAW_DATA_DIR) -> List[Path]:
    """Retourne les `count` premiers dumps réels (ordre chronologique) ou lève une erreur actionnable."""
    files = sorted(Path(directory).glob("pageviews-*.gz"))
    if len(files) < count:
        raise FileNotFoundError(
            f"{len(files)} dump(s) réel(s) trouvé(s) dans {directory}, {count} requis.\n"
            "Téléchargez-les d'abord, par exemple :\n"
            f"  python -m src.cli --download --start 2026-11-17T00 --hours {max(count, 3)}"
        )
    return files[:count]


def environment_metadata(redis_client=None) -> Dict[str, Any]:
    """Informations pour reproduire/interpréter une mesure."""
    meta: Dict[str, Any] = {
        "date_utc": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "cpu_count": __import__("os").cpu_count(),
    }
    if redis_client is not None:
        try:
            info = redis_client.info("server")
            meta["redis_version"] = info.get("redis_version")
            meta["redis_mode"] = info.get("redis_mode")
            meta["redis_host_os"] = info.get("os")
        except Exception:
            meta["redis_version"] = "inconnu"
    return meta


def write_results(name: str, title: str, markdown_body: str, data: Dict[str, Any]) -> Path:
    """Écrit reports/results/<name>.md et .json avec les mesures réelles et leur contexte."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    md_path = RESULTS_DIR / f"{name}.md"
    json_path = RESULTS_DIR / f"{name}.json"
    meta = data.get("meta", {})
    header = [f"# {title}", "", "_Mesures réelles générées automatiquement par le benchmark. Ne pas modifier à la main._", ""]
    header += [f"- **{k}** : {v}" for k, v in meta.items()]
    md_path.write_text("\n".join(header) + "\n\n" + markdown_body + "\n", encoding="utf-8")
    json_path.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return md_path


def used_memory_bytes(redis_client) -> int:
    """used_memory du serveur Redis (INFO memory)."""
    return int(redis_client.info("memory")["used_memory"])
