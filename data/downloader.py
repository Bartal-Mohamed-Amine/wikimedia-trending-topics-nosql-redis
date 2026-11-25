"""
Téléchargeur des dumps horaires RÉELS Wikimedia Pageviews.
Source officielle : https://dumps.wikimedia.org/other/pageviews/

Garanties :
  - seules des données téléchargées depuis Wikimedia sont utilisées (aucune génération, aucun repli) ;
  - un fichier n'apparaît dans data/raw/ qu'après un téléchargement complet ET une lecture gzip réussie
    (écriture dans un fichier .part puis renommage atomique) ;
  - les fichiers déjà présents sont réutilisés (cache) : relancer la commande reprend où elle s'était arrêtée ;
  - en cas d'échec (dump absent, réseau, fichier corrompu), une DumpUnavailableError explique quoi faire.
"""
import gzip
import logging
import os
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional

import requests

from src.config import (
    RAW_DATA_DIR,
    DUMPS_BASE_URL,
    DOWNLOAD_USER_AGENT,
    DOWNLOAD_TIMEOUT_SEC,
)

logger = logging.getLogger("downloader")

CHUNK_SIZE = 1 << 20  # 1 Mio
MAX_ATTEMPTS = 3


class DumpUnavailableError(RuntimeError):
    """Un dump Wikimedia demandé est introuvable, injoignable ou corrompu."""


def parse_hour(text: str) -> datetime:
    """Convertit '2026-11-17T14' (ou '2026-11-17T14:00') en datetime UTC naïf à l'heure pile."""
    for fmt in ("%Y-%m-%dT%H", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).replace(minute=0, second=0, microsecond=0)
        except ValueError:
            continue
    raise ValueError(f"Heure invalide '{text}'. Format attendu : AAAA-MM-JJTHH (UTC), ex. 2026-11-17T00")


class WikimediaDownloader:
    """Téléchargeur avec cache local et vérification d'intégrité."""

    def __init__(self, output_dir: Path = RAW_DATA_DIR, base_url: str = DUMPS_BASE_URL,
                 timeout_sec: int = DOWNLOAD_TIMEOUT_SEC):
        self.output_dir = Path(output_dir)
        self.base_url = base_url.rstrip("/")
        self.timeout_sec = timeout_sec
        self.output_dir.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    @staticmethod
    def dump_filename(dt: datetime) -> str:
        return f"pageviews-{dt.strftime('%Y%m%d-%H')}0000.gz"

    def build_dump_url(self, dt: datetime) -> str:
        """Ex. https://dumps.wikimedia.org/other/pageviews/2026/2026-11/pageviews-20261117-000000.gz"""
        return f"{self.base_url}/{dt.strftime('%Y')}/{dt.strftime('%Y-%m')}/{self.dump_filename(dt)}"

    def local_path(self, dt: datetime) -> Path:
        return self.output_dir / self.dump_filename(dt)

    def cached_files(self) -> List[Path]:
        """Dumps déjà présents localement, triés par nom (donc chronologiquement)."""
        return sorted(self.output_dir.glob("pageviews-*.gz"))

    # ------------------------------------------------------------------
    def download_hourly_dump(self, dt: datetime) -> Path:
        """
        Télécharge le dump de l'heure `dt` (UTC) ou réutilise le cache.
        Lève DumpUnavailableError avec un message actionnable en cas d'échec.
        """
        dest = self.local_path(dt)
        if dest.exists() and dest.stat().st_size > 0:
            logger.info("Déjà en cache : %s", dest.name)
            return dest

        url = self.build_dump_url(dt)
        part = dest.with_suffix(dest.suffix + ".part")
        last_error: Optional[str] = None

        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                logger.info("Téléchargement (%d/%d) : %s", attempt, MAX_ATTEMPTS, url)
                with requests.get(
                    url, stream=True, timeout=self.timeout_sec,
                    headers={"User-Agent": DOWNLOAD_USER_AGENT},
                ) as response:
                    if response.status_code == 404:
                        raise DumpUnavailableError(
                            f"Dump introuvable (HTTP 404) : {url}\n"
                            "Causes possibles : cette heure n'est pas encore publiée par Wikimedia, "
                            "ou la date est hors de la plage disponible.\n"
                            "Action : choisissez une période plus ancienne (--start) ou vérifiez "
                            f"que le fichier existe sur {self.base_url}/{dt.strftime('%Y/%Y-%m')}/ ."
                        )
                    if response.status_code != 200:
                        last_error = f"HTTP {response.status_code}"
                        if 400 <= response.status_code < 500:
                            raise DumpUnavailableError(
                                f"Réponse HTTP {response.status_code} pour {url}\n"
                                "Action : vérifiez l'URL, votre réseau/proxy et le User-Agent "
                                "(variable WIKIMEDIA_USER_AGENT)."
                            )
                        time.sleep(2 * attempt)
                        continue

                    expected = response.headers.get("Content-Length")
                    written = 0
                    with open(part, "wb") as handle:
                        for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                            if chunk:
                                handle.write(chunk)
                                written += len(chunk)

                if expected is not None and int(expected) != written:
                    last_error = f"transfert incomplet ({written} octets sur {expected})"
                    time.sleep(2 * attempt)
                    continue

                self._verify_gzip(part, url)
                os.replace(part, dest)
                logger.info("OK : %s (%.1f Mo)", dest.name, dest.stat().st_size / 1e6)
                return dest

            except DumpUnavailableError:
                self._cleanup(part)
                raise
            except (requests.RequestException, OSError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                time.sleep(2 * attempt)

        self._cleanup(part)
        raise DumpUnavailableError(
            f"Impossible de télécharger {url} après {MAX_ATTEMPTS} tentatives ({last_error}).\n"
            "Actions : vérifiez votre connexion Internet et l'accès à dumps.wikimedia.org "
            "(pare-feu/proxy d'entreprise ou d'université), puis relancez la même commande : "
            "les fichiers déjà téléchargés sont réutilisés."
        )

    def download_range(self, start: datetime, hours: int) -> List[Path]:
        """
        Télécharge `hours` dumps consécutifs à partir de `start` (UTC).
        S'arrête à la première erreur : aucun fichier de substitution n'est jamais créé.
        """
        if hours < 1:
            raise ValueError("hours doit être >= 1")
        start = start.replace(minute=0, second=0, microsecond=0)
        files: List[Path] = []
        for offset in range(hours):
            dt = start + timedelta(hours=offset)
            try:
                files.append(self.download_hourly_dump(dt))
            except DumpUnavailableError as exc:
                raise DumpUnavailableError(
                    f"{exc}\n[{len(files)}/{hours} dump(s) disponibles avant l'échec ; "
                    f"relancez la commande pour reprendre.]"
                ) from exc
        return files

    # ------------------------------------------------------------------
    @staticmethod
    def _verify_gzip(path: Path, url: str) -> None:
        """Lit tout le fichier avec gzip (vérifie le CRC). Lève DumpUnavailableError si corrompu."""
        try:
            with gzip.open(path, "rb") as handle:
                while handle.read(CHUNK_SIZE):
                    pass
        except (OSError, EOFError, gzip.BadGzipFile) as exc:
            WikimediaDownloader._cleanup(path)
            raise DumpUnavailableError(
                f"Le fichier téléchargé depuis {url} n'est pas un gzip valide ({exc}).\n"
                "Action : relancez la commande ; si le problème persiste, un proxy renvoie "
                "probablement une page d'erreur à la place du dump."
            ) from exc

    @staticmethod
    def _cleanup(path: Path) -> None:
        try:
            Path(path).unlink()
        except FileNotFoundError:
            pass
