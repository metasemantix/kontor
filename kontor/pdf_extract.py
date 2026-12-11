"""Extract a single allowlisted associated invoice XML without rendering the PDF."""
import io
import re
import sys

from .xmlsafe import MAX_XML

NAMES = {"factur-x.xml", "zugferd-invoice.xml", "xrechnung.xml"}


def extract(data):
    from pypdf import PdfReader, filters

    filters.ZLIB_MAX_OUTPUT_LENGTH = MAX_XML
    filters.MAX_DECLARED_STREAM_LENGTH = 24 * 1024 * 1024
    reader = PdfReader(io.BytesIO(data), strict=True)
    if reader.is_encrypted:
        raise ValueError("Verschlüsselte PDF-Datei.")
    catalog = reader.root_object
    files = {}
    seen: set[tuple[int, int] | int] = set()

    def add(reference, listed_name=None):
        spec = reference.get_object()
        identity = getattr(spec, "indirect_reference", None)
        if not spec.get("/EF"):
            raise ValueError("Dateiverweise ohne eingebetteten Inhalt werden abgelehnt.")
        canonical = str(spec.get("/UF", spec.get("/F", "")))
        for name in (canonical, str(spec.get("/F", "")), listed_name):
            if name is None:
                continue
            if (not name or len(name) > 160 or re.search(r"[\\/:\x00-\x1f]", name)
                    or name.startswith(".") or name.rpartition(".")[2].lower() not in
                    {"xml", "pdf", "txt", "csv", "png", "jpg", "jpeg"}):
                raise ValueError("Unsicherer Name oder Typ einer PDF-Anlage.")
        if canonical.lower() not in NAMES:
            return
        stream = spec["/EF"].get("/UF", spec["/EF"].get("/F"))
        if stream is None:
            raise ValueError("PDF-Anlage fehlt.")
        key = (identity.idnum, identity.generation) if identity else id(spec)
        files[key] = stream

    def walk(reference, depth):
        node = reference.get_object()
        identity = getattr(node, "indirect_reference", None)
        key = (identity.idnum, identity.generation) if identity else id(node)
        if depth > 12 or len(seen) >= 500 or key in seen:
            raise ValueError("Ungültiger PDF-Anlagenbaum.")
        seen.add(key)
        for child in node.get("/Kids", []):
            walk(child, depth + 1)
        entries = node.get("/Names", [])
        if len(entries) > 500 or len(entries) % 2:
            raise ValueError("Ungültige PDF-Anlagenliste.")
        for index in range(0, len(entries), 2):
            add(entries[index + 1], str(entries[index]))

    for option in ("/OpenAction", "/AA"):
        if option in catalog:
            raise ValueError("PDF mit Startaktionen wird nicht geöffnet.")
    names = catalog.get("/Names")
    if names:
        names = names.get_object()
        if "/JavaScript" in names:
            raise ValueError("PDF mit JavaScript wird nicht geöffnet.")
        if "/EmbeddedFiles" in names:
            walk(names["/EmbeddedFiles"], 0)
    associated = catalog.get("/AF", [])
    if len(associated) > 250:
        raise ValueError("Zu viele PDF-Anlagen.")
    for reference in associated:
        add(reference)
    if not files:
        return b""
    if len(files) != 1:
        raise ValueError("Mehrere mögliche XML-Rechnungen im PDF.")
    stream = next(iter(files.values())).get_object()
    if str(stream.get("/Filter", "")) not in ("", "/FlateDecode") or stream.get("/DecodeParms"):
        raise ValueError("Kompression der XML-Anlage wird nicht unterstützt.")
    xml = stream.get_data()
    if len(xml) > MAX_XML:
        raise ValueError("XML-Anlage zu groß.")
    return xml


def main():
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (512 * 1024**2, 512 * 1024**2))
        resource.setrlimit(resource.RLIMIT_CPU, (8, 8))
    try:
        # Run in a separate process, log no parser text derived from the PDF.
        data = sys.stdin.buffer.read(24 * 1024**2 + 1)
        xml = extract(data)
        sys.stdout.buffer.write(xml)
    except Exception:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
