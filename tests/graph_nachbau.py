"""Nachgebauter Graph-Server für die Tests."""
import base64
import collections
import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from umzug import kern as u


class MB:
    def __init__(s, mid): s.id, s.f, s.i, s.n = mid, {}, {}, 0
    def add(s, name, parent=None, wk=None, typ="IPF.Note", ft="1", hidden=False):
        s.n += 1; fid = f"{s.id[4:6]}/F+{s.n}=="
        s.f[fid] = dict(id=fid, displayName=name, parent=parent, wellKnownName=wk, type=typ, ft=ft, isHidden=hidden); s.i[fid] = []
        return fid
    def item(s, fid, data, size=1000):
        s.n += 1; iid = f"I/{s.n}+="; s.i[fid].append(dict(id=iid, data=data, size=size, type="IPM.Note")); return iid

def world():
    a, b = MB("MBX:a1@t1"), MB("MBX:b2@t2")
    inbox = a.add("Posteingang", wk="inbox"); k = a.add("Kunden/A & B", inbox); k2 = a.add("Tief", k)
    a.add("Postausgang", wk="outbox"); a.add("Suche", ft="2"); a.add("Geheim", hidden=True)
    t = a.add("Test"); t2 = a.add("Test2", t); cal = a.add("Kalender", wk="calendar", typ="IPF.Appointment")
    tr = a.add("Gelöscht", wk="deleteditems")
    for f, n in ((inbox, 250), (k, 45), (k2, 3), (t, 1), (t2, 1), (cal, 7), (tr, 2)):
        for x in range(n): a.item(f, base64.b64encode(f"{f}-{x}".encode()).decode())
    b.add("Inbox", wk="inbox"); b.add("Calendar", wk="calendar", typ="IPF.Appointment"); b.add("Deleted Items", wk="deleteditems")
    return {"alt": a, "neu": b}

S = {}
class H(BaseHTTPRequestHandler):
    def log_message(s, *a): pass
    def out(s, c, o, h={}):
        d = json.dumps(o).encode(); s.send_response(c)
        for k, v in h.items(): s.send_header(k, v)
        s.send_header("Content-Length", str(len(d))); s.end_headers(); s.wfile.write(d)
    def do_GET(s): s.go("GET")
    def do_POST(s): s.go("POST")
    def go(s, m):
        raw = s.rfile.read(int(s.headers.get("Content-Length") or 0)); p = urllib.parse.urlsplit(s.path); q = urllib.parse.parse_qs(p.query)
        seg = [urllib.parse.unquote(x) for x in p.path.strip("/").split("/")]
        base = f"http://127.0.0.1:{S['port']}"
        if seg[-1] == "token": return s.out(200, dict(access_token="T-" + seg[0].split(".")[0].replace("t3", "alt") + "." + base64.urlsafe_b64encode(json.dumps({"roles": S["rechte"]}).encode()).decode().rstrip("=") + ".x", expires_in=3600))
        if seg[0] == "imp":
            assert "Authorization" not in s.headers
            time.sleep(S["langsam"])
            with S["lock"]:
                S["imp"] += 1; n = S["imp"]
                if q["authtoken"][0] in S["dead"]: return s.out(403, {"error": {"code": "x", "message": "expired"}})
                if n == 5: S["dead"].add(q["authtoken"][0]); return s.out(403, {"error": {"code": "x", "message": "expired"}})
                if n in S["throttle"]: return s.out(429, {"error": {"code": "TooMany", "message": ""}}, {"Retry-After": "1"})
                j = json.loads(raw); assert j["Mode"] == "create"
                S["w"]["neu"].item(j["FolderId"], j["Data"]); return s.out(200, {"itemId": "x", "changeKey": "y"})
        ten = s.headers["Authorization"][9:].split(".")[0]; w = S["w"][ten]; S["log"].append((ten, m, p.path))
        if seg == ["users"]: return s.out(200, {"value": [{"mail": f"Support@{ten}.ch"}, {"mail": None}, {"mail": f"info@{ten}.ch"}]})
        if seg[0] == "users": return s.out(200, {"primaryMailboxId": w.id})
        assert seg[:3] == ["admin", "exchange", "mailboxes"] and seg[3] == w.id, (seg, w.id)
        r = seg[4:]
        if r == ["exportItems"]:
            ids = json.loads(raw)["itemIds"]; assert len(ids) <= 20
            if S["bad"] in ids and len(ids) > 1: return s.out(400, {"error": {"code": "Bad", "message": "kaputt"}})
            al = {i["id"]: i for l in w.i.values() for i in l}
            return s.out(200, {"value": [dict(itemId=i, error={"code": "Corrupt"}) if i == S["bad"] else dict(itemId=i, data=al[i]["data"]) for i in ids]})
        if r == ["createImportSession"]:
            S["ses"] += 1
            return s.out(201, dict(importUrl=f"{base}/imp?authtoken=s{S['ses']}", expirationDateTime=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + 3000)) + ".1052906Z"))
        if r[-1] == "items": L = [{k: i[k] for k in ("id", "size", "type")} for i in w.i[r[1]]]
        else:
            par = None if r == ["folders"] else r[1]
            if m == "POST":
                j = json.loads(raw); assert not any(f["parent"] == par and f["displayName"] == j["displayName"] for f in w.f.values())
                return s.out(201, {"id": w.add(j["displayName"], par, typ=j["type"])})
            L = [dict({k: f[k] for k in ("id", "displayName", "wellKnownName", "type", "isHidden")}, childFolderCount=sum(c["parent"] == f["id"] for c in w.f.values()), singleValueExtendedProperties=[dict(id="Integer 0x3601", value=f["ft"])]) for f in w.f.values() if f["parent"] == par]
        sk = int(q.get("$skip", ["0"])[0]); top = min(int(q.get("$top", ["10"])[0]), 100); o = {"value": L[sk:sk + top]}
        if sk + top < len(L): o["@odata.nextLink"] = f"{base}{urllib.parse.quote(p.path, safe='/%:@')}?$top={top}&$skip={sk + top}"
        s.out(200, o)

srv = ThreadingHTTPServer(("127.0.0.1", 0), H); S["port"] = srv.server_port; threading.Thread(target=srv.serve_forever, daemon=True).start()
B = f"http://127.0.0.1:{S['port']}"; u.GRAPH = B; u.LOGIN = B; u.IMPORT_PREFIX = B + "/"


def reset(**k):
    S.update(w=world(), lock=threading.Lock(), imp=0, ses=0, dead=set(), throttle=set(), log=[], bad=None, langsam=0, rechte=sorted(u.RECHTE))
    S.update(k)


def tree(w):
    def path(f):
        return (path(w.f[f["parent"]]) if f["parent"] else ()) + (f["wellKnownName"] or f["displayName"],)
    return {path(f): collections.Counter(i["data"] for i in w.i[k]) for k, f in w.f.items()
            if f["ft"] == "1" and not f["isHidden"] and f["wellKnownName"] != "outbox"}
