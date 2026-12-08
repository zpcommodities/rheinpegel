"""Liest config.toml, empfaenger.csv und .env und prüft sie auf Fehler.

Fehlermeldungen sind bewusst auf Deutsch und für Nicht-Programmierer formuliert.
"""

import csv
import re
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

ORDNER = Path(__file__).resolve().parent          # Modulordner pegel/
PROJEKT = ORDNER.parent                           # Hauptordner, dort liegt die gemeinsame .env
JA = {"ja", "j", "yes", "y", "1", "x", "true"}
NEIN = {"nein", "n", "no", "0", "", "false"}


class KonfigFehler(Exception):
    """Ein Fehler in einer der Einstellungsdateien."""


@dataclass
class Pegel:
    name: str
    id: str
    gelb_unter: float
    rot_unter: float
    abschnitt: str = ""
    faustregel_cm: float | None = None     # Abladetiefe ≈ Pegel + diesen Wert
    bfg_datei: str | None = None           # Datei der BfG-14-Tage-Vorhersage (nur Demo-Seite)


@dataclass
class Schiff:
    name: str
    bezug_cm: float      # bei dieser Abladetiefe …
    bezug_t: float       # … lädt das Schiff so viele Tonnen
    t_pro_dm: float      # je 10 cm mehr/weniger Tiefe
    voll_t: float        # Obergrenze

    def tonnen(self, abladetiefe_cm: float) -> float:
        t = self.bezug_t + (abladetiefe_cm - self.bezug_cm) / 10 * self.t_pro_dm
        return max(0.0, min(self.voll_t, t))


@dataclass
class Empfaenger:
    name: str
    email: str
    taeglich: bool
    warnung: bool


@dataclass
class Konfig:
    uhrzeit: str
    trend_stunden: int
    warn_hysterese_cm: float
    absender_name: str
    smtp_server: str
    smtp_port: int
    pegel: list[Pegel]
    abladung_platzhalter: bool
    abladung_bezugspegel: str
    abladung_tabelle: list[tuple[float, float]]
    hinweise: dict[str, str]
    korrektur_ab_cm: float = 10
    mindest_tage: int = 10
    vergleich_aktiv: bool = False
    vergleich_datei: Path | None = None
    vergleich_schwellen: list[float] = field(default_factory=list)
    vergleich_handelstage: int = 20
    vergleich_phasen_datei: Path | None = None
    vergleich_phasen_ab: int = 2000
    schiffe: list[Schiff] = field(default_factory=list)
    empfaenger: list[Empfaenger] = field(default_factory=list)
    abos: dict = field(default_factory=dict)       # Abschnitt [abos] – Pegel-Alarm für Abonnenten
    warnungen: list[str] = field(default_factory=list)


def lade_env(pfad: Path) -> dict[str, str]:
    """Liest eine einfache .env-Datei (SCHLUESSEL=Wert je Zeile)."""
    werte = {}
    if not pfad.exists():
        return werte
    for zeile in pfad.read_text(encoding="utf-8-sig").splitlines():
        zeile = zeile.strip()
        if not zeile or zeile.startswith("#") or "=" not in zeile:
            continue
        schluessel, wert = zeile.split("=", 1)
        werte[schluessel.strip()] = wert.strip().strip('"').strip("'")
    return werte


def _pflicht(abschnitt: dict, schluessel: str, wo: str):
    if schluessel not in abschnitt:
        raise KonfigFehler(f'In config.toml fehlt der Eintrag "{schluessel}" im Abschnitt [{wo}].')
    return abschnitt[schluessel]


def _ja_nein(wert: str, spalte: str, zeilennr: int) -> bool:
    w = (wert or "").strip().lower()
    if w in JA:
        return True
    if w in NEIN:
        return False
    raise KonfigFehler(
        f'empfaenger.csv, Zeile {zeilennr}: In Spalte "{spalte}" steht "{wert}". Erlaubt sind "ja" oder "nein".'
    )


def lade_empfaenger(pfad: Path) -> list[Empfaenger]:
    if not pfad.exists():
        raise KonfigFehler(f"Die Empfängerliste {pfad.name} wurde nicht gefunden.")
    # utf-8-sig, damit auch mit Excel gespeicherte Dateien funktionieren
    text = pfad.read_text(encoding="utf-8-sig")
    trenner = ";" if text.count(";") >= text.count(",") else ","
    leser = csv.DictReader(text.splitlines(), delimiter=trenner)
    noetig = {"name", "email", "aktiv", "taeglich", "warnung"}
    spalten = {s.strip().lower() for s in (leser.fieldnames or [])}
    if not noetig <= spalten:
        fehlt = ", ".join(sorted(noetig - spalten))
        raise KonfigFehler(f"empfaenger.csv: Es fehlen die Spalten: {fehlt}")

    liste = []
    for nr, zeile in enumerate(leser, start=2):
        zeile = {(k or "").strip().lower(): (v or "").strip() for k, v in zeile.items()}
        if not any(zeile.values()):
            continue
        if not _ja_nein(zeile["aktiv"], "aktiv", nr):
            continue
        email = zeile["email"]
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise KonfigFehler(f'empfaenger.csv, Zeile {nr}: "{email}" ist keine gültige E-Mail-Adresse.')
        liste.append(
            Empfaenger(
                name=zeile["name"],
                email=email,
                taeglich=_ja_nein(zeile["taeglich"], "taeglich", nr),
                warnung=_ja_nein(zeile["warnung"], "warnung", nr),
            )
        )
    return liste


def lade_konfig(pfad: Path = ORDNER / "config.toml", empfaenger: bool = True) -> Konfig:
    """empfaenger=False: ohne empfaenger.csv und .env (Live-Seite bei GitHub, Kennzahlen-Export)."""
    try:
        roh = tomllib.loads(pfad.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise KonfigFehler(f"Die Datei {pfad.name} wurde nicht gefunden.")
    except tomllib.TOMLDecodeError as e:
        raise KonfigFehler(
            f"config.toml enthält einen Schreibfehler: {e}\n"
            "Tipp: Fehlt ein Anführungszeichen, eine Klammer oder ein Komma?"
        )

    allg = _pflicht(roh, "allgemein", "allgemein")
    mail = _pflicht(roh, "mail", "mail")
    abl = _pflicht(roh, "abladung", "abladung")
    warnungen = []

    uhrzeit = str(_pflicht(allg, "uhrzeit", "allgemein"))
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", uhrzeit):
        raise KonfigFehler(f'uhrzeit = "{uhrzeit}" ist ungültig. Bitte im Format "07:00" angeben.')

    pegel = []
    for i, p in enumerate(roh.get("pegel", []), start=1):
        wo = f"pegel Nr. {i}"
        name = str(_pflicht(p, "name", wo))
        gelb = _pflicht(p, "gelb_unter", wo)
        rot = _pflicht(p, "rot_unter", wo)
        if not all(isinstance(x, (int, float)) for x in (gelb, rot)):
            raise KonfigFehler(f"Pegel {name}: gelb_unter und rot_unter müssen Zahlen sein (ohne Anführungszeichen).")
        if rot >= gelb:
            raise KonfigFehler(
                f"Pegel {name}: rot_unter ({rot}) muss kleiner sein als gelb_unter ({gelb})."
            )
        faustregel = p.get("faustregel_cm")
        if faustregel is not None and not isinstance(faustregel, (int, float)):
            raise KonfigFehler(f"Pegel {name}: faustregel_cm muss eine Zahl sein (z. B. 100 oder -260).")
        pegel.append(Pegel(
            name=name,
            id=str(_pflicht(p, "id", wo)),
            gelb_unter=gelb,
            rot_unter=rot,
            abschnitt=str(p.get("abschnitt", "")),
            faustregel_cm=faustregel,
            bfg_datei=p.get("bfg_datei"),
        ))
    if not pegel:
        raise KonfigFehler("In config.toml ist kein einziger [[pegel]] eingetragen.")

    tabelle = []
    for zeile in _pflicht(abl, "tabelle", "abladung"):
        if not (isinstance(zeile, list) and len(zeile) == 2):
            raise KonfigFehler(f"Abladungstabelle: {zeile} ist ungültig. Format je Zeile: [Pegel in cm, Beladung in %]")
        tabelle.append((float(zeile[0]), float(zeile[1])))
    if [t[0] for t in tabelle] != sorted(t[0] for t in tabelle):
        raise KonfigFehler("Abladungstabelle: Die Pegelwerte müssen von klein nach groß sortiert sein.")
    platzhalter = bool(abl.get("platzhalter", True))
    bezug = str(abl.get("bezugspegel", "Kaub"))
    if bezug not in {p.name for p in pegel}:
        raise KonfigFehler(f'Abladung: bezugspegel "{bezug}" ist nicht in der Pegelliste.')

    schiffe = []
    for i, s in enumerate(roh.get("schiff", []), start=1):
        wo = f"schiff Nr. {i}"
        werte = [_pflicht(s, k, wo) for k in ("bezug_cm", "bezug_t", "t_pro_dm", "voll_t")]
        if not all(isinstance(x, (int, float)) and x > 0 for x in werte):
            raise KonfigFehler(f"{wo}: bezug_cm, bezug_t, t_pro_dm und voll_t müssen Zahlen größer 0 sein.")
        schiffe.append(Schiff(str(_pflicht(s, "name", wo)), *map(float, werte)))
    if schiffe and next(p for p in pegel if p.name == bezug).faustregel_cm is None:
        warnungen.append(f"Schiffstypen eingetragen, aber {bezug} hat keine faustregel_cm – keine Tonnen in der Meldung.")
    if platzhalter and not schiffe:
        warnungen.append("Abladungstabelle ist noch ein PLATZHALTER – die Meldung nennt keine Prozentwerte.")

    hinweise = roh.get("hinweise", {})
    for farbe in ("gruen", "gelb", "rot"):
        if not hinweise.get(farbe):
            raise KonfigFehler(f'Im Abschnitt [hinweise] fehlt der Text für "{farbe}".')

    smtp_server = str(_pflicht(mail, "smtp_server", "mail"))
    if "HIER" in smtp_server.upper():
        warnungen.append("Mailserver ist noch nicht eingetragen (wird erst für den Versand gebraucht).")

    konfig = Konfig(
        uhrzeit=uhrzeit,
        trend_stunden=int(allg.get("trend_stunden", 24)),
        warn_hysterese_cm=float(allg.get("warn_hysterese_cm", 10)),
        absender_name=str(allg.get("absender_name", "Rheinpegel-Alarm")),
        smtp_server=smtp_server,
        smtp_port=int(mail.get("smtp_port", 587)),
        pegel=pegel,
        abladung_platzhalter=platzhalter,
        abladung_bezugspegel=bezug,
        abladung_tabelle=tabelle,
        hinweise={k: hinweise[k] for k in ("gruen", "gelb", "rot")},
        korrektur_ab_cm=float(roh.get("vorhersagecheck", {}).get("korrektur_ab_cm", 10)),
        mindest_tage=int(roh.get("vorhersagecheck", {}).get("mindest_tage", 10)),
        vergleich_aktiv=bool(roh.get("vergleich", {}).get("aktiv", False)),
        vergleich_datei=(ORDNER / roh.get("vergleich", {}).get("datei", "../daten/pegel_preise_ereignisse.csv")).resolve(),
        vergleich_schwellen=[float(s) for s in roh.get("vergleich", {}).get("schwellen_cm", [100, 80])],
        vergleich_handelstage=int(roh.get("vergleich", {}).get("handelstage", 20)),
        vergleich_phasen_datei=(ORDNER / roh.get("vergleich", {}).get("phasen_datei", "../daten/kaub_phasen.csv")).resolve(),
        vergleich_phasen_ab=int(roh.get("vergleich", {}).get("phasen_daten_ab", 2000)),
        schiffe=schiffe,
        abos=roh.get("abos", {}),
        warnungen=warnungen,
    )

    if not empfaenger:
        return konfig
    konfig.empfaenger = lade_empfaenger(ORDNER / str(allg.get("empfaenger_datei", "empfaenger.csv")))
    if not konfig.empfaenger:
        warnungen.append("In empfaenger.csv ist niemand auf aktiv = ja gesetzt.")
    for e in konfig.empfaenger:
        if "beispiel" in e.email.lower():
            warnungen.append(f'Empfänger "{e.name}" hat noch eine Beispiel-Adresse ({e.email}).')

    env = lade_env(PROJEKT / ".env")
    if not env.get("MAIL_BENUTZER") or not env.get("MAIL_PASSWORT"):
        warnungen.append(
            "Datei .env mit Mail-Zugangsdaten fehlt noch im Hauptordner (wird erst für den Versand gebraucht)."
        )

    return konfig


def zeige_zusammenfassung(k: Konfig) -> None:
    print("Einstellungen sind in Ordnung.\n")
    print(f"Tägliche Meldung um {k.uhrzeit} Uhr, Trend über {k.trend_stunden} Std.\n")
    print(f"{'Pegel':<18}{'gelb unter':>12}{'rot unter':>12}{'Faustregel':>12}")
    for p in k.pegel:
        regel = f"{p.faustregel_cm:>+9g} cm" if p.faustregel_cm is not None else f"{'offen':>12}"
        print(f"{p.name:<18}{p.gelb_unter:>9g} cm{p.rot_unter:>9g} cm{regel}")
    if k.schiffe:
        print(f"\nLadung je Schiffstyp (aus Abladetiefe {k.abladung_bezugspegel}):")
        for s in k.schiffe:
            print(f"  - {s.name}: {s.bezug_t:g} t bei {s.bezug_cm:g} cm, {s.t_pro_dm:g} t je dm, max. {s.voll_t:g} t")
    print(f"\nAktive Empfänger: {len(k.empfaenger)}")
    for e in k.empfaenger:
        arten = [a for a, an in (("täglich", e.taeglich), ("Warnung", e.warnung)) if an]
        print(f"  - {e.name} <{e.email}> ({', '.join(arten) or 'nichts'})")
    if k.warnungen:
        print("\nHinweise:")
        for w in k.warnungen:
            print(f"  ! {w}")


if __name__ == "__main__":
    try:
        zeige_zusammenfassung(lade_konfig())
    except KonfigFehler as e:
        print(f"FEHLER: {e}")
        sys.exit(1)
