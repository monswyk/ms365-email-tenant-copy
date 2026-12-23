# ms365-email-tenant-copy-macos

Kopiert Exchange-Online-Postfächer samt Ordnern, Kalendern, Kontakten und Aufgaben von einem
Microsoft-365-Tenant in einen anderen. Auch Shared Mailboxes. Ohne Zusatzlizenz.

- Das alte Postfach wird nur gelesen, nie verändert.
- Beliebig viele Postfächer gleichzeitig, aber nie zwei Aufträge auf demselben Postfach.
- Nach Abbruch oder Neustart geht es dort weiter, wo es aufgehört hat.
- Ein weiterer Lauf holt nur, was neu dazugekommen ist.
- Nur Python-Standardbibliothek und SQLite.

**Stand:** gegen einen nachgebauten Graph-Server getestet. Vor dem ersten echten Postfach mit einem
Testordner prüfen.

## 1. App in Entra anlegen (neuer Tenant)

1. App-Registrierungen → Neue Registrierung. Kontotypen: mehrere Organisationen. Umleitungs-URI: Web, `https://office.com`.
2. API-Berechtigungen → Microsoft Graph → **Anwendungsberechtigungen**: `MailboxItem.ImportExport.All`,
   `MailboxItem.Read.All`, `MailboxFolder.ReadWrite.All`, `User.Read.All`. Administratorzustimmung erteilen.
3. Zertifikate & Geheimnisse → Clientgeheimnis erstellen, den **Wert** notieren.
4. Im alten Tenant als Administrator zustimmen:
   `https://login.microsoftonline.com/ALTER-TENANT/adminconsent?client_id=APP-ID&redirect_uri=https://office.com`

Die App erreicht **alle** Postfächer beider Tenants. Nach dem Umzug in beiden Tenants löschen.

## 2. Starten

Mit Docker:

```sh
cp .env.beispiel .env      # ausfüllen
mkdir -p daten && sudo chown 99:100 daten
docker compose up -d --build
```

Compose baut das Image direkt aus diesem Repository (`main`), ein Klon ist nicht nötig. Nach Änderungen:
`docker compose build --no-cache && docker compose up -d`.

Unraid (Compose Manager): `compose.yaml` und `.env` in den Stack einfügen, vorher im Terminal
`install -d -o 99 -g 100 /mnt/user/appdata/ms365-email-tenant-copy-macos` ausführen.

Danach `http://RECHNER:8095`, Benutzer `admin`, Kennwort aus `WEB_PASSWORT`. Die Seite spricht nur HTTP:
im internen Netz lassen oder hinter einen Reverse Proxy mit TLS stellen. Wer das Kennwort kennt, kann jedes
Postfach der beiden Tenants kopieren.

Ohne Docker (macOS, Linux, Python ab 3.10):

```sh
export APP_ID=... ALT_TENANT=... NEU_TENANT=...
python3 -m umzug pruefen  --quelle alt@example.com --ziel neu@example.onmicrosoft.com
python3 -m umzug kopieren --quelle alt@example.com --ziel neu@example.onmicrosoft.com --ordner Test
```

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
