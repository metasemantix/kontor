"""Build the portable source ZIP with a fixed file order and timestamps."""
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist" / "KONTOR-0.1.0-portable.zip"
FILES = [
    "README.md", "LICENSE", "requirements.txt", "Start-KONTOR.cmd", "Ueben-mit-KONTOR.cmd",
    "scripts/assets.py", "docs/standards.md", "docs/architecture.md", "docs/limitations.md",
    "docs/benutzerhandbuch.md", "docs/third-party.md",
]

if __name__ == "__main__":
    OUT.parent.mkdir(exist_ok=True)
    names = sorted(FILES + [str(path.relative_to(ROOT).as_posix()) for path in (ROOT / "kontor").glob("*.py")])
    with zipfile.ZipFile(OUT, "w") as archive:
        for name in names:
            info = zipfile.ZipInfo("KONTOR/" + name, date_time=(2026, 12, 11, 0, 0, 0))
            archive.writestr(info, (ROOT / name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    print(OUT)
