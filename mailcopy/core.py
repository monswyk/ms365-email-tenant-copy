"""Copy engine: transfers an Exchange Online mailbox with its folders to another tenant.

Uses the mailbox import/export API of Microsoft Graph (v1.0).
The source mailbox is only read, unless a job moves items: then verified items are soft-deleted there.
"""
import base64
import collections
import datetime as dt
import http.client
import json
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"
IMPORT_PREFIX = "https://outlook.office365.com/"

EXPORT_COUNT = 20                   # maximum per request, set by Microsoft
EXPORT_BYTES = 25 * 1024 * 1024     # avoid loading 20 large messages at once
UPLOAD_BYTES = 140 * 1000 * 1000    # Exchange allows 150 MB per 5 minutes and mailbox
UPLOAD_WINDOW = 300
PARALLEL = 3                        # Exchange allows 4 concurrent requests
ATTEMPTS = 8

# Folders whose content does not belong in a new mailbox.
SKIP = {"outbox", "searchfolders", "syncissues", "conflicts", "localfailures", "serverfailures"}
TRASH = {"deleteditems", "junkemail"}

PERMISSIONS = {"MailboxItem.ImportExport.All", "MailboxItem.Read.All", "MailboxFolder.ReadWrite.All", "User.Read.All"}
MOVE_PERMISSION = "MailboxItem.ReadWrite.All"      # needed in the source tenant for moving only

# Never deleted when moving: deleting a meeting could affect its attendees.
KEEP_TYPES = ("IPM.Appointment", "IPM.OLE.CLASS")
# Deleting these unread could notify the sender (read receipt and non-receipt requested).
RECEIPTS = ("Boolean 0x0029", "Boolean 0x0C06")
# Compared between source and target to validate a copy.
COMPARED = {"String 0x0037": "subject", "String 0x1035": "message ID", "SystemTime 0x0E06": "received time",
            "Boolean 0x0E1B": "attachments"}
FLAGS = "Integer 0x0E07"            # bit 8 marks a draft


class Stopped(Exception):
    """The job was stopped."""


class GraphError(Exception):
    def __init__(self, status, code, text):
        super().__init__(f"HTTP {status} {code}: {text}" if status else f"{code}: {text}")
        self.status = status


def http_json(method, url, headers=None, data=None, stop=None):
    """One request, repeated on throttling and network errors."""
    for attempt in range(1, ATTEMPTS + 1):
        delay = min(2 ** attempt, 120)
        req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                info = json.loads(raw)
                error = info.get("error")
                if isinstance(error, dict):
                    code, text = error.get("code", ""), error.get("message", "")
                else:
                    code, text = error or "", info.get("error_description", "")
            except (ValueError, AttributeError):
                code, text = "", raw[:200].decode("utf-8", "replace")
            if e.code not in (429, 500, 502, 503, 504) or attempt == ATTEMPTS:
                raise GraphError(e.code, code, text) from None
            try:
                delay = max(1, int(e.headers.get("Retry-After", "")))
            except ValueError:
                pass
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
            if attempt == ATTEMPTS:
                raise GraphError(0, "Network", str(e)) from None
        if stop is None:
            time.sleep(delay)
        elif stop.wait(delay):
            raise Stopped


class Tenant:
    """Signs the app in to a tenant and renews the token."""

    def __init__(self, name, app_id, secret):
        self.name, self.app_id, self.secret = name, app_id, secret
        self.token, self.expires, self.lock = None, 0, threading.Lock()

    def headers(self):
        with self.lock:
            if time.time() > self.expires - 300:
                data = urllib.parse.urlencode({
                    "client_id": self.app_id, "client_secret": self.secret,
                    "scope": "https://graph.microsoft.com/.default",
                    "grant_type": "client_credentials"}).encode()
                a = http_json("POST", f"{LOGIN}/{urllib.parse.quote(self.name)}/oauth2/v2.0/token",
                              {"Content-Type": "application/x-www-form-urlencoded"}, data)
                self.token, self.expires = a["access_token"], time.time() + int(a["expires_in"])
            return {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}


class Mailbox:
    def __init__(self, tenant, address, read_only, stop=None, may_delete=False):
        self.tenant, self.address, self.read_only, self.stop = tenant, address, read_only, stop
        self.may_delete = may_delete
        a = self.request("GET", f"{GRAPH}/users/{urllib.parse.quote(address)}/settings/exchange")
        self.id = a["primaryMailboxId"]
        self.url = f"{GRAPH}/admin/exchange/mailboxes/{urllib.parse.quote(self.id, safe=':@')}"

    def request(self, method, url, body=None):
        allowed = (method == "GET" or url.endswith("/exportItems")
                   or (self.may_delete and method == "DELETE" and "/items/" in url))
        if self.read_only and not allowed:
            raise RuntimeError("Safeguard: the source mailbox must only be read.")
        data = None if body is None else json.dumps(body).encode()
        if method == "POST" and data is None:
            data = b""
        return http_json(method, url, self.tenant.headers(), data, self.stop)

    def pages(self, url):
        while url:
            a = self.request("GET", url)
            yield from a.get("value", [])
            url = a.get("@odata.nextLink")

    def folder_url(self, folder_id):
        return f"{self.url}/folders/{urllib.parse.quote(folder_id, safe='')}"

    def folders(self, parent=None, path=()):
        """All visible folders, parents before children."""
        base = self.url + "/folders" if parent is None else self.folder_url(parent) + "/childFolders"
        query = urllib.parse.urlencode({
            "$top": 100, "$expand": "singleValueExtendedProperties($filter=id eq 'Integer 0x3601')"},
            quote_via=urllib.parse.quote)
        for f in list(self.pages(f"{base}?{query}")):
            kind = {str(p.get("value")) for p in f.get("singleValueExtendedProperties") or []}
            if "2" in kind or f.get("isHidden"):    # 2 = search folder
                continue
            f["path"] = path + (f["displayName"],)
            f["known"] = (f.get("wellKnownName") or "").lower()
            f["parent"] = parent
            yield f
            if f.get("childFolderCount"):
                yield from self.folders(f["id"], f["path"])

    def items(self, folder_id, properties=()):
        query = {"$select": "id,type,size,createdDateTime", "$top": 100}
        if properties:
            condition = " or ".join(f"id eq '{p}'" for p in properties)
            query["$expand"] = f"singleValueExtendedProperties($filter={condition})"
        return self.pages(self.folder_url(folder_id) + "/items?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote))

    def delete(self, folder_id, item_id):
        """Soft delete: the item stays recoverable for the retention time of the mailbox."""
        try:
            self.request("DELETE", f"{self.folder_url(folder_id)}/items/{urllib.parse.quote(item_id, safe='')}"
                                   "?disposalType=softDelete")
        except GraphError as e:
            if e.status != 404:     # already gone, for example after a repeated request
                raise

    def export(self, ids):
        a = self.request("POST", self.url + "/exportItems", {"itemIds": ids})
        return {e.get("itemId"): e for e in a.get("value", [])}


class Throttle:
    """Keeps uploads below the Exchange limit."""

    def __init__(self, stop):
        self.stop = stop
        self.sent, self.total, self.lock = collections.deque(), 0, threading.Lock()

    def wait(self, size):
        while True:
            with self.lock:
                now = time.monotonic()
                while self.sent and self.sent[0][0] < now - UPLOAD_WINDOW:
                    self.total -= self.sent.popleft()[1]
                if not self.sent or self.total + size <= UPLOAD_BYTES:
                    self.sent.append((now, size))
                    self.total += size
                    return
                pause = self.sent[0][0] + UPLOAD_WINDOW - now
            if self.stop.wait(min(max(pause, 0.05), 5)):
                raise Stopped


class Importer:
    def __init__(self, target):
        self.target, self.session, self.expires = target, None, 0
        self.lock, self.throttle = threading.Lock(), Throttle(target.stop)

    def _url(self, used=None):
        with self.lock:
            if self.session is None or self.session == used or time.time() > self.expires - 120:
                a = self.target.request("POST", self.target.url + "/createImportSession")
                if not a["importUrl"].startswith(IMPORT_PREFIX):
                    raise RuntimeError("Unexpected import URL.")
                self.session = a["importUrl"]
                t = dt.datetime.strptime(a["expirationDateTime"][:19], "%Y-%m-%dT%H:%M:%S")
                self.expires = t.replace(tzinfo=dt.timezone.utc).timestamp()
            return self.session

    def add(self, folder_id, stream):
        data = json.dumps({"FolderId": folder_id, "Mode": "create", "Data": stream}).encode()
        self.throttle.wait(len(data))
        url = self._url()
        for last in (False, True):
            try:
                # The URL is pre-authenticated: send no Authorization header and never log it.
                return http_json("POST", url, {"Content-Type": "application/json"}, data, self.target.stop)
            except GraphError as e:
                if last or e.status not in (401, 403):
                    raise
                url = self._url(used=url)


def comparable(path):
    """Ignores case, surrounding spaces and different Unicode spellings of umlauts."""
    return tuple(unicodedata.normalize("NFC", name).casefold().strip() for name in path)


def select(source, only_folder="", skip_trash=False):
    """Source folders to walk. Only those with active=True are filled."""
    chosen, skipped = [], []
    # Folder names may contain a slash themselves, so compare the joined paths.
    wanted = "/".join(comparable(only_folder.split("/"))) if only_folder else ""
    for f in source.folders():
        p = f["path"]
        joined = "/".join(comparable(p))
        if any(p[:len(s)] == s for s in skipped):
            continue
        if f["known"] in SKIP or (skip_trash and f["known"] in TRASH):
            skipped.append(p)
            continue
        f["active"] = not wanted or joined == wanted or joined.startswith(wanted + "/")
        if f["active"] or wanted.startswith(joined + "/"):
            chosen.append(f)
    if not any(f["active"] for f in chosen):
        raise GraphError(0, "Folder", f'"{only_folder}" not found in the source mailbox')
    return chosen


def label(folder):
    return "/".join(folder["path"])


def check(source, reporter, only_folder="", skip_trash=False):
    """Counts items and size, copies nothing."""
    folders = [f for f in select(source, only_folder, skip_trash) if f["active"]]
    reporter.folders([(label(f), f.get("totalItemCount") or 0) for f in folders])
    for i, f in enumerate(folders):
        n = size = 0
        for item in source.items(f["id"]):
            n, size = n + 1, size + (item.get("size") or 0)
        reporter.progress(i, n, 0, size, 0)


class TargetFolders:
    """Finds the matching target folder or creates it.

    With a root such as "Migration", everything is placed below that folder. The Inbox then becomes
    Migration/Inbox instead of being merged into the Inbox of the target.
    """

    def __init__(self, target, root=""):
        self.target, self.known, self.children, self.mapping = target, {}, {}, {}
        for f in target.folders():
            if f["known"]:
                self.known[f["known"]] = f["id"]
            self.children[(f["parent"], f["displayName"].casefold())] = f["id"]
        self.root = None
        for part in root.split("/") if root else ():
            self.root = self.child(self.root, part, "IPF.Note")

    def child(self, parent, name, kind):
        key = (parent, name.casefold())
        if key not in self.children:
            url = self.target.url + "/folders" if parent is None else self.target.folder_url(parent) + "/childFolders"
            self.children[key] = self.target.request("POST", url, {"displayName": name, "type": kind})["id"]
        return self.children[key]

    def get(self, f):
        """Returns the target ID. Default folders match regardless of mailbox language."""
        if self.root is None and f["known"] in self.known:
            target_id = self.known[f["known"]]
        else:
            if f["parent"] is not None and f["parent"] not in self.mapping:
                raise GraphError(0, "Folder", "parent folder is missing in the target")
            target_id = self.child(self.mapping.get(f["parent"], self.root), f["displayName"], f.get("type") or "IPF.Note")
        self.mapping[f["id"]] = target_id
        return target_id


def batches(items):
    batch, total = [], 0
    for item in items:
        size = item.get("size") or 0
        if batch and (len(batch) == EXPORT_COUNT or total + size > EXPORT_BYTES):
            yield batch
            batch, total = [], 0
        batch.append(item)
        total += size
    if batch:
        yield batch


def export_batch(source, batch):
    try:
        return source.export([i["id"] for i in batch])
    except GraphError:
        result = {}     # one broken item must not block the whole batch
        for i in batch:
            try:
                result.update(source.export([i["id"]]))
            except GraphError as e:
                result[i["id"]] = {"error": e}
        return result


def properties(item):
    return {p.get("id"): str(p.get("value")) for p in item.get("singleValueExtendedProperties") or []}


def must_stay(item):
    values = properties(item)
    return (any(values.get(r, "").lower() == "true" for r in RECEIPTS)
            or (item.get("type") or "").startswith(KEEP_TYPES))


def differences(original, copied):
    """Names of the compared properties that are not the same."""
    a, b = properties(original), properties(copied)
    found = [name for key, name in COMPARED.items() if a.get(key) != b.get(key)]
    if int(a.get(FLAGS, 0)) & 8 != int(b.get(FLAGS, 0)) & 8:
        found.append("draft state")
    if original.get("type") != copied.get("type"):
        found.append("item type")
    return found


def validate(target, target_id, folder, items, copied, reporter, position):
    """Compares every copied item with its original. Returns the items that match."""
    present = {i["id"]: i for i in target.items(target_id, (*COMPARED, FLAGS))}
    valid, invalid = [], 0
    for i in items:
        if i["id"] not in copied:
            continue                # reported by the caller
        found = present.get(copied[i["id"]])
        if found is None:
            problem = "not in the target folder (missing, moved or deleted)"
        else:
            problem = ", ".join(differences(i, found))
            problem = problem and "different " + problem
        if problem:
            invalid += 1
            reporter.error(label(folder), i, f"Validation: {problem}")
        else:
            valid.append(i)
    reporter.validated(position, len(valid), invalid)
    return valid


def delete_items(source, folder, items, pool, reporter, position):
    """Deletes validated items in the source."""
    running, kept = [], 0
    for i in items:
        if must_stay(i):
            kept += 1
        else:
            running.append((i, pool.submit(source.delete, folder["id"], i["id"])))
    deleted, stopped = 0, False
    for i, future in running:
        try:
            future.result()
            deleted += 1
        except Stopped:
            stopped = True
        except GraphError as e:
            reporter.error(label(folder), i, f"Copied, but not deleted in the source: {e}")
    reporter.deleted(position, deleted, kept)
    if stopped:
        raise Stopped


def copy_items(source, importer, store, destination, folder, target_id, items, copied, pool, reporter, position):
    """Copies the items of one folder that are not in copied yet and adds them there."""
    pending = [i for i in items if i["id"] not in copied]
    size = sum(i.get("size") or 0 for i in items)
    done, done_size = len(items) - len(pending), size - sum(i.get("size") or 0 for i in pending)
    reporter.progress(position, len(items), done, size, done_size)
    for batch in batches(pending):
        if source.stop.is_set():
            raise Stopped
        exported = export_batch(source, batch)
        running = []
        for i in batch:
            x = exported.get(i["id"]) or {"error": "not exported"}
            if x.get("data"):
                running.append((i, pool.submit(importer.add, target_id, x["data"])))
            else:
                reporter.error(label(folder), i, x.get("error") or "empty export")
        # Record all results before stopping, otherwise the next run would create duplicates.
        stopped = False
        for i, future in running:
            try:
                new_id = (future.result() or {}).get("itemId") or ""
            except Stopped:
                stopped = True
            except GraphError as e:
                reporter.error(label(folder), i, e)
            else:
                store.mark_copied(source.id, destination, i["id"], new_id)
                copied[i["id"]] = new_id
                done, done_size = done + 1, done_size + (i.get("size") or 0)
        reporter.progress(position, len(items), done, size, done_size)
        if stopped:
            raise Stopped


def transfer(source, target, store, reporter, only_folder="", skip_trash=False, target_root="", move=False,
             validate_only=False):
    """Copies what is missing and validates every folder. With move, validated items are then deleted in the source."""
    # Copies below different target folders are independent of each other.
    destination = target.id + ("|" + "/".join(comparable(target_root.split("/"))) if target_root else "")
    copied = store.copied(source.id, destination)
    importer = Importer(target)
    folders = select(source, only_folder, skip_trash)
    target_folders = TargetFolders(target, target_root)
    active = [f for f in folders if f["active"]]
    reporter.folders([(label(f), f.get("totalItemCount") or 0) for f in active])
    index = {f["id"]: i for i, f in enumerate(active)}

    with ThreadPoolExecutor(PARALLEL) as pool:
        for f in folders:
            if source.stop.is_set():
                raise Stopped
            try:
                target_id = target_folders.get(f)
            except GraphError as e:
                reporter.error(label(f), {"type": "FOLDER"}, e)
                continue
            if not f["active"]:
                continue
            position = index[f["id"]]
            items = list(source.items(f["id"], (*COMPARED, FLAGS, *RECEIPTS)))
            if validate_only:
                done = [i for i in items if i["id"] in copied]
                reporter.progress(position, len(items), len(done), sum(i.get("size") or 0 for i in items),
                                  sum(i.get("size") or 0 for i in done))
            else:
                copy_items(source, importer, store, destination, f, target_id, items, copied, pool, reporter, position)
            valid = validate(target, target_id, f, items, copied, reporter, position)
            if move and not validate_only:
                delete_items(source, f, valid, pool, reporter, position)


def sign_in(row):
    return Tenant(row["tenant"], row["app_id"], row["secret"])


def connect(store, job, stop):
    rows = [store.tenant(job["source_tenant"]), store.tenant(job["target_tenant"])]
    if None in rows:
        raise GraphError(0, "Settings", "the tenant is no longer configured")
    if job["move"] and MOVE_PERMISSION not in granted(rows[0]):
        raise GraphError(0, "Permission", f"moving needs {MOVE_PERMISSION} in {rows[0]['tenant']}, nothing was copied")
    source = Mailbox(sign_in(rows[0]), job["source"], True, stop, may_delete=bool(job["move"]))
    target = Mailbox(sign_in(rows[1]), job["target"], False, stop)
    if source.id == target.id:
        raise GraphError(0, "Mailbox", "source and target are the same mailbox")
    return source, target


def list_addresses(row):
    """All addresses in the tenant, including shared mailboxes."""
    tenant, url, found = sign_in(row), f"{GRAPH}/users?$select=mail&$top=999", set()
    while url:
        a = http_json("GET", url, tenant.headers())
        found.update(u["mail"].lower() for u in a.get("value", []) if u.get("mail"))
        url = a.get("@odata.nextLink")
    return sorted(found)


def list_folders(row, address):
    """Paths of all folders in a mailbox that can be copied."""
    return [label(f) for f in select(Mailbox(sign_in(row), address, True))]


def granted(row):
    """Permissions the app has in this tenant."""
    token = sign_in(row).headers()["Authorization"].split(".")[1]
    return set(json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))).get("roles", []))


def check_access(row):
    """Returns "move" (copy and move), "copy" (copy only) or a description of the problem."""
    try:
        roles = granted(row)
    except GraphError as e:
        return str(e)
    missing = sorted(PERMISSIONS - roles)
    if missing:
        return "Consent missing for: " + ", ".join(missing)
    return "move" if MOVE_PERMISSION in roles else "copy"
