"""Start der Weboberfläche: python -m umzug"""
import dataclasses
import os
import pathlib
import signal
import sqlite3
import sys
import threading

from .ablauf import Ablauf
from .speicher import Speicher
from .web import server


@dataclasses.dataclass
class Einstellungen:
    daten: str
    passwort: str = dataclasses.field(repr=False)
    parallel: int       # 0 = unbegrenzt
    port: int


def main():
    passwort = os.environ.get("WEB_PASSWORT")
    if not passwort:
        sys.exit("WEB_PASSWORT fehlt (siehe .env.beispiel).")
    einst = Einstellungen(
        daten=os.environ.get("DATEN") or str(pathlib.Path.home() / "ms365-email-tenant-copy-macos"),
        passwort=passwort, parallel=int(os.environ.get("PARALLEL_POSTFAECHER") or 0),
        port=int(os.environ.get("PORT") or 8095))
    try:
        speicher = Speicher(einst.daten)
    except (OSError, sqlite3.Error) as f:
        sys.exit(f"Datenordner {einst.daten} nicht beschreibbar ({f}). "
                 "Im Container muss der Ordner auf dem Host dem Benutzer 99:100 gehören (siehe README).")
    ablauf = Ablauf(einst, speicher)
    s = server(einst, speicher, ablauf)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: threading.Thread(target=s.shutdown).start())
    print(f"ms365-email-tenant-copy-macos läuft auf Port {einst.port}", flush=True)
    s.serve_forever()
    ablauf.beenden()


if __name__ == "__main__":
    main()
