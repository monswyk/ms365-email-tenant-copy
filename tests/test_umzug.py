import base64
import json
import tempfile
import threading
import time
import types
import unittest
import urllib.error
import urllib.parse
import urllib.request

from tests.graph_nachbau import S, reset, tree
from umzug import ablauf, kern, web
from umzug.speicher import Speicher


def einst(**k):
    return types.SimpleNamespace(**dict(dict(parallel=0, passwort="geheim", port=0), **k))


APP = "11111111-2222-3333-4444-555555555555"

T = {"quelle_tenant": 1, "ziel_tenant": 2}


def speicher(ordner):
    s = Speicher(ordner)
    if not s.tenants():
        s.tenant_speichern(None, "alt.onmicrosoft.com", APP, "x")
        s.tenant_speichern(None, "neu.onmicrosoft.com", APP, "x")
    return s


def warte(bedingung, sekunden=20):
    ende = time.time() + sekunden
    while not bedingung():
        assert time.time() < ende, "Zeit abgelaufen"
        time.sleep(0.02)


class Kopieren(unittest.TestCase):
    def setUp(self):
        reset()
        self.s = speicher(tempfile.mkdtemp())

    def lauf(self, aktion="kopieren", ordner="", ohne=False):
        self.s.anlegen(1, "q@a.ch", 2, "z@b.ch", ordner, ohne)
        a = dict(self.s.lesen("SELECT * FROM auftrag WHERE nur_ordner=?", ordner)[0], aktion=aktion)
        r = ablauf.ausfuehren(self.s, a, threading.Event())
        return r, next(x for x in self.s.auftraege() if x["id"] == a["id"])

    def gleich(self):
        self.assertEqual(tree(S["w"]["alt"]), tree(S["w"]["neu"]))

    def test_pruefen_kopiert_nichts(self):
        r, a = self.lauf("pruefen")
        self.assertEqual((r, a["gesamt"], S["imp"]), (("geprueft", ""), 309, 0))

    def test_testordner_dann_alles_dann_nochmal(self):
        self.lauf(ordner="Test")
        self.assertEqual(sum(sum(c.values()) for c in tree(S["w"]["neu"]).values()), 2)
        self.assertEqual(self.lauf()[0], ("fertig", ""))
        self.gleich()
        n = S["imp"]
        self.lauf()
        self.assertEqual(S["imp"], n)

    def test_quelle_wird_nur_gelesen(self):
        self.lauf()
        self.assertTrue(all(m == "GET" or p.endswith("/exportItems") for t, m, p in S["log"] if t == "alt"))

    def test_drosselung(self):
        S["throttle"] = {3, 9, 10}
        self.assertEqual(self.lauf()[0], ("fertig", ""))
        self.gleich()

    def test_defektes_element_und_nachholen(self):
        w = S["w"]["alt"]
        inbox = next(k for k, v in w.f.items() if v["wellKnownName"] == "inbox")
        S["bad"] = w.i[inbox][30]["id"]
        r, a = self.lauf()
        self.assertEqual((r[0], a["fehler"], a["erledigt"]), ("fertig", 1, 308))
        S["bad"] = None
        self.assertEqual(self.lauf()[0], ("fertig", ""))
        self.gleich()

    def test_ohne_papierkorb(self):
        self.assertEqual(self.lauf(ohne=True)[1]["gesamt"], 307)

    def test_unbekannter_ordner(self):
        self.assertEqual(self.lauf(ordner="Gibtsnicht")[0][0], "fehler")

    def test_schutz_der_quelle(self):
        q, _ = kern.verbinden(self.s, dict(quelle_tenant=1, quelle="q@a.ch", ziel_tenant=2, ziel="z@b.ch"), threading.Event())
        with self.assertRaises(RuntimeError):
            q.anfrage("POST", q.url + "/folders", {})


class Oberflaeche(unittest.TestCase):
    def setUp(self):
        reset(langsam=0.02)
        self.ordner = tempfile.mkdtemp()
        self.start()

    def start(self):
        self.s = speicher(self.ordner)
        self.a = ablauf.Ablauf(einst(), self.s)
        self.srv = web.server(einst(), self.s, self.a, "127.0.0.1")
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def ruf(self, pfad, daten=None, passwort="geheim", **kopf):
        k = {"Authorization": "Basic " + base64.b64encode(f"admin:{passwort}".encode()).decode(), **kopf}
        d = None if daten is None else urllib.parse.urlencode(daten).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(self.url + pfad, d, k)) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def st(self, nr=1):
        return self.s.lesen("SELECT status FROM auftrag WHERE id=?", nr)[0][0]

    def test_anmeldung_und_fremde_herkunft(self):
        self.assertEqual(self.ruf("/", passwort="falsch")[0], 401)
        self.assertEqual(self.ruf("/gesund", passwort="falsch")[0], 200)
        self.assertEqual(self.ruf("/neu", {**T, "quelle": "a@b", "ziel": "c@d"}, Origin="https://boese.example")[0], 403)
        self.assertEqual(self.s.auftraege(), [])

    def test_einstellungen(self):
        neu = {"tenant": "T3.onmicrosoft.com", "app_id": APP, "geheimnis": "streng-geheim"}
        self.assertEqual(self.ruf("/einstellungen/neu", dict(neu, app_id="quatsch"))[0], 400)
        self.assertEqual(self.ruf("/einstellungen/neu", dict(neu, tenant="alt.onmicrosoft.com"))[0], 400)  # doppelt
        code, seite = self.ruf("/einstellungen/neu", neu)
        self.assertEqual(code, 200)
        self.assertIn("t3.onmicrosoft.com", seite)
        self.assertNotIn("streng-geheim", seite)
        self.ruf("/einstellungen/3", dict(neu, geheimnis=""))
        self.assertEqual(self.s.tenant(3)["geheimnis"], "streng-geheim")
        self.assertIn("alle Rechte vorhanden", self.ruf("/einstellungen/3/pruefen", {})[1])
        S["rechte"] = ["User.Read.All"]
        self.assertIn("Zustimmung fehlt für: MailboxFolder", self.ruf("/einstellungen/3/pruefen", {})[1])
        self.ruf("/einstellungen/3/loeschen", {})
        self.assertIsNone(self.s.tenant(3))

    def test_postfachliste(self):
        self.assertEqual(json.loads(self.ruf("/einstellungen/1/postfaecher")[1]),
                         {"postfaecher": ["info@alt.ch", "support@alt.ch"]})

    def test_auftrag_eingaben(self):
        gut = {**T, "quelle": "q@a.ch", "ziel": "z@b.ch"}
        for falsch in ({"quelle_tenant": ""}, {"ziel": ""}, {"ziel_tenant": 1, "ziel": "q@a.ch"}):
            self.assertEqual(self.ruf("/neu", {**gut, **falsch})[0], 400)
        self.assertEqual(self.ruf("/neu", gut)[0], 200)
        self.assertEqual(self.ruf("/neu", gut)[0], 400)                         # schon in der Liste
        self.assertEqual(self.ruf("/einstellungen/1/loeschen", {})[0], 400)     # noch verwendet

    def test_text_wird_maskiert(self):
        self.ruf("/neu", {**T, "quelle": "<script>@a.ch", "ziel": "z@b.ch"})
        self.assertNotIn("<script>@a.ch", self.ruf("/")[1])

    def test_anhalten_neustart_ohne_doppelte(self):
        self.ruf("/neu", {**T, "quelle": "q@a.ch", "ziel": "z@b.ch"})
        self.ruf("/auftrag/1/kopieren", {})
        warte(lambda: S["imp"] > 40)
        self.assertIn("Läuft gerade (1)", self.ruf("/")[1])
        self.ruf("/auftrag/1/anhalten", {})
        warte(lambda: self.st() == "angehalten")
        self.ruf("/auftrag/1/kopieren", {})
        warte(lambda: S["imp"] > 120)
        self.a.beenden()                    # wie beim Stoppen des Containers
        self.assertEqual(self.st(), "wartet")
        self.start()                        # neuer Container macht von selbst weiter
        warte(lambda: self.st() == "fertig")
        self.assertEqual(tree(S["w"]["alt"]), tree(S["w"]["neu"]))
        self.assertIn("Fertig", self.ruf("/auftrag/1")[1])

    def test_gleiches_postfach_nie_doppelt(self):
        self.ruf("/neu", {**T, "quelle": "q@a.ch", "ziel": "z@b.ch"})
        self.ruf("/neu", {**T, "quelle": "q@a.ch", "ziel": "z@b.ch", "nur_ordner": "Test"})
        self.ruf("/auftrag/1/kopieren", {})
        self.ruf("/auftrag/2/kopieren", {})
        self.assertEqual((self.st(1), self.st(2)), ("laeuft", "wartet"))
        warte(lambda: self.st(2) == "fertig")
        self.assertEqual(tree(S["w"]["alt"]), tree(S["w"]["neu"]))

    def test_viele_gleichzeitig(self):
        for i in range(6):
            self.ruf("/neu", {**T, "quelle": f"q{i}@a.ch", "ziel": f"z{i}@b.ch"})
            self.ruf(f"/auftrag/{i + 1}/pruefen", {})
        warte(lambda: all(self.st(i + 1) == "geprueft" for i in range(6)))


class Grenze(unittest.TestCase):
    def test_bremse(self):
        alt = kern.UPLOAD_FENSTER, kern.UPLOAD_BYTES
        kern.UPLOAD_FENSTER, kern.UPLOAD_BYTES = 1, 100
        self.addCleanup(lambda: (setattr(kern, "UPLOAD_FENSTER", alt[0]), setattr(kern, "UPLOAD_BYTES", alt[1])))
        b, t = kern.Bremse(threading.Event()), time.monotonic()
        for _ in range(3):
            b.warten(60)
        self.assertGreaterEqual(time.monotonic() - t, 1.9)


if __name__ == "__main__":
    unittest.main()
