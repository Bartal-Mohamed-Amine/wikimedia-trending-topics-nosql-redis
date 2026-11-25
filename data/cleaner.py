"""
Nettoyage et normalisation des dumps horaires RÉELS Wikimedia Pageviews.

Format officiel d'une ligne (séparateur : espace) :
    <domain_code> <page_title> <count_views> <total_response_size>
Exemples de codes de domaine : "en" (en.wikipedia), "en.m" (en.wikipedia mobile),
"en.b" (Wikibooks), "commons.m" (Commons mobile)...

Le nettoyeur ne conserve que les Wikipédias des langues ciblées (code "xx" ou "xx.m"),
décode les titres, écarte les pages techniques et fusionne desktop + mobile.
Il compte aussi chaque raison de rejet : ces compteurs alimentent la section
« qualité des données » du rapport A avec des chiffres mesurés.
"""
import re
import urllib.parse
from collections import Counter
from typing import Dict, Iterable, Optional, Tuple

from src.config import SPECIAL_PREFIXES, DISCARD_TITLES, DEFAULT_LANGUAGES

# Extensions de ressources web qui n'ont rien à faire dans un classement d'articles.
# ".js" est volontairement absent : "Node.js" ou "Vue.js" sont de vrais articles.
_WEB_RESOURCE_RE = re.compile(r"\.(jpg|jpeg|png|gif|svg|ico|php|css)$")


class WikimediaCleaner:
    """Nettoyeur/normalisateur des lignes de dumps Wikimedia (flux réel uniquement)."""

    def __init__(self, target_languages=None):
        self.target_languages = list(target_languages or DEFAULT_LANGUAGES)
        # Table stricte code de domaine -> langue : "en" et "en.m" seulement.
        # Tout autre code ("en.b", "en.m.d", "commons.m", "fr.wikt"...) est rejeté.
        self._domain_to_lang: Dict[str, str] = {}
        for lang in self.target_languages:
            self._domain_to_lang[lang] = lang
            self._domain_to_lang[f"{lang}.m"] = lang
        self.stats: Counter = Counter()

    def reset_stats(self) -> None:
        self.stats = Counter()

    # ------------------------------------------------------------------
    def extract_language(self, project_code: str) -> Optional[str]:
        """'en' -> 'en', 'en.m' -> 'en', tout le reste -> None."""
        if not project_code:
            return None
        return self._domain_to_lang.get(project_code.lower())

    def clean_title(self, raw_title: str) -> Optional[str]:
        """Décode le percent-encoding et écarte pages d'accueil, namespaces et ressources web."""
        reason, title = self._clean_title_with_reason(raw_title)
        return title

    def _clean_title_with_reason(self, raw_title: str) -> Tuple[Optional[str], Optional[str]]:
        if not raw_title:
            return "empty_title", None
        try:
            decoded = urllib.parse.unquote(raw_title)
        except Exception:
            decoded = raw_title
        decoded = decoded.strip()
        lower = decoded.lower()

        if lower in DISCARD_TITLES:
            return "main_page_or_junk", None
        for prefix in SPECIAL_PREFIXES:
            if lower.startswith(prefix):
                return "namespace", None
        if _WEB_RESOURCE_RE.search(lower):
            return "web_resource", None
        if not decoded:
            return "empty_title", None
        return None, decoded

    def parse_line(self, line: str) -> Optional[Tuple[str, str, int]]:
        """
        Analyse une ligne brute <domain_code> <page_title> <views> <bytes>.
        Retourne (lang, titre_nettoyé, vues) ou None si la ligne est rejetée.
        """
        stats = self.stats
        stats["lines_total"] += 1

        parts = line.split()
        if len(parts) < 3:
            stats["rejected_malformed"] += 1
            return None

        domain, raw_title, raw_views = parts[0], parts[1], parts[2]

        lang = self._domain_to_lang.get(domain)
        if lang is None:
            stats["rejected_other_project_or_language"] += 1
            return None

        try:
            views = int(raw_views)
        except ValueError:
            stats["rejected_malformed"] += 1
            return None
        if views <= 0:
            stats["rejected_malformed"] += 1
            return None

        reason, title = self._clean_title_with_reason(raw_title)
        if title is None:
            stats[f"rejected_{reason}"] += 1
            return None

        stats["lines_kept"] += 1
        if domain.endswith(".m"):
            stats["lines_kept_mobile"] += 1
        return (lang, title, views)

    def aggregate_hourly_records(self, lines_iterable: Iterable[str]) -> Dict[Tuple[str, str], int]:
        """
        Agrège les vues par (langue, article) pour une heure.
        Les lignes desktop ("en") et mobile ("en.m") d'un même article sont additionnées.
        Les compteurs de rejet sont dans self.stats (réinitialisés au début de chaque appel).
        """
        self.reset_stats()
        aggregated: Dict[Tuple[str, str], int] = {}
        for line in lines_iterable:
            parsed = self.parse_line(line)
            if parsed:
                lang, title, views = parsed
                key = (lang, title)
                aggregated[key] = aggregated.get(key, 0) + views
        self.stats["distinct_articles"] = len(aggregated)
        return aggregated
