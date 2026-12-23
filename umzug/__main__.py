"""Start: python -m umzug web | pruefen | kopieren"""
import argparse
import dataclasses
import getpass
import os
import pathlib
import signal
import sys
import threading

from .ablauf import Ablauf, ausfuehren
from .speicher import Speicher
from .web import server


@dataclasses.dataclass
class Einstellungen:
    app_id: str
    geheimnis: str = dataclasses.field(repr=False)
    alt_tenant: str
    neu_tenant: str
    daten: str
    passwort: str = dataclasses.field(repr=False)
    parallel: int       # 0 = unbegrenzt
    port: int


def einstellungen(web):
    def hole(name, vorgabe=None):
        wert = os.environ.get(name) or vorgabe
        if wert is None:
            sys.exit(f"Einstellung {name} fehlt (siehe .env.beispiel).")
        return wert
    geheimnis = os.environ.get("APP_GEHEIMNIS")
    if not geheimnis and not web:
        geheimnis = getpass.getpass("Clientgeheimnis (Eingabe unsichtbar): ")
    return Einstellungen(
        app_id=hole("APP_ID"), geheimnis=geheimnis or hole("APP_GEHEIMNIS"),
        alt_tenant=hole("ALT_TENANT"), neu_tenant=hole("NEU_TENANT"),
        daten=hole("DATEN", str(pathlib.Path.home() / "ms365-email-tenant-copy-macos")),
        passwort=hole("WEB_PASSWORT") if web else "",
        parallel=int(hole("PARALLEL_POSTFAECHER", "0")), port=int(hole("PORT", "8095")))


def web():
    einst = einstellungen(True)
    speicher = Speicher(einst.daten)
    ablauf = Ablauf(einst, speicher)
    s = server(einst, speicher, ablauf)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: threading.Thread(target=s.shutdown).start())
    print(f"ms365-email-tenant-copy-macos läuft auf Port {einst.port}", flush=True)
    s.serve_forever()
    ablauf.beenden()


def einzeln(args):
    einst = einstellungen(False)
    speicher = Speicher(einst.daten)
    quelle, ziel, ordner = args.quelle.lower(), args.ziel.lower(), (args.ordner or "").strip("/")
    speicher.anlegen(quelle, ziel, ordner, args.ohne_papierkorb)
    speicher.schreiben("UPDATE auftrag SET aktion=?, ohne_papierkorb=? WHERE quelle=? AND ziel=? AND nur_ordner=?",
                       args.aktion, int(args.ohne_papierkorb), quelle, ziel, ordner)
    a = speicher.lesen("SELECT * FROM auftrag WHERE quelle=? AND ziel=? AND nur_ordner=?", quelle, ziel, ordner)[0]
    stopp, ergebnis = threading.Event(), []
    signal.signal(signal.SIGINT, lambda *_: stopp.set())
    faden = threading.Thread(target=lambda: ergebnis.extend(ausfuehren(einst, speicher, a, stopp)))
    faden.start()

    def stand():
        return next(x for x in speicher.auftraege() if x["id"] == a["id"])
    while faden.is_alive():
        faden.join(2)
        x = stand()
        print(f"\r{x['erledigt'] or 0} von {x['gesamt'] or 0} Elementen", end="", flush=True)
    print()
    for o in speicher.lesen("SELECT * FROM ordner WHERE auftrag=? ORDER BY nr", a["id"]):
        print(f"{o['erledigt']:>8} / {o['gesamt']:<8} {o['bytes'] / 1e6:>10.1f} MB  {o['name']}")
    for f in speicher.lesen("SELECT * FROM fehler WHERE auftrag=?", a["id"]):
        print(f"FEHLER {f['ordner']} ({f['erstellt']}): {f['grund']}")
    status, meldung = ergebnis
    speicher.status(a["id"], status, meldung)
    print(f"Ergebnis: {status} {meldung}")
    return 0 if status in ("fertig", "geprueft") and not meldung else 1


def main():
    p = argparse.ArgumentParser(prog="umzug", description="Postfächer in einen anderen Microsoft-365-Tenant kopieren")
    u = p.add_subparsers(dest="aktion", required=True)
    u.add_parser("web", help="Weboberfläche starten")
    for aktion in ("pruefen", "kopieren"):
        x = u.add_parser(aktion)
        x.add_argument("--quelle", required=True)
        x.add_argument("--ziel", required=True)
        x.add_argument("--ordner", help="nur dieser Ordner samt Unterordnern")
        x.add_argument("--ohne-papierkorb", action="store_true")
    args = p.parse_args()
    return web() if args.aktion == "web" else einzeln(args)


if __name__ == "__main__":
    sys.exit(main())
