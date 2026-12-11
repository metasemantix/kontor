"""Tk smoke test. Run with xvfb-run on a headless Linux machine."""
import os
from pathlib import Path
import tempfile
import time
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from kontor.demo import sample
from kontor.storage import Numbering, Store
from kontor.ui import App


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def button(widget, label):
    return next(child for child in descendants(widget)
                if isinstance(child, ttk.Button) and child.cget("text") == label)


class DesktopTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            if os.environ.get("KONTOR_REQUIRE_DISPLAY") == "1":
                raise
            self.skipTest("Tk display unavailable")
        self.addCleanup(self.root.destroy)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.store = Store(self.path / "office.sqlite")
        self.store.put_numbering(Numbering(prefix="UI-", confirmed=True))
        self.assets = Path("validator-assets").resolve()

    def wait_for(self, condition, timeout=40):
        deadline = time.monotonic() + timeout
        while not condition():
            if time.monotonic() >= deadline:
                self.fail("Desktop operation did not complete")
            self.root.update()
            time.sleep(0.03)
        self.root.update()

    def test_edit_resume_finalize_export_and_import(self):
        app = App(self.root, self.store, self.assets, demo=True)
        self.root.update()
        button(self.root, "Übung: Tiere mit Ohrmarken").invoke()
        self.root.update()
        self.assertIn("Zahlbetrag", app.editor.totals.get())
        identifier = app.editor.identifier
        app.editor.variables["note"].set("Desktop-Test")
        button(self.root, "Start").invoke()
        self.assertIsNone(app.editor)
        self.assertIn("Desktop-Test", self.store.record("drafts", identifier)["data"])
        button(self.root, "Meine Rechnungen").invoke()
        table = next(child for child in descendants(app.frame) if isinstance(child, ttk.Treeview))
        table.selection_set("0")
        button(app.frame, "Öffnen").invoke()
        self.assertEqual(app.editor.invoice.buyer, sample().buyer)
        button(self.root, "Vorschau").invoke()
        preview = next(child for child in self.root.winfo_children()
                       if isinstance(child, tk.Toplevel) and child.title() == "Vorschau")
        source = next(child for child in descendants(preview) if isinstance(child, tk.Text))
        self.assertIn("Ohrmarke: 00000125", source.get("1.0", "end"))
        preview.destroy()
        if not (self.assets / "validator-1.6.3-standalone.jar").exists():
            return
        button(self.root, "Festschreiben").invoke()
        self.root.update()
        dialog = self.root.grab_current()
        check = next(child for child in descendants(dialog) if isinstance(child, ttk.Checkbutton))
        check.invoke()
        button(dialog, "Übernehmen").invoke()
        self.wait_for(lambda: app.editor is None)
        output = self.path / "export" / "invoice.xml"
        output.parent.mkdir()
        with patch("kontor.ui.filedialog.asksaveasfilename", return_value=str(output)):
            button(app.frame, "Rechnungs-XML speichern").invoke()
        self.assertEqual(output.read_bytes(), self.store.record("issued", identifier)["xml"])
        reading_copy = output.with_name("Lesefassung.html")
        with (patch("kontor.ui.filedialog.asksaveasfilename", return_value=str(reading_copy)),
              patch("kontor.ui.messagebox.askyesno", return_value=False)):
            button(app.frame, "Lesefassung drucken / PDF").invoke()
        self.assertIn("Ohrmarke: 00000125", reading_copy.read_text(encoding="utf-8"))
        with patch("kontor.ui.filedialog.askopenfilename", return_value=str(output)):
            button(self.root, "Start").invoke()
            button(self.root, "Rechnung öffnen").invoke()
        self.wait_for(lambda: bool(self.store.rows("incoming")))
        self.assertEqual(self.store.rows("incoming")[0]["profile"], "XRechnung")
