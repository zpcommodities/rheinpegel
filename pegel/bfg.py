"""Holt die 14-Tage-Vorhersage der BfG (Tagesmittel mit Wahrscheinlichkeitsspanne).

Nur für Kaub, Koblenz, Köln, Düsseldorf, Duisburg-Ruhrort, Emmerich (Dateiname je Pegel in config.toml, "bfg_datei").
Lizenz ungeklärt (siehe DATENQUELLEN.md Abschnitt 2) – für Demo und kostenlose Testphase in Ordnung.
Fehler beim Abruf führen nicht zum Abbruch: dann fehlen nur die Tage nach der WSV-Vorhersage.
"""

import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime

BASIS = "https://vorhersage.bafg.de/14-Tage-Vorhersage/"
KENNUNG = "Rheinpegel-Alarm (Z&P Commodities)"


@dataclass
class Tageswert:
    tag: date
    mitte: float | None   # 50 % – mittlere Erwartung (Tagesmittel)
    unten: float | None   # 10 %
    oben: float | None    # 90 %  → in 8 von 10 Fällen liegt der Wert zwischen unten und oben


@dataclass
class BfgVorhersage:
    erstellt: date
    tage: dict[date, Tageswert]


def _zahl(s: str) -> float | None:
    s = s.strip()
    return None if not s or s.startswith("---") else float(s.replace(",", "."))


def hole_bfg(datei: str) -> BfgVorhersage | None:
    anfrage = urllib.request.Request(BASIS + datei, headers={"User-Agent": KENNUNG})
    try:
        with urllib.request.urlopen(anfrage, timeout=20) as antwort:
            text = antwort.read().decode("latin-1")
    except (urllib.error.URLError, TimeoutError, OSError):
        return None
    erstellt, spalten, tage = None, None, {}
    for zeile in text.splitlines():
        if zeile.startswith("# Probabilistische"):
            erstellt = datetime.strptime(zeile.split(" vom ")[1][:10], "%Y-%m-%d").date()
        elif zeile.startswith("Datum;"):
            spalten = zeile.strip().split(";")
        elif spalten and zeile[:2].isdigit():
            teile = zeile.strip().split(";")
            tag = datetime.strptime(teile[0][:10], "%d.%m.%Y").date()
            wert = dict(zip(spalten, teile))
            tage[tag] = Tageswert(tag, _zahl(wert["50%"]), _zahl(wert["10%"]), _zahl(wert["90%"]))
    if erstellt is None or not tage:
        return None
    return BfgVorhersage(erstellt, tage)
