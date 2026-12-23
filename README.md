# ms365-email-tenant-copy-macos

Kopiert Exchange-Online-Postfächer samt Ordnern, Kalendern, Kontakten und Aufgaben von einem
Microsoft-365-Tenant in einen anderen. Auch Shared Mailboxes. Ohne Zusatzlizenz.

- Das alte Postfach wird nur gelesen, nie verändert.
- Beliebig viele Postfächer gleichzeitig, aber nie zwei Aufträge auf demselben Postfach.
- Nach Abbruch oder Neustart geht es dort weiter, wo es aufgehört hat.
- Ein weiterer Lauf holt nur, was neu dazugekommen ist.
- Nur Python-Standardbibliothek und SQLite.

**Stand:** gegen einen nachgebauten Graph-Server getestet, noch nicht gegen echte Tenants. Vor dem ersten echten Postfach mit einem
Testordner prüfen.

## 1. Container einrichten (nur Betreiber)

`.env` nach Vorlage `.env.beispiel`. Sie enthält keine Tenant-Daten und geht nur den Betreiber etwas an.

| Variable | Bedeutung |
|---|---|
| `WEB_PASSWORT` | Kennwort der Weboberfläche, Benutzername ist `admin` |
| `PARALLEL_POSTFAECHER` | Obergrenze gleichzeitiger Postfächer, `0` = unbegrenzt |
| `DATEN_ORDNER` | Ordner auf dem Host für `stand.sqlite`, muss `99:100` gehören |

## 2. Starten

Es werden nur `compose.yaml` und `.env` gebraucht. Compose baut das Image direkt aus diesem Repository (`main`).

**Unraid (Compose Manager):** im Terminal
`install -d -o 99 -g 100 /mnt/user/appdata/ms365-email-tenant-copy-macos` ausführen, diesen Pfad als `DATEN_ORDNER`
eintragen, beide Dateien in einen neuen Stack einfügen, «Compose Up».

**Anderer Docker-Host:**

```sh
mkdir -p daten && sudo chown 99:100 daten
docker compose up -d
```

**Aktualisieren:** `docker compose build --no-cache && docker compose up -d`. Laufende Aufträge machen danach von selbst weiter.

## 3. App in Entra anlegen

1. Im neuen Tenant: App-Registrierungen → Neue Registrierung. Name: `ms365-email-tenant-copy-macos`. Kontotypen: mehrere
   Organisationen. Umleitungs-URI: Web, `https://office.com`.
2. API-Berechtigungen → Microsoft Graph → **Anwendungsberechtigungen**: `MailboxItem.ImportExport.All`,
   `MailboxItem.Read.All`, `MailboxFolder.ReadWrite.All`, `User.Read.All`.
3. Zertifikate & Geheimnisse → Clientgeheimnis erstellen, den **Wert** notieren.

Die App erreicht **alle** Postfächer beider Tenants. Nach dem Umzug in beiden Tenants löschen.

## 4. Einstellungen in der Weboberfläche

`http://RECHNER:8095/einstellungen` öffnen und beide Tenants eintragen, je mit `onmicrosoft.com`-Name
(z. B. `t1.onmicrosoft.com`), Anwendungs-ID und Clientgeheimnis. Bei derselben App sind ID und Geheimnis für beide gleich.
Zugeordnete Domänen spielen keine Rolle.

1. **Administratorzustimmung erteilen** öffnen und als Administrator des jeweiligen Tenants zustimmen.
2. **Zugang prüfen** meldet, ob die Anmeldung klappt und alle Rechte vorhanden sind.

An einzelnen Postfächern muss sich niemand anmelden: Der Zugriff läuft über die App.

Geheimnisse liegen unverschlüsselt in `stand.sqlite` (nur für den Dienst lesbar) und werden nie wieder angezeigt.

## 5. Bedienen

`http://RECHNER:8095` öffnen.

1. Quelle und Ziel wählen, jeweils Tenant und Postfach. Für den ersten Test «Nur dieser Ordner» ausfüllen.
2. **Prüfen** zeigt Anzahl, Grösse und geschätzte Dauer. Kopiert wird dabei nichts.
3. **Kopieren** startet. Die Seite kann geschlossen werden.
4. «Ordner und Fehler» zeigt den Stand je Ordner und die Fehlerliste, auch als CSV.
5. Kurz vor der Umstellung **Weiter kopieren**: holt nur, was fehlt oder neu ist.

Die Seite spricht nur HTTP: im internen Netz lassen oder hinter einen Reverse Proxy mit TLS stellen. Alle Benutzer
teilen sich ein Kennwort und eine Liste. Wer das Kennwort kennt, kann jedes Postfach der hinterlegten
Tenants kopieren und die Einstellungen ändern.

### Ohne Docker (macOS, Linux, Python ab 3.9)

```sh
git clone https://github.com/monswyk/ms365-email-tenant-copy-macos.git
cd ms365-email-tenant-copy-macos
WEB_PASSWORT=... python3 -m umzug
```

Danach `http://localhost:8095`. Die Daten liegen in `~/ms365-email-tenant-copy-macos`, änderbar mit `DATEN`.

## Gut zu wissen

- **Dauer:** Exchange erlaubt 150 MB Upload je 5 Minuten und Postfach, praktisch rund 1.2 GB pro Stunde.
- **Kopierstand:** `stand.sqlite` im Datenordner. Geht sie verloren, wird alles noch einmal kopiert und liegt doppelt im Ziel.
- **Doppelte** entstehen auch, wenn im alten Postfach nach dem Kopieren Mails verschoben werden, oder für einzelne
  Elemente bei einem Absturz mitten in der Übertragung.
- **Änderungen** an schon kopierten Elementen (gelesen, gelöscht, Termin verschoben) werden nicht nachgezogen.
- **Nicht enthalten:** Online-Archiv, Regeln, Signaturen, Postfachrechte.
- Das Zielpostfach muss vorhanden und gross genug sein.

## Tests

```sh
python3 -m unittest
```
