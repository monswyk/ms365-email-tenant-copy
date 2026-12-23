"""Arbeitet Aufträge ab, mehrere Postfächer gleichzeitig."""
import threading
import traceback

from . import kern
from .speicher import Melder, jetzt


def ausfuehren(speicher, a, stopp):
    """Führt einen Auftrag aus und liefert (status, meldung)."""
    melder = Melder(speicher, a["id"])
    try:
        quelle, ziel = kern.verbinden(speicher, a, stopp)
        if a["aktion"] == "pruefen":
            kern.pruefen(quelle, melder, a["nur_ordner"], a["ohne_papierkorb"])
            return "geprueft", ""
        kern.kopieren(quelle, ziel, speicher, melder, a["nur_ordner"], a["ohne_papierkorb"])
        n = speicher.lesen("SELECT COUNT(*) FROM fehler WHERE auftrag=?", a["id"])[0][0]
        return "fertig", f"Nicht kopiert: {n}, siehe Fehler" if n else ""
    except kern.Abbruch:
        return "angehalten", ""
    except kern.GraphFehler as f:
        return "fehler", str(f)
    except Exception as f:      # ein kaputter Auftrag darf die anderen nicht mitreissen
        traceback.print_exc()
        return "fehler", f"Unerwarteter Fehler: {type(f).__name__}"


class Ablauf:
    def __init__(self, einst, speicher):
        self.einst, self.s = einst, speicher
        self.laufend, self.sperre = {}, threading.RLock()
        self.ende = False
        # Nach einem Neustart des Containers von selbst weitermachen.
        speicher.schreiben("UPDATE auftrag SET status='wartet' WHERE status='laeuft'")
        self.anstossen()

    def starten(self, nr, aktion):
        with self.sperre:
            if nr not in self.laufend:
                self.s.schreiben("UPDATE auftrag SET status='wartet', aktion=?, meldung='' WHERE id=?", aktion, nr)
        self.anstossen()

    def anhalten(self, nr):
        with self.sperre:
            if nr in self.laufend:
                self.laufend[nr][1].set()
            else:
                self.s.schreiben("UPDATE auftrag SET status='angehalten' WHERE id=? AND status='wartet'", nr)

    def loeschen(self, nr):
        with self.sperre:
            if nr not in self.laufend:
                for sql in ("DELETE FROM auftrag WHERE id=?", "DELETE FROM ordner WHERE auftrag=?",
                            "DELETE FROM fehler WHERE auftrag=?"):
                    self.s.schreiben(sql, nr)

    @staticmethod
    def benutzt(a):
        return {(a["quelle_tenant"], a["quelle"]), (a["ziel_tenant"], a["ziel"])}

    def anstossen(self):
        with self.sperre:
            for a in self.s.lesen("SELECT * FROM auftrag WHERE status='wartet' ORDER BY id"):
                belegt = set().union(*(self.benutzt(b) for b, _, _ in self.laufend.values()))
                if self.ende or (self.einst.parallel and len(self.laufend) >= self.einst.parallel):
                    return
                # Nie zwei Aufträge auf demselben Postfach: das gäbe Doppelte.
                if self.benutzt(a) & belegt:
                    continue
                stopp = threading.Event()
                faden = threading.Thread(target=self._lauf, args=(a, stopp), daemon=True)
                self.laufend[a["id"]] = (a, stopp, faden)
                self.s.schreiben("UPDATE auftrag SET status='laeuft', meldung='', beginn=?, ende=NULL WHERE id=?",
                                 jetzt(), a["id"])
                faden.start()

    def _lauf(self, a, stopp):
        status, meldung = ausfuehren(self.s, a, stopp)
        with self.sperre:
            if status == "angehalten" and self.ende:
                status = "wartet"
            self.s.schreiben("UPDATE auftrag SET status=?, meldung=?, ende=? WHERE id=?",
                             status, meldung, jetzt(), a["id"])
            del self.laufend[a["id"]]
        self.anstossen()

    def beenden(self):
        with self.sperre:
            self.ende = True
            faeden = [f for _, stopp, f in self.laufend.values() if not stopp.set()]
        for f in faeden:
            f.join(50)
