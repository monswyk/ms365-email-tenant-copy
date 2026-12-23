"""A small Microsoft Graph imitation for the tests."""
import base64
import collections
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mailcopy import core


class FakeMailbox:
    def __init__(self, mailbox_id):
        self.id, self.folders, self.items, self.count = mailbox_id, {}, {}, 0

    def add_folder(self, name, parent=None, known=None, kind="IPF.Note", folder_type="1", hidden=False):
        self.count += 1
        fid = f"{self.id[4:6]}/F+{self.count}=="        # characters that need URL quoting
        self.folders[fid] = {"id": fid, "displayName": name, "parent": parent, "wellKnownName": known,
                             "type": kind, "folder_type": folder_type, "isHidden": hidden}
        self.items[fid] = []
        return fid

    def add_item(self, fid, data, kind="IPM.Note", receipt=False):
        self.count += 1
        item_id = f"I/{self.count}+="
        self.items[fid].append({"id": item_id, "data": data, "size": 1000, "type": kind, "receipt": receipt})
        return item_id

    def tree(self):
        """Folder path -> items, without folders that must not be copied."""
        def path(f):
            return (path(self.folders[f["parent"]]) if f["parent"] else ()) + (f["wellKnownName"] or f["displayName"],)
        return {path(f): collections.Counter(i["data"] for i in self.items[fid]) for fid, f in self.folders.items()
                if f["folder_type"] == "1" and not f["isHidden"] and f["wellKnownName"] != "outbox"}


def mailboxes():
    old, new = FakeMailbox("MBX:a1@t1"), FakeMailbox("MBX:b2@t2")
    inbox = old.add_folder("Posteingang", known="inbox")        # other mailbox language than the target
    customers = old.add_folder("Customers/A & B", inbox)
    deep = old.add_folder("Deep", customers)
    old.add_folder("Outbox", known="outbox")
    old.add_folder("Search", folder_type="2")
    old.add_folder("Secret", hidden=True)
    test = old.add_folder("Test")
    test2 = old.add_folder("Test2", test)
    calendar = old.add_folder("Kalender", known="calendar", kind="IPF.Appointment")
    deleted = old.add_folder("Gelöscht", known="deleteditems")
    for fid, n in ((inbox, 250), (customers, 45), (deep, 3), (test, 1), (test2, 1), (calendar, 7), (deleted, 2)):
        for x in range(n):
            old.add_item(fid, base64.b64encode(f"{fid}-{x}".encode()).decode(),
                         "IPM.Appointment" if fid == calendar else "IPM.Note", receipt=fid == inbox and x < 3)
    new.add_folder("Inbox", known="inbox")
    new.add_folder("Calendar", known="calendar", kind="IPF.Appointment")
    new.add_folder("Deleted Items", known="deleteditems")
    return {"old": old, "new": new}


class State:
    pass


state = State()


def reset(**changes):
    vars(state).update(boxes=mailboxes(), lock=threading.Lock(), imports=0, sessions=0, expired=set(), throttled=set(),
                       log=[], broken=None, delay=0, roles=sorted(core.PERMISSIONS))
    vars(state).update(changes)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body, headers=None):
        data = json.dumps(body).encode()
        self.send_response(status)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def fail(self, status, headers=None):
        self.reply(status, {"error": {"code": "Failed", "message": "test"}}, headers)

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def do_DELETE(self):
        self.handle_request("DELETE")

    def handle_request(self, method):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        url = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(url.query)
        parts = [urllib.parse.unquote(x) for x in url.path.strip("/").split("/")]
        if parts[-1] == "token":
            return self.token(parts[0].split(".")[0])
        if parts[0] == "import":
            return self.import_item(query["authtoken"][0], json.loads(raw))
        name = self.headers["Authorization"][len("Bearer "):].split(".")[0]
        box = state.boxes[name]
        state.log.append((name, method, url.path))
        if parts == ["users"]:
            return self.reply(200, {"value": [{"mail": f"Support@{name}.example"}, {"mail": None},
                                              {"mail": f"info@{name}.example"}]})
        if parts[0] == "users":
            return self.reply(200, {"primaryMailboxId": box.id})
        assert parts[:4] == ["admin", "exchange", "mailboxes", box.id], parts
        rest = parts[4:]
        if rest == ["exportItems"]:
            return self.export(box, json.loads(raw)["itemIds"])
        if rest == ["createImportSession"]:
            state.sessions += 1
            expires = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + 3000)) + ".1052906Z"
            return self.reply(201, {"importUrl": f"{BASE}/import?authtoken=s{state.sessions}", "expirationDateTime": expires})
        if method == "DELETE":
            assert rest[2] == "items" and query["disposalType"] == ["softDelete"]
            box.items[rest[1]] = [i for i in box.items[rest[1]] if i["id"] != rest[3]]
            self.send_response(204)
            return self.end_headers()
        if rest[-1] == "items":
            rows = [{k: i[k] for k in ("id", "size", "type")} for i in box.items[rest[1]]]
            if "$expand" in query:
                for row, i in zip(rows, box.items[rest[1]]):
                    values = {"String 0x0037": "Subject " + i["data"], "SystemTime 0x0E06": "2020-01-01T00:00:00Z",
                              "Integer 0x0E07": i.get("flags", "1"), "Boolean 0x0029": "true" if i["receipt"] else "false"}
                    row["singleValueExtendedProperties"] = [{"id": k, "value": v} for k, v in values.items()
                                                            if f"'{k}'" in query["$expand"][0]]
            return self.paged(url, query, rows)
        parent = None if rest == ["folders"] else rest[1]
        children = [f for f in box.folders.values() if f["parent"] == parent]
        if method == "POST":
            body = json.loads(raw)
            assert body["displayName"] not in [f["displayName"] for f in children]
            return self.reply(201, {"id": box.add_folder(body["displayName"], parent, kind=body["type"])})
        rows = [{**{k: f[k] for k in ("id", "displayName", "wellKnownName", "type", "isHidden")},
                 "childFolderCount": sum(c["parent"] == f["id"] for c in box.folders.values()),
                 "singleValueExtendedProperties": [{"id": "Integer 0x3601", "value": f["folder_type"]}]} for f in children]
        return self.paged(url, query, rows)

    def token(self, tenant):
        payload = base64.urlsafe_b64encode(json.dumps({"roles": state.roles}).encode()).decode().rstrip("=")
        self.reply(200, {"access_token": f"{'new' if tenant == 'new' else 'old'}.{payload}.x", "expires_in": 3600})

    def import_item(self, session, body):
        assert "Authorization" not in self.headers and body["Mode"] == "create"
        time.sleep(state.delay)
        with state.lock:
            state.imports += 1
            if state.imports == 5:
                state.expired.add(session)
            if session in state.expired:
                return self.fail(403)
            if state.imports in state.throttled:
                return self.fail(429, {"Retry-After": "1"})
            kinds = {i["data"]: i["type"] for rows in state.boxes["old"].items.values() for i in rows}
            item_id = state.boxes["new"].add_item(body["FolderId"], body["Data"], kinds[body["Data"]])
        return self.reply(200, {"itemId": item_id, "changeKey": "y"})

    def export(self, box, ids):
        assert len(ids) <= 20
        if state.broken in ids and len(ids) > 1:
            return self.fail(400)
        items = {i["id"]: i for rows in box.items.values() for i in rows}
        return self.reply(200, {"value": [{"itemId": i, "error": {"code": "Corrupt"}} if i == state.broken
                                          else {"itemId": i, "data": items[i]["data"]} for i in ids]})

    def paged(self, url, query, rows):
        skip, top = int(query.get("$skip", ["0"])[0]), int(query.get("$top", ["10"])[0])
        body = {"value": rows[skip:skip + top]}
        if skip + top < len(rows):
            more = {k: v[0] for k, v in query.items()} | {"$skip": skip + top, "$top": top}
            body["@odata.nextLink"] = f"{BASE}{url.path}?{urllib.parse.urlencode(more)}"
        self.reply(200, body)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
BASE = f"http://127.0.0.1:{server.server_port}"
threading.Thread(target=server.serve_forever, daemon=True).start()
core.GRAPH, core.LOGIN, core.IMPORT_PREFIX = BASE, BASE, BASE + "/"
