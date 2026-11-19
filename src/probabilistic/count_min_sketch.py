"""
Implémentation de l'algorithme Count-Min Sketch (Cormode & Muthukrishnan).
Structure probabiliste sous-linéaire pour l'estimation de fréquence dans les flux.
"""
import hashlib
import math
from typing import List


class CountMinSketch:
    """
    Count-Min Sketch avec profondeur d et largeur w.
    Garantie théorique : a_x <= estimate(x) <= a_x + eps * ||a||_1 avec probabilité >= 1 - delta.
    """

    def __init__(self, epsilon: float = 0.001, delta: float = 0.01):
        self.epsilon = epsilon
        self.delta = delta
        self.width = int(math.ceil(math.e / epsilon))
        self.depth = int(math.ceil(math.log(1.0 / delta)))

        # Matrice depth x width initialisée à 0
        self.table = [[0] * self.width for _ in range(self.depth)]
        self.total_count = 0

    def _hash(self, item: str, seed: int) -> int:
        """Fonction de hachage indépendante paramétrée par seed."""
        data = f"{seed}:{item}".encode("utf-8")
        digest = hashlib.md5(data).digest()
        val = int.from_bytes(digest[:4], byteorder="big", signed=False)
        return val % self.width

    def add(self, item: str, count: int = 1) -> None:
        """Incrémente la fréquence d'un élément."""
        self.total_count += count
        for i in range(self.depth):
            col = self._hash(item, i)
            self.table[i][col] += count

    def estimate(self, item: str) -> int:
        """
        Estime la fréquence d'un élément via le minimum des cellules atteintes.
        Retourne toujours une sur-estimation bornée : estimate >= vraie_valeur.
        """
        min_val = float("inf")
        for i in range(self.depth):
            col = self._hash(item, i)
            min_val = min(min_val, self.table[i][col])
        return int(min_val)

    def memory_bytes(self) -> int:
        """Taille mémoire consommée par la matrice en octets (entiers 32-bit)."""
        return self.width * self.depth * 4
