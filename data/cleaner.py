"""
Module de nettoyage et de normalisation des dumps Wikimedia Pageviews.
Traite : pages spéciales, Main_Page, sous-domaines mobiles .m, encodage UTF-8/URL, namespaces.
"""
import re
import urllib.parse
from typing import Optional, Tuple, Dict
from src.config import SPECIAL_PREFIXES, DISCARD_TITLES, DEFAULT_LANGUAGES


class WikimediaCleaner:
    """Nettoyeur et normalisateur haute performance pour les logs Wikimedia."""

    def __init__(self, target_languages=None):
        self.target_languages = set(target_languages or DEFAULT_LANGUAGES)

    def extract_language(self, project_code: str) -> Optional[str]:
        """
        Extrait la langue principale et normalise les versions mobiles.
        Exemples:
          'en' -> 'en'
          'en.m' -> 'en' (mobile)
          'fr.m.wikipedia' -> 'fr'
          'commons.wikimedia' -> None (rejeté)
        """
        if not project_code:
            return None
        parts = project_code.lower().split(".")
        lang = parts[0]

        # On ne garde que les langues ciblées
        if lang not in self.target_languages:
            return None

        # Rejet des sous-projets non-encyclopédiques si présents dans le code (ex: fr.b -> wikibooks)
        if len(parts) > 1 and parts[1] not in ("m", "wikipedia", "org", "zero"):
            return None

        return lang

    def clean_title(self, raw_title: str) -> Optional[str]:
        """
        Décode l'URL encoding (ex: %C3%A9 -> é), élimine les pages spéciales
        et les pages d'accueil non pertinentes.
        """
        if not raw_title:
            return None

        # Décodage percent-encoding (URL)
        try:
            decoded_title = urllib.parse.unquote(raw_title)
        except Exception:
            decoded_title = raw_title

        # Nettoyage des espaces et barres obliques
        decoded_title = decoded_title.strip()
        lower_title = decoded_title.lower()

        # Rejet des pages d'accueil (Main_Page, Accueil, etc.)
        if lower_title in DISCARD_TITLES:
            return None

        # Rejet des namespaces spéciaux (Special:, Talk:, File:, etc.)
        for prefix in SPECIAL_PREFIXES:
            if lower_title.startswith(prefix):
                return None

        # Rejet des fichiers d'extension web (ex: .png, .jpg, .svg, .php)
        if re.search(r'\.(jpg|jpeg|png|gif|svg|ico|php|css|js)$', lower_title):
            return None

        # Rejet des titres anonymes ou trop courts sans sens encyclopédique
        if len(decoded_title) < 2:
            return None

        return decoded_title

    def parse_line(self, line: str) -> Optional[Tuple[str, str, int]]:
        """
        Analyse et nettoie une ligne de dump brut Wikimedia :
        Format : <code_projet> <titre_page> <nb_vues> <taille_octets>
        Retourne (lang, titre_nettoyé, nb_vues) ou None si la ligne est rejetée.
        """
        line = line.strip()
        if not line or line.startswith("#"):
            return None

        parts = line.split()
        if len(parts) < 3:
            return None

        raw_project, raw_title, raw_views = parts[0], parts[1], parts[2]

        # 1. Vérification et normalisation de la langue
        lang = self.extract_language(raw_project)
        if not lang:
            return None

        # 2. Nettoyage du titre
        title = self.clean_title(raw_title)
        if not title:
            return None

        # 3. Validation du nombre de vues
        try:
            views = int(raw_views)
            if views <= 0:
                return None
        except ValueError:
            return None

        return (lang, title, views)

    def aggregate_hourly_records(self, lines_iterable) -> Dict[Tuple[str, str], int]:
        """
        Agrège les vues pour chaque couple (langue, article) au sein d'une heure.
        Combine automatiquement les vues Desktop et Mobile (.m).
        """
        aggregated: Dict[Tuple[str, str], int] = {}
        for line in lines_iterable:
            parsed = self.parse_line(line)
            if parsed:
                lang, title, views = parsed
                key = (lang, title)
                aggregated[key] = aggregated.get(key, 0) + views
        return aggregated
