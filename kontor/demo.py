"""Fictional onboarding data used by the demo and regression tests."""
from .domain import Invoice, Line, Party


def sample(livestock=False):
    seller = Party(name="Musterhof GbR", street="Beispielweg 10", postal="12345",
                   city="Musterstadt", endpoint="hof@example.invalid", contact="Mara Muster",
                   phone="+49 30 5550100", email="hof@example.invalid", vat_id="DE123456789",
                   iban="DE89370400440532013000")
    buyer = Party(name="Beispielhandel GmbH", street="Musterweg 2", postal="23456",
                  city="Beispielstadt", endpoint="einkauf@example.invalid", reference="TEST-EINKAUF")
    lines = [
        Line("Heuballen", "Ernte vom Musterhof", "20", "C62", "6,125", rate="7"),
        Line("Losheu", "", "82,125", "KGM", "27,4321", "100", "19"),
        Line("Heu nach Gewicht", "", "0,125", "TNE", "183,101", rate="7"),
    ]
    if livestock:
        lines = [
            Line("Schafe", "", "2", "C62", "112,25", rate="7",
                 tags=["DE 00000123", "DE 00000124"], each_animal=True),
            Line("Schaf Einzelpreis", "", "1", "C62", "135,50", rate="7",
                 tags=["00000125"], each_animal=True),
        ]
    return Invoice(seller, buyer, "2026-12-10", "2026-12-09",
                   due="2026-12-31", reference=buyer.reference, lines=lines)
