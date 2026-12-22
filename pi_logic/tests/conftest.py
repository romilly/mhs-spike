"""Builds liblogic.so before any test imports pi_logic."""
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
subprocess.run(['make', '-s', '-C', str(ROOT)], check=True)
