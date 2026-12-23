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
  id INTEGER PRIMARY KEY, quelle_tenant INTEGER NOT NULL, quelle TEXT NOT NULL,
  ziel_tenant INTEGER NOT NULL, ziel TEXT NOT NULL, nur_ordner TEXT NOT NULL DEFAULT '',
  ohne_papierkorb INTEGER NOT NULL DEFAULT 0, aktion TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'bereit', meldung TEXT NOT NULL DEFAULT '', beginn TEXT, ende TEXT,
  UNIQUE (quelle_tenant, quelle, ziel_tenant, ziel, nur_ordner));
CREATE TABLE IF NOT EXISTS tenant (
  id INTEGER PRIMARY KEY, tenant TEXT NOT NULL UNIQUE, app_id TEXT NOT NULL,
  geheimnis TEXT NOT NULL, pruefung TEXT NOT NULL DEFAULT '');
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
            spalten = {z["name"] for z in self.db.execute("PRAGMA table_info(tenant)")}
            if "tenant_id" in spalten:      # Vorversion mit Domänen: Kopierstand behalten, Rest neu eingeben
                for t in ("tenant", "domaene", "auftrag", "ordner", "fehler"):
                    self.db.execute(f"DROP TABLE IF EXISTS {t}")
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

    def anlegen(self, quelle_tenant, quelle, ziel_tenant, ziel, nur_ordner="", ohne_papierkorb=False):
        return self.schreiben("INSERT OR IGNORE INTO auftrag (quelle_tenant, quelle, ziel_tenant, ziel, nur_ordner, "
                              "ohne_papierkorb) VALUES (?,?,?,?,?,?)",
                              quelle_tenant, quelle, ziel_tenant, ziel, nur_ordner, int(ohne_papierkorb))

    def tenants(self):
        return self.lesen("SELECT * FROM tenant ORDER BY tenant")

    def tenant(self, nr):
        z = self.lesen("SELECT * FROM tenant WHERE id=?", nr)
        return z[0] if z else None

    def tenant_speichern(self, nr, tenant, app_id, geheimnis):
        """Leeres Geheimnis lässt das gespeicherte unverändert. Liefert eine Fehlermeldung oder ''."""
        try:
            if nr is None:
                self.schreiben("INSERT INTO tenant (tenant, app_id, geheimnis) VALUES (?,?,?)", tenant, app_id, geheimnis)
            else:
                self.schreiben("UPDATE tenant SET tenant=?, app_id=?, pruefung='', "
                               "geheimnis=CASE WHEN ?='' THEN geheimnis ELSE ? END WHERE id=?",
                               tenant, app_id, geheimnis, geheimnis, nr)
        except sqlite3.IntegrityError:
            return f"{tenant} ist schon eingetragen."
        return ""

    def tenant_loeschen(self, nr):
        if self.lesen("SELECT 1 FROM auftrag WHERE quelle_tenant=? OR ziel_tenant=? LIMIT 1", nr, nr):
            return "Der Tenant wird noch von Postfächern in der Liste verwendet."
        self.schreiben("DELETE FROM tenant WHERE id=?", nr)
        return ""

    def auftraege(self):
        return self.lesen("""SELECT a.*, o.*, q.tenant AS quelle_name, z.tenant AS ziel_name,
              (SELECT COUNT(*) FROM fehler f WHERE f.auftrag=a.id) AS fehler
            FROM auftrag a LEFT JOIN tenant q ON q.id=a.quelle_tenant LEFT JOIN tenant z ON z.id=a.ziel_tenant
            LEFT JOIN (SELECT auftrag, SUM(gesamt) AS gesamt, SUM(erledigt) AS erledigt,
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
