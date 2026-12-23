"""SQLite: was ist kopiert, welche Aufträge gibt es, was ging schief."""
import datetime as dt
import os
import pathlib
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS kopiert (
  quelle TEXT, ziel TEXT, element TEXT, PRIMARY KEY (quelle, ziel, element)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS auftrag (
  id INTEGER PRIMARY KEY, quelle TEXT NOT NULL, ziel TEXT NOT NULL, nur_ordner TEXT NOT NULL DEFAULT '',
  ohne_papierkorb INTEGER NOT NULL DEFAULT 0, aktion TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'bereit', meldung TEXT NOT NULL DEFAULT '', beginn TEXT, ende TEXT,
  UNIQUE (quelle, ziel, nur_ordner));
CREATE TABLE IF NOT EXISTS tenant (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, tenant_id TEXT NOT NULL, app_id TEXT NOT NULL,
  geheimnis TEXT NOT NULL, pruefung TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS domaene (
  domaene TEXT PRIMARY KEY, tenant INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS ordner (
  auftrag INTEGER, nr INTEGER, name TEXT, gesamt INTEGER, erledigt INTEGER DEFAULT 0,
  bytes INTEGER DEFAULT 0, bytes_erledigt INTEGER DEFAULT 0, PRIMARY KEY (auftrag, nr));
CREATE TABLE IF NOT EXISTS fehler (
  auftrag INTEGER, ordner TEXT, typ TEXT, erstellt TEXT, bytes INTEGER, grund TEXT);
"""


def jetzt():
    return dt.datetime.now().strftime("%d.%m.%Y %H:%M")


class Speicher:
    def __init__(self, ordner):
        pathlib.Path(ordner).mkdir(parents=True, exist_ok=True)
        datei = pathlib.Path(ordner) / "stand.sqlite"
        datei.touch(mode=0o600)
        os.chmod(datei, 0o600)      # enthält Clientgeheimnisse
        self.db = sqlite3.connect(datei, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.sperre = threading.RLock()
        with self.sperre, self.db:
            self.db.executescript(SCHEMA)

    def lesen(self, sql, *werte):
        with self.sperre:
            return self.db.execute(sql, werte).fetchall()

    def schreiben(self, sql, *werte):
        with self.sperre, self.db:
            return self.db.execute(sql, werte).rowcount

    def fertige(self, quelle, ziel):
        return {z[0] for z in self.lesen("SELECT element FROM kopiert WHERE quelle=? AND ziel=?", quelle, ziel)}

    def merken(self, quelle, ziel, element):
        self.schreiben("INSERT OR IGNORE INTO kopiert VALUES (?,?,?)", quelle, ziel, element)

    def anlegen(self, quelle, ziel, nur_ordner, ohne_papierkorb):
        return self.schreiben("INSERT OR IGNORE INTO auftrag (quelle, ziel, nur_ordner, ohne_papierkorb) "
                              "VALUES (?,?,?,?)", quelle, ziel, nur_ordner, int(ohne_papierkorb))

    def tenants(self):
        return self.lesen("""SELECT t.*, (SELECT GROUP_CONCAT(domaene, ', ') FROM
            (SELECT domaene FROM domaene WHERE tenant=t.id ORDER BY domaene)) AS domaenen FROM tenant t ORDER BY name""")

    def tenant_fuer(self, adresse):
        z = self.lesen("SELECT t.* FROM tenant t JOIN domaene d ON d.tenant=t.id WHERE d.domaene=?",
                       adresse.rpartition("@")[2].lower())
        return z[0] if z else None

    def tenant_speichern(self, nr, name, tenant_id, app_id, geheimnis, domaenen):
        """Leeres Geheimnis lässt das gespeicherte unverändert. Liefert eine Fehlermeldung oder ''."""
        with self.sperre, self.db:
            for d in domaenen:
                z = self.db.execute("SELECT t.id, t.name FROM domaene d JOIN tenant t ON t.id=d.tenant "
                                    "WHERE d.domaene=?", (d,)).fetchone()
                if z and z["id"] != nr:
                    return f"Die Domäne {d} gehört schon zu «{z['name']}»."
            if nr is None:
                nr = self.db.execute("INSERT INTO tenant (name, tenant_id, app_id, geheimnis) VALUES (?,?,?,?)",
                                     (name, tenant_id, app_id, geheimnis)).lastrowid
            else:
                self.db.execute("UPDATE tenant SET name=?, tenant_id=?, app_id=?, pruefung='', "
                                "geheimnis=CASE WHEN ?='' THEN geheimnis ELSE ? END WHERE id=?",
                                (name, tenant_id, app_id, geheimnis, geheimnis, nr))
                self.db.execute("DELETE FROM domaene WHERE tenant=?", (nr,))
            self.db.executemany("INSERT INTO domaene VALUES (?,?)", [(d, nr) for d in domaenen])
        return ""

    def tenant_loeschen(self, nr):
        with self.sperre, self.db:
            self.db.execute("DELETE FROM domaene WHERE tenant=?", (nr,))
            self.db.execute("DELETE FROM tenant WHERE id=?", (nr,))

    def auftraege(self):
        return self.lesen("""SELECT a.*, o.*, (SELECT COUNT(*) FROM fehler f WHERE f.auftrag=a.id) AS fehler
            FROM auftrag a LEFT JOIN (SELECT auftrag, SUM(gesamt) AS gesamt, SUM(erledigt) AS erledigt,
              SUM(bytes) AS bytes, SUM(bytes_erledigt) AS bytes_erledigt FROM ordner GROUP BY auftrag) o
            ON o.auftrag=a.id ORDER BY a.id""")

    def status(self, nr, status, meldung=""):
        self.schreiben("UPDATE auftrag SET status=?, meldung=? WHERE id=?", status, meldung, nr)


class Melder:
    """Nimmt den Fortschritt eines Auftrags entgegen."""

    def __init__(self, speicher, nr):
        self.s, self.nr = speicher, nr

    def ordnerliste(self, liste):
        with self.s.sperre, self.s.db:
            self.s.db.execute("DELETE FROM ordner WHERE auftrag=?", (self.nr,))
            self.s.db.execute("DELETE FROM fehler WHERE auftrag=?", (self.nr,))
            self.s.db.executemany("INSERT INTO ordner (auftrag, nr, name, gesamt) VALUES (?,?,?,?)",
                                  [(self.nr, i, n, g) for i, (n, g) in enumerate(liste)])

    def fortschritt(self, i, gesamt, erledigt, groesse, bytes_erledigt):
        self.s.schreiben("UPDATE ordner SET gesamt=?, erledigt=?, bytes=?, bytes_erledigt=? WHERE auftrag=? AND nr=?",
                         gesamt, erledigt, groesse, bytes_erledigt, self.nr, i)

    def fehler(self, ordner, element, grund):
        self.s.schreiben("INSERT INTO fehler VALUES (?,?,?,?,?,?)", self.nr, ordner, element.get("type", ""),
                         element.get("createdDateTime", ""), element.get("size"), str(grund))
