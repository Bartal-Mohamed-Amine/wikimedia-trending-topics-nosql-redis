"""
Algorithme Space-Saving (Metwally et al.) pour l'estimation de Heavy Hitters / Top-K en flux.
Mémoire bornée en O(k) avec garantie d'erreur maximale sur les fréquences estimées.
"""
from typing import Dict, List, Tuple


class SpaceSavingTopK:
    """
    Structure de streaming Space-Saving maintenant une liste restreinte de k compteurs.
    Permet de trouver les k articles les plus fréquents avec mémoire constante.
    """

    def __init__(self, capacity: int = 100):
        self.capacity = capacity
        # Dictionnaire : item -> [count, error]
        self.counters: Dict[str, List[int]] = {}

    def add(self, item: str, weight: int = 1) -> None:
        """Ajoute ou incrémente un élément avec un poids donné."""
        if item in self.counters:
            self.counters[item][0] += weight
        elif len(self.counters) < self.capacity:
            self.counters[item] = [weight, 0]
        else:
            # Recherche de l'élément ayant la fréquence minimale
            min_item, (min_val, _) = min(self.counters.items(), key=lambda entry: entry[1][0])
            del self.counters[min_item]
            # Remplacement avec erreur bornée
            self.counters[item] = [min_val + weight, min_val]

    def get_top_k(self, k: int = 10) -> List[Tuple[str, int, int]]:
        """
        Retourne le classement des k éléments les plus fréquents.
        Format retour : [(item, estimation_vues, erreur_maximale), ...]
        """
        sorted_items = sorted(
            self.counters.items(),
            key=lambda entry: entry[1][0],
            reverse=True
        )
        return [(item, stats[0], stats[1]) for item, stats in sorted_items[:k]]

    def memory_bytes(self) -> int:
        """Estimation de l'empreinte mémoire (chaînes de caractères + compteurs)."""
        # ~64 octets par clé et pointeurs de dictionnaire Python
        return len(self.counters) * 80
