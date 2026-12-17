"""Writes build/version_info.txt for PyInstaller's --version-file.

Windows shows these in the exe's Properties > Details. An exe with no version resource at all is one of the
signals antivirus machine-learning models treat as suspicious, so every build gets a proper one.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    src = (ROOT / "app" / "__init__.py").read_text(encoding="utf-8")
    ver = re.search(r'__version__\s*=\s*"([^"]+)"', src).group(1)
    nums = [int(x) for x in re.findall(r"\d+", ver)][:4]
    nums += [0] * (4 - len(nums))
    t = tuple(nums)
    text = f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004, fileType=0x1, subtype=0x0,
                    date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('040904B0', [
      StringStruct('CompanyName', 'PartialLaugh'),
      StringStruct('FileDescription', 'SC MineLink - Star Citizen mining companion'),
      StringStruct('FileVersion', '{ver}'),
      StringStruct('InternalName', 'SCMineLink'),
      StringStruct('LegalCopyright', 'Copyright 2026 PartialLaugh. Apache License 2.0.'),
      StringStruct('OriginalFilename', 'SCMineLink.exe'),
      StringStruct('ProductName', 'SC MineLink'),
      StringStruct('ProductVersion', '{ver}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    out = ROOT / "build" / "version_info.txt"
    out.parent.mkdir(exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"version info {ver} -> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
