"""
Implémentation du Filtre de Bloom (Bloom Filter).
Structure d'appartenance probabiliste : 0 faux négatifs garantis.
Utilisé pour le filtrage rapide des articles déjà vus ou en liste noire.
"""
import hashlib
import math


class BloomFilter:
    """
    Filtre de Bloom optimal paramétré par capacité n et taux de faux positifs p.
    """

    def __init__(self, expected_elements: int = 100000, false_positive_rate: float = 0.01):
        self.expected_elements = expected_elements
        self.false_positive_rate = false_positive_rate

        # Calcul optimal de m (taille en bits) et k (nombre de fonctions de hachage)
        self.size = int(- (expected_elements * math.log(false_positive_rate)) / (math.log(2) ** 2))
        self.num_hashes = int((self.size / expected_elements) * math.log(2))
        self.num_hashes = max(1, self.num_hashes)

        # Tableau de bits représenté par bytearray
        self.num_bytes = (self.size + 7) // 8
        self.bit_array = bytearray(self.num_bytes)
        self.elements_count = 0

    def _hashes(self, item: str):
        """Technique de Kirsch-Mitzenmacher : simule k hashs à partir de 2 hashs 64-bit."""
        h_md5 = hashlib.md5(item.encode("utf-8")).digest()
        h1 = int.from_bytes(h_md5[:8], byteorder="big", signed=False)
        h2 = int.from_bytes(h_md5[8:16], byteorder="big", signed=False)

        for i in range(self.num_hashes):
            yield (h1 + i * h2) % self.size

    def add(self, item: str) -> None:
        """Ajoute un élément dans le filtre."""
        for bit_index in self._hashes(item):
            byte_idx = bit_index // 8
            bit_idx = bit_index % 8
            self.bit_array[byte_idx] |= (1 << bit_idx)
        self.elements_count += 1

    def contains(self, item: str) -> bool:
        """
        Vérifie l'appartenance d'un élément.
        Retourne True (peut-être présent) ou False (certainement absent).
        """
        for bit_index in self._hashes(item):
            byte_idx = bit_index // 8
            bit_idx = bit_index % 8
            if not (self.bit_array[byte_idx] & (1 << bit_idx)):
                return False
        return True

    def memory_bytes(self) -> int:
        """Empreinte mémoire en octets."""
        return self.num_bytes
