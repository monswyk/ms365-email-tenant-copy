"""Web interface, rendered on the server."""
import base64
import csv
import hmac
import io
import json
import re
import urllib.parse
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, core

NAME = "ms365-email-tenant-copy-macos"
STATUS = {"ready": "Ready", "waiting": "Waiting", "running": "Running", "done": "Done",
          "checked": "Counted", "stopped": "Stopped", "failed": "Failed"}
GB_PER_HOUR = 1.2
GUID = r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"

STYLE = """
:root{color-scheme:light dark;--bg:light-dark(#f4f5f3,#161918);--card:light-dark(#fff,#1f2423);
--text:light-dark(#1d2422,#e6ebe9);--muted:light-dark(#5b6662,#9aa6a2);--line:light-dark(#d7dcd9,#343c3a);
--accent:light-dark(#0b6b57,#5cc7ad);--red:light-dark(#b3261e,#ff9d94)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);font:16px/1.5 system-ui,sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px 16px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 12px}
p{margin:0 0 8px}a{color:var(--accent)}.muted{color:var(--muted)}.red{color:var(--red)}nav{display:flex;gap:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:16px;margin-bottom:12px}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.row>.wide{flex:1 1 240px;min-width:0;overflow-wrap:anywhere}
.columns{display:grid;gap:0 32px;grid-template-columns:minmax(0,1fr)}
@media(min-width:860px){.columns{grid-template-columns:minmax(0,5fr) minmax(0,7fr)}}
label{display:block;flex:1 1 240px;margin-bottom:8px}label.check{display:flex;gap:8px;align-items:center}
fieldset{border:0;padding:0;margin:0 0 20px}legend{font-weight:600;padding:0;margin-bottom:4px}
input:not([type=checkbox]),select{width:100%;font:inherit;padding:8px;border:1px solid var(--line);border-radius:6px;background:var(--bg);color:inherit}
button{font:inherit;min-height:40px;padding:0 14px;border-radius:6px;border:1px solid var(--line);background:var(--card);color:inherit;cursor:pointer}
button.primary{background:var(--accent);border-color:var(--accent);color:var(--card);font-weight:600}
form.inline{display:inline}summary{cursor:pointer;margin:12px 0}
progress{width:100%;height:10px;accent-color:var(--accent);margin:8px 0}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}td,th{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
footer{display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:48px;padding-top:16px;border-top:1px solid var(--line);color:var(--muted);font-size:14px}
"""
REFRESH = """setInterval(async()=>{if(document.hidden)return;try{const r=await fetch(location.pathname+'?part=1');
if(r.ok)document.getElementById('part').innerHTML=await r.text()}catch(e){}},4000)"""
# Loads mailbox suggestions once a tenant is selected. Typing an address always works.
SUGGEST = """for(const s of document.querySelectorAll('select[data-list]')){const load=async()=>{
const l=document.getElementById(s.dataset.list),h=document.querySelector(`[data-hint=${s.dataset.list}]`);
l.replaceChildren();h.textContent='';if(!s.value)return;h.textContent='Loading mailboxes';const chosen=s.value;
let d;try{d=await(await fetch('/settings/'+chosen+'/mailboxes')).json()}catch(e){d={error:'not reachable'}}
if(chosen!==s.value)return;if(d.error){h.textContent='List not available: '+d.error;return}
l.replaceChildren(...d.mailboxes.map(m=>{const o=document.createElement('option');o.value=m;return o}));
h.textContent=d.mailboxes.length+' addresses found, type to search'};s.addEventListener('change',load);load()}
for(const side of ['source','target']){const t=document.querySelector(`[name=${side}_tenant]`),m=document.querySelector(`[name=${side}]`);let last='';
const folders=async()=>{const l=document.getElementById(side+'_folders'),h=document.querySelector(`[data-hint=${side}_folders]`);
const key=t.value+' '+m.value.trim();if(key===last)return;last=key;l.replaceChildren();h.textContent='';
if(!t.value||!m.checkValidity())return;h.textContent='Loading folders';let d;
try{d=await(await fetch('/settings/'+t.value+'/folders?mailbox='+encodeURIComponent(m.value.trim()))).json()}catch(e){d={error:'not reachable'}}
if(key!==last)return;if(d.error){h.textContent='List not available: '+d.error;return}
l.replaceChildren(...d.folders.map(f=>{const o=document.createElement('option');o.value=f;return o}));
h.textContent=d.folders.length+' folders found, type to search'};
m.addEventListener('change',folders);t.addEventListener('change',folders);folders()}"""
FOOTER = f"""<footer><span>Monswyk AG</span><a href="https://www.monswyk.com" target="_blank" rel="noopener">monswyk.com</a>
<a href="https://github.com/monswyk/{NAME}/blob/main/LICENSE" target="_blank" rel="noopener">MIT License</a>
<a href="https://github.com/monswyk/{NAME}/blob/main/CHANGELOG.md" target="_blank" rel="noopener">Version {__version__}</a></footer>"""


def gb(size):
    return f"{(size or 0) / 1e9:.2f} GB"


def number(n):
    return f"{n or 0:,}"


def page(part, side="", refresh=True):
    body = f'<div id="part">{part}</div>'
    if side:
        body = f'<div class="columns"><div>{side}</div>{body}</div>'
    script = f"<script>{REFRESH}</script>" if refresh else ""
    return (f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<title>{NAME}</title><style>{STYLE}</style><main><h1>{NAME}</h1>'
            f'<nav><a href="/">Mailboxes</a><a href="/settings">Settings</a></nav>{body}{FOOTER}</main>{script}</html>')


def button(job_id, action, text, primary=False, question=""):
    ask = f' onsubmit="return confirm(\'{question}\')"' if question else ""
    return (f'<form class="inline" method="post" action="/job/{job_id}/{action}"{ask}>'
            f'<button{" class=primary" if primary else ""}>{text}</button></form>')


def job_card(job, link=True):
    job_id, status = job["id"], job["status"]
    lines = []
    if job["total"] is not None:
        if job["action"] == "check":
            lines.append(f'{number(job["total"])} items, {gb(job["size"])}. '
                         f'Estimated duration: {(job["size"] or 0) / 1e9 / GB_PER_HOUR:.1f} hours.')
        else:
            lines.append(f'<progress max="{job["total"] or 1}" value="{job["done"] or 0}"></progress>'
                         f'{number(job["done"])} of {number(job["total"])} items, {gb(job["done_size"])} copied')
            if job["valid"] is not None:
                checked = job["valid"] + (job["invalid"] or 0)
                lines.append(f'<span class="{"red" if job["invalid"] else ""}">Validation: {number(job["valid"])} of '
                             f'{number(checked)} copied items match the source</span>')
            if job["move"]:
                kept = f', {number(job["kept"])} kept there' if job["kept"] else ""
                lines.append(f'{number(job["deleted"])} items deleted in the source{kept}')
    if job["message"]:
        lines.append(f'<span class="red">{escape(job["message"])}</span>')
    times = " to ".join(t for t in (job["started"], job["ended"]) if t)
    if times:
        lines.append(f'<span class="muted">{times}</span>')
    options = ["<b>move: deletes items in the source</b>"] if job["move"] else []
    options += [f'into folder "{escape(job["target_root"])}"'] if job["target_root"] else []
    options += [f'only folder "{escape(job["only_folder"])}"'] if job["only_folder"] else []
    options += ["without deleted and junk items"] if job["skip_trash"] else []
    if status in ("running", "waiting"):
        buttons = button(job_id, "stop", "Stop")
    else:
        verb = "Move" if job["move"] else "Copy"
        if status in ("ready", "checked"):
            start = "Start moving" if job["move"] else "Start copying"
        elif status == "done":
            start = f"{verb} missing items" if job["errors"] else f"{verb} new items"
        else:
            start = "Resume moving" if job["move"] else "Resume copying"
        question = ""
        if job["move"]:
            question = "Items are deleted in the source mailbox after they were copied and verified. Continue?"
        buttons = button(job_id, "check", "Count items only")
        if job["done"]:
            buttons += button(job_id, "validate", "Validate again" if job["valid"] is not None else "Validate")
        buttons += button(job_id, "copy", start, True, question)
        if not link:
            buttons += button(job_id, "delete", "Remove from list")
    if link:
        buttons += f'<a href="/job/{job_id}">Folders and errors</a>'
    names = (f'<b>{escape(job["source"])}</b> <span class="muted">{escape(job["source_name"] or "")}</span><br>'
             f'to <b>{escape(job["target"])}</b> <span class="muted">{escape(job["target_name"] or "")}</span>')
    if options:
        names += f'<br><span class="muted">{", ".join(options)}</span>'
    return (f'<div class="card"><div class="row"><div class="wide">{names}</div>'
            f'<b class="{"red" if status == "failed" else ""}">{STATUS[status]}</b></div>'
            f'{"".join(f"<p>{line}</p>" for line in lines)}<div class="row">{buttons}</div></div>')


def mailbox_fields(side, title, tenants, values):
    chosen = values.get(side + "_tenant")
    options = "".join(f'<option value="{t["id"]}"{" selected" if str(t["id"]) == chosen else ""}>'
                      f'{escape(t["tenant"])}</option>' for t in tenants)
    return (f'<fieldset><legend>{title}</legend><label>Tenant<select name="{side}_tenant" required data-list="{side}_list">'
            f'<option value="">Please select</option>{options}</select></label>'
            f'<label>Mailbox<input type="email" name="{side}" required list="{side}_list" autocomplete="off" '
            f'value="{escape(values.get(side, ""))}"></label><datalist id="{side}_list"></datalist>'
            f'<p class="muted" data-hint="{side}_list"></p></fieldset>')


def job_form(tenants, values=None, error=""):
    values = values or {}
    if not tenants:
        return '<h2>Copy a mailbox</h2><p>First add both tenants under <a href="/settings">Settings</a>.</p>'
    message = f'<p class="red">{escape(error)}</p>' if error else ""
    return (f'<h2>Copy a mailbox</h2><p class="muted">You can close this page, copying continues in the background.</p>'
            f'{message}<form class="card" method="post" action="/new">'
            f'{mailbox_fields("source", "Source", tenants, values)}{mailbox_fields("target", "Target", tenants, values)}'
            f'<label>Copy into this target folder (empty = same place as in the source)<input name="target_root" '
            f'list="target_folders" autocomplete="off" placeholder="Migration" value="{escape(values.get("target_root", ""))}"></label>'
            f'<datalist id="target_folders"></datalist><p class="muted" data-hint="target_folders"></p>'
            f'<label>Only this source folder (empty = everything)<input name="only_folder" list="source_folders" autocomplete="off" '
            f'placeholder="Inbox/Customers" value="{escape(values.get("only_folder", ""))}"></label>'
            f'<datalist id="source_folders"></datalist><p class="muted" data-hint="source_folders"></p>'
            f'<label class="check"><input type="checkbox" name="skip_trash" value="1"'
            f'{" checked" if "skip_trash" in values else ""}>Skip deleted and junk items</label>'
            f'<label class="check"><input type="checkbox" name="move" value="1"{" checked" if "move" in values else ""}>'
            'Move instead of copy: delete items in the source after they were copied and verified</label>'
            f'<button class="primary">Add to list</button></form><script>{SUGGEST}</script>')


def tenant_form(tenant=None, values=None):
    values = values or (dict(tenant) if tenant else {})
    v = {k: escape(values.get(k) or "") for k in ("tenant", "app_id")}
    return (f'<form class="card" method="post" action="/settings/{tenant["id"] if tenant else "new"}"><div class="row">'
            f'<label>Tenant<input name="tenant" required value="{v["tenant"]}" placeholder="t1.onmicrosoft.com"></label>'
            f'<label>Application (client) ID<input name="app_id" required value="{v["app_id"]}"></label></div>'
            f'<label>Client secret (value)<input type="password" name="secret" autocomplete="new-password" '
            f'{"placeholder=unchanged" if tenant else "required"}></label><button class="primary">Save</button></form>')


def tenant_card(tenant):
    link = (f"https://login.microsoftonline.com/{urllib.parse.quote(tenant['tenant'])}/adminconsent?"
            + urllib.parse.urlencode({"client_id": tenant["app_id"], "redirect_uri": "https://office.com"}))
    access = ""
    if tenant["access"] == "move":
        access = "<p>Access checked, all permissions granted. Copying and moving are possible.</p>"
    elif tenant["access"] == "copy":
        access = ("<p>Access checked, all permissions for copying granted.</p>"
                  f'<p class="muted">Moving from this tenant also needs {core.MOVE_PERMISSION}.</p>')
    elif tenant["access"]:
        access = f'<p class="red">{escape(tenant["access"])}</p>'
    path = f'/settings/{tenant["id"]}'
    return (f'<div class="card"><p><b>{escape(tenant["tenant"])}</b></p>{access}<div class="row">'
            f'<form class="inline" method="post" action="{path}/check"><button>Check access</button></form>'
            f'<a href="{escape(link)}" target="_blank" rel="noopener noreferrer">Grant admin consent</a></div>'
            f'<details><summary>Edit</summary>{tenant_form(tenant)}'
            f'<form method="post" action="{path}/delete"><button>Remove</button></form></details></div>')


def job_details(store, job):
    html = '<p><a href="/">All mailboxes</a></p>' + job_card(job, link=False)
    errors = store.read("SELECT * FROM error WHERE job=? LIMIT 200", job["id"])
    if errors:
        rows = "".join(f'<tr><td>{escape(e["folder"])}<td>{escape((e["created"] or "")[:10])}<td>{escape(e["reason"])}</tr>'
                       for e in errors)
        html += (f'<h2>Errors ({job["errors"]})</h2><p><a href="/job/{job["id"]}/errors.csv">Download as CSV</a></p>'
                 f'<div class="card scroll"><table><tr><th>Folder<th>Created<th>Reason</tr>{rows}</table></div>')

    def validation(f):
        return "" if f["valid"] is None else f'{number(f["valid"])} of {number(f["valid"] + f["invalid"])}'

    def deleted_cells(f):
        return f'<td class=num>{number(f["deleted"])}<td class=num>{number(f["kept"])}' if job["move"] else ""
    folders = store.read("SELECT * FROM folder WHERE job=? ORDER BY position", job["id"])
    if folders:
        rows = "".join(f'<tr><td>{escape(f["name"])}<td class=num>{number(f["done"])}<td class=num>{number(f["total"])}'
                       f'<td class=num>{gb(f["size"])}<td class=num>{validation(f)}{deleted_cells(f)}</tr>' for f in folders)
        html += ('<h2>Folders</h2><div class="card scroll"><table><tr><th>Folder<th class=num>Copied<th class=num>Total'
                 f'<th class=num>Size<th class=num>Validated{"<th class=num>Deleted in source<th class=num>Kept" if job["move"] else ""}</tr>{rows}</table></div>')
    return html


def errors_csv(store, job_id):
    f = io.StringIO()
    w = csv.writer(f)
    w.writerow(["Folder", "Type", "Created", "Bytes", "Reason"])
    for row in store.read("SELECT folder,type,created,size,reason FROM error WHERE job=?", job_id):
        # Excel would run a leading = + - @ as a formula.
        w.writerow(["'" + x if isinstance(x, str) and x[:1] in ("=", "+", "-", "@") else x for x in row])
    return "\ufeff" + f.getvalue()


def create_server(store, runner, password, port, host="0.0.0.0"):
    expected = "Basic " + base64.b64encode(f"admin:{password}".encode()).decode()

    class Handler(BaseHTTPRequestHandler):
        server_version, sys_version = "mailcopy", ""

        def log_message(self, *args):
            pass

        def reply(self, status, text="", kind="text/html", **headers):
            data = text.encode()
            self.send_response(status)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in headers.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            self.wfile.write(data)

        def not_found(self):
            self.reply(404, "Not found")

        def signed_in(self):
            if hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected.encode()):
                return True
            self.reply(401, "Sign-in required", WWW_Authenticate=f'Basic realm="{NAME}"')
            return False

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            if url.path == "/health":
                return self.reply(200, "ok")
            if not self.signed_in():
                return None
            parts, only_part = url.path.strip("/").split("/"), bool(url.query)
            if url.path == "/":
                return self.home(only_part)
            if url.path == "/settings":
                return self.settings()
            if len(parts) < 2 or not parts[1].isdigit():
                return self.not_found()
            row_id = int(parts[1])
            if parts[0] == "settings" and parts[2:] == ["mailboxes"]:
                return self.listing(row_id, "mailboxes", core.list_addresses)
            if parts[0] == "settings" and parts[2:] == ["folders"]:
                address = urllib.parse.parse_qs(url.query).get("mailbox", [""])[0]
                return self.listing(row_id, "folders", lambda tenant: core.list_folders(tenant, address))
            job = next((j for j in store.jobs() if j["id"] == row_id), None)
            if parts[0] == "job" and job:
                if parts[2:] == ["errors.csv"]:
                    return self.reply(200, errors_csv(store, row_id), "text/csv",
                                      Content_Disposition='attachment; filename="errors.csv"')
                if len(parts) == 2:
                    html = job_details(store, job)
                    return self.reply(200, html if only_part else page(html))
            return self.not_found()

        def home(self, only_part=False, values=None, error=""):
            jobs = store.jobs()
            active = [j for j in jobs if j["status"] in ("running", "waiting")]
            other = [j for j in jobs if j not in active]
            part = f"<h2>In progress ({len(active)})</h2>" + (
                "".join(map(job_card, active)) or '<p class="muted">No mailbox is being copied right now.</p>')
            if other:
                part += f"<h2>Other mailboxes ({len(other)})</h2>" + "".join(map(job_card, other))
            self.reply(400 if error else 200, part if only_part else page(part, job_form(store.tenants(), values, error)))

        def settings(self, error="", values=None):
            html = f'<p class="red">{escape(error)}</p>' if error else ""
            html += "<h2>Tenants</h2>" + ("".join(map(tenant_card, store.tenants()))
                                          or '<p class="muted">No tenant added yet.</p>')
            html += ('<h2>Add a tenant</h2><p class="muted">The secret is stored but never shown again.</p>'
                     + tenant_form(values=values))
            self.reply(400 if error else 200, page(html, refresh=False))

        def listing(self, tenant_id, name, load):
            tenant = store.tenant(tenant_id)
            try:
                result = {name: load(tenant)} if tenant else {"error": "unknown tenant"}
            except core.GraphError as e:
                result = {"error": str(e)}
            self.reply(200, json.dumps(result), "application/json")

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > 10000:
                return self.reply(413)
            raw = self.rfile.read(length).decode("utf-8", "replace")
            if not self.signed_in():
                return None
            # Other websites must not trigger anything in a signed-in browser.
            origin = self.headers.get("Origin")
            if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"):
                return self.reply(403, "Foreign origin")
            form = {k: v[0].strip() for k, v in urllib.parse.parse_qs(raw).items()}
            parts = self.path.strip("/").split("/")
            if parts == ["new"]:
                return self.add_job(form)
            if parts[0] == "settings" and len(parts) in (2, 3):
                return self.change_tenant(parts, form)
            if parts[0] == "job" and len(parts) == 3 and parts[1].isdigit():
                job_id, action = int(parts[1]), parts[2]
                if action in ("check", "copy", "validate"):
                    runner.start(job_id, action)
                elif action == "stop":
                    runner.stop(job_id)
                elif action == "delete":
                    runner.delete(job_id)
                else:
                    return self.not_found()
                return self.reply(303, Location="/")
            return self.not_found()

        def add_job(self, form):
            ids = [int(form[k]) if form.get(k, "").isdigit() else 0 for k in ("source_tenant", "target_tenant")]
            source, target = form.get("source", "").lower(), form.get("target", "").lower()
            error = ""
            if not all(store.tenant(i) for i in ids):
                error = "Please select a tenant for source and target."
            elif "@" not in source or "@" not in target:
                error = "Please enter a mailbox for source and target."
            elif (ids[0], source) == (ids[1], target):
                error = "Source and target are the same mailbox."
            elif not store.add_job(ids[0], source, ids[1], target, form.get("only_folder", "").strip("/"),
                                   "skip_trash" in form, "move" in form,
                                   "/".join(p.strip() for p in form.get("target_root", "").split("/") if p.strip())):
                error = "This mailbox is already in the list."
            if error:
                return self.home(values=form, error=error)
            return self.reply(303, Location="/")

        def change_tenant(self, parts, form):
            tenant_id = int(parts[1]) if parts[1].isdigit() else None
            tenant = store.tenant(tenant_id) if tenant_id else None
            if tenant is None and parts[1:] != ["new"]:
                return self.not_found()
            error = ""
            if parts[2:] == ["delete"]:
                error = store.delete_tenant(tenant_id)
            elif parts[2:] == ["check"]:
                store.write("UPDATE tenant SET access=? WHERE id=?", core.check_access(tenant), tenant_id)
            elif len(parts) == 2:
                name, app_id, secret = form.get("tenant", "").lower(), form.get("app_id", ""), form.get("secret", "")
                if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+|" + GUID, name):
                    error = "Please enter the tenant, for example t1.onmicrosoft.com."
                elif not re.fullmatch(GUID, app_id):
                    error = "The application ID is not valid."
                elif tenant is None and not secret:
                    error = "Please enter the client secret."
                error = error or store.save_tenant(tenant_id, name, app_id, secret)
            else:
                return self.not_found()
            if error:
                return self.settings(error, form if tenant is None else None)
            return self.reply(303, Location="/settings")

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server
