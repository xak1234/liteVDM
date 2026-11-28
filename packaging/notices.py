"""Collect the notices shipped with the Windows runtime and bundled libraries."""

import sys
from importlib.metadata import distribution
from pathlib import Path


def main(destination: Path) -> None:
    runtime = Path(sys.base_prefix)
    files = []
    for pattern in ("LICENSE*", "licenses/**/*", "tcl/*/license.terms"):
        files.extend(("Python runtime", p) for p in sorted(runtime.glob(pattern)) if p.is_file())
    for package in ("mss", "Pillow", "pyvda", "comtypes", "pyinstaller"):
        dist = distribution(package)
        for entry in sorted(dist.files or []):
            if any(part.lower().startswith(("license", "licence", "copying", "notice"))
                   for part in entry.parts):
                file = Path(str(dist.locate_file(entry)))
                if file.is_file():
                    files.append((f"{package} {dist.version}", file))
    blocks = []
    for label, file in files:
        text = file.read_text(encoding="utf-8", errors="replace").strip()
        blocks.append(f"{label} — {file.name}\n\n{text}")
    if not blocks:
        raise RuntimeError("No distribution notices found")
    destination.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
