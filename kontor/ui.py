"""German native desktop workflows for KONTOR."""
import argparse
from dataclasses import asdict, replace
from datetime import date
from functools import partial
import html
import json
import os
from pathlib import Path
import queue
import sqlite3
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
import uuid
import webbrowser

from .demo import sample
from .domain import Invoice, Line, Party, UNITS, calculate, checks, decimal, from_dict, money
from .reader import formatted, view
from .storage import MAX_INPUT, Numbering, Store, ValidationFailure, atomic_write, data_home, sha
from .ubl import serialize
from .validator import Finding, Result, describe, validate

INK = "#162c29"
PAPER = "#f4f6ef"
GREEN = "#1c6454"
PARTY_LABELS = {
    "name": "Name / Firma", "street": "Straße und Hausnummer", "postal": "Postleitzahl",
    "city": "Ort", "country": "Land (Code, z. B. DE)", "endpoint": "Elektronische Adresse",
    "scheme": "Adressschema (EM für E-Mail)", "contact": "Kontaktperson", "phone": "Telefon",
    "email": "Kontakt-E-Mail", "vat_id": "Umsatzsteuer-ID", "tax_number": "Steuernummer",
    "registration": "Registerkennung", "customer_number": "Kundennummer",
    "reference": "Käuferreferenz", "iban": "IBAN",
}
INVOICE_LABELS = {
    "issued_on": "Rechnungsdatum", "supplied_on": "Lieferdatum",
    "supplied_from": "Lieferzeitraum ab", "supplied_until": "Lieferzeitraum bis",
    "due": "Zahlbar bis", "terms": "Zahlungsbedingungen", "reference": "Käuferreferenz",
    "order": "Bestellnummer", "note": "Hinweis auf der Rechnung",
}
LINE_LABELS = {
    "title": "Artikel / Leistung", "description": "Beschreibung", "quantity": "Menge",
    "unit": "Einheit", "price": "Einzelpreis netto (€)", "base": "Preisbasis",
    "rate": "Umsatzsteuer (%)",
}
DATE_FIELDS = {"issued_on", "supplied_on", "supplied_from", "supplied_until", "due"}


def canonical_date(value):
    parts = value.split(".")
    if len(parts) == 3 and all(part.isascii() and part.isdecimal() for part in parts):
        day, month, year = parts
        if len(year) == 4:
            return f"{year}-{month.zfill(2)}-{day.zfill(2)}"
    return value


def clean_name(value):
    return "".join(char if char.isascii() and (char.isalnum() or char in "-_") else "_"
                   for char in value)[:90] or "Rechnung"


def text_result(data):
    entry = json.loads(data)
    entry["findings"] = [Finding(**finding) for finding in entry["findings"]]
    return describe(Result(**entry))


class ScrollForm(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, background=PAPER)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        bar.pack(side="right", fill="y")
        self.canvas.configure(yscrollcommand=bar.set)
        self.body = ttk.Frame(self.canvas, padding=(12, 4, 20, 20))
        window = self.canvas.create_window((0, 0), window=self.body, anchor="nw")
        self.body.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda event: self.canvas.itemconfigure(window, width=event.width))
        self.canvas.bind("<MouseWheel>", lambda e: self.canvas.yview_scroll(-int(e.delta / 120), "units"))
        for key, direction in (("<Prior>", -1), ("<Next>", 1), ("<Button-4>", -1), ("<Button-5>", 1)):
            self.canvas.bind(key, partial(self.scroll, direction))

    def scroll(self, direction, _event):
        self.canvas.yview_scroll(direction, "units")

    def reveal(self, widget):
        height = self.body.winfo_height()
        if height <= self.canvas.winfo_height():
            return
        y = widget.winfo_rooty() - self.body.winfo_rooty()
        first, last = self.canvas.yview()
        if y / height < first or (y + widget.winfo_height()) / height > last:
            self.canvas.yview_moveto(max(0, y - 25) / height)


class App:
    def __init__(self, root, store, assets, demo):
        self.root, self.store, self.assets, self.demo = root, store, assets, demo
        self.editor = None
        self.frame = None
        root.title("KONTOR · Übungsmodus" if demo else "KONTOR · E-Rechnungen")
        root.geometry("1000x760")
        root.minsize(720, 550)
        root.configure(background=PAPER)
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure(".", font=("TkDefaultFont", 11), background=PAPER, foreground=INK)
        style.configure("TButton", padding=(12, 8))
        style.configure("Primary.TButton", background=GREEN, foreground="white")
        style.map("Primary.TButton", background=[("active", "#124b3e")])
        style.configure("Title.TLabel", font=("TkDefaultFont", 25, "bold"))
        style.configure("Section.TLabel", font=("TkDefaultFont", 13, "bold"))
        self.toolbar = ttk.Frame(root, padding=(18, 12))
        self.toolbar.pack(fill="x")
        ttk.Label(self.toolbar, text="KONTOR", style="Section.TLabel").pack(side="left", padx=(0, 24))
        self.button(self.toolbar, "Start", self.home, side="left")
        if demo:
            ttk.Label(self.toolbar, text="Übungsmodus · eigene Datenbank").pack(side="right")
        self.status = tk.StringVar(value=str(store.path.parent))
        ttk.Label(root, textvariable=self.status, padding=(18, 8)).pack(side="bottom", fill="x")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.home()

    def button(self, parent, label, action, side="top", primary=False):
        button = ttk.Button(parent, text=label, command=lambda: self.safe(action),
                            style="Primary.TButton" if primary else "TButton")
        button.pack(side=side, anchor="w", padx=(0, 8), pady=3)
        return button

    def safe(self, action):
        try:
            return action()
        except ValidationFailure as exc:
            self.show_text("Prüfung", describe(exc.result))
        except (ValueError, KeyError) as exc:
            messagebox.showerror("KONTOR", str(exc), parent=self.root)
        except (OSError, sqlite3.Error):
            messagebox.showerror("KONTOR", "Der lokale Vorgang konnte nicht abgeschlossen werden.",
                                 parent=self.root)

    def close(self):
        if self.editor and not self.editor.flush():
            return
        self.root.destroy()

    def page(self, title):
        if self.editor and not self.editor.flush():
            raise ValueError("Der Entwurf konnte nicht gespeichert werden.")
        self.editor = None
        if self.frame:
            self.frame.destroy()
        self.frame = ttk.Frame(self.root, padding=(18, 2, 18, 8))
        self.frame.pack(fill="both", expand=True)
        ttk.Label(self.frame, text=title, style="Title.TLabel").pack(anchor="w", pady=(2, 12))
        return self.frame

    def home(self):
        page = self.page("E-Rechnungen im Büro")
        if not self.store.setting("company"):
            ttk.Label(page, text="Zum Einstieg: Firmendaten unter Einstellungen eintragen. "
                     "Entwürfe können Sie jederzeit ändern. Festgeschriebene Rechnungen bleiben erhalten.",
                     wraplength=680).pack(anchor="w", pady=(0, 14))
        self.button(page, "Neue Rechnung", self.new_invoice, primary=True)
        self.button(page, "Rechnung öffnen", self.open_invoice)
        self.button(page, "Rechnungsempfänger", lambda: self.masters("recipient"))
        self.button(page, "Meine Rechnungen", self.history)
        self.button(page, "Einstellungen / Datensicherung", self.settings)
        if self.demo:
            self.button(page, "Übung: Heu", lambda: self.new_invoice(sample()))
            self.button(page, "Übung: Tiere mit Ohrmarken", lambda: self.new_invoice(sample(True)))
        ttk.Label(page, text="XML ist die strukturierte Rechnung. Die Lesefassung ist zum Ansehen und Drucken.",
                  wraplength=680).pack(anchor="w", pady=16)

    def form(self, parent, labels, initial, changed=None, expressions=None, focus_top=True):
        variables = {}
        expressions = expressions or {}

        def focus(widget, _event):
            widget.focus_set()

        def reveal(widget, _event):
            parent.reveal(widget)

        for row, (key, label) in enumerate(labels.items()):
            value = initial.get(key, "")
            variable = tk.BooleanVar(value=value) if isinstance(value, bool) else tk.StringVar(value=value)
            label_widget = ttk.Label(parent.body, text=label)
            label_widget.grid(row=row, column=0, sticky="w", padx=(0, 18), pady=4)
            widget: ttk.Checkbutton | ttk.Combobox | ttk.Entry
            if isinstance(value, bool):
                widget = ttk.Checkbutton(parent.body, variable=variable)
            elif key in expressions:
                widget = ttk.Combobox(parent.body, textvariable=variable, values=expressions[key])
            else:
                widget = ttk.Entry(parent.body, textvariable=variable)
            label_widget.bind("<Button-1>", partial(focus, widget))
            widget.grid(row=row, column=1, sticky="ew", pady=4)
            widget.bind("<FocusIn>", partial(reveal, widget))
            variables[key] = variable
            if row == 0 and focus_top:
                widget.focus_set()
            if changed:
                variable.trace_add("write", changed)
        parent.body.columnconfigure(1, weight=1)
        return variables

    def input_dialog(self, title, labels, initial, save, help_text="", expressions=None):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.geometry("660x" + str(min(660, 180 + len(labels) * 35)))
        dialog.grab_set()
        if help_text:
            ttk.Label(dialog, text=help_text, wraplength=590, padding=12).pack(anchor="w")
        footer = ttk.Frame(dialog, padding=10)
        footer.pack(side="bottom", fill="x")
        form = ScrollForm(dialog)
        form.pack(fill="both", expand=True)
        variables = self.form(form, labels, initial, expressions=expressions)

        def submit():
            save({key: variable.get() for key, variable in variables.items()})
            dialog.destroy()

        ttk.Button(footer, text="Übernehmen", command=lambda: self.safe(submit),
                   style="Primary.TButton").pack(side="left")
        ttk.Button(footer, text="Abbrechen", command=dialog.destroy).pack(side="left", padx=8)
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.bind("<Control-Return>", lambda _: self.safe(submit))
        return dialog

    def text_panel(self, parent, text):
        panel = ttk.Frame(parent)
        panel.pack(fill="both", expand=True)
        box = tk.Text(panel, wrap="word", padx=14, pady=10, background="white", foreground=INK,
                      font=("TkDefaultFont", 11), borderwidth=0)
        box.insert("1.0", text)
        box.configure(state="disabled")
        bar = ttk.Scrollbar(panel, orient="vertical", command=box.yview)
        bar.pack(side="right", fill="y")
        box.configure(yscrollcommand=bar.set)
        box.pack(side="left", expand=True, fill="both")
        return box

    def show_text(self, title, content):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.geometry("790x620")
        dialog.transient(self.root)
        self.button(dialog, "Schließen", dialog.destroy)
        self.text_panel(dialog, content).focus_set()
        dialog.bind("<Escape>", lambda _: dialog.destroy())

    def busy(self, title, operation, done):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.grab_set()
        dialog.protocol("WM_DELETE_WINDOW", lambda: None)
        ttk.Label(dialog, text=title + " …", padding=(30, 22)).pack()
        progress = ttk.Progressbar(dialog, mode="indeterminate", length=240)
        progress.pack(pady=(0, 20), padx=20)
        progress.start(10)
        result: queue.SimpleQueue[tuple[bool, object]] = queue.SimpleQueue()

        def run():
            try:
                result.put((True, operation()))
            except Exception as exc:
                result.put((False, exc))

        def poll():
            try:
                ok, value = result.get_nowait()
            except queue.Empty:
                self.root.after(70, poll)
                return
            dialog.destroy()
            if ok:
                self.safe(lambda: done(value))
            elif isinstance(value, ValidationFailure):
                self.show_text("Prüfbericht", describe(value.result))
            elif isinstance(value, ValueError):
                messagebox.showerror("KONTOR", str(value), parent=self.root)
            else:
                messagebox.showerror("KONTOR", "Der lokale Vorgang konnte nicht abgeschlossen werden.",
                                     parent=self.root)

        threading.Thread(target=run, daemon=True).start()
        self.root.after(70, poll)

    def party(self, title, party, save, company=False):
        hidden = ("customer_number", "reference") if company else ("tax_number", "iban")
        labels = {key: label for key, label in PARTY_LABELS.items() if key not in hidden}
        self.input_dialog(title, labels, asdict(party), lambda changes: save(Party(**changes)),
                          "Für XRechnung brauchen beide Seiten eine elektronische Adresse. "
                          "Eine Kontakt-E-Mail kann davon abweichen.")

    def line(self, title, line, save):
        tags = ", ".join(r["label"] for r in self.store.masters("tax"))
        rates = [json.loads(r["data"])["rate"].replace(".", ",") for r in self.store.masters("tax")]
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.transient(self.root)
        dialog.geometry("690x600")
        dialog.grab_set()
        ttk.Label(dialog, text=f"Preisbasis: z. B. 100 für einen Preis je 100 kg. Steuersätze: {tags}.",
                  wraplength=630, padding=12).pack(anchor="w")
        bottom = ttk.Frame(dialog, padding=12)
        bottom.pack(side="bottom", fill="x")
        form = ScrollForm(dialog)
        form.pack(expand=True, fill="both")
        initial = asdict(line)
        initial["unit"] = UNITS.get(line.unit, line.unit)
        variables = self.form(form, {**LINE_LABELS, "each_animal": "Eine Ohrmarke pro Tier"},
                              initial, expressions={"unit": list(UNITS.values()), "rate": rates})
        tk.Label(form.body, text="Ohrmarken (eine pro Zeile)", background=PAPER, foreground=INK
                 ).grid(row=10, column=0, sticky="nw")
        tagbox = tk.Text(form.body, height=5, width=32, wrap="none")
        tagbox.insert("1.0", "\n".join(line.tags))
        tagbox.grid(row=10, column=1, sticky="ew")
        tagbox.bind("<FocusIn>", lambda _: form.reveal(tagbox))
        def next_field(_event):
            target = tagbox.tk_focusNext()
            if target:
                target.focus_set()
            return "break"

        tagbox.bind("<Tab>", next_field)

        def submit():
            values = {key: variable.get() for key, variable in variables.items()}
            values["unit"] = {label: code for code, label in UNITS.items()}.get(values["unit"], values["unit"])
            values["tags"] = [value for value in tagbox.get("1.0", "end-1c").splitlines() if value.strip()]
            candidate = Line(**values)
            calculate([candidate])
            save(candidate)
            dialog.destroy()

        self.button(bottom, "Übernehmen", submit, side="left", primary=True)
        self.button(bottom, "Abbrechen", dialog.destroy, side="left")
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.bind("<Control-Return>", lambda _: self.safe(submit))

    def chooser(self, title, kind, select, manage=False):
        dialog = tk.Toplevel(self.root)
        dialog.title(title)
        dialog.geometry("620x520")
        dialog.transient(self.root)
        dialog.grab_set()
        top = ttk.Frame(dialog, padding=12)
        top.pack(fill="x")
        ttk.Label(top, text="Suchen").pack(side="left", padx=(0, 10))
        term = tk.StringVar()
        entry = ttk.Entry(top, textvariable=term)
        entry.pack(side="left", fill="x", expand=True)
        entry.focus_set()
        rows: list[sqlite3.Row] = []
        listing = tk.Listbox(dialog, font=("TkDefaultFont", 11), activestyle="dotbox")
        listing.pack(expand=True, fill="both", padx=12)
        actions = ttk.Frame(dialog, padding=12)
        actions.pack(fill="x")

        def refresh(*_):
            rows[:] = self.store.masters(kind, term.get(), include_archived=manage)
            listing.delete(0, tk.END)
            for row in rows:
                listing.insert(tk.END, row["label"] + ("" if row["active"] else " (archiviert)"))
            if rows:
                listing.selection_set(0)

        def chosen():
            index = listing.curselection()
            if not index:
                raise ValueError("Bitte einen Eintrag auswählen.")
            return rows[index[0]]

        def pick():
            row = chosen()
            if manage:
                self.edit_master(kind, row, refresh)
            else:
                dialog.destroy()
                select(json.loads(row["data"]))

        if manage:
            self.button(actions, "Neu", lambda: self.edit_master(kind, None, refresh), side="left")
            self.button(actions, "Bearbeiten", pick, side="left")

            def archive():
                row = chosen()
                self.store.save_master(kind, row["label"], json.loads(row["data"]),
                                       row["id"], not row["active"])
                refresh()

            self.button(actions, "Archivieren / aktivieren", archive, side="left")
        else:
            self.button(actions, "Auswählen", pick, side="left", primary=True)
        self.button(actions, "Schließen", dialog.destroy, side="left")
        listing.bind("<Double-Button-1>", lambda _: self.safe(pick))
        listing.bind("<Return>", lambda _: self.safe(pick))
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        term.trace_add("write", refresh)
        refresh()

    def masters(self, kind):
        titles = {"recipient": "Rechnungsempfänger", "template": "Positionsvorlagen", "tax": "Steuersätze"}
        self.chooser(titles[kind], kind, None, manage=True)

    def edit_master(self, kind, row, update):
        data = json.loads(row["data"]) if row else {}
        identifier = row["id"] if row else None

        def persist(label, value):
            if not label.strip():
                raise ValueError("Name oder Bezeichnung ergänzen.")
            self.store.save_master(kind, label, value, identifier, bool(row["active"]) if row else True)
            update()

        if kind == "recipient":
            self.party("Rechnungsempfänger", Party(**data), lambda party: persist(party.name, asdict(party)))
        elif kind == "template":
            self.line("Positionsvorlage", Line(**data), lambda line: persist(line.title, asdict(line)))
        else:
            def save(values):
                calculate([Line(rate=values["rate"])])
                start, end = values["valid_from"], values["valid_until"]
                for value in (start, end):
                    if value and date.fromisoformat(value).isoformat() != value:
                        raise ValueError("Datum im Format JJJJ-MM-TT eingeben.")
                if start and end and start > end:
                    raise ValueError("Gültigkeitszeitraum prüfen.")
                persist(values["label"], {"rate": str(decimal(values["rate"])), "category": "S",
                                          "valid_from": start, "valid_until": end})

            self.input_dialog("Steuersatz", {"label": "Bezeichnung", "rate": "Satz in %",
                                             "valid_from": "Gültig ab", "valid_until": "Gültig bis"},
                              {**data, "label": row["label"] if row else ""}, save,
                              "Die steuerliche Zuordnung für einzelne Waren mit der Buchstelle klären.")

    def settings(self):
        page = self.page("Einstellungen und Datensicherung")
        ttk.Label(page, text="Lokaler Speicher: " + str(self.store.path.parent),
                  wraplength=850).pack(anchor="w", pady=(0, 12))
        self.button(page, "Firma und Bankverbindung",
                    lambda: self.party("Firma und Bankverbindung", self.store.company(),
                                       lambda party: self.store.put("company", asdict(party)), True))
        self.button(page, "Rechnungsnummern", self.numbering)
        self.button(page, "Positionsvorlagen", lambda: self.masters("template"))
        self.button(page, "Steuersätze", lambda: self.masters("tax"))
        self.button(page, "Buchstelle und Betreff", self.accounting)
        ttk.Label(page, text="Sicherungen enthalten vertrauliche Daten. Bewahren Sie eine Kopie getrennt vom Büro-PC auf.",
                  wraplength=790).pack(anchor="w", pady=(18, 4))
        self.button(page, "Sicherung erstellen", self.backup)
        self.button(page, "Sicherung wiederherstellen", self.restore)

    def accounting(self):
        labels = {"email": "E-Mail der Buchstelle", "subject": "Betreff"}
        self.input_dialog("Dateiübergabe", labels, self.store.setting("accounting", {}),
                          lambda values: self.store.put("accounting", values))

    def numbering(self):
        rule = Numbering(**self.store.setting("numbering", {}))
        labels = {"prefix": "Präfix", "year": "Jahr in Nummer", "width": "Zählerbreite",
                  "next_value": "Nächste Zählernummer", "yearly_reset": "Bei neuem Jahr mit 1 beginnen",
                  "confirmed": "Nummerierung für dieses Büro bestätigen"}

        def save(changes):
            changes["width"], changes["next_value"] = int(changes["width"]), int(changes["next_value"])
            candidate = Numbering(current_year=rule.current_year, **changes)
            preview = candidate.candidate(date.today().isoformat())[0]
            if messagebox.askyesno("Nummernfolge", f"Beispiel für dieses Jahr: {preview}\nEinstellungen speichern?",
                                  parent=self.root):
                self.store.put_numbering(candidate, expected=rule)

        self.input_dialog("Rechnungsnummern", labels, asdict(rule), save,
                          "Übernehmen Sie bei einem Wechsel von Word Ihr vorhandenes Schema und "
                          "den nächsten freien Zähler. Die Vorschau verbraucht keine Nummer.")

    def new_invoice(self, invoice=None):
        invoice = invoice if invoice else Invoice(seller=self.store.company())
        identifier = uuid.uuid4().hex
        revision = self.store.save_draft(identifier, invoice)
        self.edit_invoice(identifier, invoice, revision)

    def edit_invoice(self, identifier, invoice, revision):
        page = self.page("Rechnungsentwurf")
        self.editor = Editor(self, page, identifier, invoice, revision)

    def history(self):
        page = self.page("Meine Rechnungen")
        tabs = ttk.Notebook(page)
        tabs.pack(fill="both", expand=True)
        for kind, title in (("drafts", "Entwürfe"), ("issued", "Festgeschrieben"),
                            ("incoming", "Eingang")):
            area = ttk.Frame(tabs, padding=8)
            tabs.add(area, text=title)
            rows = self.store.rows(kind)
            table = ttk.Treeview(area, columns=("name", "state"), show="headings", selectmode="browse")
            table.heading("name", text="Rechnung / Datei")
            table.heading("state", text="Stand")
            table.column("name", width=420)
            table.column("state", width=240)
            for index, row in enumerate(rows):
                if kind == "incoming":
                    name, state = row["name"], row["profile"]
                else:
                    invoice = json.loads(row["data"])
                    name = invoice["buyer"]["name"] or "Ohne Empfänger"
                    if kind == "issued":
                        name = row["number"] + " · " + name
                    state = invoice["issued_on"]
                table.insert("", "end", iid=str(index), values=(name, state))
            table.pack(expand=True, fill="both")

            def selected(current_table=table, current_rows=rows):
                indices = current_table.selection()
                if not indices:
                    raise ValueError("Bitte eine Rechnung auswählen.")
                return current_rows[int(indices[0])]

            def read(chosen=selected, current_kind=kind):
                row = chosen()
                if current_kind == "drafts":
                    self.edit_invoice(row["id"], from_dict(json.loads(row["data"])), row["revision"])
                else:
                    self.show_record(current_kind, row["id"])

            def activate(command, _event):
                self.safe(command)

            table.bind("<Return>", partial(activate, read))
            table.bind("<Double-Button-1>", partial(activate, read))
            bar = ttk.Frame(area)
            bar.pack(fill="x")
            self.button(bar, "Öffnen", read, side="left", primary=True)
            if kind == "drafts":
                def delete(chosen=selected):
                    row = chosen()
                    if messagebox.askyesno("Entwurf löschen", "Diesen Entwurf löschen?", parent=self.root):
                        self.store.delete_draft(row["id"], row["revision"])
                        self.history()

                self.button(bar, "Entwurf löschen", delete, side="left")

    def choose_save(self, extension, default, label):
        value = filedialog.asksaveasfilename(parent=self.root, initialfile=default,
                                             defaultextension=extension, filetypes=[(label, "*" + extension)])
        if not value:
            return None
        path = Path(value)
        if path.suffix.casefold() != extension:
            raise ValueError(f"Die Datei muss auf {extension} enden.")
        if path.resolve().parent == self.store.path.resolve().parent:
            raise ValueError("Wählen Sie für die Datei einen Ordner außerhalb des KONTOR-Datenspeichers.")
        return path

    def open_invoice(self):
        path = filedialog.askopenfilename(parent=self.root, filetypes=[("Rechnungsdateien", "*.xml *.pdf"),
                                                                        ("Alle Dateien", "*")])
        if path:
            def run():
                with Path(path).open("rb") as file:
                    original = file.read(MAX_INPUT + 1)
                document = view(original)
                result = validate(document.xml, document.profile, self.assets)
                return self.store.add_import(Path(path).name, document, original, result)

            self.busy("Datei lesen und prüfen", run, lambda identifier: self.show_record("incoming", identifier))

    def show_record(self, kind, identifier):
        record = self.store.record(kind, identifier)
        if not record or sha(record["xml"]) != (record["digest"] if kind == "issued" else record["xml_digest"]):
            raise ValueError("Original fehlt oder ist beschädigt.")
        document = view(record["xml"])
        body = document.display
        if kind == "incoming" and record["kind"] == "ZUGFeRD / Factur-X":
            body = "ZUGFeRD / Factur-X · Lesefassung aus XML\nPDF und XML wurden nicht miteinander verglichen.\n\n" + body
        page = self.page("Rechnung " + (document.number or "ohne Nummer"))
        bar = ttk.Frame(page)
        bar.pack(fill="x", pady=(0, 8))
        self.button(bar, "Prüfbericht", lambda: self.show_text("Prüfbericht", text_result(record["validation"])), side="left")
        self.button(bar, "XML ansehen", lambda: self.show_text("XML-Quelle", record["xml"].decode("utf-8-sig", "replace")), side="left")
        self.button(bar, "Lesefassung drucken / PDF", lambda: self.print_view(document.number, body), side="left")
        files = ttk.Frame(page)
        files.pack(fill="x", pady=(0, 8))
        name = clean_name(document.number)
        if kind == "issued":
            stored = from_dict(json.loads(record["data"]))

            def export():
                destination = self.choose_save(".xml", name + ".xml", "Rechnungs-XML")
                if destination:
                    self.store.export(identifier, destination)
                    self.status.set("XML gespeichert: " + str(destination))

            self.button(files, "Rechnungs-XML speichern", export, side="left", primary=True)
            self.button(files, "Als neuen Entwurf kopieren",
                        lambda: self.new_invoice(replace(stored, issued_on=date.today().isoformat(),
                                                         supplied_on="", supplied_from="",
                                                         supplied_until="", due="")), side="left")
            self.button(files, "E-Mail-Daten kopieren", lambda: self.handoff(stored, document.number), side="left")
        else:
            extension = ".pdf" if record["kind"] == "ZUGFeRD / Factur-X" else ".xml"

            def original():
                if sha(record["original"]) != record["digest"]:
                    raise ValueError("Original ist beschädigt.")
                destination = self.choose_save(extension, name + extension, "Original")
                if destination:
                    atomic_write(destination, record["original"])
                    self.status.set("Original gespeichert: " + str(destination))

            self.button(files, "Original speichern", original, side="left", primary=True)
            if extension == ".pdf":
                self.button(files, "XML-Anlage speichern",
                            lambda: self.save_bytes(name, record["xml"], False), side="left")
        self.text_panel(page, body)

    def handoff(self, invoice, number):
        accounting = self.store.setting("accounting", {})
        lines = [("Empfängeradresse", invoice.buyer.email)]
        if invoice.buyer.scheme == "EM" and not invoice.buyer.email:
            lines = [("Empfängeradresse", invoice.buyer.endpoint)]
        lines += [("Buchstelle", accounting.get("email", "")),
                  ("Betreff", " ".join((accounting.get("subject", "Rechnung"), number)))]
        dialog = tk.Toplevel(self.root)
        dialog.title("Manuelle Dateiübergabe")
        dialog.transient(self.root)
        ttk.Label(dialog, text="Fügen Sie das gespeicherte Original-XML Ihrer Nachricht als Anlage hinzu.",
                  padding=12).pack(anchor="w")

        def copy(value):
            self.root.clipboard_clear()
            self.root.clipboard_append(value)
            self.status.set("In Zwischenablage kopiert")

        for label, value in lines:
            if value:
                self.button(dialog, f"{label} kopieren · {value}", lambda text=value: copy(text))

    def print_view(self, number, view_text):
        name = clean_name(number)
        path = self.choose_save(".html", name + "-Lesefassung.html", "Druckbare Lesefassung")
        if path:
            head = """<!doctype html><html lang="de"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>KONTOR · Lesefassung</title>
<style>body{margin:2rem;color:#162c29;font:12pt system-ui}pre{white-space:pre-wrap;
font:inherit;overflow-wrap:anywhere}h1{font-size:20pt}@media print{body{margin:0}}</style>
<h1>Rechnung · Lesefassung</h1>
<p>Das XML ist die strukturierte Rechnung.</p>"""
            atomic_write(path, (head + "<pre>" + html.escape(view_text) + "</pre></html>").encode())
            self.status.set("Lesefassung gespeichert: " + str(path))
            if messagebox.askyesno("Lesefassung", "Im lokalen Browser öffnen? Dort können Sie drucken oder als PDF speichern.",
                                  parent=self.root):
                webbrowser.open(path.resolve().as_uri())

    def save_bytes(self, name, data, draft=True):
        base = "TEST-UNGEPRUEFT-" + clean_name(name) if draft else clean_name(name)
        path = self.choose_save(".xml", base + ".xml", "Rechnungs-XML")
        if path:
            atomic_write(path, data)
            self.status.set("Test-XML ohne Freigabe gespeichert" if draft else "XML-Anlage gespeichert")

    def backup(self):
        destination = self.choose_save(".kontor-backup", f"KONTOR-{date.today()}.kontor-backup", "KONTOR-Sicherung")
        if destination:
            self.busy("Sicherung erstellen", lambda: self.store.backup(destination),
                      lambda _: self.status.set("Sicherung gespeichert: " + str(destination)))

    def restore(self):
        name = filedialog.askopenfilename(parent=self.root, filetypes=[("KONTOR-Sicherung", "*.kontor-backup")])
        if not name:
            return
        package = Path(name)

        def preview(result):
            manifest, counts = result
            text = (f"Sicherung vom {manifest['created']}\n"
                    f"{counts['drafts']} Entwürfe · {counts['issued']} Rechnungen · {counts['incoming']} Eingänge\n"
                    f"{counts['master']} Stammdatensätze.\n\n"
                    "Der aktuelle Stand wird vor dem Wiederherstellen zusätzlich gesichert. Fortfahren?")
            if messagebox.askyesno("Sicherung wiederherstellen", text, parent=self.root):
                safety = self.store.path.parent / f"Vor-Wiederherstellung-{uuid.uuid4().hex[:8]}.kontor-backup"
                self.busy("Sicherung wiederherstellen",
                          lambda: self.store.restore(package, safety, expected=manifest),
                          lambda _: self.status.set("Wiederhergestellt. Vorheriger Stand: " + str(safety)))

        self.busy("Sicherung prüfen", lambda: self.store.backup_preview(package), preview)


class Editor:
    def __init__(self, app, page, identifier, invoice, revision):
        self.app, self.invoice, self.identifier, self.revision = app, invoice, identifier, revision
        self.pending = None
        self.dirty = False
        header = ttk.Frame(page)
        header.pack(fill="x")
        app.button(header, "Vorschau", self.preview, side="left")
        app.button(header, "Offiziell prüfen", self.check, side="left")
        app.button(header, "Festschreiben", self.finalize, side="left", primary=True)
        app.button(header, "Test-XML speichern", self.test_export, side="left")
        tabs = ttk.Notebook(page)
        tabs.pack(expand=True, fill="both", pady=8)
        parties = ttk.Frame(tabs, padding=14)
        tabs.add(parties, text="Empfänger und Absender")
        self.party_text = tk.StringVar()
        ttk.Label(parties, textvariable=self.party_text, style="Section.TLabel").pack(anchor="w", pady=(0, 10))
        app.button(parties, "Empfänger aus Adressbuch wählen",
                   lambda: app.chooser("Empfänger wählen", "recipient", lambda data: self.buyer(Party(**data))))
        app.button(parties, "Empfänger für diese Rechnung eingeben",
                   lambda: app.party("Empfänger im Entwurf", self.invoice.buyer, self.buyer))
        app.button(parties, "Empfänger im Adressbuch speichern", self.save_buyer)
        app.button(parties, "Aktuelle Firmendaten übernehmen", self.update_seller)
        details = ScrollForm(tabs)
        tabs.add(details, text="Rechnungsdaten")
        ttk.Label(details.body, text="Datumsformat TT.MM.JJJJ. Geben Sie ein Lieferdatum oder einen Zeitraum an.",
                  wraplength=650).grid(row=10, columnspan=2, sticky="w", pady=10)
        initial = asdict(invoice)
        for key in DATE_FIELDS:
            initial[key] = formatted(initial[key], date=True)
        self.variables = app.form(details, INVOICE_LABELS, initial, self.change, focus_top=False)
        positions = ttk.Frame(tabs, padding=10)
        tabs.add(positions, text="Positionen")
        self.table = ttk.Treeview(positions, columns=("item", "qty", "price", "tax", "net"),
                                  show="headings", selectmode="browse")
        for key, title, width in (
            ("item", "Artikel / Leistung", 300), ("qty", "Menge", 110),
            ("price", "Einzelpreis netto", 130), ("tax", "USt. %", 90), ("net", "Netto", 110),
        ):
            self.table.heading(key, text=title)
            self.table.column(key, width=width)
        self.table.pack(fill="both", expand=True)
        self.table.bind("<Double-Button-1>", lambda _: app.safe(self.edit_line))
        self.table.bind("<Return>", lambda _: app.safe(self.edit_line))
        controls = ttk.Frame(positions)
        controls.pack(fill="x", pady=6)
        for text, action in (
            ("Position hinzufügen", lambda: app.line("Neue Position", Line(), self.add_line)),
            ("Vorlage", lambda: app.chooser("Positionsvorlage", "template",
                                            lambda data: self.add_line(Line(**data)))),
            ("Bearbeiten", self.edit_line), ("Entfernen", self.remove_line),
            ("Nach oben", lambda: self.move_line(-1)), ("Nach unten", lambda: self.move_line(1)),
        ):
            app.button(controls, text, action, side="left")
        self.totals = tk.StringVar()
        ttk.Label(page, textvariable=self.totals, style="Section.TLabel", wraplength=900).pack(anchor="w")
        self.refresh()

    def change(self, *_):
        for key, variable in self.variables.items():
            text = variable.get()
            setattr(self.invoice, key, canonical_date(text) if key in DATE_FIELDS else text)
        self.dirty = True
        if self.pending is not None:
            self.app.root.after_cancel(self.pending)
        self.pending = self.app.root.after(350, self.flush)

    def flush(self):
        if self.pending is not None:
            self.app.root.after_cancel(self.pending)
            self.pending = None
        if self.dirty:
            try:
                self.revision = self.app.store.save_draft(self.identifier, self.invoice, self.revision)
            except (ValueError, sqlite3.Error):
                self.app.status.set("Speichern fehlgeschlagen. Der Entwurf wurde inzwischen geändert.")
                return False
            self.dirty = False
            self.app.status.set("Entwurf lokal gespeichert")
        return True

    def buyer(self, party):
        self.invoice.buyer = party
        self.variables["reference"].set(party.reference)
        self.refresh()

    def save_buyer(self):
        def save(party):
            if not party.name.strip():
                raise ValueError("Name ergänzen.")
            self.app.store.save_master("recipient", party.name, asdict(party))
            self.buyer(party)
        self.app.party("Im Adressbuch speichern", self.invoice.buyer, save)

    def update_seller(self):
        self.invoice.seller = self.app.store.company()
        self.change()
        self.refresh()

    def selected(self):
        selection = self.table.selection()
        if not selection:
            raise ValueError("Bitte eine Position auswählen.")
        return int(selection[0])

    def add_line(self, line):
        self.invoice.lines.append(line)
        self.change()
        self.refresh(len(self.invoice.lines) - 1)

    def edit_line(self):
        index = self.selected()

        def save(line):
            self.invoice.lines[index] = line
            self.change()
            self.refresh(index)
        self.app.line("Position bearbeiten", self.invoice.lines[index], save)

    def remove_line(self):
        self.invoice.lines.pop(self.selected())
        self.change()
        self.refresh()

    def move_line(self, direction):
        index = self.selected()
        target = index + direction
        if 0 <= target < len(self.invoice.lines):
            lines = self.invoice.lines
            lines[index], lines[target] = lines[target], lines[index]
            self.change()
            self.refresh(target)

    def refresh(self, selected=0):
        self.party_text.set(f"Empfänger: {self.invoice.buyer.name or 'offen'}\n"
                            f"Absender: {self.invoice.seller.name or 'offen'}")
        self.table.delete(*self.table.get_children())
        try:
            totals = calculate(self.invoice.lines)
            def euros(cents):
                return money(cents).replace(".", ",") + " €"

            groups = " · ".join(f"{str(rate).replace('.', ',')} %: {euros(tax)}"
                                for rate, (_, tax) in totals.groups.items())
            self.totals.set(f"Netto {euros(totals.net)} · USt. {euros(totals.tax)} · Zahlbetrag {euros(totals.gross)}"
                            + ("\n" + groups if groups else ""))
            line_totals = [euros(value) for value in totals.lines]
        except ValueError:
            self.totals.set("Beträge können noch nicht berechnet werden.")
            line_totals = [""] * len(self.invoice.lines)
        for index, line in enumerate(self.invoice.lines):
            self.table.insert("", "end", iid=str(index), values=(
                line.title or "Neue Position", f"{line.quantity} {UNITS.get(line.unit, line.unit)}",
                line.price, line.rate, line_totals[index],
            ))
        if self.table.exists(str(selected)):
            self.table.selection_set(str(selected))
            self.table.see(str(selected))

    def preview(self):
        errors, warnings = checks(self.invoice)
        body = "Entwurf · keine ausgestellte Rechnung\n"
        if errors or warnings:
            body += "\n" + "\n".join([*errors, *warnings]) + "\n"
        try:
            body += "\n" + view(serialize(self.invoice, "ENTWURF")).display
        except ValueError:
            pass
        self.app.show_text("Vorschau", body)

    def candidate(self):
        errors, warnings = checks(self.invoice)
        if errors:
            raise ValueError("\n".join(errors))
        return warnings

    def test_export(self):
        self.candidate()
        self.app.save_bytes("Entwurf", serialize(self.invoice, "TEST-UNGEPRUEFT"), True)

    def check(self):
        warnings = self.candidate()
        xml = serialize(self.invoice, "ENTWURF")
        self.app.busy("Entwurf prüfen", lambda: validate(xml, "XRechnung", self.app.assets),
                      lambda result: self.app.show_text("Prüfbericht für den Entwurf",
                                                       "\n".join([*warnings, describe(result)])))

    def finalize(self):
        warnings = self.candidate()
        if not self.flush():
            raise ValueError("Der Entwurf konnte nicht gespeichert werden.")
        rule = Numbering(**self.app.store.setting("numbering", {}))
        if not rule.confirmed:
            self.app.numbering()
            return
        try:
            number = rule.candidate(self.invoice.issued_on)[0]
        except ValueError:
            number = "Manuelle Nummer erforderlich"
        text = f"Vorgesehene Nummer: {number}. Die endgültige Nummer wird beim Festschreiben vergeben."
        if warnings:
            text += "\n" + "\n".join(warnings)

        def save(values):
            if not values["confirm"]:
                raise ValueError("Festschreiben bitte bestätigen.")
            def operation():
                return self.app.store.finalize(
                    self.identifier, self.revision,
                    lambda data: validate(data, "XRechnung", self.app.assets), values["manual"],
                )

            def done(number):
                self.app.status.set(f"Rechnung {number} festgeschrieben")
                self.app.show_record("issued", self.identifier)

            self.app.busy("Rechnung abschließend prüfen und festschreiben", operation, done)

        self.app.input_dialog("Rechnung festschreiben", {"manual": "Manuelle Nummer (optional)",
                                                        "confirm": "Festschreiben bestätigen"},
                              {"manual": "", "confirm": False}, save, text)


def main(argv=None):
    cli = argparse.ArgumentParser(description="KONTOR · Lokale E-Rechnungen")
    cli.add_argument("--demo", action="store_true", help="Separate Übungsdatenbank verwenden")
    cli.add_argument("--data-dir", type=Path, help="Lokalen Datenordner festlegen")
    cli.add_argument("--validator", type=Path, help="Ordner mit den KoSIT-Prüfdateien")
    args = cli.parse_args(argv)
    root = tk.Tk()
    root.withdraw()
    default = data_home()
    location = default / "speicherort.json"
    folder = args.data_dir
    if folder is None:
        if location.is_file():
            folder = Path(json.loads(location.read_text(encoding="utf-8"))["folder"])
        else:
            folder = default
            if not args.demo and messagebox.askyesno("KONTOR einrichten",
                    f"Vorgeschlagener lokaler Speicherort:\n{default}\n\nAnderen Ordner auswählen?", parent=root):
                selected = filedialog.askdirectory(parent=root, title="Lokalen KONTOR-Ordner wählen")
                if selected:
                    folder = Path(selected)
            if not args.demo:
                default.mkdir(parents=True, mode=0o700, exist_ok=True)
                atomic_write(location, json.dumps({"folder": str(folder)}).encode())
    if args.demo:
        folder = folder / "demo"
    environment = os.environ.get("KONTOR_VALIDATOR")
    assets = args.validator or (Path(environment) if environment else default / "validator-assets")
    if not assets.exists() and not args.validator and not environment and Path("validator-assets").is_dir():
        assets = Path("validator-assets")
    store = Store(folder / "kontor.sqlite")
    if args.demo and not store.setting("numbering"):
        store.put("company", asdict(sample().seller))
        store.put_numbering(Numbering(prefix="DEMO-", confirmed=True))
    root.deiconify()
    App(root, store, assets, args.demo)
    root.mainloop()
