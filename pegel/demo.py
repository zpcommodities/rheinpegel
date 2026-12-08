"""Demo-Seite für Kunden: aktuelle Pegel, Abladetiefe und Ladung je Schiffstyp,
je Pegel aufklappbar mit Vorhersage (Tabelle + kleines Diagramm). Deutsch und Englisch umschaltbar.

Aufruf (im Ordner pegel):
    python demo.py              erzeugt ausgabe/demo_rheinpegel_JJJJ-MM-TT.html
    python demo.py --oeffnen    und öffnet sie im Browser
    python demo.py --live       Live-Seite für GitHub Pages: web/index.html – ohne DEMO-Band, ohne BfG-Tage 5–7,
                                Kennzahlen aus kennzahlen.json, mit Impressum/Datenschutz und Stand-Warnung

Eine einzige HTML-Datei ohne Internet-Abhängigkeiten – kann per Mail oder WhatsApp
als Datei verschickt werden. Es wird NICHTS verschickt.
Enthält nur öffentliche Pegeldaten und (als Beispiel) verdichtete Werte aus Modul 3 –
keine Namen, keine einzelnen Abschlüsse.
"""

import argparse
import html
import json
import os
import sys
from datetime import datetime, timedelta
from urllib.parse import quote

from konfig import ORDNER, Konfig, lade_konfig
from meldung import Bewertung, abladetiefe, ampel, bewerte, schlechteste
from pegeldaten import AbrufFehler, hole_alle, hole_messreihe
from bfg import BfgVorhersage, hole_bfg
from vergleich import aktuelle_stufe, lade_phasendauer, lade_vergleich, tage_unter

FARBE = {"gruen": "#1f9d55", "gelb": "#d69e2e", "rot": "#c53030"}
# Diagramm und Wochentabelle: gestern + heute + 6 Tage voraus, Werte alle 2 Stunden (wie ELWIS)
TAGE_ZURUECK = 1
TAGE_VORAUS = 6
RASTER_STUNDEN = 2

# Die Seite enthält beide Sprachen; _SP ist die Sprache, in der gerade geschrieben wird.
_SP = "de"
WOCHENTAGE = {"de": ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
              "en": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]}
ANZEIGE = {"de": {"gruen": "GRÜN", "gelb": "GELB", "rot": "ROT"},
           "en": {"gruen": "GREEN", "gelb": "YELLOW", "rot": "RED"}}


# Agrar-Fassung (Standard seit 07.12.2026; alte Fassung mit --alt): für Verlader – Lage, 7-Tage-Ampel, „Was heißt das?“, Dauer;
# Schiffer-Details (Abladetiefe, Tonnen, Faustregeln) weiter unten bzw. zugeklappt.
_AGRAR = False
# Live-Seite (GitHub Pages, ab 12/2026): ohne BfG-Tendenz (Lizenz offen), Stand-Warnung, Impressum/Datenschutz
_LIVE = False
IMPRESSUM = "https://www.zpcom.de/impressum.html"
STAND_WARNUNG_STUNDEN = 3
AGRAR_PEGEL = ["Kaub", "Koblenz", "Duisburg-Ruhrort", "Emmerich"]
KONTAKT = "Moritz Krahl · Z&amp;P Commodities · <a href=\"mailto:mk@zpcom.de\">mk@zpcom.de</a>"
BEDEUTUNG = {
    "gruen": ("Keine Einschränkungen: Binnenschiffe können voll laden, Lieferungen per Schiff laufen normal.",
              "No restrictions: barges can load fully, deliveries by barge run normally."),
    "gelb": ("Eingeschränkt: Schiffe laden weniger, Schiffsraum wird knapper und Frachten ziehen meist an.",
             "Restricted: barges load less, barge space gets tighter and freight rates usually rise."),
    "rot": ("Starkes Niedrigwasser: Schiffe fahren nur teilbeladen, je Partie werden mehr Schiffe gebraucht. "
            "Frachten steigen deutlich, Verzögerungen bei Lieferungen per Schiff sind möglich.",
            "Severe low water: barges sail only part-loaded and more barges are needed per lot. "
            "Freight rates rise sharply, delays to deliveries by barge are possible."),
}


def tx(de: str, en: str) -> str:
    return de if _SP == "de" else en


def typ_name(typ: str) -> str:
    return tx("Vorhersage", "Forecast") if typ == "forecast" else tx("Abschätzung", "Estimate")


def _e(text) -> str:
    return html.escape(str(text))


def _t(tonnen: float) -> str:
    s = f"{round(tonnen / 50) * 50:,.0f}"
    return (s.replace(",", ".") if _SP == "de" else s) + " t"


def _datum(zeit) -> str:
    return f"{zeit:%d.%m.}" if _SP == "de" else f"{zeit:%d/%m}"


def _tag(zeit: datetime) -> str:
    return f"{WOCHENTAGE[_SP][zeit.weekday()]} {_datum(zeit)}"


def _trend(cm: float | None) -> str:
    if cm is None:
        return ""
    if abs(cm) < 5:
        return tx("→ gleichbleibend", "→ steady")
    if cm < 0:
        return tx(f"↘ fällt {abs(cm):.0f} cm/Tag", f"↘ falling {abs(cm):.0f} cm/day")
    return tx(f"↗ steigt {cm:.0f} cm/Tag", f"↗ rising {cm:.0f} cm/day")


# Abladetiefe und Tonnen werden im Browser neu gerechnet, wenn der Nutzer Faustregel oder Schiffsdaten
# ändert. Dafür trägt jede solche Zahl den Pegelwert (data-w) und den Pegelnamen (data-p).
def _at(w: float, p) -> str:
    t = abladetiefe(w, p)
    return f'<span class="at" data-p="{_e(p.name)}" data-w="{w:g}">{"–" if t is None else f"{t:.0f}"}</span>'


def _to(w: float, p, i: int, sch) -> str:
    t = abladetiefe(w, p)
    return (f'<span class="to" data-p="{_e(p.name)}" data-w="{w:g}" data-s="{i}">'
            f'{"–" if t is None else _t(sch.tonnen(t))}</span>')


def _nur_fr(p) -> str:
    """Attribute für Teile, die nur mit Faustregel sichtbar sind."""
    return f' data-fr="{_e(p.name)}"' + (' style="display:none"' if p.faustregel_cm is None else "")


def _fr_feld(p) -> str:
    wert = "" if p.faustregel_cm is None else f"{p.faustregel_cm:g}"
    return (f'<input type="number" step="5" inputmode="numeric" class="fr-in" data-p="{_e(p.name)}" value="{wert}" '
            f'placeholder="?" aria-label="{tx("Faustregel", "Rule of thumb")} {_e(p.name)} in cm">')


def _std(p) -> str:
    return "–" if p.faustregel_cm is None else f"{p.faustregel_cm:+g}"


def _schiff_kurz(sch) -> str:
    """'135-m-Schiff (4.000 t)' → '135-m-Schiff' bzw. '135 m vessel'."""
    laenge = sch.name.split("-m")[0]
    return tx(sch.name.split(" (")[0], f"{laenge} m vessel")


def _farbklasse(w: float, p) -> str:
    return " r" if w < p.rot_unter else " g" if w < p.gelb_unter else ""


def _wochentabelle(b: Bewertung, k: Konfig, verlauf: dict, bfg: BfgVorhersage | None) -> str:
    """Tabelle wie bei ELWIS: Tage als Spalten (gestern … +6), Uhrzeiten als Zeilen (2-h-Raster).
    Gemessen bis jetzt, danach WSV-Vorhersage/Abschätzung; Tage danach als BfG-Tendenz (Tagesmittel).
    Unten je Tag: tiefster Wert, Abladetiefe und Ladung je Schiffstyp."""
    pd, p = b.daten, b.daten.pegel
    heute = pd.zeit.date()
    tage = [heute + timedelta(days=i) for i in range(-TAGE_ZURUECK, TAGE_VORAUS + 1)]
    stunden = list(range(1, 24, RASTER_STUNDEN))
    # Schlüssel (Tag, Stunde) in Ortszeit der Daten – so passt es auch über die Zeitumstellung
    mess = {(z.date(), z.hour): w for z, w in verlauf.items() if z.minute == 0 and z <= pd.zeit}
    mess[(pd.zeit.date(), pd.zeit.hour)] = mess.get((pd.zeit.date(), pd.zeit.hour), pd.stand)
    vorh = {(v.zeit.date(), v.zeit.hour): v for v in pd.vorhersage if v.zeit > pd.zeit and v.zeit.minute == 0}

    spalten = []  # je Tag: Liste der Zellen (oder None) + ggf. zusammengefasste Zelle ab Zeile x
    for d in tage:
        zellen, typen = [], set()
        for h in stunden:
            if (d, h) in mess and (d, h) <= (pd.zeit.date(), pd.zeit.hour):
                zellen.append((mess[(d, h)], "m"))
                typen.add("gemessen")
            elif (d, h) in vorh:
                v = vorh[(d, h)]
                zellen.append((v.wert, "v" if v.typ == "forecast" else "a"))
                typen.add("vorhersage" if v.typ == "forecast" else "abschaetzung")
            else:
                zellen.append(None)
        belegt = [i for i, z in enumerate(zellen) if z]
        ab = (belegt[-1] + 1) if belegt else 0
        tendenz = bfg.tage.get(d) if bfg and d > heute else None
        if tendenz and tendenz.mitte is not None and len(stunden) - ab >= 3:
            block = ("t", ab, tendenz)
            typen.add("tendenz")
        elif d > heute and not belegt:
            block = ("leer", 0, None)
        else:
            block = None
        werte = [z[0] for z in zellen if z] + ([tendenz.mitte] if block and block[0] == "t" else [])
        spalten.append(dict(tag=d, zellen=zellen, block=block, typen=typen,
                            tief=min(werte) if werte else None, nur_tendenz=bool(block and block[0] == "t" and not belegt)))

    kurz = {"gemessen": tx("gemessen", "measured"), "vorhersage": tx("Vorhers.", "forecast"),
            "abschaetzung": tx("Abschätz.", "estimate"), "tendenz": tx("Tendenz", "outlook")}
    kopf = f"<tr><th>{tx('Uhr', 'Time')}</th>" + "".join(
        f"<th{' class=heute' if s['tag'] == heute else ''}>"
        f"{tx('heute', 'today') if s['tag'] == heute else WOCHENTAGE[_SP][s['tag'].weekday()]}"
        f"<br>{_datum(s['tag'])}<br><span class='klein'>"
        f"{'<br>'.join(kurz[t] for t in kurz if t in s['typen']) or '–'}</span></th>" for s in spalten) + "</tr>"

    zeilen = []
    for r, h in enumerate(stunden):
        z = [f"<td>{h:02d}:00</td>"]
        for s in spalten:
            art, ab, t = s["block"] or (None, None, None)
            if art and r >= ab:
                if r == ab:
                    hoehe = len(stunden) - ab
                    if art == "t":
                        z.append(f'<td rowspan="{hoehe}" class="tend{_farbklasse(t.mitte, p)}">'
                                 f'{tx("Tendenz<br>Tagesmittel", "Outlook<br>daily mean")}<br>'
                                 f'<b>{t.mitte:.0f}</b><br><span class="klein">{t.unten:.0f}–{t.oben:.0f}</span></td>')
                    else:
                        z.append(f'<td rowspan="{hoehe}" class="tend klein">{tx("keine<br>Vorhersage", "no<br>forecast")}</td>')
                continue
            zelle = s["zellen"][r]
            if zelle is None:
                z.append("<td class='klein'>–</td>")
            else:
                w, typ = zelle
                z.append(f"<td class='{typ}{_farbklasse(w, p)}'>{w:.0f}</td>")
        zeilen.append("<tr>" + "".join(z) + "</tr>")

    fuss = [f"<tr class='fuss'><td>{tx('tiefster', 'lowest')}</td>" + "".join(
        f"<td>{'~' if s['nur_tendenz'] else ''}{s['tief']:.0f}</td>" if s["tief"] is not None else "<td>–</td>"
        for s in spalten) + "</tr>"]
    fuss.append(f"<tr class='fuss'{_nur_fr(p)}><td>{tx('Ablade&shy;tiefe', 'Draught')}</td>" + "".join(
        f"<td>{_at(s['tief'], p)}</td>" if s["tief"] is not None else "<td>–</td>" for s in spalten) + "</tr>")
    for i, sch in enumerate(k.schiffe):
        fuss.append(f"<tr class='fuss'{_nur_fr(p)}><td>{_e(sch.name.split('-m')[0])} m</td>" + "".join(
            f"<td>{_to(s['tief'], p, i, sch)}</td>" if s["tief"] is not None else "<td>–</td>" for s in spalten) + "</tr>")
    return f'<div class="tab"><table class="woche">{kopf}{"".join(zeilen)}{"".join(fuss)}</table></div>'


def _diagramm(b: Bewertung, verlauf: dict, bfg: BfgVorhersage | None) -> str:
    """Verlauf über denselben Zeitraum wie die Tabelle: gemessen (Linie mit Fläche), WSV-Vorhersage
    (gestrichelt), Abschätzung (heller), BfG-Tendenz (Band 10–90 % mit Mittellinie).
    Hintergrund: gelbe und rote Zone unter den Schwellen. Maus/Finger zeigt den genauen Wert."""
    pd, p = b.daten, b.daten.pegel
    heute = pd.zeit.date()
    tz = pd.zeit.tzinfo
    start = datetime.combine(heute - timedelta(days=TAGE_ZURUECK), datetime.min.time(), tz)
    # Messwerte stündlich (ruhigere Linie), dazu der aktuelle Wert
    gemessen = sorted((z, w) for z, w in verlauf.items() if z >= start and z.minute == 0 and z < pd.zeit)
    gemessen.append((pd.zeit, pd.stand))
    vorh = [v for v in pd.vorhersage if v.zeit > pd.zeit]
    fc = [(v.zeit, v.wert) for v in vorh if v.typ == "forecast"]
    ab = [(v.zeit, v.wert) for v in vorh if v.typ != "forecast"]
    letzte_vorh = vorh[-1].zeit if vorh else pd.zeit
    # BfG-Tendenz für die Tage nach der WSV-Vorhersage, Punkt jeweils 12:00 Uhr
    band = []
    if bfg:
        for i in range(1, TAGE_VORAUS + 1):
            d = heute + timedelta(days=i)
            t = bfg.tage.get(d)
            mittag = datetime.combine(d, datetime.min.time(), tz) + timedelta(hours=12)
            if t and t.mitte is not None and t.unten is not None and t.oben is not None and mittag > letzte_vorh:
                band.append((mittag, t))
    if len(gemessen) + len(vorh) < 2:
        return ""
    if band:
        ende = band[-1][0] + timedelta(hours=12)
    else:
        ende = max(letzte_vorh, pd.zeit + timedelta(hours=12))

    werte = ([w for _, w in gemessen] + [v.wert for v in vorh] + [t.unten for _, t in band] + [t.oben for _, t in band]
             + [p.gelb_unter, p.rot_unter])
    spanne = max(werte) - min(werte)
    schritt = 10 if spanne < 60 else 20 if spanne < 150 else 50
    lo = (min(werte) - 5) // schritt * schritt
    hi = -((-(max(werte) + 5)) // schritt) * schritt
    B, H, L, R, O, U = 400, 240, 30, 8, 16, 34
    unten = H - U

    def x(z):
        return L + (z - start).total_seconds() / (ende - start).total_seconds() * (B - L - R)

    def y(w):
        return O + (hi - w) / (hi - lo) * (unten - O)

    def pfad(pkt):
        return " ".join(f"{x(z):.1f},{y(w):.1f}" for z, w in pkt)

    def info(z, w, zeile1, zusatz=""):
        # [x, y, Zeile 1, Pegelwert, Zusatz] – Zeile 2 mit Abladetiefe baut das Skript (Faustregel einstellbar)
        return [round(x(z), 1), round(y(w), 1), zeile1, round(w, 1), zusatz]
    daten = ([info(z, w, f"{_tag(z)} {z:%H:%M} · {tx('gemessen', 'measured')}") for z, w in gemessen]
             + [info(v.zeit, v.wert, f"{_tag(v.zeit)} {v.zeit:%H:%M} · {typ_name(v.typ)}") for v in vorh]
             + [info(z, t.mitte, f"{_tag(z)} · {tx('Tendenz (Tagesmittel)', 'Outlook (daily mean)')}",
                     f" ({t.unten:.0f}–{t.oben:.0f})") for z, t in band])

    gid = f"fl-{_e(p.id)}-{_SP}"
    teile = [f'<svg viewBox="0 0 {B} {H}" role="img" aria-label="{tx("Verlauf", "Chart")} {_e(p.name)}" '
             f'data-pegel="{_e(p.name)}" data-p="{_e(json.dumps(daten, ensure_ascii=False, separators=(",", ":")))}">',
             f'<defs><linearGradient id="{gid}" x1="0" x2="0" y1="0" y2="1">'
             f'<stop offset="0" class="fl0"/><stop offset="1" class="fl1"/></linearGradient></defs>']
    # Zonen unter den Schwellen
    breite = B - L - R
    y_gelb, y_rot = min(max(y(p.gelb_unter), O), unten), min(max(y(p.rot_unter), O), unten)
    teile.append(f'<rect x="{L}" y="{y_gelb:.1f}" width="{breite}" height="{y_rot - y_gelb:.1f}" class="zone-g"/>'
                 f'<rect x="{L}" y="{y_rot:.1f}" width="{breite}" height="{unten - y_rot:.1f}" class="zone-r"/>')
    # Waagrechtes Raster mit runden Werten
    w = lo
    while w <= hi:
        teile.append(f'<line x1="{L}" x2="{B - R}" y1="{y(w):.1f}" y2="{y(w):.1f}" class="gr"/>'
                     f'<text x="{L - 5}" y="{y(w) + 4:.1f}" text-anchor="end" class="ax">{w:.0f}</text>')
        w += schritt
    # Schwellen
    for wert, art, name in ((p.gelb_unter, "g", tx("gelb", "yellow")), (p.rot_unter, "r", tx("rot", "red"))):
        if lo <= wert <= hi:
            teile.append(f'<line x1="{L}" x2="{B - R}" y1="{y(wert):.1f}" y2="{y(wert):.1f}" class="sw-{art}"/>'
                         f'<text x="{B - R - 3}" y="{y(wert) - 4:.1f}" text-anchor="end" class="swt-{art}">{name} {wert:g}</text>')
    # Tage: Trennlinie um Mitternacht, Beschriftung mittig
    tag = start
    while tag < ende:
        naechster = tag + timedelta(days=1)
        if tag > start:
            teile.append(f'<line x1="{x(tag):.1f}" x2="{x(tag):.1f}" y1="{O}" y2="{unten}" class="tg"/>')
        mitte = x(tag + (min(naechster, ende) - tag) / 2)
        if min(naechster, ende) - tag >= timedelta(hours=14):
            heute_k = " heute" if tag.date() == heute else ""
            teile.append(f'<text x="{mitte:.1f}" y="{unten + 13}" text-anchor="middle" class="tw{heute_k}">'
                         f'{WOCHENTAGE[_SP][tag.weekday()]}</text>'
                         f'<text x="{mitte:.1f}" y="{unten + 27}" text-anchor="middle" class="ax">{_datum(tag)}</text>')
        tag = naechster
    # Tendenz-Band
    if band:
        anfang = (vorh[-1].zeit, vorh[-1].wert) if vorh else (pd.zeit, pd.stand)
        oben = [anfang] + [(z, t.oben) for z, t in band]
        unten_l = [(z, t.unten) for z, t in reversed(band)] + [anfang]
        teile.append(f'<polygon points="{pfad(oben + unten_l)}" class="band"/>'
                     f'<polyline points="{pfad([anfang] + [(z, t.mitte) for z, t in band])}" class="tend"/>')
    # Messung mit Fläche
    teile.append(f'<polygon points="{pfad(gemessen + [(gemessen[-1][0], lo), (gemessen[0][0], lo)])}" '
                 f'fill="url(#{gid})"/>'
                 f'<polyline points="{pfad(gemessen)}" class="mess"/>')
    if fc:
        teile.append(f'<polyline points="{pfad([(pd.zeit, pd.stand)] + fc)}" class="vorh"/>')
    if ab:
        teile.append(f'<polyline points="{pfad([fc[-1] if fc else (pd.zeit, pd.stand)] + ab)}" class="absch"/>')
    # Jetzt
    teile.append(f'<line x1="{x(pd.zeit):.1f}" x2="{x(pd.zeit):.1f}" y1="{O - 4}" y2="{unten}" class="jetzt"/>'
                 f'<text x="{x(pd.zeit):.1f}" y="{O - 5}" text-anchor="middle" class="jt">{tx("jetzt", "now")}</text>'
                 f'<circle cx="{x(pd.zeit):.1f}" cy="{y(pd.stand):.1f}" r="4.5" class="punkt"/>')
    teile.append(f'<g class="zeiger" style="display:none"><line y1="{O}" y2="{unten}" class="zl"/>'
                 f'<circle r="4" class="zp"/><rect rx="4" class="zb"/><text class="zt"><tspan/><tspan/></text></g>'
                 f'<rect x="{L}" y="0" width="{breite}" height="{H}" fill="transparent" class="fang"/>')
    teile.append("</svg>")
    return "".join(teile)


def _ampel(farbe: str | None) -> str:
    if not farbe:
        return ""
    return f'<span class="ampel" style="background:{FARBE[farbe]}">{ANZEIGE[_SP][farbe]}</span>'


def _pegelkarte(b: Bewertung, k: Konfig, verlauf: dict, bfg: BfgVorhersage | None, offen: bool) -> str:
    pd = b.daten
    if not pd.ok:
        return (f'<div class="karte"><div class="kopf"><b>{_e(pd.pegel.name)}</b>'
                f'<span class="klein">{tx("keine aktuellen Daten", "no current data")}</span></div></div>')
    rechts = "" if _AGRAR else \
        f'<span class="tiefe"{_nur_fr(pd.pegel)}>{tx("Abladetiefe", "Draught")} ~{_at(pd.stand, pd.pegel)} cm</span>'
    kopf = (f'<summary><span class="name">{_e(pd.pegel.name)}</span>'
            f'<span class="stand">{pd.stand:.0f} cm</span>'
            f'<span class="trend">{_e(_trend(pd.trend_cm_pro_tag))}</span>{rechts}{_ampel(b.ampel_jetzt)}</summary>')

    inhalt = []
    if b.wechsel:
        inhalt.append(f'<p class="hinweis">{tx("Laut", "According to")} {typ_name(b.wechsel.typ)} '
                      f'{tx("ab", "from")} {_tag(b.wechsel.zeit)} {_ampel(b.ampel_vorhersage)}</p>')
    inhalt.append(_diagramm(b, verlauf, bfg))
    if not pd.vorhersage:
        inhalt.append(f'<p class="klein">{tx("Für diesen Pegel veröffentlichen WSV und BfG keine Vorhersage – nur Messwerte.", "No forecast is published for this gauge – measurements only.")}</p>')
    inhalt.append(_wochentabelle(b, k, verlauf, bfg))
    inhalt.append(f'<p class="klein fr">{tx("Faustregel", "Rule of thumb")} {_e(pd.pegel.name)}: '
                  f'{tx("Abladetiefe = Pegel", "draught = gauge")} {_fr_feld(pd.pegel)} cm '
                  f'<span class="std">(Standard {_std(pd.pegel)})</span></p>')
    return f'<details class="karte"{" open" if offen else ""}>{kopf}<div class="inhalt">{"".join(inhalt)}</div></details>'


def _tageswerte(b: Bewertung, verlauf: dict, bfg: BfgVorhersage | None) -> list[tuple]:
    """Je Tag (heute … +6): (Tag, tiefster Wert, Art) – Art m = gemessen/Vorhersage, t = BfG-Tendenz."""
    pd = b.daten
    heute = pd.zeit.date()
    werte = []
    for i in range(TAGE_VORAUS + 1):
        d = heute + timedelta(days=i)
        tag = [v.wert for v in pd.vorhersage if v.zeit.date() == d and v.zeit > pd.zeit]
        if i == 0:
            tag += [w for z, w in verlauf.items() if z.date() == d and z <= pd.zeit] + [pd.stand]
        if tag:
            werte.append((d, min(tag), "m"))
        elif bfg and bfg.tage.get(d) and bfg.tage[d].mitte is not None:
            werte.append((d, bfg.tage[d].mitte, "t"))
        else:
            werte.append((d, None, None))
    return werte


def _ampel7(ok, verlaeufe: dict, bfgs: dict) -> str:
    """Kleine Übersicht: je Pegel und Tag ein farbiges Feld mit dem tiefsten Wert des Tages."""
    zeilen, kopf = [], None
    for b in ok:
        p = b.daten.pegel
        if p.name not in AGRAR_PEGEL:
            continue
        werte = _tageswerte(b, verlaeufe.get(p.name, {}), bfgs.get(p.name))
        if kopf is None:
            kopf = "<tr><th></th>" + "".join(
                f"<th>{tx('heute', 'today') if i == 0 else WOCHENTAGE[_SP][d.weekday()]}</th>"
                for i, (d, _, _) in enumerate(werte)) + "</tr>"
        zellen = "".join(
            "<td><span class='a7 leer'>–</span></td>" if w is None else
            f"<td><span class='a7 a7-{ampel(w, p)}{' a7-t' if art == 't' else ''}' "
            f"title='{_tag(d)}: {w:.0f} cm'>{'~' if art == 't' else ''}{w:.0f}</span></td>"
            for d, w, art in werte)
        zeilen.append(f"<tr><td class='a7-name'>{_e(p.name.replace('Duisburg-', ''))}</td>{zellen}</tr>")
    if not zeilen:
        return ""
    n = TAGE_VORAUS + 1
    hinweis = (tx("Tiefster Wert je Tag in cm, Farbe = Ampel des Pegels. Ab Tag 3 Abschätzung, unsicherer.",
                  "Lowest level per day in cm, colour = gauge status. From day 3 an estimate, less certain.") if not bfgs else
               tx("Tiefster Wert je Tag in cm, Farbe = Ampel des Pegels. ~ = Tendenz (Tage 5–7, unsicherer).",
                  "Lowest level per day in cm, colour = gauge status. ~ = outlook (days 5–7, less certain)."))
    return (f"<section class='sieben'><h2>{tx(f'Die nächsten {n} Tage', f'The next {n} days')}</h2>"
            f"<div class='tab'><table class='a7-tab'>{kopf}{''.join(zeilen)}</table></div>"
            f"<p class='klein'>{hinweis}</p></section>")


def _lage_agrar(k: Konfig, bezug: Bewertung | None, kaub_reihe: dict) -> str:
    """Lage in einem Satz, „Was heißt das?“ und „Wie lange dauert das?“ für den Bezugspegel (Kaub)."""
    if not bezug:
        return ""
    pd, p = bezug.daten, bezug.daten.pegel
    farbe = schlechteste([bezug.ampel_jetzt, bezug.ampel_vorhersage])
    stufe_name = {"gruen": tx("Normaler Wasserstand", "Normal water level"),
                  "gelb": tx("Niedriger Wasserstand", "Low water level"),
                  "rot": tx("Niedrigwasser", "Low water")}[bezug.ampel_jetzt]
    satz = f"<b>{stufe_name}:</b> {p.name} {pd.stand:.0f} cm ({_e(_trend(pd.trend_cm_pro_tag))})"
    if bezug.endwert:
        satz += f" – {tx('laut Vorhersage', 'forecast')} {_tag(bezug.endwert.zeit)} <b>{bezug.endwert.wert:.0f} cm</b>"
    satz += "."
    teile = [f"<p class='lage-satz'>{satz} {_ampel(bezug.ampel_jetzt)}</p>",
             f"<h3>{tx('Was heißt das?', 'What does this mean?')}</h3>"
             f"<p>{tx(*BEDEUTUNG[farbe])}</p>"]
    if bezug.ampel_vorhersage and bezug.ampel_vorhersage != bezug.ampel_jetzt and bezug.wechsel:
        teile.append(f"<p class='klein'>{tx('Laut Vorhersage ab', 'Forecast from')} {_tag(bezug.wechsel.zeit)} "
                     f"{ANZEIGE[_SP][bezug.ampel_vorhersage]}.</p>")
    stufe = aktuelle_stufe(pd, [p.gelb_unter, p.rot_unter] + k.vergleich_schwellen)
    if stufe is not None and kaub_reihe and k.vergleich_phasen_datei:
        tage, mind = tage_unter(kaub_reihe, stufe, pd.zeit.date())
        d = lade_phasendauer(k.vergleich_phasen_datei, stufe)
        zeile = tx(f"{p.name} liegt seit {'über ' if mind else ''}{tage} {'Tag' if tage == 1 else 'Tagen'} unter {stufe:.0f} cm.",
                   f"{p.name} has been below {stufe:.0f} cm for {'more than ' if mind else ''}{tage} day{'s' if tage != 1 else ''}.")
        if d:
            seit = min(d.seit, k.vergleich_phasen_ab)
            zeile += " " + tx(
                f"Seit {seit} gab es {d.anzahl} solche Phasen (mindestens 5 Tage); meist dauerten sie "
                f"{d.von:.0f} bis {d.bis:.0f} Tage (Median {d.median:.0f}, längste {d.laengste} Tage, {d.laengste_jahr}).",
                f"Since {seit} there were {d.anzahl} such phases (at least 5 days); most lasted "
                f"{d.von:.0f} to {d.bis:.0f} days (median {d.median:.0f}, longest {d.laengste} days, {d.laengste_jahr}).")
        teile.append(f"<h3>{tx('Wie lange dauert so etwas?', 'How long does this usually last?')}</h3><p>{zeile}</p>")
    teile.append(_preis_einordnung(k, bezug))
    return f"<section class='blick lage'>{''.join(teile)}</section>"


def _preis_einordnung(k: Konfig, bezug: Bewertung) -> str:
    """NR-Folgemonat in früheren Niedrigwasserphasen (Modul 3) – nur verdichtete Werte, freigegeben von Moritz
    am 07.12.2026 für die Agrar-Seite. Nur wenn Kaub jetzt oder laut Vorhersage unter einer Vergleichsschwelle liegt."""
    if not (k.vergleich_aktiv and k.vergleich_datei):
        return ""
    pd = bezug.daten
    tiefster = min([pd.stand] + [v.wert for v in pd.vorhersage if v.zeit > pd.zeit])
    passend = [s for s in sorted(k.vergleich_schwellen) if tiefster < s]
    if not passend:
        return ""
    schwelle = passend[0]
    v = lade_vergleich(k.vergleich_datei, schwelle, k.vergleich_handelstage)
    if v is None:
        return ""
    wochen = round(k.vergleich_handelstage / 5)
    richtung = tx("über", "above") if v.median >= 0 else tx("unter", "below")
    text = tx(
        f"In früheren Phasen mit {pd.pegel.name} unter {schwelle:.0f} cm (n={v.faelle} seit {v.seit}) lag der "
        f"NR-Rapsschrot-Folgemonat {wochen} Wochen nach Beginn im Median <b>{abs(v.median):.0f} €/t {richtung}</b> "
        f"dem saisonüblichen Verlauf – in {v.ueber} von {v.faelle} Fällen darüber, Spanne {v.minimum:+.0f} bis "
        f"{v.maximum:+.0f} €/t.",
        f"In earlier phases with {pd.pegel.name} below {schwelle:.0f} cm (n={v.faelle} since {v.seit}) the NR rapeseed "
        f"meal next-month price was a median of <b>€{abs(v.median):.0f}/t {richtung}</b> its usual seasonal path "
        f"{wochen} weeks after the start – above in {v.ueber} of {v.faelle} cases, range {v.minimum:+.0f} to "
        f"{v.maximum:+.0f} €/t.")
    hinweis = tx("Grundlage: Z&amp;P-Briefkurse NR seit 2016. Kleine Fallzahl – Muster der Vergangenheit, keine Prognose.",
                 "Based on Z&amp;P NR offer prices since 2016. Small sample – a pattern of the past, not a forecast.")
    return (f"<h3>{tx('Und die Rapsschrot-Preise?', 'And rapeseed meal prices?')}</h3>"
            f"<p>{text}</p><p class='klein'>{hinweis}</p>")


def _alarmbox(k: Konfig) -> str:
    """Box „Pegel-Alarm per Mail“: Der Knopf öffnet eine vorbereitete Mail an Moritz (Anmeldung von Hand)."""
    adresse = str(k.abos.get("anmelde_adresse", ""))
    pegel = ", ".join(p.name for p in k.pegel)
    betreff = tx("Pegel-Alarm anfordern", "Request water level alert")
    text = tx(f"Bitte richten Sie mir den Pegel-Alarm ein.\n\n"
              f"Pegel ({pegel}): Kaub\n"
              f"Melden, wenn unter (cm): 100\n"
              f"Auslöser (gemessen / Vorhersage / beides): beides\n"
              f"Sprache (Deutsch / English): Deutsch\n"
              f"Name / Firma: \n\n"
              f"Weitere Pegel einfach als weitere Zeilen ergänzen.\n\n"
              f"Ich bin einverstanden, dass Z&P Commodities meine Mailadresse für diesen Pegel-Alarm speichert. "
              f"Abmeldung jederzeit per Antwort auf eine Alarm-Mail.",
              f"Please set up the water level alert for me.\n\n"
              f"Gauge ({pegel}): Kaub\n"
              f"Alert when below (cm): 100\n"
              f"Trigger (measured / forecast / both): both\n"
              f"Language (Deutsch / English): English\n"
              f"Name / company: \n\n"
              f"For more gauges simply add further lines.\n\n"
              f"I agree that Z&P Commodities stores my e-mail address for this water level alert. "
              f"Unsubscribe at any time by replying to an alert e-mail.")
    if "@" in adresse:
        knopf = (f'<a class="knopf" href="mailto:{_e(adresse)}?subject={quote(betreff)}&amp;body={quote(text)}">'
                 f'{tx("Alarm per Mail anfordern", "Request alert by e-mail")}</a>')
    else:
        knopf = f'<span class="klein">{tx("(Anmeldung startet in Kürze)", "(sign-up opens shortly)")}</span>'
    return f"""<section class="alarm"><h2>{tx("Pegel-Alarm per Mail", "Water level alert by e-mail")}</h2>
<p>{tx("Kostenlos: Wir schicken Ihnen eine Mail, sobald ein Pegel Ihrer Wahl unter Ihre Schwelle fällt – gemessen oder schon laut Vorhersage.",
       "Free of charge: we send you an e-mail as soon as a gauge of your choice falls below your threshold – measured or already in the forecast.")}</p>
<p>{knopf}</p>
{f'<p>{tx("Oder einfach eine Mail an", "Or simply send an e-mail to")} <b class="adresse">{_e(adresse)}</b> {tx("mit Pegel und Schwelle, z. B. „Kaub unter 100 cm“.", "with gauge and threshold, e.g. “Kaub below 100 cm”.")}</p>' if "@" in adresse else ""}
<p class="klein">{tx("Der Knopf öffnet eine vorbereitete Mail – Pegel und Schwelle einfach anpassen. " if "@" in adresse else "", "The button opens a prepared e-mail – just adjust gauge and threshold. " if "@" in adresse else "")}{tx("Ihre Adresse nutzen wir nur für diesen Alarm; abmelden jederzeit per Antwort auf eine Alarm-Mail. Ohne Gewähr.",
                     "We use your address only for this alert; unsubscribe at any time by replying to an alert e-mail. No liability.")}</p>
</section>"""


def _rechtliches() -> str:
    """Impressum (Verweis auf zpcom.de) und kurzer Datenschutz-Hinweis – Entwurf, von Moritz prüfen lassen."""
    impressum = f'<a href="{IMPRESSUM}">{tx("Impressum", "Legal notice")}</a>'
    dse = f'<a href="https://www.zpcom.de/datenschutz.html">{tx("Datenschutzerklärung", "privacy policy")}</a>'
    github = ('<a href="https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement">'
              f'{tx("Datenschutzerklärung von GitHub", "GitHub privacy statement")}</a>')
    text = tx(
        f"Diese Seite wird bei GitHub (GitHub Inc., USA, ein Unternehmen von Microsoft) gespeichert und ausgeliefert. "
        f"Beim Aufruf verarbeitet GitHub technisch notwendige Zugriffsdaten wie Ihre IP-Adresse, u. a. für den sicheren "
        f"Betrieb ({github}). Die Seite setzt keine Cookies und nutzt keine Analyse- oder Werbedienste; Sprache und "
        f"Einstellungen werden nur in Ihrem Browser gespeichert. Fordern Sie den Pegel-Alarm per Mail an, speichern wir "
        f"Ihre Mailadresse und Angaben nur für diesen Alarm, bis Sie sich abmelden. Verantwortlich und Ihre Rechte: "
        f"{impressum} und {dse} von Z&amp;P Commodities.",
        f"This page is stored and delivered by GitHub (GitHub Inc., USA, a Microsoft company). When you open it, GitHub "
        f"processes technically necessary access data such as your IP address, e.g. for secure operation ({github}). "
        f"The page sets no cookies and uses no analytics or advertising services; language and settings are stored in "
        f"your browser only. If you request the water level alert by e-mail, we store your address and details only for "
        f"this alert until you unsubscribe. Controller and your rights: {impressum} and {dse} of Z&amp;P Commodities.")
    return (f'<div class="recht">{impressum} · <details class="dsk"><summary>{tx("Datenschutz", "Privacy")}</summary>'
            f'<p>{text}</p></details></div>')


def _seite(k: Konfig, bew, ok, verlaeufe, bfgs, bfg_stand, messzeit, gesamt, bezug, kaub_reihe=None) -> str:
    """Inhalt der Seite in der Sprache _SP."""
    blick = []
    if bezug:
        pd = bezug.daten
        p = pd.pegel
        z = f"<b>{p.name} {pd.stand:.0f} cm</b> {_e(_trend(pd.trend_cm_pro_tag))}"
        if bezug.endwert:
            z += f" – {tx('laut Vorhersage', 'forecast')} {_tag(bezug.endwert.zeit)} <b>{bezug.endwert.wert:.0f} cm</b>"
        blick.append(z)
        if k.schiffe:
            z = f"{tx('Abladetiefe', 'Draught')} {p.name} ~{_at(pd.stand, p)} cm: " + ", ".join(
                f"{_e(_schiff_kurz(s))} <b>~{_to(pd.stand, p, i, s)}</b>" for i, s in enumerate(k.schiffe))
            if bezug.endwert:
                w2 = bezug.endwert.wert
                z += f"<br>{_tag(bezug.endwert.zeit)} (~{_at(w2, p)} cm): " + ", ".join(
                    f"{_e(_schiff_kurz(s))} <b>~{_to(w2, p, i, s)}</b>" for i, s in enumerate(k.schiffe))
            blick.append(f"<span{_nur_fr(p)}>{z}</span>")
    wechsel = sorted((b for b in ok if b.wechsel), key=lambda b: b.wechsel.zeit)
    if wechsel:
        blick.append(tx("Schlechter laut Vorhersage: ", "Worse according to forecast: ") + ", ".join(
            f"{_e(b.daten.pegel.name)} {tx('ab', 'from')} {_tag(b.wechsel.zeit)} {ANZEIGE[_SP][b.ampel_vorhersage]}"
            for b in wechsel))
    elif all(b.ampel_jetzt == "gruen" for b in ok):
        blick.append(tx("Alle Pegel GRÜN, keine Verschlechterung in Sicht.", "All gauges GREEN, no deterioration in sight."))

    abschnitte = {"Ober-/Mittelrhein": "Upper/Middle Rhine", "Niederrhein": "Lower Rhine"}
    karten, abschnitt = [], None
    for b in bew:
        if b.daten.pegel.abschnitt != abschnitt:
            abschnitt = b.daten.pegel.abschnitt
            karten.append(f"<h3>{_e(tx(abschnitt, abschnitte.get(abschnitt, abschnitt)))}</h3>")
        karten.append(_pegelkarte(b, k, verlaeufe.get(b.daten.pegel.name, {}), bfgs.get(b.daten.pegel.name),
                                  offen=(b is bezug)))

    regeln = ", ".join(f"{p.name} {p.faustregel_cm:+g}" for p in k.pegel if p.faustregel_cm is not None)
    schiffe = "; ".join(
        tx(f"{s.name}: {s.bezug_t:,.0f} t bei {s.bezug_cm / 100:.2f} m, je dm ±{s.t_pro_dm:g} t".replace(",", "#")
           .replace(".", ",").replace("#", "."),
           f"{_schiff_kurz(s)}: {s.bezug_t:,.0f} t at {s.bezug_cm / 100:.2f} m, ±{s.t_pro_dm:g} t per dm")
        for s in k.schiffe)

    fr_zeilen = "".join(
        f"<tr><td>{_e(p.name)}</td><td>{tx('Pegel', 'gauge')} {_fr_feld(p)} cm</td>"
        f"<td class='klein'>Standard {_std(p)}</td></tr>" for p in k.pegel)
    felder = (("bezug_cm", tx("Bezugstiefe (cm)", "Reference draught (cm)")),
              ("bezug_t", tx("Ladung bei Bezugstiefe (t)", "Load at reference draught (t)")),
              ("t_pro_dm", tx("je dm mehr/weniger (t)", "per dm more/less (t)")),
              ("voll_t", tx("volle Ladung (t)", "full load (t)")))

    def std_wert(v):
        s = f"{v:g}"
        return s.replace(".", ",") if _SP == "de" else s
    sch_bloecke = "".join(
        f"<div class='schiff'><b>{_e(tx(s.name, _schiff_kurz(s) + ' (' + f'{s.voll_t:,.0f}' + ' t)'))}</b>" + "".join(
            f"<label>{text}<input type='number' inputmode='decimal' class='sch-in' data-s='{i}' data-k='{feld}' "
            f"value='{getattr(s, feld):g}'><span class='klein'>Std. {std_wert(getattr(s, feld))}</span></label>"
            for feld, text in felder) + "</div>"
        for i, s in enumerate(k.schiffe))
    einst_titel = (tx("Für Disponenten: Faustregel und Schiffsdaten", "For dispatchers: rule of thumb and vessel data")
                   if _AGRAR else tx("Einstellungen", "Settings"))
    einstellungen = f"""<details class="einst"><summary><span class="name">{einst_titel}</span>
<span class="klein einst-status">{tx("Standardwerte", "default values")}</span></summary><div class="inhalt">
<p class="klein">{tx("Jeder rechnet etwas anders: Faustregel und Schiffsdaten hier anpassen – Abladetiefe und Ladung auf der ganzen Seite rechnen sich sofort neu. Die Werte bleiben nur in diesem Browser gespeichert.",
                     "Everyone calculates a little differently: adjust the rule of thumb and vessel data here – draught and load are recalculated across the whole page immediately. Values are stored in this browser only.")}</p>
<h4>{tx("Faustregel je Pegel", "Rule of thumb per gauge")}</h4><table class="einst-tab">{fr_zeilen}</table>
<h4>{tx("Schiffe", "Vessels")}</h4>{sch_bloecke}
<p><button type="button" class="alle zurueck">{tx("Auf Standard zurücksetzen", "Reset to defaults")}</button></p>
</div></details>"""

    beispiel = tx(
        """<section class="np"><h2>Bei Niedrigwasser zusätzlich (Beispiel)</h2>
<p>Fällt Kaub unter 100 cm, ergänzt die Meldung zum Beispiel:</p>
<p><i>„Kaub seit 12 Tagen unter 100 cm. Seit 2000 gab es n=35 solche Phasen; meist dauerten sie 8–29 Tage (Median 15).“</i></p>
<p><i>„In vergleichbaren Phasen (Kaub &lt; 100 cm, n=11 seit 2016) lag der NR-Rapsschrot-Folgemonat nach 4 Wochen im Median 26 €/t über dem saisonüblichen Verlauf (8 von 11 Fällen darüber).“</i></p>
</section>""",
        """<section class="np"><h2>Additionally at low water (example)</h2>
<p>If Kaub falls below 100 cm, the report adds, for example:</p>
<p><i>“Kaub below 100 cm for 12 days. Since 2000 there were n=35 such phases; most lasted 8–29 days (median 15).”</i></p>
<p><i>“In comparable phases (Kaub &lt; 100 cm, n=11 since 2016) the NR rapeseed meal next-month price was a median €26/t above its usual seasonal path after 4 weeks (8 of 11 cases above).”</i></p>
</section>""")

    if _AGRAR:
        beispiel = ""   # NR-Preis-Einordnung nur nach Moritz' Freigabe
    bfg_vom = (tx(f" vom {bfg_stand:%d.%m.}", f" of {bfg_stand:%d/%m}") if bfg_stand else "")
    tendenz = tx(
        f"""„Tendenz“ = 14-Tage-Vorhersage der BfG{bfg_vom}: Tagesmittel, darunter die Spanne, in der der Wert in 8 von 10 Fällen liegt – nur Orientierung (für Kaub, Koblenz, Köln, Düsseldorf, Ruhrort, Emmerich).
""",
        f"""“Outlook” = 14-day forecast of the German Federal Institute of Hydrology (BfG){bfg_vom}: daily mean, below it the range the level falls within in 8 of 10 cases – guidance only (Kaub, Koblenz, Cologne, Düsseldorf, Ruhrort, Emmerich).
""") if bfgs else ""
    fuss = tx(
        f"""<p><b>Abladetiefe</b> = Pegel + Faustregel (Standard: {_e(regeln)} cm) – Planungshilfe, keine amtliche Fahrrinnentiefe. Einstellbar bei jedem Pegel und unter „Einstellungen“.</p>
<p><b>Ladung</b> = Faustwerte je Schiffstyp (Standard: {_e(schiffe)}), gerundet auf 50 t. Einstellbar unter „Einstellungen“.</p>
<p><b>Tabelle:</b> Werte in cm alle 2 Stunden. „Vorhersage“ = ca. 2 Tage, „Abschätzung“ = bis ca. Tag 4, unsicherer.
{tendenz}Gelb/rot hinterlegt = unter der Schwelle. Unten je Tag: tiefster Wert, Abladetiefe und mögliche Ladung{" (~ = aus der Tendenz)" if bfgs else ""}.</p>
<p>Quelle: WSV/PEGELONLINE, Vorhersagen BfG. Ungeprüfte Rohdaten, ohne Gewähr. Statistik = Muster der Vergangenheit, keine Prognose.</p>""",
        f"""<p><b>Draught</b> = gauge + rule of thumb (default: {_e(regeln)} cm) – planning aid, not an official fairway depth. Adjustable at each gauge and under “Settings”.</p>
<p><b>Load</b> = rule-of-thumb values per vessel type (default: {_e(schiffe)}), rounded to 50 t. Adjustable under “Settings”.</p>
<p><b>Table:</b> values in cm every 2 hours. “Forecast” = approx. 2 days, “estimate” = up to approx. day 4, less certain.
{tendenz}Yellow/red shading = below threshold. Bottom rows per day: lowest level, draught and possible load{" (~ = from the outlook)" if bfgs else ""}.</p>
<p>Source: WSV/PEGELONLINE (German Federal Waterways), forecasts BfG. Unverified raw data, no liability. Statistics = patterns of the past, not a forecast.</p>""")
    if _LIVE:
        fuss += _rechtliches()

    gesamt_txt = ANZEIGE[_SP][gesamt] if gesamt else "–"
    if _LIVE:
        band = (f'<div class="demo stand-alt" hidden>{tx(f"Achtung: Die Daten sind älter als {STAND_WARNUNG_STUNDEN} Stunden – die Aktualisierung ist gestört. Aktuelle Werte: pegelonline.wsv.de", f"Note: the data is more than {STAND_WARNUNG_STUNDEN} hours old – updating is disrupted. Current values: pegelonline.wsv.de")}</div>')
        aktualisiert = tx(" · wird alle 30 Min. aktualisiert", " · updated every 30 min")
    else:
        band = f'<div class="demo"><b>{tx("DEMO / Probe", "DEMO / preview")}</b> – {tx(f"echte Werte vom {messzeit:%d.%m.%Y, %H:%M} Uhr, zur Ansicht. Feedback willkommen.", f"real values as of {messzeit:%d/%m/%Y, %H:%M}, for review. Feedback welcome.")}</div>'
        aktualisiert = ""
    return f"""<div class="wrap" lang="{_SP}" data-sprache="{_SP}"{' hidden' if _SP != 'de' else ''}>
<div class="sprache"><button type="button" data-zu="de"{' class="an"' if _SP == 'de' else ''}>DE</button><button type="button" data-zu="en"{' class="an"' if _SP == 'en' else ''}>EN</button></div>
{band}
<header><h1>{tx("Rheinpegel-Lage", "Rhine water levels")} {_tag(messzeit)}{tx("", "/")}{messzeit:%Y}</h1>
<p>{tx("Messung", "Measured")} {messzeit:%H:%M}{tx(" Uhr", "")}{aktualisiert} · {tx("Gesamttendenz", "Overall")} {gesamt_txt} · Z&amp;P Commodities</p></header>
{_lage_agrar(k, bezug, kaub_reihe) + _ampel7(ok, verlaeufe, bfgs) if _AGRAR else
 f'<section class="blick"><h2>{tx("Auf einen Blick", "At a glance")}</h2><ul>{"".join(f"<li>{z}</li>" for z in blick)}</ul></section>'}
{_alarmbox(k)}
{f'<h2 class="abschnitt">{tx("Pegel im Einzelnen", "Gauges in detail")}</h2>' if _AGRAR else ""}
<p class="klein">{tx("Pegel antippen für Verlauf, 7-Tage-Tabelle (seitlich wischen) und Ladung je Tag.", "Tap a gauge for chart, 7-day table (swipe sideways) and load per day.")}
<button type="button" class="alle alle-auf" data-auf="{tx("Alle aufklappen", "Expand all")}" data-zu="{tx("Alle zuklappen", "Collapse all")}">{tx("Alle aufklappen", "Expand all")}</button></p>
<p class="klein legende"{' hidden' if _AGRAR else ''}><span>{tx("schwarz = gemessen", "black = measured")}</span><span style="color:var(--akzent)">{tx("blau = Vorhersage", "blue = forecast")}</span><span style="color:var(--akzent);font-style:italic;opacity:.7">{tx("kursiv = Abschätzung", "italic = estimate")}</span><span>{tx("schraffiert / Band = Tendenz", "hatched / band = outlook")}</span></p>
{"".join(karten)}
{einstellungen}
{beispiel}
{f'<section class="kontakt">{tx("Fragen?", "Questions?")} {KONTAKT}</section>' if _AGRAR else ""}
<footer>
{fuss}
</footer>
</div>"""


def erstelle(k: Konfig) -> str:
    global _SP
    liste = hole_alle(k.pegel, k.trend_stunden)
    bew = [bewerte(pd) for pd in liste]
    ok = [b for b in bew if b.ampel_jetzt]
    verlaeufe, bfgs = {}, {}
    for b in ok:
        try:
            verlaeufe[b.daten.pegel.name] = hole_messreihe(b.daten.pegel, tage=4)
        except AbrufFehler:
            verlaeufe[b.daten.pegel.name] = {}
        if b.daten.pegel.bfg_datei and not _LIVE:
            bfgs[b.daten.pegel.name] = hole_bfg(b.daten.pegel.bfg_datei)
    bfg_stand = min((v.erstellt for v in bfgs.values() if v), default=None)

    messzeit = max(b.daten.zeit for b in ok)
    gesamt = schlechteste([b.ampel_jetzt for b in ok] + [b.ampel_vorhersage for b in ok])
    bezug = next((b for b in ok if b.daten.pegel.name == k.abladung_bezugspegel), None)
    kaub_reihe = {}
    if _AGRAR and bezug:
        try:
            kaub_reihe = hole_messreihe(bezug.daten.pegel)   # 31 Tage für „seit X Tagen unter …“
        except AbrufFehler:
            pass

    inhalte = []
    for sp in ("de", "en"):
        _SP = sp
        inhalte.append(_seite(k, bew, ok, verlaeufe, bfgs, bfg_stand, messzeit, gesamt, bezug, kaub_reihe))
    _SP = "de"

    # Einstellungen (im Browser des Nutzers gespeichert): Faustregel je Pegel, Schiffsdaten
    standard = {"fr": {p.name: p.faustregel_cm for p in k.pegel},
                "schiffe": [dict(bezug_cm=s.bezug_cm, bezug_t=s.bezug_t, t_pro_dm=s.t_pro_dm, voll_t=s.voll_t)
                            for s in k.schiffe]}

    return f"""<title>Rheinpegel-Lage{"" if _LIVE else " Demo"}</title>
<meta name="claude:viewport-fit-sides" content="cover">
<style>
/* Eine Spalte, mobil zuerst: Kurzlage oben, darunter aufklappbare Pegelkarten flussabwärts */
:root {{ --bg:#f3f5f8; --karte:#ffffff; --text:#17202c; --leise:#566274; --linie:#dfe4eb; --akzent:#1c4e80;
        --demo-bg:#fff3cd; --demo-text:#664d03; }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg:#11151b; --karte:#1b212a; --text:#e5e9ef;
        --leise:#9aa6b6; --linie:#2b3441; --akzent:#86b4e8; --demo-bg:#3a3214; --demo-text:#f1dc9a; color-scheme:dark; }} }}
:root[data-theme="dark"] {{ --bg:#11151b; --karte:#1b212a; --text:#e5e9ef; --leise:#9aa6b6; --linie:#2b3441;
        --akzent:#86b4e8; --demo-bg:#3a3214; --demo-text:#f1dc9a; color-scheme:dark; }}
* {{ box-sizing:border-box; }}
[hidden] {{ display:none !important; }}
body {{ margin:0; background:var(--bg); color:var(--text); font:15px/1.45 -apple-system,"Segoe UI",Roboto,Arial,sans-serif; }}
.wrap {{ max-width:760px; margin:0 auto; padding-block:16px; position:relative;
        padding-left:max(16px, env(safe-area-inset-left, 0px)); padding-right:max(16px, env(safe-area-inset-right, 0px)); }}
.sprache {{ display:flex; justify-content:flex-end; gap:0; margin-bottom:8px; }}
.sprache button {{ font:inherit; font-size:12px; font-weight:600; padding:3px 10px; border:1px solid var(--linie);
        background:var(--karte); color:var(--leise); cursor:pointer; }}
.sprache button:first-child {{ border-radius:12px 0 0 12px; }} .sprache button:last-child {{ border-radius:0 12px 12px 0; border-left:none; }}
.sprache button.an {{ background:var(--akzent); color:var(--karte); border-color:var(--akzent); }}
.demo {{ background:var(--demo-bg); color:var(--demo-text); border-radius:8px; padding:8px 12px; font-size:13px; margin-bottom:12px; }}
summary:focus-visible {{ outline:2px solid var(--akzent); outline-offset:2px; }}
header h1 {{ font-size:20px; margin:0 0 2px; color:var(--akzent); }}
header p {{ margin:0 0 14px; color:var(--leise); font-size:13px; }}
.blick {{ background:var(--karte); border-left:4px solid {FARBE[gesamt] if gesamt else "#999"}; border-radius:8px; padding:12px 14px; margin-bottom:16px; }}
.blick h2 {{ font-size:15px; margin:0 0 6px; }}
.blick ul {{ margin:0; padding-left:18px; }} .blick li {{ margin:4px 0; }}
h3 {{ font-size:13px; text-transform:uppercase; letter-spacing:.05em; color:var(--leise); margin:18px 0 6px; }}
.karte {{ background:var(--karte); border-radius:8px; margin-bottom:8px; border:1px solid var(--linie); }}
summary {{ list-style:none; cursor:pointer; padding:10px 12px; display:flex; flex-wrap:wrap; align-items:center; gap:4px 12px; }}
summary::-webkit-details-marker {{ display:none; }}
summary::before {{ content:"▸"; color:var(--leise); }} details[open] summary::before {{ content:"▾"; }}
.name {{ font-weight:600; min-width:120px; }} .stand {{ font-weight:600; font-size:17px; }}
.trend {{ color:var(--leise); font-size:13px; }} .tiefe {{ font-size:13px; }}
.ampel {{ margin-left:auto; color:#fff; font-size:11px; font-weight:700; padding:2px 8px; border-radius:10px; }}
.inhalt {{ padding:0 12px 12px; border-top:1px solid var(--linie); }}
.hinweis {{ margin:10px 0 0; }}
svg {{ width:100%; height:auto; margin-top:8px; }}
svg .ax {{ font-size:11px; fill:var(--leise); }} svg .gr {{ stroke:var(--linie); stroke-width:.7; }}
svg .tg {{ stroke:var(--linie); stroke-width:1; }}
svg .tw {{ font-size:12px; font-weight:600; fill:var(--leise); }} svg .tw.heute {{ fill:var(--text); }}
svg .zone-g {{ fill:{FARBE["gelb"]}; opacity:.10; }} svg .zone-r {{ fill:{FARBE["rot"]}; opacity:.10; }}
svg .sw-g {{ stroke:{FARBE["gelb"]}; stroke-width:1; }} svg .sw-r {{ stroke:{FARBE["rot"]}; stroke-width:1; }}
svg .swt-g, svg .swt-r {{ font-size:11px; font-weight:600; }} svg .swt-g {{ fill:{FARBE["gelb"]}; }} svg .swt-r {{ fill:{FARBE["rot"]}; }}
svg .fl0 {{ stop-color:var(--akzent); stop-opacity:.22; }} svg .fl1 {{ stop-color:var(--akzent); stop-opacity:0; }}
svg .mess {{ fill:none; stroke:var(--akzent); stroke-width:2.4; stroke-linejoin:round; stroke-linecap:round; }}
svg .vorh {{ fill:none; stroke:var(--akzent); stroke-width:2.4; stroke-dasharray:5 4; stroke-linecap:round; }}
svg .absch {{ fill:none; stroke:var(--akzent); stroke-width:2; stroke-dasharray:2 4; stroke-linecap:round; opacity:.7; }}
svg .band {{ fill:var(--akzent); opacity:.13; }} svg .tend {{ fill:none; stroke:var(--akzent); stroke-width:1.5; stroke-dasharray:1 3; stroke-linecap:round; opacity:.8; }}
svg .jetzt {{ stroke:var(--text); stroke-width:1; opacity:.35; }} svg .jt {{ font-size:11px; fill:var(--leise); }}
svg .punkt {{ fill:var(--akzent); stroke:var(--karte); stroke-width:2; }}
svg[data-p] {{ touch-action:pan-y; cursor:crosshair; }}
svg .zl {{ stroke:var(--text); stroke-width:1; opacity:.5; }} svg .zp {{ fill:var(--karte); stroke:var(--text); stroke-width:2; }}
svg .zb {{ fill:var(--text); opacity:.88; }} svg .zt {{ fill:var(--karte); font-size:12px; }} svg .zt tspan:last-child {{ font-weight:700; }}
.tab {{ overflow-x:auto; }}
table {{ border-collapse:collapse; width:100%; font-size:13px; margin-top:8px; font-variant-numeric:tabular-nums; }}
th, td {{ text-align:right; padding:5px 4px; border-bottom:1px solid var(--linie); white-space:nowrap; }}
th:first-child, td:first-child {{ text-align:left; }} th {{ color:var(--leise); font-weight:600; }}
.woche {{ width:auto; min-width:100%; font-size:12px; }}
.woche th, .woche td {{ text-align:center; padding:3px 5px; border:1px solid var(--linie); }}
.woche th {{ font-weight:600; vertical-align:top; line-height:1.25; }} .woche th.heute {{ color:var(--text); }}
.woche th:first-child, .woche td:first-child {{ position:sticky; left:0; background:var(--karte); text-align:left; z-index:1; }}
.woche td.v {{ color:var(--akzent); }} .woche td.a {{ color:var(--akzent); opacity:.7; font-style:italic; }}
.woche td.g {{ background:rgba(214,158,46,.18); }} .woche td.r {{ background:rgba(197,48,48,.18); }}
.woche td.tend {{ vertical-align:middle; line-height:1.4; background:repeating-linear-gradient(135deg,transparent 0 6px,rgba(127,127,127,.07) 6px 12px); }}
.woche td.tend.g {{ background-color:rgba(214,158,46,.18); }} .woche td.tend.r {{ background-color:rgba(197,48,48,.18); }}
.woche tr.fuss td {{ font-weight:600; }}
.alle {{ margin-left:6px; font:inherit; font-size:12px; color:var(--akzent); background:none; border:1px solid var(--linie);
        border-radius:12px; padding:2px 10px; cursor:pointer; }}
input[type=number] {{ font:inherit; width:4.6em; padding:2px 4px; border:1px solid var(--linie); border-radius:4px;
        background:var(--bg); color:var(--text); text-align:right; }}
.fr {{ margin:8px 0 0; }} .fr input {{ font-size:12px; }}
.einst {{ background:var(--karte); border-radius:8px; margin-top:14px; border:1px solid var(--linie); }}
.einst h4 {{ font-size:13px; margin:12px 0 4px; }}
.einst-tab {{ width:auto; margin-top:0; }} .einst-tab td {{ text-align:left; padding:3px 10px 3px 0; }}
.schiff {{ margin:8px 0; }} .schiff label {{ display:flex; align-items:center; gap:8px; margin:4px 0; font-size:13px; }}
.schiff label input {{ margin-left:auto; width:5.5em; }} .schiff label .klein {{ width:5.5em; }}
.legende {{ margin:6px 0 0; }} .legende span {{ display:inline-block; margin-right:10px; }}
.klein {{ color:var(--leise); font-size:12px; }}
.lage .lage-satz {{ font-size:16px; margin:0 0 8px; }} .lage .ampel {{ margin-left:6px; vertical-align:1px; }}
.lage h3 {{ text-transform:none; letter-spacing:0; color:var(--text); font-size:14px; margin:12px 0 2px; }}
.lage p {{ margin:2px 0; }}
.sieben {{ background:var(--karte); border-radius:8px; padding:12px 14px; margin-bottom:16px; border:1px solid var(--linie); }}
.sieben h2, h2.abschnitt {{ font-size:15px; margin:0 0 6px; }} h2.abschnitt {{ margin-top:4px; }}
.a7-tab {{ width:auto; min-width:100%; margin-top:0; }}
.a7-tab th, .a7-tab td {{ text-align:center; padding:2px 1px; border:none; font-size:11px; }}
.a7-tab td.a7-name {{ text-align:left; padding-right:4px; font-weight:600; font-size:12px; }}
.a7 {{ display:inline-block; min-width:31px; padding:3px 2px; border-radius:6px; font-size:12px; font-weight:600; color:#fff; }}
.a7-gruen {{ background:{FARBE["gruen"]}; }} .a7-gelb {{ background:{FARBE["gelb"]}; }} .a7-rot {{ background:{FARBE["rot"]}; }}
.a7-t {{ opacity:.6; }} .a7.leer {{ color:var(--leise); }}
.kontakt {{ margin-top:16px; font-size:13px; }} .kontakt a {{ color:var(--akzent); }}
.alarm {{ background:var(--karte); border-radius:8px; padding:12px 14px; margin-bottom:16px; border:1px solid var(--linie); }}
.alarm h2 {{ font-size:15px; margin:0 0 6px; }} .alarm p {{ margin:6px 0; }}
.knopf {{ display:inline-block; background:var(--akzent); color:var(--karte); text-decoration:none; font-weight:600;
        padding:8px 16px; border-radius:18px; }}
.alarm .adresse {{ user-select:all; word-break:break-all; }}
.knopf:focus-visible {{ outline:2px solid var(--akzent); outline-offset:2px; }}
.np {{ background:var(--karte); border-radius:8px; padding:12px 14px; margin-top:16px; border:1px dashed var(--linie); }}
.np h2 {{ font-size:15px; margin:0 0 6px; }} .np p {{ margin:4px 0; }}
footer {{ color:var(--leise); font-size:12px; margin-top:18px; }} footer p {{ margin:4px 0; }}
footer a {{ color:var(--akzent); }} .dsk {{ display:inline; }} .dsk summary {{ display:inline; padding:0; color:var(--akzent); }}
.dsk summary::before {{ content:none; }} .dsk[open] p {{ margin-top:6px; }}
</style>
{"".join(inhalte)}
<script>
/* Sprache: Deutsch/Englisch, Wahl wird im Browser gemerkt (sonst Browsersprache) */
var SPRACHE_SCHLUESSEL = "rheinpegel-sprache";
function sprache(sp) {{
  document.querySelectorAll(".wrap[data-sprache]").forEach(function (w) {{ w.hidden = w.dataset.sprache !== sp; }});
  document.documentElement.lang = sp;
  try {{ localStorage.setItem(SPRACHE_SCHLUESSEL, sp); }} catch (e) {{}}
}}
(function () {{
  var sp = null;
  try {{ sp = localStorage.getItem(SPRACHE_SCHLUESSEL); }} catch (e) {{}}
  if (sp !== "de" && sp !== "en") sp = (navigator.language || "de").toLowerCase().indexOf("de") === 0 ? "de" : "en";
  sprache(sp);
}})();
document.querySelectorAll(".sprache button").forEach(function (b) {{
  b.addEventListener("click", function () {{ sprache(b.dataset.zu); }});
}});

/* Alle auf-/zuklappen (je Sprache) */
document.querySelectorAll(".alle-auf").forEach(function (knopf) {{
  knopf.addEventListener("click", function () {{
    var d = knopf.closest(".wrap").querySelectorAll("details.karte"),
        auf = [].some.call(d, function (e) {{ return !e.open; }});
    d.forEach(function (e) {{ e.open = auf; }});
    knopf.textContent = auf ? knopf.dataset.zu : knopf.dataset.auf;
  }});
}});

/* Einstellungen: Faustregel je Pegel und Schiffsdaten – gespeichert nur in diesem Browser */
var STANDARD = {json.dumps(standard, ensure_ascii=False)}, SCHLUESSEL = "rheinpegel-einstellungen-v1";
function kopie(o) {{ return JSON.parse(JSON.stringify(o)); }}
var E = (function () {{
  try {{
    var s = JSON.parse(localStorage.getItem(SCHLUESSEL));
    if (s && s.fr && s.schiffe && s.schiffe.length === STANDARD.schiffe.length) return s;
  }} catch (e) {{}}
  return kopie(STANDARD);
}})();
function speichern() {{ try {{ localStorage.setItem(SCHLUESSEL, JSON.stringify(E)); }} catch (e) {{}} }}
function fr(p) {{ var f = E.fr[p]; return (f === null || f === undefined || isNaN(f)) ? null : f; }}
function sp(el) {{ var w = el.closest("[data-sprache]"); return w ? w.dataset.sprache : "de"; }}
function tonnen(tiefe, s, sprache) {{
  var t = s.bezug_t + (tiefe - s.bezug_cm) / 10 * s.t_pro_dm;
  t = Math.max(0, Math.min(s.voll_t, t));
  return (Math.round(t / 50) * 50).toLocaleString(sprache === "de" ? "de-DE" : "en-GB") + " t";
}}
function rechnen() {{
  document.querySelectorAll(".at").forEach(function (el) {{
    var f = fr(el.dataset.p); el.textContent = f === null ? "–" : Math.round(+el.dataset.w + f);
  }});
  document.querySelectorAll(".to").forEach(function (el) {{
    var f = fr(el.dataset.p);
    el.textContent = f === null ? "–" : tonnen(+el.dataset.w + f, E.schiffe[+el.dataset.s], sp(el));
  }});
  document.querySelectorAll("[data-fr]").forEach(function (el) {{
    el.style.display = fr(el.dataset.fr) === null ? "none" : "";
  }});
  document.querySelectorAll(".fr-in").forEach(function (el) {{
    if (el !== document.activeElement) {{ var f = fr(el.dataset.p); el.value = f === null ? "" : f; }}
  }});
  document.querySelectorAll(".sch-in").forEach(function (el) {{
    if (el !== document.activeElement) el.value = E.schiffe[+el.dataset.s][el.dataset.k];
  }});
  var eigen = JSON.stringify(E) !== JSON.stringify(STANDARD);
  document.querySelectorAll(".einst-status").forEach(function (st) {{
    st.textContent = sp(st) === "de" ? (eigen ? "eigene Werte aktiv" : "Standardwerte")
                                     : (eigen ? "custom values active" : "default values");
  }});
}}
document.querySelectorAll(".fr-in").forEach(function (el) {{
  el.addEventListener("input", function () {{
    E.fr[el.dataset.p] = el.value.trim() === "" ? null : parseFloat(el.value);
    speichern(); rechnen();
  }});
  el.addEventListener("blur", rechnen);
}});
document.querySelectorAll(".sch-in").forEach(function (el) {{
  el.addEventListener("input", function () {{
    var v = parseFloat(el.value);
    if (!isNaN(v) && v >= 0) {{ E.schiffe[+el.dataset.s][el.dataset.k] = v; speichern(); rechnen(); }}
  }});
  el.addEventListener("blur", rechnen);
}});
document.querySelectorAll(".zurueck").forEach(function (knopf) {{
  knopf.addEventListener("click", function () {{
    E = kopie(STANDARD); try {{ localStorage.removeItem(SCHLUESSEL); }} catch (e) {{}} rechnen();
  }});
}});
rechnen();

/* Diagramm: Maus bzw. Finger zeigt den genauen Wert am nächsten Zeitpunkt */
document.querySelectorAll("svg[data-p]").forEach(function (s) {{
  var P = JSON.parse(s.getAttribute("data-p")), g = s.querySelector(".zeiger"),
      l = g.querySelector(".zl"), c = g.querySelector(".zp"), b = g.querySelector(".zb"),
      t = g.querySelector(".zt"), z = t.querySelectorAll("tspan"), B = s.viewBox.baseVal.width,
      wort = sp(s) === "de" ? " · Abladetiefe " : " · draught ";
  function zeige(e) {{
    var m = s.getScreenCTM(); if (!m) return;
    var pt = s.createSVGPoint(); pt.x = e.clientX; pt.y = e.clientY; pt = pt.matrixTransform(m.inverse());
    var q = P[0];
    for (var i = 1; i < P.length; i++) if (Math.abs(P[i][0] - pt.x) < Math.abs(q[0] - pt.x)) q = P[i];
    g.style.display = "";
    l.setAttribute("x1", q[0]); l.setAttribute("x2", q[0]);
    c.setAttribute("cx", q[0]); c.setAttribute("cy", q[1]);
    var f = fr(s.dataset.pegel);
    z[0].textContent = q[2];
    z[1].textContent = Math.round(q[3]) + " cm" + q[4] + (f === null ? "" : wort + Math.round(q[3] + f) + " cm");
    var w = Math.max(z[0].getComputedTextLength(), z[1].getComputedTextLength()) + 12,
        x = q[0] + 10 + w > B ? q[0] - 10 - w : q[0] + 10, y = q[1] > 70 ? 8 : 104;
    b.setAttribute("x", x); b.setAttribute("y", y); b.setAttribute("width", w); b.setAttribute("height", 38);
    z[0].setAttribute("x", x + 6); z[0].setAttribute("y", y + 15);
    z[1].setAttribute("x", x + 6); z[1].setAttribute("y", y + 31);
  }}
  s.addEventListener("pointermove", zeige);
  s.addEventListener("pointerdown", zeige);
  s.addEventListener("pointerleave", function () {{ g.style.display = "none"; }});
}});
{_live_skript(messzeit) if _LIVE else ""}
</script>
"""


def _live_skript(messzeit: datetime) -> str:
    """Live-Seite: Warnung, wenn die Messung zu alt ist; neu laden, wenn die Seite länger offen war."""
    return f"""
/* Live: Warnung bei alten Daten, nach 30 Min. neu laden (nur wenn die Seite sichtbar ist) */
(function () {{
  var MESSUNG = new Date("{messzeit.isoformat()}").getTime(), GELADEN = Date.now();
  function pruefen() {{
    var alt = Date.now() - MESSUNG > {STAND_WARNUNG_STUNDEN} * 3600000;
    document.querySelectorAll(".stand-alt").forEach(function (el) {{ el.hidden = !alt; }});
    if (document.visibilityState === "visible" && Date.now() - GELADEN > 30 * 60000) location.reload();
  }}
  pruefen();
  setInterval(pruefen, 5 * 60000);
  document.addEventListener("visibilitychange", pruefen);
}})();"""


LOKAL_KOPF = ('<!doctype html>\n<html lang="de"><head><meta charset="utf-8">\n'
              '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"></head><body>\n')


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Demo-Seite Rheinpegel (kein Versand)")
    parser.add_argument("--oeffnen", action="store_true")
    parser.add_argument("--alt", action="store_true",
                        help="alte Fassung (bis 07.12.2026, „Auf einen Blick“ mit Tonnen) statt der Agrar-Fassung")
    parser.add_argument("--live", action="store_true",
                        help="Live-Seite für GitHub Pages nach web/index.html (läuft dort automatisch)")
    args = parser.parse_args()
    global _AGRAR
    _AGRAR = not args.alt
    if args.live:
        return live()
    zusatz = "_alt" if args.alt else ""
    print("Hole Daten von PEGELONLINE …")
    seite = erstelle(lade_konfig())
    (ORDNER / "ausgabe").mkdir(exist_ok=True)
    ziel = ORDNER / "ausgabe" / f"demo_rheinpegel{zusatz}_{datetime.now():%Y-%m-%d}.html"
    ziel.write_text(LOKAL_KOPF + seite + "</body></html>\n", encoding="utf-8")
    # Fassung ohne Seitengerüst – zum Online-Stellen als Link (nur nach Moritz' OK)
    (ORDNER / "ausgabe" / f"demo_rheinpegel{zusatz}_online.html").write_text(seite, encoding="utf-8")
    print(f"Gespeichert: {ziel}\nDEMO – es wurde nichts verschickt.")
    if args.oeffnen:
        os.startfile(ziel)
    return 0


def live() -> int:
    """Live-Seite: nur PEGELONLINE (Lizenz DL-DE Zero), Tage heute … +4, Kennzahlen aus kennzahlen.json
    (die Seite läuft bei GitHub ohne Zugriff auf daten/). Schreibt web/index.html."""
    global _LIVE, TAGE_VORAUS
    _LIVE, TAGE_VORAUS = True, 4
    k = lade_konfig(empfaenger=False)
    k.vergleich_datei = k.vergleich_phasen_datei = ORDNER / "kennzahlen.json"
    print("Hole Daten von PEGELONLINE …")
    seite = erstelle(k)
    ziel = ORDNER / "web" / "index.html"
    ziel.parent.mkdir(exist_ok=True)
    kopf = ('<!doctype html>\n<html lang="de"><head><meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
            '<meta name="description" content="Rheinpegel Kaub, Koblenz, Ruhrort, Emmerich: aktuelle Lage, '
            'Vorhersage und Einordnung für Agrarhandel – Z&amp;P Commodities"></head><body>\n')
    ziel.write_text(kopf + seite + "</body></html>\n", encoding="utf-8")
    print(f"Gespeichert: {ziel}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
