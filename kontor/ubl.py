"""UBL 2.1 XRechnung 3.0 CIUS Invoice authoring."""
from xml.etree import ElementTree as ET

from .domain import calculate, decimal, lexical, money

UBL = "urn:oasis:names:specification:ubl:schema:xsd:Invoice-2"
CREDIT = "urn:oasis:names:specification:ubl:schema:xsd:CreditNote-2"
CBC = "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"
CAC = "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2"
EN = "urn:cen.eu:en16931:2017"
XR = EN + "#compliant#urn:xeinkauf.de:kosit:xrechnung_3.0"
PROCESS = "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0"
ET.register_namespace("", UBL)
ET.register_namespace("cbc", CBC)
ET.register_namespace("cac", CAC)


def basic(parent, tag, value, **attributes):
    if value != "":
        ET.SubElement(parent, f"{{{CBC}}}{tag}", attributes).text = value


def aggregate(parent, tag):
    return ET.SubElement(parent, f"{{{CAC}}}{tag}")


def amount(parent, tag, cents):
    basic(parent, tag, money(cents), currencyID="EUR")


def scheme(parent):
    basic(aggregate(parent, "TaxScheme"), "ID", "VAT")


def party(root, role, value):
    element = aggregate(aggregate(root, role), "Party")
    basic(element, "EndpointID", value.endpoint, schemeID=value.scheme)
    if role == "AccountingCustomerParty" and value.customer_number:
        basic(aggregate(element, "PartyIdentification"), "ID", value.customer_number)
    address = aggregate(element, "PostalAddress")
    basic(address, "StreetName", value.street)
    basic(address, "CityName", value.city)
    basic(address, "PostalZone", value.postal)
    basic(aggregate(address, "Country"), "IdentificationCode", value.country)
    if value.vat_id:
        tax = aggregate(element, "PartyTaxScheme")
        basic(tax, "CompanyID", value.vat_id)
        scheme(tax)
    if value.tax_number and role == "AccountingSupplierParty":
        tax = aggregate(element, "PartyTaxScheme")
        basic(tax, "CompanyID", value.tax_number)
        basic(aggregate(tax, "TaxScheme"), "ID", "FC")
    legal = aggregate(element, "PartyLegalEntity")
    basic(legal, "RegistrationName", value.name)
    basic(legal, "CompanyID", value.registration)
    if value.contact or value.phone or value.email:
        contact = aggregate(element, "Contact")
        basic(contact, "Name", value.contact)
        basic(contact, "Telephone", value.phone)
        basic(contact, "ElectronicMail", value.email)


def serialize(invoice, number):
    totals = calculate(invoice.lines)
    root = ET.Element(f"{{{UBL}}}Invoice")
    basic(root, "CustomizationID", XR)
    basic(root, "ProfileID", PROCESS)
    basic(root, "ID", number)
    basic(root, "IssueDate", invoice.issued_on)
    basic(root, "DueDate", invoice.due)
    basic(root, "InvoiceTypeCode", "380")
    basic(root, "Note", invoice.note)
    basic(root, "DocumentCurrencyCode", "EUR")
    basic(root, "BuyerReference", invoice.reference)
    if invoice.supplied_from:
        period = aggregate(root, "InvoicePeriod")
        basic(period, "StartDate", invoice.supplied_from)
        basic(period, "EndDate", invoice.supplied_until)
    if invoice.order:
        basic(aggregate(root, "OrderReference"), "ID", invoice.order)
    party(root, "AccountingSupplierParty", invoice.seller)
    party(root, "AccountingCustomerParty", invoice.buyer)
    if invoice.supplied_on:
        basic(aggregate(root, "Delivery"), "ActualDeliveryDate", invoice.supplied_on)
    if invoice.seller.iban:
        payment = aggregate(root, "PaymentMeans")
        basic(payment, "PaymentMeansCode", "58")
        basic(payment, "PaymentID", number)
        account = aggregate(payment, "PayeeFinancialAccount")
        basic(account, "ID", invoice.seller.iban.replace(" ", ""))
    if invoice.terms:
        basic(aggregate(root, "PaymentTerms"), "Note", invoice.terms)
    tax = aggregate(root, "TaxTotal")
    amount(tax, "TaxAmount", totals.tax)
    for rate, (net, vat) in totals.groups.items():
        group = aggregate(tax, "TaxSubtotal")
        amount(group, "TaxableAmount", net)
        amount(group, "TaxAmount", vat)
        category = aggregate(group, "TaxCategory")
        basic(category, "ID", "S")
        basic(category, "Percent", lexical(rate))
        scheme(category)
    total = aggregate(root, "LegalMonetaryTotal")
    for tag in ("LineExtensionAmount", "TaxExclusiveAmount"):
        amount(total, tag, totals.net)
    for tag in ("TaxInclusiveAmount", "PayableAmount"):
        amount(total, tag, totals.gross)
    for index, (line, net) in enumerate(zip(invoice.lines, totals.lines, strict=True), 1):
        entry = aggregate(root, "InvoiceLine")
        basic(entry, "ID", str(index))
        basic(entry, "InvoicedQuantity", lexical(decimal(line.quantity)), unitCode=line.unit)
        amount(entry, "LineExtensionAmount", net)
        item = aggregate(entry, "Item")
        basic(item, "Description", line.description)
        basic(item, "Name", line.title)
        category = aggregate(item, "ClassifiedTaxCategory")
        basic(category, "ID", line.category)
        basic(category, "Percent", lexical(decimal(line.rate)))
        scheme(category)
        for tag in line.tags:
            attribute = aggregate(item, "AdditionalItemProperty")
            basic(attribute, "Name", "Ohrmarke")
            basic(attribute, "Value", tag)
        price = aggregate(entry, "Price")
        basic(price, "PriceAmount", lexical(decimal(line.price)), currencyID="EUR")
        basic(price, "BaseQuantity", lexical(decimal(line.base)), unitCode=line.unit)
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
