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

`http://RECHNER:8095/einstellungen` öffnen und je Tenant einen Eintrag anlegen: Domänen, Verzeichnis-ID, Anwendungs-ID
und Clientgeheimnis. Anwendungs-ID und Geheimnis sind für beide Tenants gleich, wenn dieselbe App verwendet wird.
Über die Domäne einer Adresse findet das Programm den passenden Tenant.

1. **Administratorzustimmung erteilen** öffnen und als Administrator des jeweiligen Tenants zustimmen.
2. **Zugang prüfen** meldet, ob die Anmeldung klappt und alle Rechte vorhanden sind.

Als Verzeichnis-ID die GUID nehmen, nicht die Domain. Zieht eine Domain in den anderen Tenant um, sie beim alten Eintrag
entfernen, beim neuen eintragen und die alten Postfächer über ihre `onmicrosoft.com`-Adresse ansprechen.

Geheimnisse liegen unverschlüsselt in `stand.sqlite` (nur für den Dienst lesbar) und werden nie wieder angezeigt.

## 5. Bedienen

`http://RECHNER:8095` öffnen.

1. Altes und neues Postfach eintragen, für den ersten Test mit «Nur dieser Ordner».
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
