"""Kopierkern: überträgt ein Exchange-Online-Postfach samt Ordnern in einen anderen Tenant.

Nutzt die Mailbox-Import/Export-Schnittstelle von Microsoft Graph (v1.0).
Das Quellpostfach wird ausschliesslich gelesen.
"""
import base64
import collections
import datetime as dt
import http.client
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

GRAPH = "https://graph.microsoft.com/v1.0"
LOGIN = "https://login.microsoftonline.com"
IMPORT_PREFIX = "https://outlook.office365.com/"

EXPORT_ANZAHL = 20                  # Maximum laut Microsoft
EXPORT_BYTES = 25 * 1024 * 1024     # grosse Mails nicht zu 20 auf einmal laden
UPLOAD_BYTES = 140 * 1000 * 1000    # Exchange erlaubt 150 MB je 5 Minuten und Postfach
UPLOAD_FENSTER = 300
PARALLEL = 3                        # Exchange erlaubt 4 gleichzeitige Anfragen
VERSUCHE = 8

# Diese Ordner enthalten nichts, was in ein neues Postfach gehört.
AUSLASSEN = {"outbox", "searchfolders", "syncissues", "conflicts", "localfailures", "serverfailures"}
PAPIERKORB = {"deleteditems", "junkemail"}


class Abbruch(Exception):
    """Der Auftrag wurde angehalten."""


class GraphFehler(Exception):
    def __init__(self, status, code, text):
        super().__init__(f"HTTP {status} {code}: {text}")
        self.status = status


def http_json(methode, url, kopf=None, daten=None, stopp=None):
    """Eine Anfrage mit Wiederholung bei Drosselung und Netzfehlern."""
    for versuch in range(1, VERSUCHE + 1):
        warten = min(2 ** versuch, 120)
        req = urllib.request.Request(url, data=daten, method=methode, headers=kopf or {})
        try:
            with urllib.request.urlopen(req, timeout=300) as r:
                roh = r.read()
                return json.loads(roh) if roh else {}
        except urllib.error.HTTPError as e:
            roh = e.read()
            try:
                info = json.loads(roh)
                fehler = info.get("error")
                if isinstance(fehler, dict):
                    code, text = fehler.get("code", ""), fehler.get("message", "")
                else:
                    code, text = fehler or "", info.get("error_description", "")
            except (ValueError, AttributeError):
                code, text = "", roh[:200].decode("utf-8", "replace")
            if e.code not in (429, 500, 502, 503, 504) or versuch == VERSUCHE:
                raise GraphFehler(e.code, code, text) from None
            try:
                warten = max(1, int(e.headers.get("Retry-After", "")))
            except ValueError:
                pass
        except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
            if versuch == VERSUCHE:
                raise GraphFehler(0, "Netzwerk", str(e)) from None
        if stopp is None:
            time.sleep(warten)
        elif stopp.wait(warten):
            raise Abbruch


class Tenant:
    """Anmeldung der App an einem Tenant; erneuert das Token selbst."""

    def __init__(self, name, app_id, geheimnis):
        self.name, self.app_id, self.geheimnis = name, app_id, geheimnis
        self.token, self.ablauf, self.sperre = None, 0, threading.Lock()

    def kopf(self):
        with self.sperre:
            if time.time() > self.ablauf - 300:
                daten = urllib.parse.urlencode({
                    "client_id": self.app_id, "client_secret": self.geheimnis,
                    "scope": "https://graph.microsoft.com/.default",
                    "grant_type": "client_credentials"}).encode()
                a = http_json("POST", f"{LOGIN}/{urllib.parse.quote(self.name)}/oauth2/v2.0/token",
                              {"Content-Type": "application/x-www-form-urlencoded"}, daten)
                self.token, self.ablauf = a["access_token"], time.time() + int(a["expires_in"])
            return {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"}


class Postfach:
    def __init__(self, tenant, adresse, nur_lesen, stopp=None):
        self.tenant, self.adresse, self.nur_lesen, self.stopp = tenant, adresse, nur_lesen, stopp
        a = self.anfrage("GET", f"{GRAPH}/users/{urllib.parse.quote(adresse)}/settings/exchange")
        self.id = a["primaryMailboxId"]
        self.url = f"{GRAPH}/admin/exchange/mailboxes/{urllib.parse.quote(self.id, safe=':@')}"

    def anfrage(self, methode, url, inhalt=None):
        if self.nur_lesen and methode != "GET" and not url.endswith("/exportItems"):
            raise RuntimeError("Schutz: Das Quellpostfach darf nur gelesen werden.")
        daten = None if inhalt is None else json.dumps(inhalt).encode()
        if methode == "POST" and daten is None:
            daten = b""
        return http_json(methode, url, self.tenant.kopf(), daten, self.stopp)

    def liste(self, url):
        while url:
            a = self.anfrage("GET", url)
            yield from a.get("value", [])
            url = a.get("@odata.nextLink")

    def ordner_url(self, ordner_id):
        return f"{self.url}/folders/{urllib.parse.quote(ordner_id, safe='')}"

    def ordnerbaum(self, eltern=None, pfad=()):
        """Alle sichtbaren Ordner, Eltern vor Kindern."""
        basis = self.url + "/folders" if eltern is None else self.ordner_url(eltern) + "/childFolders"
        frage = urllib.parse.urlencode({
            "$top": 100, "$expand": "singleValueExtendedProperties($filter=id eq 'Integer 0x3601')"},
            quote_via=urllib.parse.quote)
        for o in list(self.liste(f"{basis}?{frage}")):
            art = {str(p.get("value")) for p in o.get("singleValueExtendedProperties") or []}
            if "2" in art or o.get("isHidden"):     # 2 = Suchordner
                continue
            o["pfad"] = pfad + (o["displayName"],)
            o["bekannt"] = (o.get("wellKnownName") or "").lower()
            o["eltern"] = eltern
            yield o
            if o.get("childFolderCount"):
                yield from self.ordnerbaum(o["id"], o["pfad"])

    def elemente(self, ordner_id):
        return self.liste(self.ordner_url(ordner_id) + "/items?$select=id,type,size,createdDateTime&$top=100")

    def exportieren(self, ids):
        a = self.anfrage("POST", self.url + "/exportItems", {"itemIds": ids})
        return {e.get("itemId"): e for e in a.get("value", [])}


class Bremse:
    """Hält die Upload-Grenze von Exchange ein."""

    def __init__(self, stopp):
        self.stopp = stopp
        self.liste, self.summe, self.sperre = collections.deque(), 0, threading.Lock()

    def warten(self, menge):
        while True:
            with self.sperre:
                jetzt = time.monotonic()
                while self.liste and self.liste[0][0] < jetzt - UPLOAD_FENSTER:
                    self.summe -= self.liste.popleft()[1]
                if not self.liste or self.summe + menge <= UPLOAD_BYTES:
                    self.liste.append((jetzt, menge))
                    self.summe += menge
                    return
                pause = self.liste[0][0] + UPLOAD_FENSTER - jetzt
            if self.stopp.wait(min(max(pause, 0.05), 5)):
                raise Abbruch


class Importeur:
    def __init__(self, ziel):
        self.ziel, self.sitzung, self.ablauf = ziel, None, 0
        self.sperre, self.bremse = threading.Lock(), Bremse(ziel.stopp)

    def _url(self, verbraucht=None):
        with self.sperre:
            if self.sitzung is None or self.sitzung == verbraucht or time.time() > self.ablauf - 120:
                a = self.ziel.anfrage("POST", self.ziel.url + "/createImportSession")
                if not a["importUrl"].startswith(IMPORT_PREFIX):
                    raise RuntimeError("Unerwartete Import-Adresse, Abbruch.")
                self.sitzung = a["importUrl"]
                zeit = dt.datetime.strptime(a["expirationDateTime"][:19], "%Y-%m-%dT%H:%M:%S")
                self.ablauf = zeit.replace(tzinfo=dt.timezone.utc).timestamp()
            return self.sitzung

    def importieren(self, ordner_id, strom):
        daten = json.dumps({"FolderId": ordner_id, "Mode": "create", "Data": strom}).encode()
        self.bremse.warten(len(daten))
        url = self._url()
        for letzter in (False, True):
            try:
                # Die Adresse ist vorab angemeldet: kein Authorization-Kopf, nie ausgeben.
                return http_json("POST", url, {"Content-Type": "application/json"}, daten,
                                 self.ziel.stopp)
            except GraphFehler as e:
                if letzter or e.status not in (401, 403):
                    raise
                url = self._url(verbraucht=url)


def auswahl(quelle, nur_ordner="", ohne_papierkorb=False):
    """Quellordner, die kopiert werden sollen. Nur die mit aktiv=True werden befüllt."""
    gewaehlt, weg = [], []
    soll = tuple(nur_ordner.split("/")) if nur_ordner else ()
    for o in quelle.ordnerbaum():
        p = o["pfad"]
        if any(p[:len(w)] == w for w in weg):
            continue
        if o["bekannt"] in AUSLASSEN or (ohne_papierkorb and o["bekannt"] in PAPIERKORB):
            weg.append(p)
            continue
        o["aktiv"] = p[:len(soll)] == soll
        if o["aktiv"] or soll[:len(p)] == p:
            gewaehlt.append(o)
    if not any(o["aktiv"] for o in gewaehlt):
        raise GraphFehler(0, "Ordner", f"«{nur_ordner}» im Quellpostfach nicht gefunden")
    return gewaehlt


def name(o):
    return "/".join(o["pfad"])


def pruefen(quelle, melder, nur_ordner="", ohne_papierkorb=False):
    """Zählt Elemente und Grösse, kopiert nichts."""
    ordner = [o for o in auswahl(quelle, nur_ordner, ohne_papierkorb) if o["aktiv"]]
    melder.ordnerliste([(name(o), o.get("totalItemCount") or 0) for o in ordner])
    for nr, o in enumerate(ordner):
        n = b = 0
        for e in quelle.elemente(o["id"]):
            n, b = n + 1, b + (e.get("size") or 0)
        melder.fortschritt(nr, n, 0, b, 0)


class Zielordner:
    """Findet den passenden Zielordner oder legt ihn an."""

    def __init__(self, ziel):
        self.ziel, self.bekannt, self.kinder, self.zuordnung = ziel, {}, {}, {}
        for o in ziel.ordnerbaum():
            self._aufnehmen(o)

    def _aufnehmen(self, o):
        if o["bekannt"]:
            self.bekannt[o["bekannt"]] = o["id"]
        self.kinder[(o["eltern"], o["displayName"].casefold())] = o["id"]

    def fuer(self, o):
        """Liefert die Ziel-ID. Standardordner werden sprachunabhängig zugeordnet."""
        if o["bekannt"] in self.bekannt:
            zid = self.bekannt[o["bekannt"]]
        else:
            if o["eltern"] is not None and o["eltern"] not in self.zuordnung:
                raise GraphFehler(0, "Ordner", "übergeordneter Ordner fehlt im Ziel")
            eltern = self.zuordnung.get(o["eltern"])
            zid = self.kinder.get((eltern, o["displayName"].casefold()))
            if zid is None:
                url = self.ziel.url + "/folders" if eltern is None else self.ziel.ordner_url(eltern) + "/childFolders"
                neu = self.ziel.anfrage("POST", url, {
                    "displayName": o["displayName"], "type": o.get("type") or "IPF.Note"})
                zid = neu["id"]
                self.kinder[(eltern, o["displayName"].casefold())] = zid
        self.zuordnung[o["id"]] = zid
        return zid


def pakete(elemente):
    paket, menge = [], 0
    for e in elemente:
        g = e.get("size") or 0
        if paket and (len(paket) == EXPORT_ANZAHL or menge + g > EXPORT_BYTES):
            yield paket
            paket, menge = [], 0
        paket.append(e)
        menge += g
    if paket:
        yield paket


def kopieren(quelle, ziel, stand, melder, nur_ordner="", ohne_papierkorb=False):
    """Kopiert alles, was laut stand noch fehlt."""
    stopp = quelle.stopp
    fertig = stand.fertige(quelle.id, ziel.id)
    importeur = Importeur(ziel)
    ordner = auswahl(quelle, nur_ordner, ohne_papierkorb)
    zielordner = Zielordner(ziel)
    aktiv = [o for o in ordner if o["aktiv"]]
    melder.ordnerliste([(name(o), o.get("totalItemCount") or 0) for o in aktiv])
    nummer = {o["id"]: nr for nr, o in enumerate(aktiv)}

    with ThreadPoolExecutor(PARALLEL) as pool:
        for o in ordner:
            if stopp.is_set():
                raise Abbruch
            try:
                zid = zielordner.fuer(o)
            except GraphFehler as f:
                melder.fehler(name(o), {"type": "ORDNER"}, f)
                continue
            if not o["aktiv"]:
                continue
            alle = list(quelle.elemente(o["id"]))
            offen = [e for e in alle if e["id"] not in fertig]
            groesse = sum(e.get("size") or 0 for e in alle)
            erledigt, bytes_erledigt = len(alle) - len(offen), groesse - sum(e.get("size") or 0 for e in offen)
            melder.fortschritt(nummer[o["id"]], len(alle), erledigt, groesse, bytes_erledigt)
            for paket in pakete(offen):
                if stopp.is_set():
                    raise Abbruch
                export = exportiere_paket(quelle, paket)
                auftraege = []
                for e in paket:
                    x = export.get(e["id"]) or {"error": "nicht exportiert"}
                    if x.get("data"):
                        auftraege.append((e, pool.submit(importeur.importieren, zid, x["data"])))
                    else:
                        melder.fehler(name(o), e, x.get("error") or "leerer Export")
                # Erst alle Ergebnisse notieren, dann abbrechen: sonst gäbe es später Doppelte.
                abbruch = False
                for e, auftrag in auftraege:
                    try:
                        auftrag.result()
                    except Abbruch:
                        abbruch = True
                    except GraphFehler as f:
                        melder.fehler(name(o), e, f)
                    else:
                        stand.merken(quelle.id, ziel.id, e["id"])
                        erledigt, bytes_erledigt = erledigt + 1, bytes_erledigt + (e.get("size") or 0)
                melder.fortschritt(nummer[o["id"]], len(alle), erledigt, groesse, bytes_erledigt)
                if abbruch:
                    raise Abbruch


def exportiere_paket(quelle, paket):
    try:
        return quelle.exportieren([e["id"] for e in paket])
    except GraphFehler:
        export = {}     # ein defektes Element soll nicht das ganze Paket stoppen
        for e in paket:
            try:
                export.update(quelle.exportieren([e["id"]]))
            except GraphFehler as f:
                export[e["id"]] = {"error": f}
        return export


def anmeldung(zeile):
    return Tenant(zeile["tenant"], zeile["app_id"], zeile["geheimnis"])


def verbinden(speicher, a, stopp):
    zeilen = [speicher.tenant(a["quelle_tenant"]), speicher.tenant(a["ziel_tenant"])]
    if None in zeilen:
        raise GraphFehler(0, "Einstellungen", "Der Tenant ist nicht mehr hinterlegt")
    q = Postfach(anmeldung(zeilen[0]), a["quelle"], True, stopp)
    z = Postfach(anmeldung(zeilen[1]), a["ziel"], False, stopp)
    if q.id == z.id:
        raise GraphFehler(0, "Postfach", "Quelle und Ziel sind dasselbe Postfach")
    return q, z


def postfaecher(zeile):
    """Alle Adressen im Tenant, auch freigegebene Postfächer."""
    t, url, liste = anmeldung(zeile), f"{GRAPH}/users?$select=mail&$top=999", []
    while url:
        a = http_json("GET", url, t.kopf())
        liste += [u["mail"].lower() for u in a.get("value", []) if u.get("mail")]
        url = a.get("@odata.nextLink")
    return sorted(set(liste))


RECHTE = {"MailboxItem.ImportExport.All", "MailboxItem.Read.All", "MailboxFolder.ReadWrite.All", "User.Read.All"}


def zugang_pruefen(zeile):
    """Meldet die App am Tenant an und vergleicht die erteilten Rechte. '' = alles in Ordnung."""
    try:
        token = anmeldung(zeile).kopf()["Authorization"].split(".")[1]
        rechte = set(json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))).get("roles", []))
    except GraphFehler as f:
        return str(f)
    fehlt = sorted(RECHTE - rechte)
    return "Zustimmung fehlt für: " + ", ".join(fehlt) if fehlt else ""
