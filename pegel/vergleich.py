"""Satz "In vergleichbaren Phasen …" für die Lagemeldung.

Grundlage ist die Auswertung aus Modul 3 (daten/pegel_preise_ereignisse.csv): je Niedrigwasserphase,
wie stark der NR-Folgemonat nach N Handelstagen über oder unter dem saisonüblichen Verlauf lag.
Nur eigenständige Phasen zählen (keine Folgephasen). Nach außen gehen nur verdichtete Werte
(Median, Anzahl, Spanne) – keine einzelnen Abschlüsse oder Namen.

Fehlt die Datei, gibt es einfach keinen Satz.

Statt der CSV-Dateien geht auch kennzahlen.json (nur verdichtete Werte, für die Live-Seite;
erzeugt mit  python seitenkennzahlen.py).
"""

import csv
import json
import statistics
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from pegeldaten import PegelDaten


@dataclass
class Vergleich:
    schwelle: float
    faelle: int
    ueber: int        # Fälle über üblich
    median: float
    minimum: float
    maximum: float
    seit: int


def _zahl(text: str) -> float | None:
    text = (text or "").strip().replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def _aus_json(datei: Path, teil: str, schluessel: str) -> dict | None:
    return json.loads(datei.read_text(encoding="utf-8")).get(teil, {}).get(schluessel)


def lade_vergleich(datei: Path, schwelle: float, handelstage: int) -> Vergleich | None:
    if not datei.exists():
        return None
    if datei.suffix == ".json":
        w = _aus_json(datei, "vergleich", f"{schwelle:g}|{handelstage}")
        return Vergleich(**w) if w else None
    werte, jahre = [], []
    with open(datei, encoding="utf-8-sig", newline="") as f:
        for z in csv.DictReader(f, delimiter=";"):
            if _zahl(z.get("Schwelle")) != schwelle or z.get("Folgephase", "").strip() == "True":
                continue
            w = _zahl(z.get(f"Mehr_{handelstage}"))
            if w is not None:
                werte.append(w)
                jahre.append(int(z["Beginn"][:4]))
    if len(werte) < 3:
        return None
    return Vergleich(schwelle, len(werte), sum(w > 0 for w in werte), statistics.median(werte),
                     min(werte), max(werte), min(jahre))


def vergleichszeile(liste: list[PegelDaten], bezugspegel: str, datei: Path,
                    schwellen: list[float], handelstage: int) -> list[str]:
    """Eine Zeile, wenn der Bezugspegel jetzt oder laut Vorhersage unter einer Schwelle liegt – sonst leer."""
    pd = next((p for p in liste if p.pegel.name == bezugspegel and p.ok), None)
    if pd is None:
        return []
    zukunft = [v.wert for v in pd.vorhersage if v.zeit > pd.zeit]
    tiefster = min([pd.stand] + zukunft)
    passend = [s for s in sorted(schwellen) if tiefster < s]
    if not passend:
        return []
    schwelle = passend[0]  # die engste passende Stufe
    v = lade_vergleich(datei, schwelle, handelstage)
    if v is None:
        return []
    wann = "aktuell" if pd.stand < schwelle else "laut Vorhersage demnächst"
    wochen = round(handelstage / 5)
    richtung = "über" if v.median >= 0 else "unter"
    return [
        f"Einordnung: {bezugspegel} {wann} unter {schwelle:.0f} cm. In vergleichbaren Phasen "
        f"({v.faelle} Fälle seit {v.seit}) lag der NR-Folgemonat nach {wochen} Wochen im Median "
        f"{abs(v.median):.0f} €/t {richtung} dem saisonüblichen Verlauf "
        f"({v.ueber} von {v.faelle} Fällen darüber, Spanne {v.minimum:+.0f} bis {v.maximum:+.0f} €/t). "
        f"Kleine Fallzahl – Muster, keine Prognose."
    ]


# ---------------------------------------------------------------------------
#  Wie lange schon / wie lange dauern solche Phasen?
# ---------------------------------------------------------------------------

def aktuelle_stufe(pd: PegelDaten, schwellen: list[float]) -> float | None:
    """Die engste Schwelle, unter der der Pegel JETZT liegt (z. B. 100 bei 90 cm)."""
    passend = [s for s in sorted(schwellen) if pd.ok and pd.stand < s]
    return passend[0] if passend else None


def tage_unter(messreihe: dict[datetime, float], schwelle: float, heute: date) -> tuple[int, bool]:
    """(Anzahl Tage, mindestens?) – heute mitgezählt, dazu alle Vortage am Stück mit Tagesmittel unter der Schwelle.
    "mindestens" = die Messreihe (31 Tage) reicht nicht weiter zurück."""
    je_tag = defaultdict(list)
    for zeit, wert in messreihe.items():
        je_tag[zeit.date()].append(wert)
    mittel = {t: sum(w) / len(w) for t, w in je_tag.items()}
    tage, tag = 1, heute
    while True:
        tag = date.fromordinal(tag.toordinal() - 1)
        if tag not in mittel:
            return tage, tag < min(mittel, default=heute)
        if mittel[tag] >= schwelle:
            return tage, False
        tage += 1


@dataclass
class Phasendauer:
    anzahl: int
    seit: int
    median: float
    von: float      # unteres Viertel
    bis: float      # oberes Viertel
    laengste: int
    laengste_jahr: int


def lade_phasendauer(datei: Path, schwelle: float) -> Phasendauer | None:
    if not datei.exists():
        return None
    if datei.suffix == ".json":
        w = _aus_json(datei, "phasendauer", f"{schwelle:g}")
        return Phasendauer(**w) if w else None
    dauer, jahre = [], []
    with open(datei, encoding="utf-8-sig", newline="") as f:
        for z in csv.DictReader(f, delimiter=";"):
            if _zahl(z.get("Schwelle")) == schwelle and _zahl(z.get("Tage")) is not None:
                dauer.append(int(_zahl(z["Tage"])))
                jahre.append(int(z["Beginn"][:4]))
    if len(dauer) < 4:
        return None
    q = statistics.quantiles(dauer, n=4, method="inclusive")
    i = dauer.index(max(dauer))
    return Phasendauer(len(dauer), min(jahre), statistics.median(dauer), q[0], q[2], dauer[i], jahre[i])


def dauerzeile(stufe: float, phasen_datei: Path, pegelname: str, daten_ab: int) -> list[str]:
    d = lade_phasendauer(phasen_datei, stufe)
    if d is not None:
        d.seit = min(d.seit, daten_ab)  # ab Beginn der Messreihe, nicht ab der ersten Phase
    if d is None:
        return []
    return [
        f"Einordnung: Seit {d.seit} lag {pegelname} {d.anzahl}-mal mindestens 5 Tage unter {stufe:.0f} cm. "
        f"Meist dauerte das {d.von:.0f} bis {d.bis:.0f} Tage (Median {d.median:.0f}), "
        f"am längsten {d.laengste} Tage ({d.laengste_jahr})."
    ]
