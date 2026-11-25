"""Rend la racine du projet importable (data/, src/) quand on lance simplement `pytest`."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
