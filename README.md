# KONTOR

Lokale Desktop-Anwendung für elektronische Rechnungen. KONTOR schreibt XRechnung als XML und liest XRechnung (UBL und CII) sowie unterstützte CII-Anlagen aus ZUGFeRD-/Factur-X-PDFs. Die Daten bleiben im lokalen SQLite-Speicher.

## Installation und Start

Voraussetzungen sind **Python 3.12 mit Tk** und, für die offizielle Prüfung, **Java 21** im PATH. Unter Windows bei der Python-Installation „tcl/tk and IDLE“ und den Python Launcher auswählen. Entpacken Sie das portable Archiv in einen eigenen Ordner. Alternativ verwenden Sie den Quellcode aus dem Repository. Die einmalige Einrichtung benötigt Internetzugang oder zuvor heruntergeladene Installationsdateien.

Im Anwendungsordner unter Windows ausführen:

```powershell
py -3.12 -m pip install --require-hashes -r requirements.txt
py -3.12 scripts/assets.py validator-assets
.\Ueben-mit-KONTOR.cmd
```

Danach startet `Start-KONTOR.cmd` die Büro-Datenbank. `Ueben-mit-KONTOR.cmd` öffnet die getrennte Übungsdatenbank. Auf Linux und macOS sind die entsprechenden Befehle:

```sh
python3.12 -m pip install --require-hashes -r requirements.txt
python3.12 scripts/assets.py validator-assets
python3.12 -m kontor --demo
python3.12 -m kontor
```

Eine virtuelle Umgebung kann unter allen Betriebssystemen verwendet werden. Starten Sie dann mit deren Python und `-m kontor`. Prüfen Sie Tk mit `python -m tkinter` und Java mit `java -version`. Die App lädt beim Arbeiten nichts nach. `--validator /pfad/zum/ordner` oder die Umgebungsvariable `KONTOR_VALIDATOR` wählt einen anderen Artefaktordner. Wenn Java oder eine vollständige offizielle Prüfung fehlt, bleibt die Festschreibung gesperrt. Sie können trotzdem Entwürfe bearbeiten und ausdrücklich als Test markierte XMLs speichern. Für die Offline-Einrichtung akzeptiert `scripts/assets.py` mit `--source ORDNER` die zuvor heruntergeladenen Originalarchive. Das Skript kontrolliert deren SHA-256-Werte.

Beim ersten Bürostart können Sie einen lokalen Speicherordner wählen. Standardpfade sind unter Windows `%LOCALAPPDATA%\KONTOR`, unter macOS `~/Library/Application Support/KONTOR` und unter Linux `$XDG_DATA_HOME/kontor` bzw. `~/.local/share/kontor`. `--data-dir ORDNER` überschreibt die Auswahl. Übungsdaten liegen darunter im Unterordner `demo`. Nur einen lokalen, durch das Benutzerkonto geschützten Ordner verwenden.

## Bedienung und Umfang

- [Kurzanleitung](docs/benutzerhandbuch.md)
- [Unterstützte Formate und offene Punkte](docs/limitations.md)
- [Standards und Quellen](docs/standards.md)
- [Architektur](docs/architecture.md)
- [Drittanbieter und Testdaten](docs/third-party.md)

## Entwicklung

```sh
python -m pip install --require-hashes -r requirements.txt
python scripts/assets.py validator-assets --fixtures
python -m compileall -q kontor scripts tests
python -m unittest discover -s tests -v
python scripts/package_portable.py
```

Die offiziellen Regressionstests verwenden die separat installierte KoSIT-Suite. Ohne diese Dateien werden die entsprechenden Tests übersprungen. Das portable ZIP entsteht unter `dist/`. Es enthält den Anwendungsquellcode und Windows-Startdateien. Python/Tk, Java und KoSIT-Artefakte werden separat installiert.

Apache-2.0, siehe [LICENSE](LICENSE).
