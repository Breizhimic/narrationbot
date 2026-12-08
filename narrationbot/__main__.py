"""python -m narrationbot service   → interface web en arrière-plan (utilisé au démarrage de Windows)"""
import sys

from .service import run

if __name__ == "__main__":
    if sys.argv[1:] != ["service"]:
        print("usage : python -m narrationbot service")
        sys.exit(2)
    sys.exit(run())
