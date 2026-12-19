"""Entry point for the standalone FitPack app (FitPack.exe on Windows)."""
import multiprocessing
import sys

from fitpack.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
