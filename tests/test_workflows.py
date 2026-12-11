import concurrent.futures
from dataclasses import asdict, replace
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from xml.etree import ElementTree as ET
import zipfile

from pypdf import PdfWriter

from kontor.demo import sample
from kontor.domain import Line, calculate, checks, decimal, from_dict
from kontor.reader import CII, RAM, view
from kontor.storage import Numbering, Store, ValidationFailure, sha
from kontor.ubl import CBC, EN, XR, serialize
from kontor.validator import Result, validate
from kontor.xmlsafe import MAX_XML

FIXTURES = Path(__file__).parent / "fixtures"
ASSETS = Path(os.environ.get("KONTOR_VALIDATOR", "validator-assets"))
OFFICIAL = ASSETS / "fixtures/instances/standard"


def hybrid(xml, name="factur-x.xml", second=None):
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.add_attachment(name, xml)
    if second:
        writer.add_attachment(second, b"opaque")
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


def approved(data):
    return Result("accepted", sha(data), schema=True, business=True)


class DomainTests(unittest.TestCase):
    def test_exact_mixed_rates_and_rounding(self):
        totals = calculate(sample().lines)
        self.assertEqual(totals.lines, [12250, 2253, 2289])
        self.assertEqual(totals.groups[decimal("7")], (14539, 1018))
        self.assertEqual(totals.groups[decimal("19")], (2253, 428))
        self.assertEqual(totals.gross, 18238)
        lines = [Line(price="0,005", rate="8,25"), Line(price="0,00", rate="8,25")]
        self.assertEqual(calculate(lines).lines, [1, 0])
        self.assertEqual(calculate([Line(quantity="1", price="0.015", base="3")]).net, 1)
        self.assertEqual(calculate([Line(quantity="0.33333333", price="999.99999999")]).net, 33333)

    def test_bad_values_and_tag_warnings(self):
        for value in ("1 234,50", "1.234,50", "-1", "1e2", "NaN", "1,2.3", "0.123456789"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                decimal(value)
        for line in (Line(rate="0"), Line(category="Z"), Line(unit="XYZ"), Line(quantity="0"), Line(base="0")):
            with self.subTest(line=line), self.assertRaises(ValueError):
                calculate([line])
        invoice = sample(True)
        invoice.lines[1].tags = ["DE 00000123", "00000125"]
        errors, warnings = checks(invoice)
        self.assertFalse(errors)
        self.assertEqual(len(warnings), 2)
        invoice.reference = ""
        self.assertTrue(checks(invoice)[0])

    def test_numbering_and_year_boundary(self):
        rollover = Numbering(prefix="R/", width=5, current_year="2026", next_value=90, yearly_reset=True)
        self.assertEqual(rollover.candidate("2027-01-01"), ("R/2027-00001", 1, "2027"))
        self.assertEqual(rollover.candidate("2026-12-31")[0], "R/2026-00090")
        with self.assertRaises(ValueError):
            rollover.candidate("2025-01-01")
        with self.assertRaises(ValueError):
            replace(rollover, year=False).candidate("2027-01-01")


class ReadingTests(unittest.TestCase):
    def test_original_and_attributes(self):
        data = (FIXTURES / "livestock.xml").read_bytes()
        doc = view(data)
        self.assertEqual((doc.kind, doc.profile, doc.xml), ("UBL", "XRechnung", data))
        self.assertIn("Ohrmarke: DE 00000123", doc.display)
        self.assertIn("Ohrmarke: 00000125", doc.display)
        self.assertIn("Einzelpreis netto: 135,50", doc.display)

    def test_unsafe_unsupported_and_plain(self):
        samples = (
            b"<!DOCTYPE x [<!ENTITY x SYSTEM 'file:///etc/hostname'>]><x>&x;</x>",
            b"<?xml-stylesheet href='https://example.invalid/s.xsl'?><x/>",
            b"<a>" * 70 + b"</a>" * 70,
            b"<a>" + b" " * MAX_XML + b"</a>",
            b"<Invoice/>", b"<x>", b"%PDF-1.7\ntruncated",
        )
        for data in samples:
            with self.subTest(prefix=data[:60]), self.assertRaises(ValueError):
                view(data)
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        result = io.BytesIO()
        writer.write(result)
        with self.assertRaisesRegex(ValueError, "keine unterstützte"):
            view(result.getvalue())
        xml = (FIXTURES / "hay.xml").read_bytes()
        self.assertEqual(view(xml.replace(XR.encode(), b"urn:example:different")).profile,
                         "Nicht unterstütztes Profil")
        for name, second in (("../factur-x.xml", None), ("bad.exe", None),
                             ("factur-x.xml", "zugferd-invoice.xml"),
                             ("factur-x.xml", "other.exe")):
            with self.subTest(name=name, second=second), self.assertRaises(ValueError):
                view(hybrid(xml, name, second))

    def test_cii_tags_and_hybrid(self):
        xml = f"""<r:CrossIndustryInvoice xmlns:r="{CII}" xmlns:m="{RAM}">
        <r:ExchangedDocumentContext><m:GuidelineSpecifiedDocumentContextParameter><m:ID>{EN}</m:ID>
        </m:GuidelineSpecifiedDocumentContextParameter></r:ExchangedDocumentContext>
        <r:ExchangedDocument><m:ID>TEST-CII</m:ID></r:ExchangedDocument>
        <r:SupplyChainTradeTransaction><m:IncludedSupplyChainTradeLineItem>
        <m:SpecifiedTradeProduct><m:Name>Schafe</m:Name><m:ApplicableProductCharacteristic>
        <m:Description>Ohrmarke</m:Description><m:Value>00000125</m:Value>
        </m:ApplicableProductCharacteristic></m:SpecifiedTradeProduct>
        </m:IncludedSupplyChainTradeLineItem></r:SupplyChainTradeTransaction></r:CrossIndustryInvoice>""".encode()
        # This small synthetic XML checks reading only, without an official validity claim.
        for data, kind in ((xml, "CII"), (hybrid(xml), "ZUGFeRD / Factur-X")):
            doc = view(data)
            self.assertEqual((doc.kind, doc.profile, doc.xml), (kind, "EN 16931", xml))
            self.assertIn("Ohrmarke: 00000125", doc.display)


class StorageTests(unittest.TestCase):
    def setUp(self):
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.folder = Path(workspace.name)
        self.path = self.folder / "db.sqlite"
        self.store = Store(self.path)
        self.store.put_numbering(Numbering(prefix="TEST/", width=3, next_value=26, confirmed=True))

    def test_resume_snapshot_repeat_export_and_duplicate(self):
        invoice = sample(True)
        recipient = self.store.save_master("recipient", invoice.buyer.name, asdict(invoice.buyer))
        self.store.put("company", asdict(invoice.seller))
        revision = self.store.save_draft("draft", invoice)
        resumed = Store(self.path)
        self.assertEqual(resumed.masters("recipient", "beispiel")[0]["id"], recipient)
        self.assertEqual(from_dict(json.loads(resumed.record("drafts", "draft")["data"])), invoice)
        number = resumed.finalize("draft", revision, approved)
        self.assertEqual(number, "TEST/2026-026")
        self.assertEqual(resumed.setting("numbering")["next_value"], 27)
        resumed.put("company", asdict(replace(invoice.seller, name="Neu")))
        resumed.save_master("recipient", "Neu", asdict(replace(invoice.buyer, name="Neu")), recipient)
        resumed.save_master("tax", "20 %", {"rate": "20", "category": "S"}, "tax-19")
        old = resumed.record("issued", "draft")
        self.assertEqual(from_dict(json.loads(old["data"])), invoice)
        for name in ("first.xml", "second.xml"):
            export = self.folder / name
            resumed.export("draft", export)
            self.assertEqual(export.read_bytes(), old["xml"])
        copied = resumed.save_draft("copy", from_dict(json.loads(old["data"])))
        with self.assertRaisesRegex(ValueError, "bereits vergeben"):
            resumed.finalize("copy", copied, approved, number)
        self.assertIsNotNone(resumed.record("drafts", "copy"))

    def test_validation_failure_rollback_concurrency_and_stale_settings(self):
        invoice = sample()
        first = self.store.save_draft("first", invoice)
        second = self.store.save_draft("second", invoice)
        current = Numbering(**self.store.setting("numbering"))
        with self.assertRaises(ValidationFailure):
            self.store.finalize("first", first, lambda xml: Result("unavailable", sha(xml)))
        self.assertEqual(self.store.setting("numbering")["next_value"], 26)
        self.assertFalse(self.store.rows("issued"))
        barrier = threading.Barrier(2)

        def issue(candidate):
            barrier.wait(timeout=10)
            return self.store.finalize(*candidate, approved)

        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            numbers = set(pool.map(issue, [("first", first), ("second", second)]))
        self.assertEqual(numbers, {"TEST/2026-026", "TEST/2026-027"})
        with self.assertRaises(ValueError):
            self.store.finalize("first", first, approved)
        with self.assertRaisesRegex(ValueError, "inzwischen geändert"):
            self.store.put_numbering(current, expected=current)

    def test_backup_restore_and_protect_newer_originals(self):
        invoice = sample(True)
        self.store.put("company", asdict(invoice.seller))
        self.store.save_master("recipient", invoice.buyer.name, asdict(invoice.buyer))
        draft = self.store.save_draft("issued", invoice)
        self.store.finalize("issued", draft, approved)
        xml = serialize(invoice, "EINGANG")
        doc = view(xml)
        incoming = self.store.add_import("Eingang.xml", doc, xml, approved(xml))
        self.assertEqual(incoming, self.store.add_import("Doppelt.xml", doc, xml, approved(xml)))
        backup = self.folder / "backup.kontor-backup"
        self.store.backup(backup)
        restored = Store(self.folder / "restored.sqlite")
        manifest, counts = restored.backup_preview(backup)
        self.assertEqual((counts["incoming"], counts["issued"]), (1, 1))
        safety = self.folder / "pre-restore.kontor-backup"
        restored.restore(backup, safety, expected=manifest)
        self.assertTrue(safety.is_file())
        self.assertEqual(restored.record("incoming", incoming)["original"], xml)
        self.assertEqual(restored.record("issued", "issued")["digest"],
                         self.store.record("issued", "issued")["digest"])
        self.assertEqual(restored.company(), invoice.seller)
        self.assertEqual(len(restored.masters("recipient")), 1)
        self.assertEqual(restored.setting("numbering")["next_value"], 27)
        new = restored.save_draft("new", invoice)
        restored.finalize("new", new, approved)
        with self.assertRaisesRegex(ValueError, "neuere Originale"):
            restored.restore(backup, safety)
        self.assertIsNotNone(restored.record("issued", "new"))
        malicious = self.folder / "bad.kontor-backup"
        with zipfile.ZipFile(malicious, "w") as archive:
            archive.writestr("../data.sqlite", b"bogus")
        for damaged in (malicious, safety.with_name("corrupt.kontor-backup")):
            if damaged != malicious:
                damaged.write_bytes(backup.read_bytes()[:125])
            with self.assertRaises(ValueError):
                restored.restore(damaged, safety)
        self.assertIsNotNone(restored.record("issued", "new"))


@unittest.skipUnless((ASSETS / "validator-1.6.3-standalone.jar").is_file(), "KoSIT assets not installed")
class OfficialTests(unittest.TestCase):
    def checked(self, xml):
        doc = view(xml)
        return validate(doc.xml, doc.profile, ASSETS)

    def test_authoring_and_real_finalize_reopen(self):
        for demo in ("hay", "livestock"):
            source = (FIXTURES / f"{demo}.xml").read_bytes()
            result = self.checked(source)
            self.assertTrue(result.accepted, result)
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            store = Store(folder / "db.sqlite")
            store.put_numbering(Numbering(prefix="DEMO-", confirmed=True))
            invoice = sample(True)
            invoice.lines[0].rate = "8,25"
            revision = store.save_draft("draft", invoice)
            number = store.finalize("draft", revision, self.checked)
            resumed = Store(folder / "db.sqlite")
            path = folder / "invoice.xml"
            resumed.export("draft", path)
            doc = view(path.read_bytes())
            self.assertEqual(doc.number, number)
            self.assertIn("Ohrmarke: 00000125", doc.display)

    @unittest.skipUnless(OFFICIAL.is_dir(), "Official fixture archive not installed")
    def test_official_ubl_cii_and_negative_mutations(self):
        for syntax in ("ubl", "uncefact"):
            orig = (OFFICIAL / f"01.01a-INVOICE_{syntax}.xml").read_bytes()
            with self.subTest(syntax=syntax):
                result = self.checked(orig)
                self.assertTrue(result.accepted, result)
                self.assertTrue(any(finding.code == "BR-DE-TMP-32" for finding in result.findings))
                node = ET.fromstring(orig)
                if syntax == "ubl":
                    node.remove(node.find(f"{{{CBC}}}BuyerReference"))
                else:
                    agreement = node.find(f".//{{{RAM}}}ApplicableHeaderTradeAgreement")
                    agreement.remove(agreement.find(f"{{{RAM}}}BuyerReference"))
                failed = self.checked(ET.tostring(node, encoding="utf-8"))
                self.assertEqual(failed.status, "invalid", failed)
                self.assertTrue(any(finding.code == "BR-DE-15" for finding in failed.findings))
                if syntax == "uncefact":
                    wrapped = hybrid(orig, "xrechnung.xml")
                    self.assertTrue(self.checked(wrapped).accepted)
                    with tempfile.TemporaryDirectory() as work:
                        store = Store(Path(work) / "hybrid.sqlite")
                        document = view(wrapped)
                        identifier = store.add_import("Anlage.pdf", document, wrapped, result)
                        self.assertEqual(store.record("incoming", identifier)["original"], wrapped)
                        self.assertEqual(store.record("incoming", identifier)["xml"], orig)

    @unittest.skipUnless(OFFICIAL.is_dir(), "Official fixture archive not installed")
    def test_extension_and_en16931_scenario(self):
        extension = OFFICIAL.parent / "extension/04.01a-INVOICE_ubl.xml"
        result = self.checked(extension.read_bytes())
        self.assertTrue(result.accepted, result)
        self.assertIn(("UBL-CR-646", "warning"), {(f.code, f.level) for f in result.findings})
        cii = (OFFICIAL / "01.01a-INVOICE_uncefact.xml").read_bytes()
        result = self.checked(hybrid(cii.replace(XR.encode(), EN.encode())))
        self.assertTrue(result.accepted, result)

    def test_unavailable_unknown_and_unknown_unit(self):
        source = (FIXTURES / "hay.xml").read_bytes()
        self.assertEqual(validate(source, "XRechnung", None).status, "unavailable")
        self.assertEqual(validate(source, "unknown", ASSETS).status, "unsupported")
        warning = self.checked(source.replace(b'unitCode="C62"', b'unitCode="NOT_A_UNIT_CODE"'))
        self.assertTrue(any(finding.code == "BR-CL-23" for finding in warning.findings), warning)


if __name__ == "__main__":
    unittest.main()
