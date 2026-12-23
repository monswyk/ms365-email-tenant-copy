"""SQLite: what has been copied, which jobs exist, what went wrong."""
import datetime as dt
import os
import pathlib
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS copied (
  source TEXT, target TEXT, item TEXT, target_item TEXT NOT NULL DEFAULT '', PRIMARY KEY (source, target, item)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS tenant (
  id INTEGER PRIMARY KEY, tenant TEXT NOT NULL UNIQUE, app_id TEXT NOT NULL,
  secret TEXT NOT NULL, access TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS job (
  id INTEGER PRIMARY KEY, source_tenant INTEGER NOT NULL, source TEXT NOT NULL,
  target_tenant INTEGER NOT NULL, target TEXT NOT NULL, target_root TEXT NOT NULL DEFAULT '', only_folder TEXT NOT NULL DEFAULT '',
  skip_trash INTEGER NOT NULL DEFAULT 0, move INTEGER NOT NULL DEFAULT 0, action TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ready', message TEXT NOT NULL DEFAULT '', started TEXT, ended TEXT,
  UNIQUE (source_tenant, source, target_tenant, target, target_root, only_folder));
CREATE TABLE IF NOT EXISTS folder (
  job INTEGER, position INTEGER, name TEXT, total INTEGER, done INTEGER DEFAULT 0,
  size INTEGER DEFAULT 0, done_size INTEGER DEFAULT 0, deleted INTEGER DEFAULT 0, kept INTEGER DEFAULT 0,
  valid INTEGER, invalid INTEGER, PRIMARY KEY (job, position));
CREATE TABLE IF NOT EXISTS error (
  job INTEGER, folder TEXT, type TEXT, created TEXT, size INTEGER, reason TEXT);
"""

# Columns added after the first version.
NEW_COLUMNS = (("copied", "target_item", "TEXT NOT NULL DEFAULT ''"), ("job", "move", "INTEGER NOT NULL DEFAULT 0"),
               ("folder", "deleted", "INTEGER DEFAULT 0"), ("folder", "kept", "INTEGER DEFAULT 0"),
               ("folder", "valid", "INTEGER"), ("folder", "invalid", "INTEGER"))


def now():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


class Store:
    def __init__(self, directory):
        pathlib.Path(directory).mkdir(parents=True, exist_ok=True)
        file = pathlib.Path(directory) / "state.sqlite"
        file.touch(mode=0o600)
        os.chmod(file, 0o600)       # contains client secrets
        self.db = sqlite3.connect(file, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock, self.db:
            self.db.executescript(SCHEMA)
            for table, column, kind in NEW_COLUMNS:
                if column not in self.columns(table):
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            if "target_root" not in self.columns("job"):
                # The unique constraint changed, so the table has to be created again.
                names = ", ".join(self.columns("job"))
                self.db.executescript(f"""ALTER TABLE job RENAME TO old_job; {SCHEMA}
                    INSERT INTO job ({names}) SELECT {names} FROM old_job; DROP TABLE old_job;""")
            self.db.execute("UPDATE tenant SET access='copy' WHERE access='ok'")

    def columns(self, table):
        return [r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")]

    def read(self, sql, *values):
        with self.lock:
            return self.db.execute(sql, values).fetchall()

    def write(self, sql, *values):
        with self.lock, self.db:
            return self.db.execute(sql, values).rowcount

    def copied(self, source, target):
        """Copied items of the source and their IDs in the target."""
        return {r[0]: r[1] for r in self.read("SELECT item, target_item FROM copied WHERE source=? AND target=?", source, target)}

    def mark_copied(self, source, target, item, target_item):
        self.write("INSERT OR IGNORE INTO copied (source, target, item, target_item) VALUES (?,?,?,?)",
                   source, target, item, target_item)

    def tenants(self):
        return self.read("SELECT * FROM tenant ORDER BY tenant")

    def tenant(self, tenant_id):
        rows = self.read("SELECT * FROM tenant WHERE id=?", tenant_id)
        return rows[0] if rows else None

    def save_tenant(self, tenant_id, tenant, app_id, secret):
        """An empty secret keeps the stored one. Returns an error message or ''."""
        try:
            if tenant_id is None:
                self.write("INSERT INTO tenant (tenant, app_id, secret) VALUES (?,?,?)", tenant, app_id, secret)
            else:
                self.write("UPDATE tenant SET tenant=?, app_id=?, access='', "
                           "secret=CASE WHEN ?='' THEN secret ELSE ? END WHERE id=?",
                           tenant, app_id, secret, secret, tenant_id)
        except sqlite3.IntegrityError:
            return f"{tenant} already exists."
        return ""

    def delete_tenant(self, tenant_id):
        if self.read("SELECT 1 FROM job WHERE source_tenant=? OR target_tenant=? LIMIT 1", tenant_id, tenant_id):
            return "This tenant is still used by mailboxes in the list."
        self.write("DELETE FROM tenant WHERE id=?", tenant_id)
        return ""

    def add_job(self, source_tenant, source, target_tenant, target, only_folder="", skip_trash=False, move=False,
                target_root=""):
        return self.write("INSERT OR IGNORE INTO job (source_tenant, source, target_tenant, target, only_folder, "
                          "skip_trash, move, target_root) VALUES (?,?,?,?,?,?,?,?)",
                          source_tenant, source, target_tenant, target, only_folder, int(skip_trash), int(move),
                          target_root)

    def jobs(self):
        return self.read("""SELECT j.*, f.*, s.tenant AS source_name, t.tenant AS target_name,
              (SELECT COUNT(*) FROM error e WHERE e.job=j.id) AS errors
            FROM job j LEFT JOIN tenant s ON s.id=j.source_tenant LEFT JOIN tenant t ON t.id=j.target_tenant
            LEFT JOIN (SELECT job, SUM(total) AS total, SUM(done) AS done, SUM(size) AS size,
              SUM(done_size) AS done_size, SUM(deleted) AS deleted, SUM(kept) AS kept,
              SUM(valid) AS valid, SUM(invalid) AS invalid FROM folder GROUP BY job) f
            ON f.job=j.id ORDER BY j.id""")

    def delete_job(self, job_id):
        for sql in ("DELETE FROM job WHERE id=?", "DELETE FROM folder WHERE job=?", "DELETE FROM error WHERE job=?"):
            self.write(sql, job_id)


class Reporter:
    """Receives the progress of one job."""

    def __init__(self, store, job_id):
        self.store, self.job_id = store, job_id

    def folders(self, rows):
        with self.store.lock, self.store.db as db:
            db.execute("DELETE FROM folder WHERE job=?", (self.job_id,))
            db.execute("DELETE FROM error WHERE job=?", (self.job_id,))
            db.executemany("INSERT INTO folder (job, position, name, total) VALUES (?,?,?,?)",
                           [(self.job_id, i, name, total) for i, (name, total) in enumerate(rows)])

    def progress(self, position, total, done, size, done_size):
        self.store.write("UPDATE folder SET total=?, done=?, size=?, done_size=? WHERE job=? AND position=?",
                         total, done, size, done_size, self.job_id, position)

    def deleted(self, position, deleted, kept):
        self.store.write("UPDATE folder SET deleted=?, kept=? WHERE job=? AND position=?",
                         deleted, kept, self.job_id, position)

    def validated(self, position, valid, invalid):
        self.store.write("UPDATE folder SET valid=?, invalid=? WHERE job=? AND position=?",
                         valid, invalid, self.job_id, position)

    def error(self, folder, item, reason):
        self.store.write("INSERT INTO error VALUES (?,?,?,?,?,?)", self.job_id, folder, item.get("type", ""),
                         item.get("createdDateTime", ""), item.get("size"), str(reason))
