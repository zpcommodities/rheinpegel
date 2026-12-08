"""Holt Wasserstände und Vorhersagen von PEGELONLINE (WSV).

Lizenz der Daten: Datenlizenz Deutschland – Zero – Version 2.0 (siehe DATENQUELLEN.md).
Fällt ein Pegel aus, wird das vermerkt – die anderen Pegel werden trotzdem geholt.
"""

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from konfig import Pegel

BASIS = "https://www.pegelonline.wsv.de/webservices/rest-api/v2/stations"
KENNUNG = "Rheinpegel-Alarm (Z&P Commodities)"

# Plausibilitätsgrenzen für ungeprüfte Rohdaten
MAX_SPRUNG_CM = 30          # mehr Änderung zwischen zwei 15-Minuten-Werten gilt als verdächtig
MAX_ALTER_STUNDEN = 3       # ältere Messwerte gelten als veraltet

WOCHENTAGE = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


class AbrufFehler(Exception):
    """PEGELONLINE war nicht erreichbar oder lieferte Unbrauchbares."""


class NichtVorhanden(AbrufFehler):
    """Diese Datenreihe gibt es bei PEGELONLINE nicht (z. B. keine Vorhersage für Maxau)."""


@dataclass
class Vorhersagewert:
    zeit: datetime
    wert: float
    typ: str  # "forecast" = Vorhersage, "estimate" = Abschätzung


@dataclass
class PegelDaten:
    pegel: Pegel
    stand: float | None = None
    zeit: datetime | None = None
    trend_cm_pro_tag: float | None = None
    vorhersage: list[Vorhersagewert] = field(default_factory=list)
    vorhersage_erstellt: datetime | None = None
    fehler: str | None = None
    warnungen: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.fehler is None and self.stand is not None


def _hole_json(url: str, versuche: int = 3):
    anfrage = urllib.request.Request(url, headers={"User-Agent": KENNUNG, "Accept": "application/json"})
    letzter_fehler = None
    for versuch in range(versuche):
        try:
            with urllib.request.urlopen(anfrage, timeout=20) as antwort:
                return json.load(antwort)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                raise NichtVorhanden("Daten bei PEGELONLINE nicht vorhanden (404)")
            letzter_fehler = f"Serverfehler {e.code}"
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            letzter_fehler = f"keine Verbindung ({getattr(e, 'reason', e)})"
        except json.JSONDecodeError:
            letzter_fehler = "unlesbare Antwort"
        if versuch < versuche - 1:
            time.sleep(5)
    raise AbrufFehler(letzter_fehler)


def _zeit(text: str) -> datetime:
    return datetime.fromisoformat(text)


def _hole_messwerte(pd: PegelDaten, trend_stunden: int) -> None:
    werte = _hole_json(f"{BASIS}/{pd.pegel.id}/W/measurements.json?start=PT{trend_stunden + 1}H")
    werte = [(_zeit(w["timestamp"]), float(w["value"])) for w in werte if w.get("value") is not None]
    if not werte:
        raise AbrufFehler("keine aktuellen Messwerte")

    # Ausreißer am Ende verwerfen (ungeprüfte Rohdaten)
    while len(werte) >= 2 and abs(werte[-1][1] - werte[-2][1]) > MAX_SPRUNG_CM:
        pd.warnungen.append(
            f"Messwert {werte[-1][1]:.0f} cm um {werte[-1][0]:%H:%M} wirkt unplausibel und wurde verworfen."
        )
        werte.pop()

    pd.zeit, pd.stand = werte[-1]
    alter = datetime.now(pd.zeit.tzinfo) - pd.zeit
    if alter > timedelta(hours=MAX_ALTER_STUNDEN):
        pd.warnungen.append(f"Letzter Messwert ist {alter.total_seconds() / 3600:.0f} Stunden alt.")

    # Trend: Vergleich mit dem Wert, der am nächsten an "jetzt minus trend_stunden" liegt
    ziel = pd.zeit - timedelta(hours=trend_stunden)
    alt_zeit, alt_wert = min(werte, key=lambda w: abs(w[0] - ziel))
    stunden = (pd.zeit - alt_zeit).total_seconds() / 3600
    if stunden >= trend_stunden / 2:
        pd.trend_cm_pro_tag = (pd.stand - alt_wert) / stunden * 24
    else:
        pd.warnungen.append("Zu wenige Messwerte für eine Trendangabe.")


def _hole_vorhersage(pd: PegelDaten) -> None:
    try:
        werte = _hole_json(f"{BASIS}/{pd.pegel.id}/WV/measurements.json")
    except NichtVorhanden:
        return  # für diesen Pegel gibt es grundsätzlich keine Vorhersage
    except AbrufFehler as e:
        pd.warnungen.append(f"Keine Vorhersage verfügbar: {e}")
        return
    pd.vorhersage = [
        Vorhersagewert(_zeit(w["timestamp"]), float(w["value"]), w.get("type", "forecast"))
        for w in werte
        if w.get("value") is not None
    ]
    if not pd.vorhersage:
        pd.warnungen.append("Vorhersage ist leer.")
        return
    erstellt = werte[0].get("initialized")
    pd.vorhersage_erstellt = _zeit(erstellt) if erstellt else None
    if pd.vorhersage_erstellt and pd.vorhersage_erstellt.date() < datetime.now(pd.vorhersage_erstellt.tzinfo).date():
        pd.warnungen.append(f"Vorhersage ist vom {pd.vorhersage_erstellt:%d.%m.} – die heutige liegt noch nicht vor.")


def hole_messreihe(pegel: Pegel, tage: int = 31) -> dict[datetime, float]:
    """Alle gemessenen Werte der letzten Tage (PEGELONLINE liefert höchstens 31 Tage)."""
    werte = _hole_json(f"{BASIS}/{pegel.id}/W/measurements.json?start=P{min(tage, 31)}D")
    return {_zeit(w["timestamp"]): float(w["value"]) for w in werte if w.get("value") is not None}


def hole_pegel(pegel: Pegel, trend_stunden: int) -> PegelDaten:
    pd = PegelDaten(pegel=pegel)
    try:
        _hole_messwerte(pd, trend_stunden)
    except AbrufFehler as e:
        pd.fehler = f"Wasserstand nicht abrufbar: {e}"
        return pd
    _hole_vorhersage(pd)
    return pd


def hole_alle(pegel_liste: list[Pegel], trend_stunden: int) -> list[PegelDaten]:
    return [hole_pegel(p, trend_stunden) for p in pegel_liste]


def zeige_daten(liste: list[PegelDaten]) -> None:
    namen = {"forecast": "Vorhersage", "estimate": "Abschätzung"}
    for pd in liste:
        print(f"\n== {pd.pegel.name}")
        if not pd.ok:
            print(f"   FEHLER: {pd.fehler}")
            continue
        trend = "–" if pd.trend_cm_pro_tag is None else f"{pd.trend_cm_pro_tag:+.0f} cm/Tag"
        print(f"   Stand:  {pd.stand:.0f} cm  ({pd.zeit:%d.%m. %H:%M} Uhr)   Trend: {trend}")
        if pd.vorhersage:
            erstellt = f"{pd.vorhersage_erstellt:%d.%m. %H:%M}" if pd.vorhersage_erstellt else "?"
            print(f"   Vorhersage (Stand {erstellt} Uhr, Quelle BfG), jeweils 07:00 Uhr:")
            for v in pd.vorhersage:
                if v.zeit.hour == 7 and v.zeit.minute == 0 and v.zeit > pd.zeit:
                    tag = WOCHENTAGE[v.zeit.weekday()]
                    print(f"     {tag} {v.zeit:%d.%m.}  {v.wert:5.0f} cm  ({namen.get(v.typ, v.typ)})")
            tief = min(pd.vorhersage, key=lambda v: v.wert)
            print(f"   Tiefster Wert: {tief.wert:.0f} cm am {tief.zeit:%d.%m. %H:%M} Uhr")
        for w in pd.warnungen:
            print(f"   ! {w}")
