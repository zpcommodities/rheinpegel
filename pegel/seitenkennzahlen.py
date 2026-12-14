"""Verdichtete Kennzahlen für die Live-Seite – schreibt kennzahlen.json.

Die Live-Seite wird bei GitHub erzeugt und hat keinen Zugriff auf den Ordner daten/.
Deshalb bekommt sie nur diese kleine Datei mit genau den Werten, die die Seite ohnehin zeigt:
  - je Schwelle: Anzahl Fälle, Median, Spanne, „x von n darüber“ (NR-Folgemonat RELATIV zum
    saisonüblichen Verlauf, aus Modul 3) – keine Kurse, keine Abschlüsse, keine Mengen, keine Namen
  - je Schwelle: wie lange Kaub-Niedrigwasserphasen dauerten (reine Pegeldaten)
Freigegeben von Moritz am 08.12.2026. Die Datei ist auf GitHub öffentlich einsehbar.

Neu erzeugen (z. B. nach einer neuen Modul-3-Auswertung), im Ordner pegel:
    python seitenkennzahlen.py
"""

import csv
import json
import sys
from dataclasses import asdict

from konfig import ORDNER, lade_konfig
from vergleich import _zahl, lade_phasendauer, lade_vergleich

ZIEL = ORDNER / "kennzahlen.json"


def _schwellen(datei) -> list[float]:
    with open(datei, encoding="utf-8-sig", newline="") as f:
        return sorted({_zahl(z.get("Schwelle")) for z in csv.DictReader(f, delimiter=";")} - {None})


def _gerundet(d: dict) -> dict:
    return {k: round(v, 1) if isinstance(v, float) else v for k, v in d.items()}


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    k = lade_konfig(empfaenger=False)
    for datei in (k.vergleich_datei, k.vergleich_phasen_datei):
        if not datei.exists():
            print(f"FEHLER: {datei} fehlt – kennzahlen.json bleibt unverändert.")
            return 1
    daten = {"hinweis": "Nur verdichtete Werte (Median, Anzahl, Spanne, Dauer) – erzeugt mit seitenkennzahlen.py",
             "vergleich": {}, "phasendauer": {}}
    for s in k.vergleich_schwellen:   # nur die Schwellen, die die Seite auch zeigt
        v = lade_vergleich(k.vergleich_datei, s, k.vergleich_handelstage)
        if v:
            daten["vergleich"][f"{s:g}|{k.vergleich_handelstage}"] = _gerundet(asdict(v))
    for s in _schwellen(k.vergleich_phasen_datei):
        d = lade_phasendauer(k.vergleich_phasen_datei, s)
        if d:
            daten["phasendauer"][f"{s:g}"] = _gerundet(asdict(d))
    ZIEL.write_text(json.dumps(daten, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"Gespeichert: {ZIEL}")
    print(f"  Preis-Einordnung für Schwellen: {', '.join(daten['vergleich']) or '–'}")
    print(f"  Phasendauer für Schwellen:      {', '.join(daten['phasendauer']) or '–'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
