"""Transactional local storage, numbering and verified snapshot backups."""
from contextlib import contextmanager, closing
from dataclasses import asdict, dataclass
from datetime import date, datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import time
import unicodedata
import uuid
import zipfile

from .domain import Invoice, Line, Party, checks, from_dict
from .ubl import serialize
from .validator import Result
from .xmlsafe import MAX_XML

SCHEMA_VERSION = 1
MAX_BACKUP = 256 * 1024 * 1024
MAX_INPUT = 24 * 1024 * 1024
MIGRATIONS = {1: """
CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE master (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL CHECK(kind IN ('recipient','template','tax')),
    label TEXT NOT NULL, data TEXT NOT NULL, active INTEGER NOT NULL CHECK(active IN (0,1))
);
CREATE TABLE drafts (
    id TEXT PRIMARY KEY, data TEXT NOT NULL, updated TEXT NOT NULL, revision INTEGER NOT NULL
);
CREATE TABLE issued (
    id TEXT PRIMARY KEY, number TEXT NOT NULL UNIQUE, data TEXT NOT NULL, xml BLOB NOT NULL,
    digest TEXT NOT NULL, validation TEXT NOT NULL, issued_at TEXT NOT NULL
);
CREATE TABLE exports (
    id INTEGER PRIMARY KEY, invoice_id TEXT NOT NULL REFERENCES issued(id), exported_at TEXT NOT NULL
);
CREATE TABLE incoming (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, kind TEXT NOT NULL, profile TEXT NOT NULL,
    original BLOB NOT NULL, digest TEXT NOT NULL UNIQUE, xml BLOB, xml_digest TEXT,
    validation TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE TRIGGER issued_no_update BEFORE UPDATE ON issued BEGIN
    SELECT RAISE(ABORT, 'issued invoices are immutable');
END;
CREATE TRIGGER issued_no_delete BEFORE DELETE ON issued BEGIN
    SELECT RAISE(ABORT, 'issued invoices are immutable');
END;
CREATE TRIGGER incoming_no_update BEFORE UPDATE ON incoming BEGIN
    SELECT RAISE(ABORT, 'originals are immutable');
END;
CREATE TRIGGER incoming_no_delete BEFORE DELETE ON incoming BEGIN
    SELECT RAISE(ABORT, 'originals are immutable');
END;
INSERT INTO master VALUES ('tax-7','tax','7 %','{"rate":"7","category":"S"}',1);
INSERT INTO master VALUES ('tax-19','tax','19 %','{"rate":"19","category":"S"}',1);
"""}


def now():
    return datetime.now(timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def number_text(value, limit):
    return (len(value) <= limit and value == value.strip()
            and all(not unicodedata.category(char).startswith("C") for char in value))


def verify_shape(value, example):
    if type(value) is not type(example):
        raise ValueError("Ein Datensatz in der Sicherung hat einen ungültigen Feldtyp.")
    if isinstance(example, dict):
        if value.keys() != example.keys():
            raise ValueError("Ein Datensatz in der Sicherung hat unerwartete Felder.")
        for key, field in example.items():
            verify_shape(value[key], field)
    if isinstance(example, list):
        for entry in value:
            verify_shape(entry, example[0] if example else "")


def data_home():
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "KONTOR"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "KONTOR"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "kontor"


def atomic_write(path: Path, data: bytes):
    if path.exists() and not path.is_file():
        raise ValueError("Das Ziel ist keine reguläre Datei.")
    with TemporaryDirectory(dir=path.parent, prefix=".kontor-") as work:
        staging = Path(work) / "datei"
        with staging.open("wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(staging, path)


@dataclass
class Numbering:
    prefix: str = ""
    year: bool = True
    width: int = 4
    next_value: int = 1
    yearly_reset: bool = False
    current_year: str = ""
    confirmed: bool = False

    def candidate(self, issued_on):
        year = str(date.fromisoformat(issued_on).year)
        if not number_text(self.prefix, 40):
            raise ValueError("Nummernpräfix enthält ungültige Zeichen.")
        if not (1 <= self.width <= 12 and 1 <= self.next_value < 10**12):
            raise ValueError("Zähler und Breite prüfen.")
        if self.yearly_reset and not self.year:
            raise ValueError("Jahreswechsel benötigt das Jahr in der Nummer.")
        if self.yearly_reset and self.current_year and year < self.current_year:
            raise ValueError("Für dieses Vorjahr ist eine manuelle Nummer nötig.")
        counter = self.next_value
        if self.yearly_reset and self.current_year and year > self.current_year:
            counter = 1
        stem = self.prefix + (year + "-" if self.year else "")
        return f"{stem}{counter:0{self.width}d}", counter, year


class ValidationFailure(ValueError):
    def __init__(self, result: Result):
        self.result = result
        super().__init__("Die Rechnung wurde nicht festgeschrieben.")


def verify_backup_records(candidate):
    invoice = asdict(Invoice())
    for (payload,) in candidate.execute("SELECT data FROM drafts UNION ALL SELECT data FROM issued"):
        verify_shape(json.loads(payload), invoice)
    examples = {"recipient": asdict(Party()), "template": asdict(Line())}
    for kind, payload in candidate.execute("SELECT kind,data FROM master"):
        value = json.loads(payload)
        if kind == "tax":
            tax = {"rate": "", "category": "", "valid_from": "", "valid_until": ""}
            verify_shape({**dict.fromkeys(tax, ""), **value}, tax)
        else:
            verify_shape(value, examples[kind])
    configs = {"numbering": asdict(Numbering()), "company": asdict(Party()),
               "accounting": {"email": "", "subject": ""}}
    for key, payload in candidate.execute("SELECT key,value FROM config"):
        if key not in configs:
            raise ValueError("Die Sicherung enthält eine unbekannte Einstellung.")
        verify_shape(json.loads(payload), configs[key])
    for (payload,) in candidate.execute("SELECT validation FROM incoming UNION ALL SELECT validation FROM issued"):
        result = asdict(Result("", ""))
        result["findings"] = [{"code": "", "level": "", "message": ""}]
        verify_shape(json.loads(payload), result)


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
        with self.connection(write=True) as conn:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise ValueError("Die Datenbank stammt aus einer neueren KONTOR-Version.")
            for next_version in range(version + 1, SCHEMA_VERSION + 1):
                statement = ""
                for line in MIGRATIONS[next_version].splitlines(keepends=True):
                    statement += line
                    if sqlite3.complete_statement(statement):
                        conn.execute(statement)
                        statement = ""
                conn.execute(f"PRAGMA user_version = {next_version}")

    @contextmanager
    def connection(self, write=False):
        with closing(sqlite3.connect(self.path, timeout=40)) as conn:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA trusted_schema=OFF")
            with conn:
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn

    @staticmethod
    def _setting(conn, key, default=None):
        row = conn.execute("SELECT value FROM config WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    @staticmethod
    def _put(conn, key, data):
        conn.execute("INSERT INTO config VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, encode(data)))

    def setting(self, key, default=None):
        with self.connection() as conn:
            return self._setting(conn, key, default)

    def put(self, key, value):
        with self.connection(write=True) as conn:
            self._put(conn, key, value)

    def company(self):
        return Party(**self.setting("company", {}))

    def put_numbering(self, rule, expected=None):
        rule.candidate(date.today().isoformat())
        with self.connection(write=True) as conn:
            previous = Numbering(**self._setting(conn, "numbering", {}))
            if expected is not None and previous != expected:
                raise ValueError("Nummerierung wurde inzwischen geändert. Einstellungen neu öffnen.")
            self._put(conn, "numbering", asdict(rule))

    def save_master(self, kind, label, data, identifier=None, active=True):
        identifier = identifier or uuid.uuid4().hex
        with self.connection(write=True) as conn:
            conn.execute("""INSERT INTO master VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                         label=excluded.label,data=excluded.data,active=excluded.active
                         WHERE master.kind=excluded.kind""",
                         (identifier, kind, label, encode(data), int(active)))
        return identifier

    def masters(self, kind, search="", include_archived=False):
        with self.connection() as conn:
            rows = conn.execute("SELECT * FROM master WHERE kind=? ORDER BY label COLLATE NOCASE",
                                (kind,)).fetchall()
        return [r for r in rows if (r["active"] or include_archived)
                and search.casefold() in r["label"].casefold()]

    def save_draft(self, identifier, invoice, revision=None):
        with self.connection(write=True) as conn:
            data = encode(asdict(invoice))
            next_revision = time.time_ns()
            if revision is None:
                conn.execute("INSERT INTO drafts VALUES (?,?,?,?)", (identifier, data, now(), next_revision))
                return next_revision
            changed = conn.execute("""UPDATE drafts SET data=?, updated=?, revision=?
                                   WHERE id=? AND revision=?""",
                                   (data, now(), next_revision, identifier, revision))
            if changed.rowcount != 1:
                raise ValueError("Entwurf wurde in einem anderen Fenster geändert oder abgeschlossen.")
            return next_revision

    def delete_draft(self, identifier, revision):
        with self.connection(write=True) as conn:
            conn.execute("DELETE FROM drafts WHERE id=? AND revision=?", (identifier, revision))

    def rows(self, kind):
        queries = {
            "drafts": "SELECT * FROM drafts ORDER BY updated DESC",
            "issued": "SELECT id,number,data,digest,validation,issued_at FROM issued ORDER BY issued_at DESC",
            "incoming": "SELECT id,name,kind,profile,digest,received_at FROM incoming ORDER BY received_at DESC",
        }
        with self.connection() as conn:
            return conn.execute(queries[kind]).fetchall()

    def record(self, kind, identifier):
        queries = {k: f"SELECT * FROM {k} WHERE id=?" for k in ("drafts", "issued", "incoming")}
        with self.connection() as conn:
            return conn.execute(queries[kind], (identifier,)).fetchone()

    def finalize(self, identifier, revision, validator, manual=""):
        with self.connection(write=True) as conn:
            row = conn.execute("SELECT * FROM drafts WHERE id=? AND revision=?",
                               (identifier, revision)).fetchone()
            if row is None:
                raise ValueError("Entwurf wurde geändert oder bereits festgeschrieben.")
            invoice = from_dict(json.loads(row["data"]))
            errors, _ = checks(invoice)
            if errors:
                raise ValueError("\n".join(errors))
            rule = Numbering(**self._setting(conn, "numbering", {}))
            if not rule.confirmed:
                raise ValueError("Nummerierung zuerst in den Einstellungen bestätigen.")
            if manual:
                if not number_text(manual, 60):
                    raise ValueError("Manuelle Nummer prüfen.")
                number = manual
            else:
                number, counter, year = rule.candidate(invoice.issued_on)
            if conn.execute("SELECT 1 FROM issued WHERE number=?", (number,)).fetchone():
                raise ValueError("Diese Rechnungsnummer wurde bereits vergeben.")
            xml = serialize(invoice, number)
            digest = sha(xml)
            result = validator(xml)
            if not result.accepted or result.digest != digest:
                raise ValidationFailure(result)
            conn.execute("INSERT INTO issued VALUES (?,?,?,?,?,?,?)",
                         (identifier, number, row["data"], xml, digest, encode(asdict(result)), now()))
            conn.execute("DELETE FROM drafts WHERE id=?", (identifier,))
            if not manual:
                rule.next_value = counter + 1
                rule.current_year = year
                self._put(conn, "numbering", asdict(rule))
            return number

    def add_import(self, name, document, original, result):
        identifier = uuid.uuid4().hex
        digest = sha(original)
        if not original or len(original) > MAX_INPUT or not document.xml or len(document.xml) > MAX_XML:
            raise ValueError("Original oder XML überschreitet die Speichergrenze.")
        with self.connection(write=True) as conn:
            existing = conn.execute("SELECT id FROM incoming WHERE digest=?", (digest,)).fetchone()
            if existing:
                return existing["id"]
            conn.execute("INSERT INTO incoming VALUES (?,?,?,?,?,?,?,?,?,?)",
                         (identifier, name, document.kind, document.profile, original, digest,
                          document.xml, sha(document.xml), encode(asdict(result)), now()))
        return identifier

    def export(self, identifier, destination):
        record = self.record("issued", identifier)
        if record is None or sha(record["xml"]) != record["digest"]:
            raise ValueError("Das XML-Original fehlt oder ist beschädigt.")
        atomic_write(destination, record["xml"])
        with self.connection(write=True) as conn:
            conn.execute("INSERT INTO exports(invoice_id,exported_at) VALUES (?,?)", (identifier, now()))

    def backup(self, destination: Path):
        with TemporaryDirectory(dir=destination.parent, prefix=".kontor-backup-") as work:
            folder = Path(work)
            snapshot = folder / "data.sqlite"
            with self.connection() as live, closing(sqlite3.connect(snapshot)) as copy:
                live.backup(copy)
            if snapshot.stat().st_size > MAX_BACKUP:
                raise ValueError("Datenbank überschreitet die Paketgrenze von 256 MiB.")
            with snapshot.open("rb") as file:
                checksum = hashlib.file_digest(file, "sha256").hexdigest()
            manifest = {"format": 1, "schema": SCHEMA_VERSION, "sha256": checksum, "created": now()}
            package = folder / "backup"
            with zipfile.ZipFile(package, "w", zipfile.ZIP_STORED) as output:
                output.writestr("manifest.json", encode(manifest))
                output.write(snapshot, "data.sqlite")
            with package.open("r+b") as file:
                os.fsync(file.fileno())
            os.replace(package, destination)

    @contextmanager
    def open_backup(self, package):
        with TemporaryDirectory(prefix="kontor-restore-") as work:
            snapshot = Path(work) / "data.sqlite"
            try:
                with zipfile.ZipFile(package) as archive:
                    if sorted(archive.namelist()) != ["data.sqlite", "manifest.json"]:
                        raise ValueError("Unerwartete Dateien in der Sicherung.")
                    if any(i.compress_type != zipfile.ZIP_STORED for i in archive.infolist()):
                        raise ValueError("Diese Paketkomprimierung wird nicht unterstützt.")
                    if (archive.getinfo("manifest.json").file_size > 8192 or
                            archive.getinfo("data.sqlite").file_size > MAX_BACKUP):
                        raise ValueError("Sicherung ist zu groß.")
                    manifest = json.loads(archive.read("manifest.json"))
                    if not isinstance(manifest, dict) or manifest.get("format") != 1 or manifest.get("schema") != SCHEMA_VERSION:
                        raise ValueError("Sicherungsformat oder Datenbankversion wird nicht unterstützt.")
                    with archive.open("data.sqlite") as source, snapshot.open("wb") as target:
                        while block := source.read(1024 * 1024):
                            target.write(block)
                with snapshot.open("rb") as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() != manifest.get("sha256"):
                        raise ValueError("Prüfsumme der Sicherung stimmt nicht.")
                with closing(sqlite3.connect(snapshot.as_uri() + "?immutable=1", uri=True)) as candidate:
                    candidate.row_factory = sqlite3.Row
                    candidate.execute("PRAGMA trusted_schema=OFF")
                    if (candidate.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION or
                            candidate.execute("PRAGMA integrity_check").fetchone()[0] != "ok"):
                        raise ValueError("Datenbank in der Sicherung ist ungültig.")
                    with self.connection() as live:
                        query = "SELECT type,name,sql FROM sqlite_schema ORDER BY name"
                        if candidate.execute(query).fetchall() != live.execute(query).fetchall():
                            raise ValueError("Unerwarteter Aufbau der Datenbank.")
                    if candidate.execute("PRAGMA foreign_key_check").fetchone():
                        raise ValueError("Ungültige Verknüpfungen in der Sicherung.")
                    verify_backup_records(candidate)
                    for table, columns in (
                        ("issued", "xml,digest,NULL,NULL"),
                        ("incoming", "original,digest,xml,xml_digest"),
                    ):
                        for original, digest, extra, extra_hash in candidate.execute(f"SELECT {columns} FROM {table}"):
                            if (not isinstance(original, bytes) or len(original) > MAX_INPUT or
                                    sha(original) != digest or (extra is not None and
                                    (not isinstance(extra, bytes) or len(extra) > MAX_XML or
                                     sha(extra) != extra_hash))):
                                raise ValueError("Ein Original in der Sicherung ist beschädigt.")
                    yield candidate, manifest
            except (zipfile.BadZipFile, sqlite3.Error, TypeError, UnicodeError) as exc:
                raise ValueError("Die Sicherungsdatei konnte nicht geprüft werden.") from exc

    def backup_preview(self, package):
        with self.open_backup(package) as (candidate, manifest):
            counts = {table: candidate.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in ("drafts", "issued", "incoming", "master")}
            return manifest, counts

    def restore(self, package, safety_copy, expected=None):
        with self.open_backup(package) as (candidate, manifest):
            if expected is not None and manifest != expected:
                raise ValueError("Die Sicherungsdatei wurde seit der Vorschau geändert.")
            with self.connection(write=True) as live:
                self.backup(safety_copy)
                for table in ("issued", "incoming"):
                    for identifier, digest in live.execute(f"SELECT id,digest FROM {table}"):
                        item = candidate.execute(f"SELECT digest FROM {table} WHERE id=?",
                                                 (identifier,)).fetchone()
                        if not item or item["digest"] != digest:
                            raise ValueError("Die Sicherung würde neuere Originale verlieren. Separat öffnen.")
                for table in ("exports", "drafts", "master", "config"):
                    live.execute(f"DELETE FROM {table}")
                for table, count in (("config", 2), ("master", 5), ("drafts", 4), ("issued", 7),
                                     ("incoming", 10), ("exports", 3)):
                    placeholders = ",".join("?" for _ in range(count))
                    conflict = " ON CONFLICT(id) DO NOTHING" if table in ("issued", "incoming") else ""
                    for row in candidate.execute(f"SELECT * FROM {table}"):
                        live.execute(f"INSERT INTO {table} VALUES ({placeholders}){conflict}", tuple(row))
                live.execute("UPDATE drafts SET revision=?", (time.time_ns(),))
