"""Install explicitly requested pinned release assets into an empty local directory."""
import argparse
import hashlib
from pathlib import Path
import shutil
import stat
from tempfile import TemporaryDirectory
from urllib.request import urlretrieve
import zipfile

BASE = "https://github.com/itplr-kosit/"
JAR = "validator-1.6.3-standalone.jar"
CONFIG = "xrechnung-3.0.2-validator-configuration-2026-08-31.zip"
FIXTURES = "xrechnung-3.0.2-testsuite-2026-08-31.zip"
ASSETS = {
    JAR: ("validator/releases/download/v1.6.3/", "799e64befca97d4080e03608c80b85dd5a5ecc5f4ae4f35d1116ec2855b9a7c9"),
    CONFIG: ("validator-configuration-xrechnung/releases/download/v2026-08-31/", "2530cd107c414511c5d0462ec10f886910395abfca820db82e83d70bf01221a8"),
    FIXTURES: ("xrechnung-testsuite/releases/download/v2026-08-31/", "1e81ef7563e0fa04c0e0b0631318a7e0843a3c0beb57d83ef95ac0c4a095e3d7"),
}


def install(destination, source, fixtures):
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise FileExistsError(destination)
    with TemporaryDirectory(dir=destination.parent) as temp:
        stage = Path(temp, "ready")
        stage.mkdir()
        for name in (JAR, CONFIG, FIXTURES) if fixtures else (JAR, CONFIG):
            relative, digest = ASSETS[name]
            archive = Path(temp, name)
            if source:
                shutil.copyfile(source / name, archive)
            else:
                urlretrieve(BASE + relative + name, archive)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
                raise ValueError(f"SHA-256 stimmt nicht: {name}")
            if name == JAR:
                archive.rename(stage / name)
                continue
            folder = stage / ("config" if name == CONFIG else "fixtures")
            with zipfile.ZipFile(archive) as package:
                for member in package.infolist():
                    target = (folder / member.filename).resolve()
                    if not target.is_relative_to(folder) or stat.S_ISLNK(member.external_attr >> 16):
                        raise ValueError("Unsicherer Archivpfad.")
                package.extractall(folder)
        # Keep the verified original configuration alongside the installation.
        shutil.move(Path(temp, CONFIG), stage / CONFIG)
        stage.rename(destination)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("destination", type=Path)
    cli.add_argument("--source", type=Path)
    cli.add_argument("--fixtures", action="store_true")
    args = cli.parse_args()
    install(args.destination, args.source, args.fixtures)
