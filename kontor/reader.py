"""Read known invoice structures as data while preserving the original XML."""
from dataclasses import dataclass
import re
import subprocess
import sys

from .storage import MAX_INPUT
from .ubl import CAC, CBC, CREDIT, EN, UBL, XR
from .xmlsafe import parse

CII = "urn:un:unece:uncefact:data:standard:CrossIndustryInvoice:100"
RAM = "urn:un:unece:uncefact:data:standard:ReusableAggregateBusinessInformationEntity:100"
UDT = "urn:un:unece:uncefact:data:standard:UnqualifiedDataType:100"
NS = {"a": CAC, "b": CBC, "r": CII, "m": RAM, "u": UDT}
PROFILES = {
    XR: "XRechnung",
    XR + "#conformant#urn:xeinkauf.de:kosit:extension:xrechnung_3.0": "XRechnung Extension",
    EN: "EN 16931",
    "urn:factur-x.eu:1p0:minimum": "Factur-X MINIMUM · nicht unterstützt",
    "urn:factur-x.eu:1p0:basicwl": "Factur-X BASIC WL · nicht unterstützt",
    EN + "#compliant#urn:factur-x.eu:1p0:basic": "Factur-X BASIC · nicht unterstützt",
    EN + "#conformant#urn:factur-x.eu:1p0:extended": "Factur-X EXTENDED · nicht unterstützt",
}
EU_CODES = {"C62": "Stück", "KGM": "kg", "TNE": "t", "HUR": "Stunden", "DAY": "Tage",
            "MTR": "m", "LTR": "Liter"}


@dataclass
class Document:
    kind: str
    profile: str
    profile_id: str
    number: str
    display: str
    xml: bytes
    hybrid: bool = False


def view(original: bytes) -> Document:
    if len(original) > MAX_INPUT:
        raise ValueError("Datei zu groß (maximal 24 MiB).")
    pdf = original.startswith(b"%PDF-")
    if pdf:
        try:
            outcome = subprocess.run([sys.executable, "-m", "kontor.pdf_extract"], input=original,
                                     capture_output=True, timeout=12, check=True,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("PDF-Anlagen konnten nicht sicher gelesen werden.") from exc
        xml = outcome.stdout
        if not xml:
            raise ValueError("PDF enthält keine unterstützte strukturierte Rechnungsanlage.")
    else:
        xml = original
    root = parse(xml)
    if root.tag in (f"{{{UBL}}}Invoice", f"{{{CREDIT}}}CreditNote") and not pdf:
        profile = value(root, "b:CustomizationID")
        number = value(root, "b:ID")
        return document("UBL", profile, number, read_ubl(root), xml)
    if root.tag == f"{{{CII}}}CrossIndustryInvoice":
        profile = value(root, "r:ExchangedDocumentContext/m:GuidelineSpecifiedDocumentContextParameter/m:ID")
        number = value(root, "r:ExchangedDocument/m:ID")
        return document("ZUGFeRD / Factur-X" if pdf else "CII", profile, number, read_cii(root), xml, pdf)
    raise ValueError("XML ist keine unterstützte UBL- oder CII-Rechnung.")


def document(kind, profile, number, summary, xml, pdf=False):
    name = PROFILES.get(profile, "Nicht unterstütztes Profil")
    heading = [f"{kind} · {name}", ""]
    if pdf:
        heading += ["Ansicht aus der XML-Anlage. PDF und XML wurden nicht miteinander verglichen.", ""]
    heading += [*summary, "", "Die Ansicht enthält ausgewählte Felder. Vollständige Angaben stehen im Original."]
    return Document(kind, name, profile, number, "\n".join(heading), xml, pdf)


def value(node, path, attribute=None):
    if node is None:
        return ""
    found = node.find(path, NS)
    if found is None:
        return ""
    return found.get(attribute, "") if attribute else "".join(found.itertext()).strip()


def values(node, path):
    return node.findall(path, NS) if node is not None else []


def formatted(value, date=False, amount=False):
    if date:
        return re.sub(r"^(\d{4})-?(\d{2})-?(\d{2})$", r"\3.\2.\1", value)
    return value.replace(".", ",") if amount else value


def fields(output, node, entries):
    for entry in entries:
        label, path, *flags = entry
        text = value(node, path)
        if text:
            output.append(f"{label}: {formatted(text, date='date' in flags, amount='money' in flags)}")


def attributes(output, node, path, names):
    for attribute in values(node, path):
        label = value(attribute, names[0])
        content = attribute.findtext(names[1], "", NS)
        output.append(f"  {label or 'Artikelmerkmal'}: {content}")


def read_ubl(root):
    out: list[str] = []
    fields(out, root, [
        ("Rechnungsnummer", "b:ID"), ("Rechnungstyp", "b:InvoiceTypeCode"),
        ("Gutschriftsart", "b:CreditNoteTypeCode"), ("Rechnungsdatum", "b:IssueDate", "date"),
        ("Währung", "b:DocumentCurrencyCode"), ("Käuferreferenz", "b:BuyerReference"),
        ("Bestellung", "a:OrderReference/b:ID"),
        ("Vorherige Rechnung", "a:BillingReference/a:InvoiceDocumentReference/b:ID"),
        ("Lieferdatum", "a:Delivery/b:ActualDeliveryDate", "date"),
        ("Lieferzeitraum ab", "a:InvoicePeriod/b:StartDate", "date"),
        ("Lieferzeitraum bis", "a:InvoicePeriod/b:EndDate", "date"),
    ])
    for role, name in (("AccountingSupplierParty", "Absender"), ("AccountingCustomerParty", "Empfänger")):
        out.extend(("", name))
        party = root.find(f"a:{role}/a:Party", NS)
        fields(out, party, [
            ("Name", "a:PartyLegalEntity/b:RegistrationName"), ("Handelsname", "a:PartyName/b:Name"),
            ("Kennung", "a:PartyIdentification/b:ID"), ("Elektronische Adresse", "b:EndpointID"),
            ("Straße", "a:PostalAddress/b:StreetName"), ("PLZ", "a:PostalAddress/b:PostalZone"),
            ("Ort", "a:PostalAddress/b:CityName"), ("Land", "a:PostalAddress/a:Country/b:IdentificationCode"),
            ("Kontakt", "a:Contact/b:Name"), ("Telefon", "a:Contact/b:Telephone"),
            ("E-Mail", "a:Contact/b:ElectronicMail"),
        ])
        for tax in values(party, "a:PartyTaxScheme"):
            fields(out, tax, [("Steuerkennung", "b:CompanyID")])
    out.extend(("", "Positionen"))
    for line in values(root, "a:InvoiceLine") + values(root, "a:CreditNoteLine"):
        quantity = "b:InvoicedQuantity" if line.find("b:InvoicedQuantity", NS) is not None else "b:CreditedQuantity"
        unit = value(line, quantity, "unitCode")
        out.append(f"{value(line, 'b:ID')}. {value(line, 'a:Item/b:Name')}")
        out.append(f"  Menge: {formatted(value(line, quantity), amount=True)} {EU_CODES.get(unit, unit)}")
        fields(out, line, [
            ("  Beschreibung", "a:Item/b:Description"), ("  Einzelpreis netto", "a:Price/b:PriceAmount", "money"),
            ("  Preisbasis", "a:Price/b:BaseQuantity", "money"),
            ("  Steuersatz %", "a:Item/a:ClassifiedTaxCategory/b:Percent", "money"),
            ("  Nettobetrag", "b:LineExtensionAmount", "money"),
        ])
        attributes(out, line, "a:Item/a:AdditionalItemProperty", ("b:Name", "b:Value"))
        allowances(out, line)
    allowances(out, root)
    out.extend(("", "Steuern und Beträge"))
    for tax in values(root, "a:TaxTotal"):
        fields(out, tax, [("Umsatzsteuer", "b:TaxAmount", "money")])
        for group in values(tax, "a:TaxSubtotal"):
            fields(out, group, [("  Steuerkategorie", "a:TaxCategory/b:ID"),
                                ("  Steuersatz %", "a:TaxCategory/b:Percent", "money"),
                                ("  Bemessungsgrundlage", "b:TaxableAmount", "money"),
                                ("  Steuerbetrag", "b:TaxAmount", "money")])
    fields(out, root.find("a:LegalMonetaryTotal", NS), [
        ("Netto", "b:TaxExclusiveAmount", "money"), ("Brutto", "b:TaxInclusiveAmount", "money"),
        ("Vorauszahlung", "b:PrepaidAmount", "money"), ("Zahlbetrag", "b:PayableAmount", "money"),
    ])
    out.extend(("", "Zahlung und Hinweise"))
    fields(out, root, [
        ("Fälligkeit", "b:DueDate", "date"), ("Zahlungsbedingungen", "a:PaymentTerms/b:Note"),
        ("IBAN/Konto", "a:PaymentMeans/a:PayeeFinancialAccount/b:ID"),
        ("Zahlungsreferenz", "a:PaymentMeans/b:PaymentID"),
    ])
    for note in values(root, "b:Note"):
        if note.text:
            out.append(note.text)
    return out


def allowances(out, node, cii=False):
    for entry in values(node, "m:SpecifiedTradeAllowanceCharge" if cii else "a:AllowanceCharge"):
        indicator = value(entry, "m:ChargeIndicator/u:Indicator" if cii else "b:ChargeIndicator")
        reason = value(entry, "m:Reason" if cii else "b:AllowanceChargeReason")
        amount = value(entry, "m:ActualAmount" if cii else "b:Amount")
        kind = "Zuschlag" if indicator in ("true", "1") else "Nachlass"
        out.append(f"  {kind}: {formatted(amount, amount=True)} {reason}".rstrip())


def read_cii(root):
    out: list[str] = []
    fields(out, root.find("r:ExchangedDocument", NS), [
        ("Rechnungsnummer", "m:ID"), ("Rechnungstyp", "m:TypeCode"),
        ("Rechnungsdatum", "m:IssueDateTime/u:DateTimeString", "date"),
    ])
    transaction = root.find("r:SupplyChainTradeTransaction", NS)
    if transaction is None:
        return out
    agreement = transaction.find("m:ApplicableHeaderTradeAgreement", NS)
    delivery = transaction.find("m:ApplicableHeaderTradeDelivery", NS)
    settlement = transaction.find("m:ApplicableHeaderTradeSettlement", NS)
    fields(out, agreement, [("Käuferreferenz", "m:BuyerReference"),
                            ("Bestellung", "m:BuyerOrderReferencedDocument/m:IssuerAssignedID")])
    fields(out, delivery, [("Lieferdatum",
                            "m:ActualDeliverySupplyChainEvent/m:OccurrenceDateTime/u:DateTimeString", "date")])
    fields(out, settlement, [
        ("Währung", "m:InvoiceCurrencyCode"),
        ("Vorherige Rechnung", "m:InvoiceReferencedDocument/m:IssuerAssignedID"),
        ("Lieferzeitraum ab", "m:BillingSpecifiedPeriod/m:StartDateTime/u:DateTimeString", "date"),
        ("Lieferzeitraum bis", "m:BillingSpecifiedPeriod/m:EndDateTime/u:DateTimeString", "date"),
    ])
    for role, label in (("m:SellerTradeParty", "Absender"), ("m:BuyerTradeParty", "Empfänger")):
        out.extend(("", label))
        party = agreement.find(role, NS) if agreement is not None else None
        fields(out, party, [
            ("Name", "m:Name"), ("Kennung", "m:ID"),
            ("Elektronische Adresse", "m:URIUniversalCommunication/m:URIID"),
            ("Straße", "m:PostalTradeAddress/m:LineOne"), ("PLZ", "m:PostalTradeAddress/m:PostcodeCode"),
            ("Ort", "m:PostalTradeAddress/m:CityName"), ("Land", "m:PostalTradeAddress/m:CountryID"),
            ("Kontakt", "m:DefinedTradeContact/m:PersonName"),
            ("Telefon", "m:DefinedTradeContact/m:TelephoneUniversalCommunication/m:CompleteNumber"),
            ("E-Mail", "m:DefinedTradeContact/m:EmailURIUniversalCommunication/m:URIID"),
            ("Steuerkennung", "m:SpecifiedTaxRegistration/m:ID"),
        ])
    out.extend(("", "Positionen"))
    for line in values(transaction, "m:IncludedSupplyChainTradeLineItem"):
        product = line.find("m:SpecifiedTradeProduct", NS)
        quantity = "m:SpecifiedLineTradeDelivery/m:BilledQuantity"
        unit = value(line, quantity, "unitCode")
        out.append(f"{value(line, 'm:AssociatedDocumentLineDocument/m:LineID')}. {value(product, 'm:Name')}")
        out.append(f"  Menge: {formatted(value(line, quantity), amount=True)} {EU_CODES.get(unit, unit)}")
        fields(out, product, [("  Beschreibung", "m:Description")])
        fields(out, line, [
            ("  Einzelpreis netto", "m:SpecifiedLineTradeAgreement/m:NetPriceProductTradePrice/m:ChargeAmount", "money"),
            ("  Preisbasis", "m:SpecifiedLineTradeAgreement/m:NetPriceProductTradePrice/m:BasisQuantity", "money"),
            ("  Steuersatz %", "m:SpecifiedLineTradeSettlement/m:ApplicableTradeTax/m:RateApplicablePercent", "money"),
            ("  Nettobetrag", "m:SpecifiedLineTradeSettlement/m:SpecifiedTradeSettlementLineMonetarySummation/m:LineTotalAmount", "money"),
        ])
        attributes(out, product, "m:ApplicableProductCharacteristic", ("m:Description", "m:Value"))
        allowances(out, line.find("m:SpecifiedLineTradeSettlement", NS), True)
    allowances(out, settlement, True)
    out.extend(("", "Steuern und Beträge"))
    for tax in values(settlement, "m:ApplicableTradeTax"):
        fields(out, tax, [("  Steuerkategorie", "m:CategoryCode"), ("  Steuersatz %", "m:RateApplicablePercent", "money"),
                          ("  Bemessungsgrundlage", "m:BasisAmount", "money"),
                          ("  Steuerbetrag", "m:CalculatedAmount", "money")])
    total = settlement.find("m:SpecifiedTradeSettlementHeaderMonetarySummation", NS) if settlement is not None else None
    fields(out, total, [
        ("Netto", "m:TaxBasisTotalAmount", "money"), ("Umsatzsteuer", "m:TaxTotalAmount", "money"),
        ("Brutto", "m:GrandTotalAmount", "money"), ("Vorauszahlung", "m:TotalPrepaidAmount", "money"),
        ("Zahlbetrag", "m:DuePayableAmount", "money"),
    ])
    out.extend(("", "Zahlung und Hinweise"))
    fields(out, settlement, [
        ("IBAN/Konto", "m:SpecifiedTradeSettlementPaymentMeans/m:PayeePartyCreditorFinancialAccount/m:IBANID"),
        ("Zahlungsreferenz", "m:PaymentReference"),
        ("Fälligkeit", "m:SpecifiedTradePaymentTerms/m:DueDateDateTime/u:DateTimeString", "date"),
        ("Zahlungsbedingungen", "m:SpecifiedTradePaymentTerms/m:Description"),
    ])
    for note in values(root, "r:ExchangedDocument/m:IncludedNote"):
        fields(out, note, [("Hinweis", "m:Content")])
    return out
