"""Refuses to build with PyInstaller's stock (pre-built) launcher.

The stock launcher is byte-identical in every PyInstaller app - including a lot of malware - so antivirus
machine-learning scanners flag apps built with it (Elastic, SentinelOne, SecureAge, ...). tools/build_bootloader.bat
compiles our own. This check compares the windowed launcher we ship (runw.exe) against the stock hashes.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

# sha256 of runw.exe in the official PyInstaller wheels (add a line when PyInstaller is upgraded)
STOCK_RUNW = {
    "6.22.3": "2291f269c3a3804fde1079462239e09a8b32fffbeeaa8f628a531faf5be77d41",
}


def main() -> int:
    try:
        import PyInstaller
    except ImportError:
        print("PyInstaller is not installed - run tools\\build_bootloader.bat")
        return 1
    runw = Path(PyInstaller.__file__).parent / "bootloader" / "Windows-64bit-intel" / "runw.exe"
    if not runw.is_file():
        print(f"launcher missing: {runw}")
        return 1
    digest = hashlib.sha256(runw.read_bytes()).hexdigest()
    stock = STOCK_RUNW.get(PyInstaller.__version__)
    if stock is None:
        print(f"WARNING: no stock hash recorded for PyInstaller {PyInstaller.__version__}; can't verify the launcher "
              f"was compiled here. Run tools\\build_bootloader.bat and add the stock hash to {Path(__file__).name}.")
        return 1
    if digest == stock:
        print("PyInstaller is using its STOCK launcher (antivirus false positives). Run tools\\build_bootloader.bat first.")
        return 1
    print(f"PyInstaller {PyInstaller.__version__}: using a launcher compiled on this PC ({digest[:12]}...)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
