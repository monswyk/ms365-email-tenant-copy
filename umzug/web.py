"""Weboberfläche: eine Seite, vom Server erzeugt."""
import base64
import csv
import hmac
import io
import re
import urllib.parse
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import kern

STATUS = {"bereit": "Bereit", "wartet": "Wartet", "laeuft": "Läuft", "fertig": "Fertig",
          "geprueft": "Geprüft", "angehalten": "Angehalten", "fehler": "Fehler"}
GB_PRO_STUNDE = 1.2

STIL = """
:root{color-scheme:light dark;--bg:light-dark(#f4f5f3,#161918);--fl:light-dark(#fff,#1f2423);
--tx:light-dark(#1d2422,#e6ebe9);--ne:light-dark(#5b6662,#9aa6a2);--li:light-dark(#d7dcd9,#343c3a);
--ak:light-dark(#0b6b57,#5cc7ad);--ro:light-dark(#b3261e,#ff9d94)}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:16px/1.5 system-ui,sans-serif}
main{max-width:1200px;margin:0 auto;padding:24px 16px 64px}h1{font-size:24px;margin:0 0 4px}h2{font-size:18px;margin:32px 0 12px}
p{margin:0 0 8px}.ne{color:var(--ne)}.ro{color:var(--ro)}a{color:var(--ak)}
.k{background:var(--fl);border:1px solid var(--li);border-radius:8px;padding:16px;margin-bottom:12px}
.z{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.z>.w{flex:1 1 240px;min-width:0;overflow-wrap:anywhere}
label{display:block;flex:1 1 240px}label.c{display:flex;gap:8px;align-items:center}
nav{display:flex;gap:16px}footer{display:flex;flex-wrap:wrap;gap:4px 16px;margin-top:48px;padding-top:16px;border-top:1px solid var(--li);color:var(--ne);font-size:14px}code{overflow-wrap:anywhere}summary{cursor:pointer;margin:12px 0}
input:not([type=checkbox]){width:100%;font:inherit;padding:8px;border:1px solid var(--li);border-radius:6px;background:var(--bg);color:inherit}
button{font:inherit;min-height:40px;padding:0 14px;border-radius:6px;border:1px solid var(--li);background:var(--fl);color:inherit;cursor:pointer}
button.h{background:var(--ak);border-color:var(--ak);color:var(--fl);font-weight:600}form.i{display:inline}
progress{width:100%;height:10px;accent-color:var(--ak);margin:8px 0}
.g{display:grid;gap:0 32px;grid-template-columns:minmax(0,1fr)}@media(min-width:860px){.g{grid-template-columns:minmax(0,5fr) minmax(0,7fr)}}
.t{overflow-x:auto}table{border-collapse:collapse;width:100%}td,th{padding:6px 8px;border-bottom:1px solid var(--li);text-align:left}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
"""
SKRIPT = """setInterval(async()=>{if(document.hidden)return;try{const r=await fetch(location.pathname+'?teil=1');
if(r.ok)document.getElementById('teil').innerHTML=await r.text()}catch(e){}},4000)"""


def zahl(n):
    return f"{n or 0:,}".replace(",", "'")


def gb(b):
    return f"{(b or 0) / 1e9:.2f} GB"


def knopf(nr, aktion, text, haupt=False):
    return (f'<form class="i" method="post" action="/auftrag/{nr}/{aktion}">'
            f'<button{" class=h" if haupt else ""}>{text}</button></form>')


def karte(a, link=True):
    nr, st = a["id"], a["status"]
    zeilen = []
    if a["gesamt"] is not None:
        if a["aktion"] == "pruefen":
            zeilen.append(f'{zahl(a["gesamt"])} Elemente, {gb(a["bytes"])}. '
                          f'Dauer grob {(a["bytes"] or 0) / 1e9 / GB_PRO_STUNDE:.1f} Stunden.')
        else:
            zeilen.append(f'<progress max="{a["gesamt"] or 1}" value="{a["erledigt"] or 0}"></progress>'
                          f'{zahl(a["erledigt"])} von {zahl(a["gesamt"])} Elementen, {gb(a["bytes_erledigt"])} übertragen')
    if a["meldung"]:
        zeilen.append(f'<span class="ro">{escape(a["meldung"])}</span>')
    zeit = " bis ".join(x for x in (a["beginn"], a["ende"]) if x)
    if zeit:
        zeilen.append(f'<span class="ne">{zeit}</span>')
    zusatz = [f'nur Ordner «{escape(a["nur_ordner"])}»'] if a["nur_ordner"] else []
    zusatz += ["ohne Papierkorb und Junk"] if a["ohne_papierkorb"] else []
    if st in ("laeuft", "wartet"):
        tasten = knopf(nr, "anhalten", "Anhalten")
    else:
        tasten = (knopf(nr, "pruefen", "Prüfen") + " " +
                  knopf(nr, "kopieren", "Kopieren" if st in ("bereit", "geprueft") else "Weiter kopieren", True))
        if not link:
            tasten += " " + knopf(nr, "loeschen", "Aus Liste entfernen")
    return (f'<div class="k"><div class="z"><div class="w"><b>{escape(a["quelle"])}</b><br>nach {escape(a["ziel"])}'
            f'{"<br><span class=ne>" + ", ".join(zusatz) + "</span>" if zusatz else ""}</div>'
            f'<div><b class="{"ro" if st == "fehler" else ""}">{STATUS[st]}</b></div></div>'
            f'{"".join(f"<p>{z}</p>" for z in zeilen)}<div class="z">{tasten}'
            f'{f"""<a href="/auftrag/{nr}">Ordner und Fehler</a>""" if link else ""}</div></div>')


FUSS = """<footer><span>Monswyk AG</span><a href="https://www.monswyk.com" target="_blank" rel="noopener">monswyk.com</a>
<a href="https://github.com/monswyk/ms365-email-tenant-copy-macos/blob/main/LICENSE" target="_blank" rel="noopener">MIT-Lizenz</a></footer>"""


def seite(teil, rest="", nachladen=True):
    return (f'<!doctype html><html lang="de"><meta charset="utf-8"><meta name="viewport" content="width=device-width">'
            f'<title>ms365-email-tenant-copy-macos</title><style>{STIL}</style><main><h1>ms365-email-tenant-copy-macos</h1>'
            f'<nav><a href="/">Postfächer</a><a href="/einstellungen">Einstellungen</a></nav>'
            f'{f"""<div class="g"><div>{rest}</div><div id="teil">{teil}</div></div>""" if rest else f"""<div id="teil">{teil}</div>"""}{FUSS}</main>{f"<script>{SKRIPT}</script>" if nachladen else ""}</html>')


def tenant_formular(t=None, werte=None):
    w = werte or (dict(t) if t else {})
    v = {k: escape(w.get(k) or "") for k in ("name", "tenant_id", "app_id", "domaenen")}
    return (f'<form class="k" method="post" action="/einstellungen/{t["id"] if t else "neu"}">'
            f'<div class="z"><label>Bezeichnung<input name="name" required value="{v["name"]}" placeholder="Alter Tenant"></label>'
            f'<label>Domänen, mit Komma getrennt<input name="domaenen" required value="{v["domaenen"]}" placeholder="example.com, example.org"></label></div>'
            f'<p></p><div class="z"><label>Verzeichnis-ID (Tenant)<input name="tenant_id" required value="{v["tenant_id"]}"></label>'
            f'<label>Anwendungs-ID (Client)<input name="app_id" required value="{v["app_id"]}"></label></div>'
            f'<p></p><label>Clientgeheimnis (Wert)<input type="password" name="geheimnis" autocomplete="new-password" '
            f'{"placeholder=unverändert" if t else "required"}></label><p></p><button class="h">Speichern</button></form>')


def tenant_karte(t):
    link = (f"https://login.microsoftonline.com/{urllib.parse.quote(t['tenant_id'])}/adminconsent?"
            + urllib.parse.urlencode({"client_id": t["app_id"], "redirect_uri": "https://office.com"}))
    stand = t["pruefung"]
    zeile = "" if not stand else f'<p class="{"" if stand == "ok" else "ro"}">{"Zugang geprüft, alle Rechte vorhanden." if stand == "ok" else escape(stand)}</p>'
    return (f'<div class="k"><b>{escape(t["name"])}</b><p>{escape(t["domaenen"] or "")}</p>{zeile}<div class="z">'
            f'<form class="i" method="post" action="/einstellungen/{t["id"]}/pruefen"><button>Zugang prüfen</button></form>'
            f'<a href="{escape(link)}" target="_blank" rel="noopener noreferrer">Administratorzustimmung erteilen</a></div>'
            f'<details><summary>Bearbeiten</summary>{tenant_formular(t)}'
            f'<form method="post" action="/einstellungen/{t["id"]}/loeschen"><button>Entfernen</button></form></details></div>')


FORMULAR = """<h2>Postfach hinzufügen</h2>HINWEIS<form class="k" method="post" action="/neu">
<div class="z"><label>Altes Postfach<input type="email" name="quelle" required></label>
<label>Neues Postfach<input type="email" name="ziel" required></label></div>
<p></p><div class="z"><label>Nur dieser Ordner (leer = alles)<input type="text" name="nur_ordner" placeholder="Test"></label>
<label class="c"><input type="checkbox" name="ohne_papierkorb" value="1">Papierkorb und Junk auslassen</label></div>
<p></p><button class="h">Hinzufügen</button></form>"""


def server(einst, speicher, ablauf, adresse="0.0.0.0"):
    class Seite(BaseHTTPRequestHandler):
        server_version, sys_version = "Umzug", ""

        def log_message(self, *a):
            pass

        def antwort(self, status, text="", art="text/html", **kopf):
            daten = text.encode()
            self.send_response(status)
            self.send_header("Content-Type", art + "; charset=utf-8")
            self.send_header("Content-Length", str(len(daten)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            for k, v in kopf.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            self.wfile.write(daten)

        def erlaubt(self):
            soll = "Basic " + base64.b64encode(f"admin:{einst.passwort}".encode()).decode()
            if hmac.compare_digest(self.headers.get("Authorization", "").encode(), soll.encode()):
                return True
            self.antwort(401, "Anmeldung nötig", WWW_Authenticate='Basic realm="ms365-email-tenant-copy-macos"')
            return False

        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            if url.path == "/gesund":
                return self.antwort(200, "ok")
            if not self.erlaubt():
                return
            teile = url.path.strip("/").split("/")
            if url.path == "/":
                alle = speicher.auftraege()
                aktiv = [a for a in alle if a["status"] in ("laeuft", "wartet")]
                rest = [a for a in alle if a not in aktiv]
                teil = f"<h2>Läuft gerade ({len(aktiv)})</h2>" + (
                    "".join(map(karte, aktiv)) or '<p class="ne">Im Moment wird kein Postfach kopiert.</p>')
                if rest:
                    teil += f"<h2>Weitere Postfächer ({len(rest)})</h2>" + "".join(map(karte, rest))
                hinweis = '<p class="ne">Du kannst die Seite schliessen, kopiert wird im Hintergrund.</p>'
                if not speicher.tenants():
                    hinweis = '<p>Zuerst unter <a href="/einstellungen">Einstellungen</a> beide Tenants hinterlegen.</p>'
                return self.antwort(200, teil if url.query else seite(teil, FORMULAR.replace("HINWEIS", hinweis)))
            if url.path == "/einstellungen":
                return self.einstellungen()
            if teile[0] == "auftrag" and len(teile) >= 2 and teile[1].isdigit():
                nr = int(teile[1])
                a = next((x for x in speicher.auftraege() if x["id"] == nr), None)
                if a and teile[2:] == ["fehler.csv"]:
                    f = io.StringIO()
                    w = csv.writer(f, delimiter=";")
                    w.writerow(["Ordner", "Typ", "Erstellt", "Bytes", "Grund"])
                    for z in speicher.lesen("SELECT ordner,typ,erstellt,bytes,grund FROM fehler WHERE auftrag=?", nr):
                        # Führendes = + - @ würde Excel als Formel ausführen.
                        w.writerow(["'" + x if isinstance(x, str) and x[:1] in "=+-@" and x else x for x in z])
                    return self.antwort(200, "\ufeff" + f.getvalue(), "text/csv",
                                        Content_Disposition='attachment; filename="fehler.csv"')
                if a and len(teile) == 2:
                    return self.antwort(200, self.detail(a) if url.query else seite(self.detail(a)))
            self.antwort(404, "Nicht gefunden")

        def einstellungen(self, fehler="", werte=None):
            t = f'<p class="ro">{escape(fehler)}</p>' if fehler else ""
            t += "<h2>Tenants und Domänen</h2>" + ("".join(map(tenant_karte, speicher.tenants())) or
                                                     '<p class="ne">Noch nichts hinterlegt.</p>')
            t += ("<h2>Tenant hinzufügen</h2><p class=ne>Das Geheimnis wird gespeichert, aber nie wieder angezeigt.</p>"
                  + tenant_formular(werte=werte))
            self.antwort(400 if fehler else 200, seite(t, nachladen=False))

        def einstellungen_post(self, teile, f):
            """Liefert True, wenn die Antwort schon gesendet ist."""
            nr = int(teile[1]) if teile[1].isdigit() else None
            t = next((x for x in speicher.tenants() if x["id"] == nr), None)
            if t is None and teile[1:] != ["neu"]:
                self.antwort(404, "Nicht gefunden")
                return True
            if teile[2:] == ["loeschen"]:
                speicher.tenant_loeschen(nr)
            elif teile[2:] == ["pruefen"]:
                speicher.schreiben("UPDATE tenant SET pruefung=? WHERE id=?", kern.zugang_pruefen(t) or "ok", nr)
            elif len(teile) == 2:
                domaenen = sorted({d.lower().lstrip("@") for d in re.split(r"[,;\s]+", f.get("domaenen", "")) if d})
                fehler = ""
                if not f.get("name"):
                    fehler = "Bitte eine Bezeichnung angeben."
                elif not domaenen or not all(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", d) for d in domaenen):
                    fehler = "Bitte gültige Domänen angeben, zum Beispiel example.com."
                elif not re.fullmatch(r"[A-Za-z0-9.-]{3,}", f.get("tenant_id", "")):
                    fehler = "Die Verzeichnis-ID ist ungültig."
                elif not re.fullmatch(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}", f.get("app_id", "")):
                    fehler = "Die Anwendungs-ID ist ungültig."
                elif t is None and not f.get("geheimnis"):
                    fehler = "Bitte das Clientgeheimnis angeben."
                fehler = fehler or speicher.tenant_speichern(nr, f["name"], f["tenant_id"], f["app_id"],
                                                             f.get("geheimnis", ""), domaenen)
                if fehler:
                    self.einstellungen(fehler, f if t is None else None)
                    return True
            else:
                self.antwort(404, "Nicht gefunden")
                return True
            return False

        def detail(self, a):
            t = '<p><a href="/">Alle Postfächer</a></p>' + karte(a, link=False)
            fehler = speicher.lesen("SELECT * FROM fehler WHERE auftrag=? LIMIT 200", a["id"])
            if fehler:
                t += (f'<h2>Fehler ({a["fehler"]})</h2><p><a href="/auftrag/{a["id"]}/fehler.csv">Als CSV laden</a></p>'
                      '<div class="k t"><table><tr><th>Ordner<th>Erstellt<th>Grund</tr>' + "".join(
                          f'<tr><td>{escape(f["ordner"])}<td>{escape((f["erstellt"] or "")[:10])}<td>{escape(f["grund"])}</tr>'
                          for f in fehler) + "</table></div>")
            ordner = speicher.lesen("SELECT * FROM ordner WHERE auftrag=? ORDER BY nr", a["id"])
            if ordner:
                t += ('<h2>Ordner</h2><div class="k t"><table><tr><th>Ordner<th class=n>Kopiert<th class=n>Gesamt'
                      '<th class=n>Grösse</tr>' + "".join(
                          f'<tr><td>{escape(o["name"])}<td class=n>{zahl(o["erledigt"])}<td class=n>{zahl(o["gesamt"])}'
                          f'<td class=n>{gb(o["bytes"])}</tr>' for o in ordner) + "</table></div>")
            return t

        def do_POST(self):
            laenge = int(self.headers.get("Content-Length") or 0)
            if laenge > 10000:
                return self.antwort(413)
            roh = self.rfile.read(laenge)
            if not self.erlaubt():
                return
            # Fremde Webseiten dürfen im angemeldeten Browser nichts auslösen.
            herkunft = self.headers.get("Origin")
            if herkunft and urllib.parse.urlsplit(herkunft).netloc != self.headers.get("Host"):
                return self.antwort(403, "Fremde Herkunft")
            teile = self.path.strip("/").split("/")
            zurueck = "/"
            f = {k: v[0].strip() for k, v in urllib.parse.parse_qs(roh.decode("utf-8", "replace")).items()}
            if teile[0] == "einstellungen" and len(teile) >= 2:
                if self.einstellungen_post(teile, f):
                    return
                zurueck = "/einstellungen"
            elif teile == ["neu"]:
                if "@" not in f.get("quelle", "") or "@" not in f.get("ziel", ""):
                    return self.antwort(400, "Bitte beide Adressen angeben.")
                for adresse in (f["quelle"], f["ziel"]):
                    if speicher.tenant_fuer(adresse) is None:
                        return self.einstellungen(f"Für die Domäne von {adresse} ist noch nichts hinterlegt. "
                                                  "Trag sie hier ein und füg das Postfach danach noch einmal hinzu.")
                speicher.anlegen(f["quelle"].lower(), f["ziel"].lower(), f.get("nur_ordner", "").strip("/"),
                                 "ohne_papierkorb" in f)
            elif len(teile) == 3 and teile[0] == "auftrag" and teile[1].isdigit():
                nr, aktion = int(teile[1]), teile[2]
                if aktion in ("pruefen", "kopieren"):
                    ablauf.starten(nr, aktion)
                elif aktion == "anhalten":
                    ablauf.anhalten(nr)
                elif aktion == "loeschen":
                    ablauf.loeschen(nr)
                else:
                    return self.antwort(404, "Nicht gefunden")
            else:
                return self.antwort(404, "Nicht gefunden")
            self.antwort(303, Location=zurueck)

    s = ThreadingHTTPServer((adresse, einst.port), Seite)
    s.daemon_threads = True
    return s
