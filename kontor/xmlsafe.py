"""Bound structured data before passing it to ElementTree or KoSIT."""
from xml.etree import ElementTree as ET
from xml.parsers import expat

MAX_XML = 8 * 1024 * 1024


def parse(data: bytes):
    if not data or len(data) > MAX_XML:
        raise ValueError("XML-Datei ist leer oder zu groß (maximal 8 MiB).")
    parser = expat.ParserCreate(namespace_separator="|")
    depth = count = 0

    def reject(*_args):
        raise ValueError("XML mit DTD, Entitäten oder Verarbeitungsanweisungen wird nicht geöffnet.")

    def enter(_tag, attrs):
        nonlocal depth, count
        depth += 1
        count += 1
        if depth > 64 or count > 80_000 or len(attrs) > 40:
            raise ValueError("XML-Struktur überschreitet die Verarbeitungsgrenze.")

    def leave(_tag):
        nonlocal depth
        depth -= 1

    parser.StartElementHandler = enter
    parser.EndElementHandler = leave
    parser.StartDoctypeDeclHandler = reject
    parser.EntityDeclHandler = reject
    parser.ExternalEntityRefHandler = reject
    parser.ProcessingInstructionHandler = reject
    try:
        parser.Parse(data, True)
        return ET.fromstring(data)
    except (expat.ExpatError, ET.ParseError, LookupError) as exc:
        raise ValueError("XML konnte nicht gelesen werden.") from exc
