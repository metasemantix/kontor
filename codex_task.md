# KONTOR — Codex implementation brief

Date: 2026-12-11  
Repository: metasemantix/kontor  
License: Apache-2.0

## 1. Mission and working agreement

Build a local-first, open-source desktop application for creating, reading, validating and managing German structured electronic invoices. The first users are a small German agricultural GbR, including family members who currently write invoices in Word, print them and scan them back to PDF. The application must be usable by people who have no knowledge of XML, electronic invoicing standards, databases or developer tools.

Deliver an actual working MVP, not just an architecture proposal, mockup, scaffold or research report. Research the standards and technical risks first, record decisions, then implement incrementally. Make safe, reversible decisions autonomously; ask the owner only when a consequential business decision cannot be deferred or represented as a setting. Do not silently substitute a cloud service or reduce validation requirements. If a milestone cannot be finished, leave the repository runnable and identify exactly what is missing.

Read the existing repository, README, license and any agent instructions before editing. Preserve existing work. Work on a dedicated branch and present a reviewable PR if the environment supports it; do not merge on your own. Use small coherent commits, update documentation, and distinguish implemented and tested functionality from planned functionality. No live invoices, live customer data, credentials or paid service signups are needed.

## 2. Confirmed user requirements

- One local office PC initially; multiple people may use the same installation, without separate accounts. No synchronization or remote backend is required.
- German, approachable UI suitable for the owner's parents. Assume Windows as a provisional first packaging target, not a confirmed OS; retain portability where practical.
- Create outgoing invoices as standalone structured XML (XRechnung); do not require a PDF wrapper or generate ZUGFeRD as the primary output.
- Read incoming XRechnung in both UBL and CII syntax, plus ZUGFeRD PDF with embedded CII XML. A readable representation should be derived from the structured source.
- Save recurring recipients in an address book; maintain seller/company details and reusable invoice positions.
- Typical invoices: hay (bales, quantities, weights) and livestock (including ear tag identifiers, potentially several animals on one invoice).
- Regular VAT taxation (Regelbesteuerung); support configurable VAT rates including non-integer custom rates. Do not presume any particular rate applies to every agricultural product.
- Existing invoice numbering convention is unknown. Defer the real configuration until before first live issuance. Support existing business numbering rather than impose a new sequence.
- Manage drafts, issued invoices, readable print/PDF exports and backups locally.
- Accounting office (Buchstelle) integration initially means an ordinary file export and manual handoff by email or another agreed channel. Its actual requirements and archival responsibility remain unconfirmed. No special mailbox or DATEV account is required for the MVP.
- Keep future Oscar integration, shared storage, additional formats and fuller accounting features possible through clean boundaries; none is a prerequisite.

## 3. Phase 0 — standards and feasibility

Before implementing the invoicing engine, verify current authoritative sources and record access dates, exact versions, release dates, URLs and license terms in docs/standards.md. Do not treat this brief as tax law or a current normative specification.

Research:
1. Current German XRechnung specification, syntax bindings, accepted UBL/CII versions, business rules, code lists, national extensions and applicable profiles; EN 16931 semantic model and current validation artifacts.
2. Current supported ZUGFeRD/Factur-X versions and profiles, PDF attachment discovery and extraction; identify profiles that do not meet the intended EN 16931 requirements.
3. Official KoSIT validator, XRechnung configuration, testsuite and visualization. Starting points (verify repository availability and current releases):
   - https://www.xoev.de/xrechnung/
   - https://github.com/itplr-kosit/validator
   - https://github.com/itplr-kosit/validator-configuration-xrechnung
   - https://github.com/itplr-kosit/xrechnung-testsuite
   - https://github.com/itplr-kosit/xrechnung-visualization
   - https://www.ferd-net.de/
   - https://github.com/ConnectingEurope/eInvoicing-EN16931
4. Applicable BMF e-invoicing guidance, UStG/UStDV and GoBD boundaries, especially preservation of original structured invoices, correction, invoice numbers, VAT and B2B versus public-sector fields. Use primary sources (BMF, laws, standards bodies). Do not require a Leitweg-ID for ordinary B2B unless the actual applicable rule or recipient demands it; verify buyer reference and electronic address rules independently.
5. A standards-compliant mapping for livestock ear tags (evaluate item attributes, item identifiers or descriptions against syntax cardinalities, semantics and validation rules). Never invent custom XML elements in normative namespaces. Verify that every supported ear tag survives export, import and visualization.
6. Feasibility of fully offline official validation and redistribution: Java/runtime requirements, sidecar or library options, packaging size, supported OS, artifact licenses, NOTICE obligations and updates. Compare alternatives. Prefer a verified local validator invoking pinned official XSD/Schematron/business-rule configurations over ad hoc substitutes.
7. Decimal arithmetic, official rounding rules, units and tax categories; verify examples against validator fixtures.

Document the chosen architecture in docs/architecture.md and short ADRs as needed. Record known limitations, dependency selection and supported standards matrix. If exact current releases cannot be obtained in the environment, identify the gap and do not claim current compatibility. Continue with safely testable work where possible.

## 4. Architecture

Provisional stack: React + TypeScript + Vite UI, Tauri desktop shell, SQLite. Assess packaging and validator feasibility before locking the stack. If an alternative is necessary, document evidence and preserve offline use, installability, maintainability and separation of concerns. Do not introduce Firebase, a cloud account or an external invoice-processing API.

Proposed boundaries (actual directory structure may differ):
- domain/core: typed canonical invoice model, pure calculations, lifecycle and numbering rules, independent of UI, file IO and database.
- formats: explicit UBL import/export, CII import and ZUGFeRD extraction adapters; format detection by content/namespace/profile rather than filename alone.
- validation: application checks and official standards validation, structured findings, profile/version tracking.
- persistence: SQLite schema, transactions, migrations, repositories, original byte storage and backup.
- desktop: narrowly scoped native commands for files, persistence and validation; no unrestricted shell or file-system access from the renderer.
- ui: German views, accessibility, error handling, print representation, settings and onboarding.

Keep interfaces small and explicit; avoid a speculative plugin framework. Canonical data should support all fields necessary for the supported authoring scenarios. Incoming documents can contain additional fields that the authoring model does not support: retain the original bytes and report any mapping losses. Never imply that import -> model -> export is lossless for arbitrary invoices. Do not rewrite an imported original to store it.

Represent monetary quantities, tax rates, unit prices and quantities using exact decimal arithmetic (decimal strings or a suitable arbitrary precision library); never use JS floating point for authoritative money calculations. Round only according to verified standards rules. Currency defaults to EUR; avoid pretending to support conversion or arbitrary currencies if not implemented.

## 5. Data and lifecycle

Design explicit models for:
- Company profile: legal name, address, country, tax identifiers, registration details if relevant, contact, electronic address and scheme where applicable, bank account, payment terms and invoice preferences.
- Recipient: stable internal ID, legal name, address, contact and email, tax ID, customer number, electronic address/scheme and buyer reference as needed; search, edit, archive/deactivate and select. Store only relevant fields. Allow one-off recipients without saving to the address book.
- Optional item templates: description, unit, default net price, default VAT category/rate and optional attributes; editable per invoice.
- Invoice: internal draft ID, kind/type, number (nullable until assigned), dates including supply date/period, seller and buyer snapshots, currency, lines, taxes, totals, payment instructions, references, notes, status, source/format metadata and validation result metadata.
- Line: description, quantity, unit code, net unit price, price base quantity if supported/required, discounts or charges where supported, tax category/rate and structured item attributes including ear tags.
- Tax configuration: label, category/code, exact decimal rate, optional exemption reason/code, validity interval, active status. Seed regular German rates 7 and 19 percent as editable options; verify applicability and avoid automatic legal classification of goods. Custom rates are not proof of legal or technical validity. Disallow invalid combinations and never silently map them to another category.
- Issued record: immutable snapshot of the actual invoice and exact exported XML bytes; checksum, timestamp, format/profile/version, validator version and validation status; optional derived readable PDF. Retain all supported references for future correction.
- Imported document: original bytes, detected format, digest, received/imported timestamp, parser/validator status and source metadata. For ZUGFeRD preserve the original PDF and separately preserve extracted XML. Do not confuse imported invoices with outgoing drafts.

Use transactional schema migrations, foreign keys and integrity constraints. Keep historical seller, buyer, item, tax and bank data as snapshots: editing master data must never alter past invoices. Lifecycle at minimum: draft -> validation -> finalized/issued -> exported; delivery is a separate fact and never inferred from export. Drafts are editable and deletable; finalized invoices are not editable or silently deleted through the normal UI. Corrections must retain history and link to the original. Implement supported standards-compliant correction types if feasible; otherwise clearly disable them, document the gap and block a production-ready claim until the real correction process is verified. Do not permit overwriting an issued record as a workaround.

### Invoice numbering

Provide configurable prefix/year/counter patterns, counter width, starting value and preview. Let the user enter existing scheme and next number before first live finalization; do not guess them. Support manual number assignment if necessary, with confirmation and uniqueness protection. Scope uniqueness explicitly (initially the single issuing business). Number assignment and persistence must be atomic, using SQLite transactions and unique constraints; avoid races between windows or accidental reuse. Do not consume a real number for draft previews. Test year transitions, imports/history conflicts and counter changes; never silently renumber past records or reuse issued numbers. Document how to transition from the Word workflow; do not claim gapless numbering is a universal legal requirement. Use a separate demo database/mode for testing.

## 6. Authoring workflow and UI

Home screen with large, clearly labeled actions:
- Neue Rechnung
- Rechnung öffnen
- Rechnungsempfänger
- Meine Rechnungen
- Einstellungen / Datensicherung

First-run flow: choose/create local storage, set company details, optionally add customer data, explain draft versus finalized invoice and backup. Let users explore with fictional examples; do not require complete live business settings until real issuance.

New invoice:
1. Select an existing recipient, create/save a new one, or enter a one-off recipient. Copy the relevant current master data to the draft.
2. Set invoice and supply dates, terms and references. Expose conditional required fields with German explanations.
3. Add, remove and reorder items. Choose a reusable template or enter free text. Compute line net amounts, tax breakdown by category and rate, total net/tax/gross and amount due; display currency and clearly distinguish net from gross.
4. Save draft automatically and allow resumption after restart. Preview the readable invoice before finalization.
5. Validate against application requirements and the selected official format/profile. Show actionable German messages; allow viewing technical rule IDs and details. Do not mark an unvalidated or partially checked invoice as valid.
6. Finalize only after a successful full validation and confirmation of live numbering; ensure final bytes correspond to the final assigned number. Validation failure must not leave a partially issued invoice. Keep original finalized bytes available for repeat export. Reopening or re-exporting does not create a new number.
7. Export standalone XML; optionally export/print a clearly labeled human-readable PDF generated from the same structured document. Explain that the XML is the structured invoice, not the companion PDF. Provide convenient file location, recipient email copy and optional accounting-office address/subject copy. No automated sending or transmission to third parties in MVP; no assertion that a mailto action has sent a file.

Agriculture:
- Hay: reusable templates; quantities in pieces, bales (using a verified appropriate unit code and clear description), kg, tonnes; decimal quantities and price units where supported.
- Livestock: optional structured ear tag list per line; allow multiple tags (e.g. paste one per line), preserve leading zeros, country prefixes and identifier text. If needed, allow one line per animal with individual price. Display tags in preview, readable export and import view. Do not impose cattle-specific formatting rules on other species. Warn about duplicate tags in the same invoice and mismatched counts when the user explicitly selects one-tag-per-animal semantics.
- Additional named item attributes may be supported only with a documented mapping to standard fields. Arbitrary custom UI fields must never disappear silently from the issued invoice.
- No animal registration portal, inventory or official livestock register integration in this release.

Use ordinary German terminology, sensible defaults, keyboard navigation, large click targets, good contrast and readable layout. Dates and amounts display in German locale, but export uses required standardized lexical forms. Support comma-decimal input with explicit normalization; reject ambiguous entries. Hide XML jargon behind an expandable technical section. No decorative dashboard or unnecessary account setup.

## 7. Reader and validator

Open files via file picker or drag/drop. Support UBL XML, CII XML, and supported ZUGFeRD/Factur-X PDFs with embedded structured invoice XML. Check actual content, namespaces and declared profile; identify unsupported or malformed documents explicitly. Plain PDFs may be identified as non-structured; OCR and conversion are not required.

Render readable seller/buyer details, invoice ID/date, supply data, positions, units, ear tags and other mapped attributes, allowances/charges, taxes, totals, references, payment instructions and notes. Display additional known fields where possible and indicate if not all fields can be rendered. Provide source inspection and export original. For hybrid invoices, use the XML as source for KONTOR's structured view and optionally offer the original PDF separately; do not assert that visual and XML content agree without verification. Never substitute visible PDF values for XML silently.

Distinguish: format recognized; parsed; application checks passed; schema checks passed; business rules passed; warnings; invalid; unsupported; validation unavailable. Run official validator artifacts pinned to documented versions. Preserve rule IDs, severity, profile and validator configuration version. Validate official positive and negative fixtures. No network calls during normal reading/validation; include required runtime/artifacts in the distributable or provide an explicit, documented local installation dependency. If full offline validation is not yet possible, disable live finalization and state the blocker.

## 8. Storage, security and backups

Treat incoming XML/PDF and backup content as untrusted. Disable DTD/external entity expansion, external resource resolution and network requests; guard against entity expansion, oversized/deep XML, malformed attachments, zip/path traversal and resource exhaustion. Use maintained parsers, strict allowlists, bounded processing and non-executing PDF extraction. Never render unsanitized XML/PDF-derived HTML in a privileged webview. No executable attachments, arbitrary shell arguments, remote scripts or unsafe file paths. Use restrictive Tauri capabilities/CSP and parameterized SQL. Run any validator sidecar with fixed arguments, controlled temporary paths, limits/timeouts and no unrestricted network access. Report errors without leaking invoice content.

Default application data to an OS-appropriate private local directory outside the repository. No telemetry, online analytics, external fonts/CDNs or background uploads. Do not log full invoices, account identifiers or customer data. Document local OS account access, disk encryption and backup recommendations; do not claim encryption at rest unless actually implemented.

Extend .gitignore for local database files and sidecars, app data, exports, invoices, private data, backups, native build outputs and secrets. Keep synthetic XML fixtures tracked; do not ignore every XML file. Only fictional test data in source control and CI.

Retain exact input/output originals and integrity digests; checksums help detect changes but are not proof of legally compliant archiving. Provide a one-click backup and restore workflow covering database, originals, settings, numbering, metadata and schema version. Use a consistent snapshot (SQLite backup API or equivalent) rather than copying an active DB blindly. Backup includes a versioned manifest and checksums; restore validates content, previews impact, saves current state, avoids destructive replacement until integrity/schema checks pass, and is atomic or recoverable. Explain that backups contain confidential data and the user should store copies separately from the PC.

Document retention and handoff requirements to verify with the accounting office: who preserves originals, access for the entire required retention period, exportability, handling of corrections, email retention when it contains relevant information, and procedure documentation. KONTOR is not to be marketed as GoBD-certified, audit-proof or a complete legal archive. An immutable UI or a checksum alone does not establish GoBD conformity.

## 9. Implementation milestones

M0 — research, decisions, scaffold:
- Inspect repository, verify sources, choose stack and pin dependencies, establish reproducible build.
- Create working desktop shell, core module boundaries, test runner, migration framework and CI.
- Document capability matrix and outstanding legal/technical questions.

M1 — local authoring vertical slice:
- Company settings, recipient CRUD/search, item templates, SQLite persistence, draft editor, exact calculations.
- Realistic fictional hay and livestock invoice fixtures.
- UBL export and official validation for the supported authoring subset; readable preview and finalized record with transactional numbering.
- No fake “valid” state; if validator unavailable, draft export must be explicitly labeled test/unvalidated, with live issuance disabled.

M2 — incoming document reader:
- UBL/CII parsing, ZUGFeRD extraction, original preservation, structured display, format/profile identification and validation findings.
- Robust handling of unsupported profiles and malicious documents; test with official fixtures and own synthetic agriculture cases.

M3 — everyday usability and distribution:
- History, copy invoice to draft, backup/restore, print/PDF reading copy, convenient XML handoff.
- German onboarding, keyboard and accessibility checks, restart/crash recovery, installer or portable package with documented prerequisites.
- Produce a first runnable end-to-end MVP. Do not stop at scaffolding unless the environment genuinely blocks further work.

Optional future work, not MVP: sync/multi-user accounts, Oscar integration, DATEV connector, automatic email processing, payment reconciliation, inventory, ZUGFeRD authoring, full legally assessed archive, multi-company management, AI features.

## 10. Tests and acceptance criteria

Use deterministic automated unit, integration and UI/smoke tests as appropriate; run official validation as an independent oracle, not simply export/import self-consistency. Include at least:
- 20 fictional hay bales, fractional kg/tonne quantities, price precision, VAT rate 7/19 percent and mixed rates, decimal custom rates and prohibited combinations.
- Verify rounding and totals against official rules; test zero values, high precision, decimal input, allowances/charges where supported and unsupported field reporting.
- Multiple fictional animal tags including leading zero, individual per-animal prices, tag paste, duplicate/mismatched count warnings, and preservation through XML and readable display.
- Create saved recipient, restart, reuse in invoice, edit customer/company/VAT settings, prove historical records remain unchanged.
- Resume draft, set numbering start, finalize, restart, duplicate-number rejection, concurrent finalization, failure rollback, repeat byte-identical XML export, new draft from old record, year boundary.
- Valid and invalid UBL/CII official samples and supported ZUGFeRD fixtures; malformed XML, spoofed extensions, external entity payloads, oversized input and unsafe PDF attachments. No external resolution or executable content.
- Missing required business fields, unknown code lists, invalid profile, validator unavailable and warning handling; verify honest UI states.
- Backup, restore into clean install, verify original hashes, settings, customers, historical records and next number; reject corrupt or unsafe backups without damaging current data.
- Offline full workflow after installation with network disabled. Confirm no invoice data leaves the machine. Clean install/build and launch on target platform where available.

Definition of done for the first usable MVP: a nontechnical German-speaking tester can install/open the app, configure fictional company data and numbering, save a recipient, create and validate a hay/livestock invoice, finalize and export valid standalone XRechnung XML, reopen the same XML in KONTOR and see the expected data including tags, read supported external UBL/CII/ZUGFeRD invoices, and back up and restore locally. Automated tests pass; independent validator passes the supported authoring fixtures; limitations are accurately disclosed. Real use remains conditional on actual accounting-office and tax/numbering configuration, verified standards support and operational review. Do not represent a demo as production-ready.

## 11. Deliverables and reporting

- Working source code and reproducible dependency lockfiles; setup, development, build/test and installation instructions in README.
- docs/standards.md, docs/architecture.md, docs/limitations.md (include supported profiles, known gaps, accounting-office questions, security/retention boundaries and decisions pending real usage).
- Short German user guide with first-run setup, everyday workflow, backup/restore and XML/PDF distinction.
- Synthetic fixtures and provenance/license attribution for third-party fixtures/artifacts; preserve Apache-2.0 and required third-party notices.
- CI workflow for typecheck, lint, test, build and validator integration where practical; no unverified binaries or secrets.
- End-of-task report: changed files, architecture decisions and reasons, actual commands/results, exact validator/config versions and tested profiles, installer status and target OS, known gaps, recommended next action. Identify any test not actually run (e.g. Windows GUI in Linux CI) separately. Report verified results rather than estimated success.

## 12. Deferred owner decisions

Do not block initial development on these:
- Exact office PC OS/version and packaging preference (Windows is only a provisional target).
- Actual company/bank/tax details and recipients (never put these into the public repo).
- Existing invoice numbering scheme and next number.
- Accounting-office handoff and original archive responsibilities, including whether it accepts standalone XRechnung and preferred delivery workflow.
- Actual tax classification for each product and whether further invoice/correction scenarios are needed.
- Shared storage, synchronization, Oscar integration and future commercial features.

Start with repository inspection and Phase 0, then execute the milestones in order. Prefer a small demonstrably correct end-to-end implementation over a large collection of incomplete modules. Keep the owner able to review progress and continue in later Codex sessions.
