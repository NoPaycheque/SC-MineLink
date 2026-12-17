"""Launcher used for `python run.py` and as the PyInstaller entry script."""
import sys

from app.main import main

if __name__ == "__main__":
    sys.exit(main())
