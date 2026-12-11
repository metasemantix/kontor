"""Exact calculations and application requirements for positive EUR invoices."""
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from fractions import Fraction
import re

UNITS = {"C62": "Stück", "KGM": "kg", "TNE": "t"}


@dataclass
class Party:
    name: str = ""
    street: str = ""
    postal: str = ""
    city: str = ""
    country: str = "DE"
    endpoint: str = ""
    scheme: str = "EM"
    contact: str = ""
    phone: str = ""
    email: str = ""
    vat_id: str = ""
    tax_number: str = ""
    registration: str = ""
    customer_number: str = ""
    reference: str = ""
    iban: str = ""


@dataclass
class Line:
    title: str = ""
    description: str = ""
    quantity: str = "1"
    unit: str = "C62"
    price: str = "0"
    base: str = "1"
    rate: str = "19"
    category: str = "S"
    tags: list[str] = field(default_factory=list)
    each_animal: bool = False


@dataclass
class Invoice:
    seller: Party = field(default_factory=Party)
    buyer: Party = field(default_factory=Party)
    issued_on: str = field(default_factory=lambda: date.today().isoformat())
    supplied_on: str = field(default_factory=lambda: date.today().isoformat())
    supplied_from: str = ""
    supplied_until: str = ""
    due: str = ""
    terms: str = ""
    reference: str = ""
    order: str = ""
    note: str = ""
    lines: list[Line] = field(default_factory=lambda: [Line()])


def from_dict(data):
    return Invoice(**{
        **data,
        "seller": Party(**data["seller"]),
        "buyer": Party(**data["buyer"]),
        "lines": [Line(**line) for line in data["lines"]],
    })


def decimal(value: str) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,12}(?:[.,][0-9]{1,8})?", value.strip()):
        raise ValueError("Zahl ohne Tausendertrennzeichen eingeben (z. B. 12,50).")
    return Decimal(value.strip().replace(",", "."))


def lexical(value: Decimal) -> str:
    return format(value, "f")


def cents(value: Fraction) -> int:
    scaled = value * 100
    return (scaled.numerator * 2 + scaled.denominator) // (scaled.denominator * 2)


def money(value: int) -> str:
    return f"{value // 100}.{value % 100:02d}"


@dataclass
class Totals:
    lines: list[int]
    groups: dict[Decimal, tuple[int, int]]
    net: int
    tax: int

    @property
    def gross(self):
        return self.net + self.tax


def calculate(lines: list[Line]) -> Totals:
    nets = []
    bases: dict[Decimal, int] = {}
    for line in lines:
        quantity, price, base, rate = map(decimal, (line.quantity, line.price, line.base, line.rate))
        if quantity <= 0 or base <= 0:
            raise ValueError("Menge und Preisbasis müssen größer als null sein.")
        if line.category != "S" or not 0 < rate <= 100:
            raise ValueError("Unterstützt werden positive Steuersätze bis 100 % in Kategorie S.")
        if line.unit not in UNITS:
            raise ValueError("Unbekannte Einheit.")
        net = cents(Fraction(quantity) * Fraction(price) / Fraction(base))
        nets.append(net)
        bases[rate] = bases.get(rate, 0) + net
    groups = {rate: (net, cents(Fraction(net, 100) * Fraction(rate) / 100))
              for rate, net in bases.items()}
    return Totals(nets, groups, sum(nets), sum(tax for _, tax in groups.values()))


def checks(invoice: Invoice) -> tuple[list[str], list[str]]:
    errors, warnings = [], []
    for label, party in (("Absender", invoice.seller), ("Empfänger", invoice.buyer)):
        if not all(x.strip() for x in (party.name, party.street, party.postal, party.city)):
            errors.append(f"{label}: Name und Anschrift ergänzen.")
        if not re.fullmatch(r"[A-Z]{2}", party.country):
            errors.append(f"{label}: Zweistelligen Ländercode angeben.")
        if not party.endpoint.strip() or not party.scheme.strip():
            errors.append(f"{label}: Elektronische Adresse und Adressschema ergänzen.")
    seller = invoice.seller
    if not (seller.vat_id.strip() or seller.tax_number.strip()):
        errors.append("Absender: Umsatzsteuer-ID oder Steuernummer ergänzen.")
    if not all(x.strip() for x in (seller.contact, seller.phone, seller.email, seller.iban)):
        errors.append("Absender: Kontaktperson, Telefon, E-Mail und IBAN ergänzen.")
    if not invoice.reference.strip():
        errors.append("Käuferreferenz ergänzen. Bei Firmen kann sie mit dem Empfänger vereinbart werden.")
    if not invoice.due and not invoice.terms.strip():
        errors.append("Fälligkeit oder Zahlungsbedingungen angeben.")
    if not invoice.issued_on or not (invoice.supplied_on or (invoice.supplied_from and invoice.supplied_until)):
        errors.append("Rechnungsdatum und Lieferdatum oder Lieferzeitraum angeben.")
    if bool(invoice.supplied_from) != bool(invoice.supplied_until) or (
        invoice.supplied_from and invoice.supplied_from > invoice.supplied_until
    ):
        errors.append("Vollständigen, aufsteigenden Lieferzeitraum angeben.")
    if invoice.supplied_on and invoice.supplied_from:
        errors.append("Ein Lieferdatum oder einen Lieferzeitraum auswählen.")
    for value in (invoice.issued_on, invoice.supplied_on, invoice.supplied_from,
                  invoice.supplied_until, invoice.due):
        if value:
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                errors.append("Datum im Format JJJJ-MM-TT eingeben.")
    if not 1 <= len(invoice.lines) <= 500:
        errors.append("Eine bis 500 Positionen angeben.")
    tags = set()
    for number, line in enumerate(invoice.lines, 1):
        if not line.title.strip():
            errors.append(f"Position {number}: Bezeichnung ergänzen.")
        if any(not tag.strip() or len(tag) > 160 for tag in line.tags) or len(line.tags) > 500:
            errors.append(f"Position {number}: Ohrmarken prüfen (maximal 160 Zeichen je Marke).")
        for tag in line.tags:
            if tag in tags:
                warnings.append(f"Position {number}: Doppelte Ohrmarke {tag}.")
            tags.add(tag)
        try:
            if line.each_animal and (line.unit != "C62" or decimal(line.quantity) != len(line.tags)):
                warnings.append(f"Position {number}: Anzahl Tiere und Ohrmarken stimmen nicht überein.")
            calculate([line])
        except ValueError as exc:
            errors.append(f"Position {number}: {exc}")
    return errors, warnings
