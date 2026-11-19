"""
Implémentation de l'algorithme HyperLogLog (Flajolet et al.) pour l'estimation de cardinalité.
Architecture conforme au standard Redis (m = 16384 registres, empreinte ~12 Ko).
"""
import hashlib
import math
from typing import List


class LocalHyperLogLog:
    """
    HyperLogLog avec m = 2^p registres (p = 14 par défaut -> 16 384 registres).
    Erreur standard théorique : 1.04 / sqrt(m) ≈ 0.81%.
    """

    def __init__(self, p: int = 14):
        self.p = p
        self.m = 1 << p  # 16384
        self.registers = bytearray(self.m)
        self.alpha = self._get_alpha(self.m)

    @staticmethod
    def _get_alpha(m: int) -> float:
        if m == 16:
            return 0.673
        elif m == 32:
            return 0.697
        elif m == 64:
            return 0.709
        else:
            return 0.7213 / (1.0 + 1.079 / m)

    def _hash(self, item: str) -> int:
        """Génère un hash 64-bit uniforme via SHA-256."""
        digest = hashlib.sha256(item.encode("utf-8")).digest()
        # Prendre les 8 premiers octets comme entier 64-bit non signé
        return int.from_bytes(digest[:8], byteorder="big", signed=False)

    def add(self, item: str) -> None:
        """Ajoute un élément dans la structure."""
        x = self._hash(item)
        # Les p premiers bits servent d'index de registre
        j = x >> (64 - self.p)
        # Reste des bits pour le comptage des zéros de tête
        w = (x << self.p) & 0xFFFFFFFFFFFFFFFF
        # Nombre de zéros de tête + 1
        leading_zeros = self._clz(w) + 1
        if leading_zeros > self.registers[j]:
            self.registers[j] = leading_zeros

    @staticmethod
    def _clz(x: int) -> int:
        """Compte le nombre de zéros consécutifs à gauche (64-bit)."""
        if x == 0:
            return 64
        return (64 - x.bit_length())

    def count(self) -> int:
        """
        Estime la cardinalité via la moyenne harmonique des registres
        avec corrections pour petites cardinalités (Linear Counting).
        """
        indicator = sum(math.pow(2.0, -reg) for reg in self.registers)
        raw_estimate = self.alpha * (self.m ** 2) / indicator

        # Correction pour petites cardinalités
        if raw_estimate <= 2.5 * self.m:
            zeros = self.registers.count(0)
            if zeros != 0:
                return int(self.m * math.log(self.m / zeros))
            return int(raw_estimate)

        # Correction pour très grandes cardinalités (près de 2^64)
        if raw_estimate > (1.0 / 30.0) * (2 ** 64):
            return int(-(2 ** 64) * math.log(1.0 - raw_estimate / (2 ** 64)))

        return int(raw_estimate)

    def memory_bytes(self) -> int:
        """Empreinte mémoire en octets."""
        return len(self.registers)
