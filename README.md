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

## 1. App in Entra anlegen (neuer Tenant)

1. App-Registrierungen → Neue Registrierung. Name: `ms365-email-tenant-copy-macos`. Kontotypen: mehrere Organisationen. Umleitungs-URI: Web, `https://office.com`.
2. API-Berechtigungen → Microsoft Graph → **Anwendungsberechtigungen**: `MailboxItem.ImportExport.All`,
   `MailboxItem.Read.All`, `MailboxFolder.ReadWrite.All`, `User.Read.All`. Administratorzustimmung erteilen.
3. Zertifikate & Geheimnisse → Clientgeheimnis erstellen, den **Wert** notieren.
4. Im alten Tenant als Administrator zustimmen:
   `https://login.microsoftonline.com/ALTER-TENANT/adminconsent?client_id=APP-ID&redirect_uri=https://office.com`

Die App erreicht **alle** Postfächer beider Tenants. Nach dem Umzug in beiden Tenants löschen.

## 2. Einstellungen (`.env`)

Vorlage: `.env.beispiel`. Die ausgefüllte `.env` nie einchecken.

| Variable | Bedeutung |
|---|---|
| `APP_ID` | Anwendungs-ID (Client) der App |
| `APP_GEHEIMNIS` | Wert des Clientgeheimnisses, nicht dessen ID |
| `ALT_TENANT` | Domain oder ID des alten Tenants |
| `NEU_TENANT` | Domain oder ID des neuen Tenants |
| `WEB_PASSWORT` | Kennwort der Weboberfläche, Benutzername ist `admin` |
| `PARALLEL_POSTFAECHER` | Obergrenze gleichzeitiger Postfächer, `0` = unbegrenzt |
| `DATEN_ORDNER` | Ordner auf dem Host für `stand.sqlite`, muss `99:100` gehören |

Zieht die Domain in `ALT_TENANT` später in den neuen Tenant um, hier vorher auf die Tenant-ID wechseln.

## 3. Starten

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

## 4. Bedienen

`http://RECHNER:8095` öffnen.

1. Altes und neues Postfach eintragen, für den ersten Test mit «Nur dieser Ordner».
2. **Prüfen** zeigt Anzahl, Grösse und geschätzte Dauer. Kopiert wird dabei nichts.
3. **Kopieren** startet. Die Seite kann geschlossen werden.
4. «Ordner und Fehler» zeigt den Stand je Ordner und die Fehlerliste, auch als CSV.
5. Kurz vor der Umstellung **Weiter kopieren**: holt nur, was fehlt oder neu ist.

Die Seite spricht nur HTTP: im internen Netz lassen oder hinter einen Reverse Proxy mit TLS stellen. Alle Benutzer
teilen sich ein Kennwort und eine Liste. Wer das Kennwort kennt, kann jedes Postfach der beiden Tenants kopieren.

### Ohne Docker (macOS, Linux, Python ab 3.9)

```sh
git clone https://github.com/monswyk/ms365-email-tenant-copy-macos.git
cd ms365-email-tenant-copy-macos
export APP_ID=... ALT_TENANT=... NEU_TENANT=...
python3 -m umzug pruefen  --quelle alt@example.com --ziel neu@example.onmicrosoft.com
python3 -m umzug kopieren --quelle alt@example.com --ziel neu@example.onmicrosoft.com --ordner Test
```

Das Geheimnis wird abgefragt. Der Kopierstand liegt in `~/ms365-email-tenant-copy-macos`, änderbar mit `DATEN`.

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
