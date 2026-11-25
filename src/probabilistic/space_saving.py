"""
Algorithme Space-Saving (Metwally et al.) pour l'estimation de Heavy Hitters / Top-K en flux.
Mémoire bornée en O(k) avec garantie d'erreur maximale sur les fréquences estimées.
"""
import heapq
from typing import Dict, List, Tuple


class SpaceSavingTopK:
    """
    Maintient au plus `capacity` compteurs. Quand un nouvel élément arrive alors que la structure est pleine,
    il remplace l'élément de plus petit compteur et hérite de ce compteur (erreur maximale = ancien minimum).
    Un tas min avec invalidation paresseuse rend l'éviction O(log k) au lieu de O(k).
    """

    def __init__(self, capacity: int = 100):
        self.capacity = capacity
        # item -> [count, error]
        self.counters: Dict[str, List[int]] = {}
        self._heap: List[Tuple[int, str]] = []  # (count, item) ; des entrées périmées sont tolérées

    def _push(self, item: str, count: int) -> None:
        heapq.heappush(self._heap, (count, item))
        if len(self._heap) > 8 * self.capacity + 64:  # purge des entrées périmées
            self._heap = [(entry[0], item) for item, entry in self.counters.items()]
            heapq.heapify(self._heap)

    def _pop_min(self) -> Tuple[str, int]:
        while True:
            count, item = heapq.heappop(self._heap)
            entry = self.counters.get(item)
            if entry is not None and entry[0] == count:
                return item, count

    def add(self, item: str, weight: int = 1) -> None:
        """Ajoute ou incrémente un élément avec un poids donné (ex. nombre de vues)."""
        entry = self.counters.get(item)
        if entry is not None:
            entry[0] += weight
            self._push(item, entry[0])
        elif len(self.counters) < self.capacity:
            self.counters[item] = [weight, 0]
            self._push(item, weight)
        else:
            min_item, min_val = self._pop_min()
            del self.counters[min_item]
            self.counters[item] = [min_val + weight, min_val]
            self._push(item, min_val + weight)

    def get_top_k(self, k: int = 10) -> List[Tuple[str, int, int]]:
        """[(item, estimation, erreur_maximale), ...] triés par estimation décroissante."""
        ranked = sorted(self.counters.items(), key=lambda entry: entry[1][0], reverse=True)
        return [(item, stats[0], stats[1]) for item, stats in ranked[:k]]

    def memory_bytes(self) -> int:
        """Estimation théorique : ~80 octets par compteur (clé + entiers + pointeurs de dictionnaire)."""
        return len(self.counters) * 80
