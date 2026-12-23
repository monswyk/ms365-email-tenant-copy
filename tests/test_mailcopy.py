import base64
import contextlib
import json
import pathlib
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request

from mailcopy import core, runner, web
from mailcopy.store import Store
from tests.fake_graph import reset, state

APP = "11111111-2222-3333-4444-555555555555"
TENANTS = {"source_tenant": 1, "target_tenant": 2}
JOB = {**TENANTS, "source": "a@old.example", "target": "a@new.example"}


def new_store(directory):
    store = Store(directory)
    if not store.tenants():
        store.save_tenant(None, "old.onmicrosoft.com", APP, "x")
        store.save_tenant(None, "new.onmicrosoft.com", APP, "x")
    return store


def wait_for(condition, seconds=20):
    end = time.time() + seconds
    while not condition():
        assert time.time() < end, "timed out"
        time.sleep(0.02)


class Base(unittest.TestCase):
    def assert_same(self):
        self.assertEqual(state.boxes["old"].tree(), state.boxes["new"].tree())


class Copying(Base):
    def setUp(self):
        reset()
        self.store = new_store(tempfile.mkdtemp())

    def run_job(self, action="copy", folder="", skip_trash=False, move=False, root=""):
        self.store.add_job(1, "a@old.example", 2, "a@new.example", folder, skip_trash, target_root=root)
        job = dict(self.store.read("SELECT * FROM job WHERE only_folder=? AND target_root=?", folder, root)[0], action=action, move=move)
        result = runner.execute(self.store, job, threading.Event())
        return result, next(j for j in self.store.jobs() if j["id"] == job["id"])

    def test_check_copies_nothing(self):
        result, job = self.run_job("check")
        self.assertEqual((result, job["total"], state.imports), (("checked", ""), 309, 0))

    def test_folder_then_everything_then_again(self):
        self.run_job(folder="Test")
        self.assertEqual(sum(sum(c.values()) for c in state.boxes["new"].tree().values()), 2)
        self.assertEqual(self.run_job()[0], ("done", ""))
        self.assert_same()
        before = state.imports
        self.run_job()
        self.assertEqual(state.imports, before)

    def test_source_is_only_read(self):
        self.run_job()
        self.assertTrue(all(m == "GET" or p.endswith("/exportItems") for name, m, p in state.log if name == "old"))

    def test_throttling(self):
        state.throttled = {3, 9, 10}
        self.assertEqual(self.run_job()[0], ("done", ""))
        self.assert_same()

    def test_broken_item_is_reported_and_retried(self):
        old = state.boxes["old"]
        inbox = next(fid for fid, f in old.folders.items() if f["wellKnownName"] == "inbox")
        state.broken = old.items[inbox][30]["id"]
        result, job = self.run_job()
        self.assertEqual((result[0], job["errors"], job["done"]), ("done", 1, 308))
        state.broken = None
        self.assertEqual(self.run_job()[0], ("done", ""))
        self.assert_same()

    def test_skip_trash(self):
        self.assertEqual(self.run_job(skip_trash=True)[1]["total"], 307)

    def test_folder_name_with_slash_and_other_case(self):
        result, job = self.run_job(folder="posteingang/CUSTOMERS/a & b")
        self.assertEqual((result, job["total"]), (("done", ""), 48))
        self.assertEqual(self.run_job(), (("done", ""), self.store.jobs()[1]))
        self.assert_same()

    def new_inbox(self):
        new = state.boxes["new"]
        return new.items[next(fid for fid, f in new.folders.items() if f["wellKnownName"] == "inbox")]

    def test_validation(self):
        job = self.run_job()[1]
        self.assertEqual((job["valid"], job["invalid"]), (309, 0))
        self.new_inbox()[0]["data"] = "changed"
        self.new_inbox()[1]["flags"] = "9"              # a draft
        del self.new_inbox()[2]
        imports = state.imports
        result, job = self.run_job("validate")
        self.assertEqual((job["valid"], job["invalid"], state.imports), (306, 3, imports))
        self.assertEqual(result, ("done", "Problems: 3, see errors"))
        reasons = [r[0] for r in self.store.read("SELECT reason FROM error")]
        self.assertCountEqual(reasons, ["Validation: different subject", "Validation: different draft state",
                                   "Validation: not in the target folder (missing, moved or deleted)"])

    def test_target_folder(self):
        job = self.run_job(root="Migration/2026")[1]
        self.assertEqual((job["valid"], job["invalid"]), (309, 0))
        tree = state.boxes["new"].tree()
        self.assertEqual(sum(tree[("Migration", "2026", "Posteingang")].values()), 250)
        self.assertEqual(sum(tree[("Migration", "2026", "Posteingang", "Customers/A & B", "Deep")].values()), 3)
        self.assertEqual(sum(tree[("inbox",)].values()), 0)
        imports = state.imports
        self.run_job(root="Migration/2026")
        self.assertEqual(state.imports, imports)
        self.run_job()                                  # a copy to the original place is independent
        self.assertEqual(sum(state.boxes["new"].tree()[("inbox",)].values()), 250)

    def test_unknown_folder(self):
        self.assertEqual(self.run_job(folder="Missing")[0][0], "failed")

    def test_source_safeguard(self):
        source, _ = core.connect(self.store, {**JOB, "move": 0}, threading.Event())
        for method, url in (("POST", source.url + "/folders"), ("DELETE", source.folder_url("x") + "/items/y")):
            with self.assertRaises(RuntimeError):
                source.request(method, url)

    def move(self, **options):
        state.roles = sorted(core.PERMISSIONS | {core.MOVE_PERMISSION})
        return self.run_job(move=True, **options)

    def left(self):
        return sum(sum(c.values()) for c in state.boxes["old"].tree().values())

    def test_move(self):
        before = state.boxes["old"].tree()
        result, job = self.move()
        self.assertEqual(result, ("done", ""))
        self.assertEqual(state.boxes["new"].tree(), before)
        # 7 appointments and 3 messages with a read receipt request stay
        self.assertEqual((job["deleted"], job["kept"], self.left()), (299, 10, 10))

    def test_move_after_copy(self):
        self.run_job()
        imports = state.imports
        self.assertEqual(self.move()[1]["deleted"], 299)
        self.assertEqual(state.imports, imports)

    def test_move_deletes_only_what_is_in_the_target(self):
        self.run_job()
        new = state.boxes["new"]
        inbox = next(fid for fid, f in new.folders.items() if f["wellKnownName"] == "inbox")
        new.items[inbox] = new.items[inbox][:100]       # as if 150 items were missing in the target
        job = self.move()[1]
        self.assertEqual((job["deleted"], job["invalid"], self.left()), (149, 150, 160))

    def test_move_keeps_items_that_failed(self):
        old = state.boxes["old"]
        inbox = next(fid for fid, f in old.folders.items() if f["wellKnownName"] == "inbox")
        state.broken = old.items[inbox][30]["id"]
        self.move()
        self.assertIn(state.broken, [i["id"] for i in old.items[inbox]])

    def test_move_needs_permission(self):
        self.assertEqual(self.run_job(move=True)[0][0], "failed")
        self.assertEqual((state.imports, self.left()), (0, 309))

    def test_database_of_the_first_version(self):
        directory = tempfile.mkdtemp()
        with contextlib.closing(sqlite3.connect(directory + "/state.sqlite")) as db:
            db.executescript("""CREATE TABLE copied (source TEXT, target TEXT, item TEXT,
                PRIMARY KEY (source, target, item)) WITHOUT ROWID; INSERT INTO copied VALUES ('a','b','c');
                CREATE TABLE folder (job INTEGER, position INTEGER, name TEXT, total INTEGER, done INTEGER DEFAULT 0,
                size INTEGER DEFAULT 0, done_size INTEGER DEFAULT 0, PRIMARY KEY (job, position));
                CREATE TABLE job (id INTEGER PRIMARY KEY, source_tenant INTEGER NOT NULL, source TEXT NOT NULL,
                target_tenant INTEGER NOT NULL, target TEXT NOT NULL, only_folder TEXT NOT NULL DEFAULT '',
                skip_trash INTEGER NOT NULL DEFAULT 0, action TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'ready', message TEXT NOT NULL DEFAULT '', started TEXT, ended TEXT,
                UNIQUE (source_tenant, source, target_tenant, target, only_folder));
                INSERT INTO job (id, source_tenant, source, target_tenant, target) VALUES (7, 1, 'x', 2, 'y');""")
        self.assertEqual(Store(directory).copied("a", "b"), {"c": ""})
        store = Store(directory)
        self.assertEqual([(j["id"], j["source"], j["target_root"]) for j in store.jobs()], [(7, "x", "")])
        self.assertEqual((store.add_job(1, "x", 2, "y"), store.add_job(1, "x", 2, "y", target_root="M")), (0, 1))

    def test_upload_limit(self):
        before = core.UPLOAD_WINDOW, core.UPLOAD_BYTES
        core.UPLOAD_WINDOW, core.UPLOAD_BYTES = 1, 100
        try:
            throttle, start = core.Throttle(threading.Event()), time.monotonic()
            for _ in range(3):
                throttle.wait(60)
            self.assertGreaterEqual(time.monotonic() - start, 1.9)
        finally:
            core.UPLOAD_WINDOW, core.UPLOAD_BYTES = before


class Web(Base):
    def setUp(self):
        reset(delay=0.02)
        self.directory = tempfile.mkdtemp()
        self.start()

    def start(self):
        self.store = new_store(self.directory)
        self.runner = runner.Runner(self.store)
        self.server = web.create_server(self.store, self.runner, "secret", 0, "127.0.0.1")
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, path, form=None, password="secret", **headers):
        headers["Authorization"] = "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()
        data = None if form is None else urllib.parse.urlencode(form).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + path, data, headers)) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def status(self, job_id=1):
        return self.store.read("SELECT status FROM job WHERE id=?", job_id)[0][0]

    def test_sign_in_and_foreign_origin(self):
        self.assertEqual(self.call("/", password="wrong")[0], 401)
        self.assertEqual(self.call("/health", password="wrong")[0], 200)
        self.assertEqual(self.call("/new", JOB, Origin="https://evil.example")[0], 403)
        self.assertEqual(self.store.jobs(), [])

    def test_settings(self):
        form = {"tenant": "T3.onmicrosoft.com", "app_id": APP, "secret": "top-secret"}
        self.assertEqual(self.call("/settings/new", {**form, "app_id": "nonsense"})[0], 400)
        self.assertEqual(self.call("/settings/new", {**form, "tenant": "old.onmicrosoft.com"})[0], 400)
        code, html = self.call("/settings/new", form)
        self.assertEqual(code, 200)
        self.assertIn("t3.onmicrosoft.com", html)
        self.assertNotIn("top-secret", html)
        self.call("/settings/3", {**form, "secret": ""})
        self.assertEqual(self.store.tenant(3)["secret"], "top-secret")
        self.assertIn("all permissions for copying granted", self.call("/settings/3/check", {})[1])
        state.roles = ["User.Read.All"]
        self.assertIn("Consent missing for: MailboxFolder", self.call("/settings/3/check", {})[1])
        self.call("/settings/3/delete", {})
        self.assertIsNone(self.store.tenant(3))

    def test_mailbox_list(self):
        self.assertEqual(json.loads(self.call("/settings/1/mailboxes")[1]),
                         {"mailboxes": ["info@old.example", "support@old.example"]})

    def test_folder_list(self):
        folders = json.loads(self.call("/settings/1/folders?mailbox=a@old.example")[1])["folders"]
        self.assertIn("Posteingang/Customers/A & B/Deep", folders)
        self.assertIn("Test/Test2", folders)
        self.assertFalse({"Outbox", "Search", "Secret"} & set(folders))

    def test_job_form(self):
        for wrong in ({"source_tenant": ""}, {"target": ""}, {"target_tenant": 1, "target": JOB["source"]}):
            self.assertEqual(self.call("/new", {**JOB, **wrong})[0], 400)
        self.assertEqual(self.call("/new", JOB)[0], 200)
        self.assertEqual(self.call("/new", JOB)[0], 400)                    # already in the list
        self.assertEqual(self.call("/settings/1/delete", {})[0], 400)       # still in use

    def test_escaping(self):
        self.call("/new", {**JOB, "source": "<script>@old.example"})
        self.assertNotIn("<script>@old", self.call("/")[1])

    def test_stop_and_restart_without_duplicates(self):
        self.call("/new", JOB)
        self.assertIn("Start copying", self.call("/")[1])
        self.call("/job/1/copy", {})
        wait_for(lambda: state.imports > 40)
        self.assertIn("In progress (1)", self.call("/")[1])
        self.call("/job/1/stop", {})
        wait_for(lambda: self.status() == "stopped")
        self.assertIn("Resume copying", self.call("/")[1])
        self.call("/job/1/copy", {})
        wait_for(lambda: state.imports > 120)
        self.runner.close()                 # as when the container stops
        self.assertEqual(self.status(), "waiting")
        self.start()                        # the new container resumes on its own
        wait_for(lambda: self.status() == "done")
        self.assert_same()
        self.assertIn("Copy new items", self.call("/job/1")[1])

    def test_same_mailbox_never_twice(self):
        self.call("/new", JOB)
        self.call("/new", {**JOB, "only_folder": "Test"})
        self.call("/job/1/copy", {})
        self.call("/job/2/copy", {})
        self.assertEqual((self.status(1), self.status(2)), ("running", "waiting"))
        wait_for(lambda: self.status(2) == "done")
        self.assert_same()

    def test_many_at_once(self):
        for i in range(6):
            self.call("/new", {**TENANTS, "source": f"s{i}@old.example", "target": f"t{i}@new.example"})
            self.call(f"/job/{i + 1}/check", {})
        wait_for(lambda: all(self.status(i + 1) == "checked" for i in range(6)))


class Readme(unittest.TestCase):
    def test_compose_file_is_up_to_date(self):
        root = pathlib.Path(__file__).parent.parent
        self.assertIn((root / "compose.yaml").read_text(encoding="utf-8"), (root / "README.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
