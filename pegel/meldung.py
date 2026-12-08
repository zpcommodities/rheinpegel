"""Bewertet die Pegel (Ampel) und schreibt die Lagemeldung (je Pegel eine Zeile,
gegliedert nach "abschnitt" aus config.toml).

Die Texte zu Fracht und Kahnraum kommen aus [hinweise] in config.toml.
"""

from dataclasses import dataclass
from datetime import datetime

from pegeldaten import WOCHENTAGE, PegelDaten, Vorhersagewert
from konfig import Konfig, Pegel

RANG = {"gruen": 0, "gelb": 1, "rot": 2}
ANZEIGE = {"gruen": "GRÜN", "gelb": "GELB", "rot": "ROT"}
TYP = {"forecast": "Vorhersage", "estimate": "Abschätzung"}


@dataclass
class Bewertung:
    daten: PegelDaten
    ampel_jetzt: str | None = None
    ampel_vorhersage: str | None = None          # schlechteste Farbe in der Vorhersage
    wechsel: Vorhersagewert | None = None        # erster Vorhersagewert in der schlechteren Farbe
    endwert: Vorhersagewert | None = None        # letzter Vorhersagewert


def ampel(wert: float, pegel: Pegel) -> str:
    if wert < pegel.rot_unter:
        return "rot"
    if wert < pegel.gelb_unter:
        return "gelb"
    return "gruen"


def schlechteste(farben) -> str | None:
    farben = [f for f in farben if f]
    return max(farben, key=RANG.get) if farben else None


def bewerte(pd: PegelDaten) -> Bewertung:
    b = Bewertung(daten=pd)
    if not pd.ok:
        return b
    b.ampel_jetzt = ampel(pd.stand, pd.pegel)
    zukunft = [v for v in pd.vorhersage if v.zeit > pd.zeit]
    if not zukunft:
        return b
    b.endwert = zukunft[-1]
    b.ampel_vorhersage = schlechteste(ampel(v.wert, pd.pegel) for v in zukunft)
    if RANG[b.ampel_vorhersage] > RANG[b.ampel_jetzt]:
        b.wechsel = next(v for v in zukunft if ampel(v.wert, pd.pegel) == b.ampel_vorhersage)
    return b


def abladung(wert: float, tabelle: list[tuple[float, float]]) -> float:
    """Mögliche Beladung in % für einen Pegelwert, geradlinig zwischen den Tabellenzeilen."""
    if wert <= tabelle[0][0]:
        return tabelle[0][1]
    for (p1, b1), (p2, b2) in zip(tabelle, tabelle[1:]):
        if wert <= p2:
            return b1 + (b2 - b1) * (wert - p1) / (p2 - p1)
    return tabelle[-1][1]


def abladetiefe(wert: float, pegel: Pegel) -> float | None:
    """Abladetiefe nach Faustregel (Pegel + faustregel_cm) – keine amtliche Fahrrinnentiefe."""
    return None if pegel.faustregel_cm is None else wert + pegel.faustregel_cm


def _abladetiefe_text(b: Bewertung) -> str:
    pd = b.daten
    jetzt = abladetiefe(pd.stand, pd.pegel)
    if jetzt is None:
        return ""
    text = f"Abladetiefe ca. {jetzt:.0f} cm"
    if b.endwert:
        text += f" → {abladetiefe(b.endwert.wert, pd.pegel):.0f} cm"
    return text


def _t(tonnen: float) -> str:
    """Auf 50 t gerundet, mit Tausenderpunkt."""
    return f"{round(tonnen / 50) * 50:,.0f}".replace(",", ".") + " t"


def _ladung(b: Bewertung, konfig: Konfig) -> str:
    """Mögliche Ladung je Schiffstyp aus der Abladetiefe des Bezugspegels (Faustwerte)."""
    pd = b.daten
    jetzt = abladetiefe(pd.stand, pd.pegel)
    text = f"Ladung bei Abladetiefe {pd.pegel.name} ca. {jetzt:.0f} cm: " + ", ".join(
        f"{s.name.split(' (')[0]} ca. {_t(s.tonnen(jetzt))}" for s in konfig.schiffe)
    if b.endwert:
        spaeter = abladetiefe(b.endwert.wert, pd.pegel)
        text += f"; {_tag(b.endwert.zeit)} ({spaeter:.0f} cm): " + " / ".join(
            _t(s.tonnen(spaeter)) for s in konfig.schiffe)
    return text + "."


def _tag(zeit: datetime) -> str:
    return f"{WOCHENTAGE[zeit.weekday()]} {zeit:%d.%m.}"


def _trend(cm_pro_tag: float | None) -> str:
    if cm_pro_tag is None:
        return "Trend unbekannt"
    if abs(cm_pro_tag) < 5:
        return "zuletzt gleichbleibend"
    return f"{'fällt' if cm_pro_tag < 0 else 'steigt'} {abs(cm_pro_tag):.0f} cm/Tag"


def _pegelzeile(b: Bewertung) -> str:
    pd = b.daten
    if not pd.ok:
        return f"{pd.pegel.name}: keine aktuellen Daten ({pd.fehler})"
    zeile = f"{pd.pegel.name} {pd.stand:.0f} cm, {_trend(pd.trend_cm_pro_tag)}"
    if b.endwert:
        zeile += f" → {_tag(b.endwert.zeit)} {b.endwert.wert:.0f} cm"
    else:
        zeile += " (keine Vorhersage)"
    if tiefe := _abladetiefe_text(b):
        zeile += f" · {tiefe}"
    zeile += f" | {ANZEIGE[b.ampel_jetzt]}"
    if b.wechsel:
        zeile += (
            f", {ANZEIGE[b.ampel_vorhersage]} ab {_tag(b.wechsel.zeit)}"
            f" ({TYP.get(b.wechsel.typ, b.wechsel.typ)})"
        )
    return zeile


def _einschaetzung(bewertungen: list[Bewertung], konfig: Konfig) -> str:
    ok = [b for b in bewertungen if b.ampel_jetzt]
    if not ok:
        return "Einschätzung: nicht möglich, es liegen keine Daten vor."
    jetzt = schlechteste(b.ampel_jetzt for b in ok)
    spaeter = schlechteste([jetzt] + [b.ampel_vorhersage for b in ok])

    teile = []
    bezug = next((b for b in ok if b.daten.pegel.name == konfig.abladung_bezugspegel), None)
    if konfig.schiffe and bezug and bezug.daten.pegel.faustregel_cm is not None:
        teile.append(_ladung(bezug, konfig))
    elif konfig.abladung_platzhalter:
        if not any(b.daten.pegel.faustregel_cm is not None for b in ok):
            teile.append("Abladung: [Platzhalter – Tabelle folgt].")
    elif bezug:
        text = f"Abladung ({bezug.daten.pegel.name}) heute ca. {abladung(bezug.daten.stand, konfig.abladung_tabelle):.0f} %"
        if bezug.endwert:
            text += f", {_tag(bezug.endwert.zeit)} ca. {abladung(bezug.endwert.wert, konfig.abladung_tabelle):.0f} %"
        teile.append(text + ".")

    if RANG[spaeter] > RANG[jetzt]:
        erster = min((b.wechsel for b in ok if b.wechsel and b.ampel_vorhersage == spaeter), key=lambda v: v.zeit)
        teile.append(f"Ab {_tag(erster.zeit)} laut Vorhersage: {konfig.hinweise[spaeter]}")
    else:
        teile.append(konfig.hinweise[jetzt])
    return "Einschätzung: " + " ".join(teile)


def _auf_einen_blick(bewertungen: list[Bewertung], konfig: Konfig, seit_text: str,
                     korrektur_cm: float | None) -> list[str]:
    """Bis zu drei Kurzzeilen für Leser, die nur kurz draufschauen."""
    ok = [b for b in bewertungen if b.ampel_jetzt]
    if not ok:
        return []
    zeilen = []
    bezug = next((b for b in ok if b.daten.pegel.name == konfig.abladung_bezugspegel), None)
    if bezug:
        pd = bezug.daten
        z = f"• {pd.pegel.name} {pd.stand:.0f} cm, {_trend(pd.trend_cm_pro_tag)}"
        if bezug.endwert:
            z += f" – laut Vorhersage {_tag(bezug.endwert.zeit)} {bezug.endwert.wert:.0f} cm"
        if (tiefe := abladetiefe(pd.stand, pd.pegel)) is not None:
            z += f"; Abladetiefe ca. {tiefe:.0f} cm"
            if bezug.endwert:
                z += f", {_tag(bezug.endwert.zeit)} ca. {abladetiefe(bezug.endwert.wert, pd.pegel):.0f} cm"
        if seit_text:
            z += f", {seit_text}"
        zeilen.append(z + ".")

    wechsel = sorted((b for b in ok if b.wechsel), key=lambda b: b.wechsel.zeit)
    if not wechsel and all(b.ampel_jetzt == "gruen" for b in ok):
        zeilen.append("• Alle Pegel GRÜN, keine Verschlechterung in Sicht.")
    else:
        anzahl = [f"{sum(b.ampel_jetzt == f for b in ok)}× {ANZEIGE[f]}" for f in ("rot", "gelb", "gruen")
                  if any(b.ampel_jetzt == f for b in ok)]
        z = "• Jetzt " + ", ".join(anzahl)
        if wechsel:
            namen = [f"{b.daten.pegel.name} ab {_tag(b.wechsel.zeit)} {ANZEIGE[b.ampel_vorhersage]}" for b in wechsel[:3]]
            z += "; schlechter laut Vorhersage: " + ", ".join(namen) + (" u. a." if len(wechsel) > 3 else "")
        zeilen.append(z if z.endswith(".") else z + ".")

    if bezug and korrektur_cm is not None and abs(korrektur_cm) >= konfig.korrektur_ab_cm:
        richtung = "nach unten" if korrektur_cm < 0 else "nach oben"
        zeilen.append(f"• Vorhersage {bezug.daten.pegel.name} gegenüber der vorigen um {abs(korrektur_cm):.0f} cm "
                      f"{richtung} korrigiert.")
    return zeilen


def erstelle_meldung(liste: list[PegelDaten], konfig: Konfig, zusatz: list[str] = (),
                     seit_text: str = "", korrektur_cm: float | None = None) -> tuple[str, str, list[Bewertung]]:
    """Gibt (Betreff, Text, Bewertungen) zurück. "zusatz" kommt vor die Quellenzeile.
    "seit_text" (z. B. "seit 12 Tagen unter 100 cm") und "korrektur_cm" (Vorhersagekorrektur des
    Bezugspegels) fließen in den Block "Auf einen Blick" ein."""
    bewertungen = [bewerte(pd) for pd in liste]
    ok = [b for b in bewertungen if b.ampel_jetzt]
    gesamt = schlechteste([b.ampel_jetzt for b in ok] + [b.ampel_vorhersage for b in ok])

    messzeit = max((b.daten.zeit for b in ok), default=None)
    heute = messzeit or datetime.now()
    kopf = f"Rheinpegel-Lage {_tag(heute)}{heute:%Y}"
    if messzeit:
        kopf += f", Messung {messzeit:%H:%M} Uhr"
    if gesamt:
        kopf += f" – Gesamttendenz: {ANZEIGE[gesamt]}"
    else:
        kopf += " – STÖRUNG: keine Daten abrufbar"
    veraltet = sorted({b.daten.vorhersage_erstellt.date() for b in ok if b.daten.vorhersage_erstellt}
                      - {messzeit.date()} if messzeit else set())
    if veraltet:
        kopf += f" (Vorhersage vom {veraltet[0]:%d.%m.})"

    zeilen = [kopf]
    blick = _auf_einen_blick(bewertungen, konfig, seit_text, korrektur_cm)
    if blick:
        zeilen += ["Auf einen Blick:"] + blick
    abschnitt = None
    for b in bewertungen:
        if b.daten.pegel.abschnitt and b.daten.pegel.abschnitt != abschnitt:
            abschnitt = b.daten.pegel.abschnitt
            zeilen.append(f"– {abschnitt} –")
        zeilen.append(_pegelzeile(b))
    zeilen.append(_einschaetzung(bewertungen, konfig))
    zeilen += zusatz
    regeln = [f"{p.name} {p.faustregel_cm:+g} cm" for p in konfig.pegel if p.faustregel_cm is not None]
    if regeln:
        zeilen.append(f"Abladetiefe = Pegel + Faustregel ({', '.join(regeln)}); Planungshilfe, "
                      "keine amtliche Fahrrinnentiefe" + ("; Tonnen = Faustwerte je Schiffstyp." if konfig.schiffe else "."))
    zeilen.append("Quelle: WSV/PEGELONLINE, Vorhersage BfG. Rohdaten, ohne Gewähr.")

    betreff = f"Rheinpegel-Lage {heute:%d.%m.}"
    bezug = next((b for b in ok if b.daten.pegel.name == konfig.abladung_bezugspegel), None)
    if bezug:
        betreff += f": {bezug.daten.pegel.name} {bezug.daten.stand:.0f} cm, {_trend(bezug.daten.trend_cm_pro_tag)}"
    betreff += f" – {ANZEIGE[gesamt]}" if gesamt else " – STÖRUNG, keine Daten"
    return betreff, "\n".join(zeilen), bewertungen
