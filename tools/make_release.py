"""Zips dist\\CoverWall (made by build.ps1) with the licenses into dist\\CoverWall-<version>-win64.zip.

    .\\.venv\\Scripts\\python.exe tools\\make_release.py
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "dist" / "CoverWall"
EXTRA = ["LICENSE", "THIRD-PARTY-NOTICES.txt", "licenses"]


def main() -> None:
    version = re.search(r'__version__ = "([^"]+)"', (ROOT / "coverwall" / "__init__.py").read_text()).group(1)
    if not (APP / "CoverWall.exe").exists():
        raise SystemExit("Build it first: .\\build.ps1")
    out = ROOT / "dist" / f"CoverWall-{version}-win64.zip"
    out.unlink(missing_ok=True)
    files = [(p, p.relative_to(APP)) for p in APP.rglob("*") if p.is_file()]
    for name in EXTRA:
        src = ROOT / name
        targets = src.rglob("*") if src.is_dir() else [src]
        files += [(p, p.relative_to(ROOT).with_suffix(".txt") if p.name == "LICENSE" else p.relative_to(ROOT))
                  for p in targets if p.is_file()]
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for src, rel in sorted(files, key=lambda f: str(f[1])):
            z.write(src, Path("CoverWall") / rel)
    with zipfile.ZipFile(out) as z:
        if z.testzip() is not None:
            raise SystemExit("zip is damaged")
    print(f"{out}  ({len(files)} files, {out.stat().st_size / 2**20:.1f} MB)")


if __name__ == "__main__":
    main()
