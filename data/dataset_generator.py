"""
Générateur de jeux de données réalistes Wikimedia Pageviews.
Simule 3 à 7 jours d'activité horaire pour 4 langues (en, fr, es, de) :
- Distribution Zipfienne (Power Law) des consultations
- Cycle circadien (creux nocturnes, pics diurnes selon fuseaux horaires)
- Événements viraux injectés (pics d'actualité / breaking news)
- Données brutes 'sales' réalistes (pages spéciales, versions .m, encodages URL %XX)
"""
import gzip
import math
import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Dict
from src.config import RAW_DATA_DIR, DEFAULT_LANGUAGES, DEFAULT_DAYS


# Pool d'articles de référence par langue pour réalisme encyclopédique
SAMPLE_ARTICLES = {
    "en": [
        "Artificial_intelligence", "Quantum_computing", "Taylor_Swift", "Cristiano_Ronaldo",
        "Elon_Musk", "United_States", "Albert_Einstein", "Climate_change", "World_War_II",
        "Python_(programming_language)", "ChatGPT", "James_Webb_Space_Telescope",
        "Mars", "Bitcoin", "The_Beatles", "Super_Bowl", "DNA", "Black_hole", "Barack_Obama",
        "Leonardo_da_Vinci", "Renewable_energy", "French_Revolution", "NASA", "OpenAI"
    ],
    "fr": [
        "Intelligence_artificielle", "Tour_Eiffel", "Kylian_Mbappé", "Emmanuel_Macron",
        "Victor_Hugo", "France", "Révolution_française", "Paris", "Marie_Curie",
        "Albert_Camus", "Système_solaire", "Jeanne_d%27Arc", "Musée_du_Louvre",
        "Réchauffement_climatique", "Seconde_Guerre_mondiale", "Napoléon_Ier",
        "Caf%C3%A9", "Th%C3%A9orie_de_la_relativit%C3%A9", "Renaissance", "Philosophie"
    ],
    "es": [
        "Inteligencia_artificial", "Lionel_Messi", "Espa%C3%B1a", "Miguel_de_Cervantes",
        "Madrid", "Gabriel_Garc%C3%ADa_M%C3%A1rquez", "Am%C3%A9rica_Latina", "F%C3%BAtbol",
        "Don_Quijote_de_la_Mancha", "Cambio_clim%C3%A1tico", "M%C3%A9xico", "Pablo_Picasso",
        "Amazonas", "Energ%C3%ADa_solar", "Segunda_Guerra_Mundial", "Barcelona"
    ],
    "de": [
        "K%C3%BCnstliche_Intelligenz", "Berlin", "Albert_Einstein", "Deutschland",
        "Johann_Wolfgang_von_Goethe", "Ludwig_van_Beethoven", "Zweiter_Weltkrieg",
        "Klimawandel", "Quantenmechanik", "Philosophie", "Europ%C3%A4ische_Union",
        "M%C3%BCnchen", "Automobil", "Erneuerbare_Energien", "Alpen"
    ]
}

# Injection de pics d'actualité majeurs pour tester la détection de tendances
VIRAL_SPIKE_EVENTS = [
    {
        "lang": "en",
        "article": "James_Webb_Space_Telescope",
        "trigger_hour": 38,
        "duration_hours": 8,
        "multiplier": 18.5,
        "description": "Découverte majeure d'exoplanète habitable annoncée par la NASA"
    },
    {
        "lang": "fr",
        "article": "Kylian_Mbappé",
        "trigger_hour": 52,
        "duration_hours": 6,
        "multiplier": 15.0,
        "description": "Triplé historique en finale et transfert record"
    },
    {
        "lang": "es",
        "article": "Lionel_Messi",
        "trigger_hour": 20,
        "duration_hours": 5,
        "multiplier": 12.0,
        "description": "Victoire en Coupe et but décisif"
    },
    {
        "lang": "de",
        "article": "K%C3%BCnstliche_Intelligenz",
        "trigger_hour": 60,
        "duration_hours": 7,
        "multiplier": 14.0,
        "description": "Sommet européen sur la régulation de l'IA à Berlin"
    }
]

# Données bruitées pour tester le module de nettoyage (Main Page, Special, etc.)
DIRTY_ARTIFACTS = [
    ("Main_Page", 45000),
    ("Wikip%C3%A9dia:Accueil_principal", 28000),
    ("Portada", 22000),
    ("Hauptseite", 19000),
    ("Special:Search", 12000),
    ("Sp%C3%A9cial:Recherche", 8000),
    ("Especial:Buscar", 7500),
    ("Spezial:Suche", 6000),
    ("Talk:Main_Page", 450),
    ("User:Admin", 200),
    ("File:Logo.png", 3500)
]


def generate_wikimedia_dumps(
    days: int = DEFAULT_DAYS,
    languages: List[str] = None,
    output_dir: Path = RAW_DATA_DIR,
    start_date: datetime = datetime(2026, 3, 1, 0, 0)
) -> List[Path]:
    """
    Génère les fichiers horaires de pageviews compressés au format officiel Wikimedia.
    Format de fichier : pageviews-YYYYMMDD-HH0000.gz
    """
    languages = languages or DEFAULT_LANGUAGES
    generated_files: List[Path] = []
    output_dir.mkdir(parents=True, exist_ok=True)

    total_hours = days * 24
    print(f"--> Génération de {total_hours} heures de logs Wikimedia ({days} jours, {len(languages)} langues)...")

    for hour_idx in range(total_hours):
        current_time = start_date + timedelta(hours=hour_idx)
        file_name = f"pageviews-{current_time.strftime('%Y%m%d-%H')}0000.gz"
        file_path = output_dir / file_name

        # Facteur circadien : pic d'audience l'après-midi (14h-21h), creux à 04h du matin
        hour_of_day = current_time.hour
        # Fonction cosinus inversée déphasée centrée sur 16h
        circadian_factor = 0.5 + 0.5 * math.sin(math.pi * (hour_of_day - 8) / 12)
        circadian_factor = max(0.25, min(1.3, circadian_factor))

        lines: List[str] = []

        # 1. Génération des pages encyclopédiques
        for lang in languages:
            articles = SAMPLE_ARTICLES.get(lang, [])
            for rank, art in enumerate(articles, start=1):
                # Loi de Zipf pour la popularité de base
                base_views = int(3500 / (rank ** 0.85))

                # Application du cycle circadien + composante stochastique
                views = int(base_views * circadian_factor * random.uniform(0.85, 1.15))

                # Vérification d'un pic d'actualité viral (spike)
                for event in VIRAL_SPIKE_EVENTS:
                    if event["lang"] == lang and event["article"] == art:
                        if event["trigger_hour"] <= hour_idx < (event["trigger_hour"] + event["duration_hours"]):
                            progress = (hour_idx - event["trigger_hour"]) / event["duration_hours"]
                            # Montée rapide, décroissance progressive
                            shape = math.sin(math.pi * progress) if progress < 0.5 else math.cos(math.pi * (progress - 0.5))
                            boost = 1.0 + (event["multiplier"] - 1.0) * max(0.2, shape)
                            views = int(views * boost)

                views = max(5, views)

                # Répartition Desktop vs Mobile (.m)
                # En conditions réelles, 60% du trafic provient du mobile
                mobile_views = int(views * random.uniform(0.55, 0.65))
                desktop_views = views - mobile_views

                # Version desktop
                lines.append(f"{lang} {art} {desktop_views} 0")
                # Version mobile (.m)
                lines.append(f"{lang}.m {art} {mobile_views} 0")

            # 2. Ajout d'artefacts "sales" à filtrer pour cette langue
            for dirty_title, dirty_views in DIRTY_ARTIFACTS:
                dirt_count = int(dirty_views * circadian_factor * random.uniform(0.7, 1.3))
                lines.append(f"{lang} {dirty_title} {dirt_count} 0")
                lines.append(f"{lang}.m {dirty_title} {int(dirt_count * 0.7)} 0")

        # Écriture du fichier compressé .gz
        with gzip.open(file_path, "wt", encoding="utf-8") as gz_file:
            for line in lines:
                gz_file.write(line + "\n")

        generated_files.append(file_path)

    print(f"--> [OK] {len(generated_files)} fichiers de dumps horaires générés dans {output_dir}")
    return generated_files


if __name__ == "__main__":
    generate_wikimedia_dumps(days=3)
