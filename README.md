# ms365-email-tenant-copy-macos

Kopiert Exchange-Online-Postfächer samt Ordnern, Kalendern, Kontakten und Aufgaben von einem
Microsoft-365-Tenant in einen anderen. Auch Shared Mailboxes. Ohne Zusatzlizenz.

- Das alte Postfach wird nur gelesen, nie verändert.
- Beliebig viele Postfächer gleichzeitig, aber nie zwei Aufträge auf demselben Postfach.
- Nach Abbruch oder Neustart geht es dort weiter, wo es aufgehört hat.
- Ein weiterer Lauf holt nur, was neu dazugekommen ist.
- Nur Python-Standardbibliothek und SQLite.

**Stand:** automatische Tests gegen einen nachgebauten Graph-Server. Gegen echte Tenants noch nicht getestet, deshalb
zuerst mit einem Testordner beginnen (Schritt 5).

## Voraussetzungen

- Ein Docker-Host mit Internetzugang (Unraid, Linux) **oder** ein Rechner mit Python ab 3.9
- In beiden Tenants ein Konto mit der Rolle **Globaler Administrator**
- Die Zielpostfächer sind im neuen Tenant vorhanden und gross genug. Freigegebene Postfächer legt man im
  Microsoft 365 Admin Center unter «Teams und Gruppen → Freigegebene Postfächer» an.

Entra ID ist in jedem Microsoft-365-Tenant enthalten, eine Zusatzlizenz ist nicht nötig.

## 1. Container starten

### Unraid mit Compose Manager

1. Im Terminal den Datenordner anlegen:

   ```sh
   mkdir -p /mnt/user/appdata/ms365-email-tenant-copy-macos
   chown 99:100 /mnt/user/appdata/ms365-email-tenant-copy-macos
   ```

2. Docker → Compose → **Add New Stack**, Name `ms365-email-tenant-copy-macos`.
3. Beim Stack auf das Zahnrad → **Edit Stack** → **Compose File**: Inhalt von [`compose.yaml`](compose.yaml) einfügen, speichern.
4. Zahnrad → **Edit Stack** → **Env File**: diese drei Zeilen einfügen, eigenes Kennwort zwischen die Hochkommas setzen, speichern.

   ```sh
   WEB_PASSWORT='hier-ein-langes-kennwort'
   PARALLEL_POSTFAECHER=0
   DATEN_ORDNER=/mnt/user/appdata/ms365-email-tenant-copy-macos
   ```

5. **Compose Up**. Das Image wird direkt aus diesem Repository gebaut, ein Klon ist nicht nötig.

### Anderer Docker-Host

```sh
mkdir -p ms365-email-tenant-copy-macos/daten && cd ms365-email-tenant-copy-macos
sudo chown 99:100 daten
curl -O https://raw.githubusercontent.com/monswyk/ms365-email-tenant-copy-macos/main/compose.yaml
curl -o .env https://raw.githubusercontent.com/monswyk/ms365-email-tenant-copy-macos/main/.env.beispiel
# .env bearbeiten: WEB_PASSWORT setzen
docker compose up -d
```

### Ohne Docker (macOS, Linux)

```sh
git clone https://github.com/monswyk/ms365-email-tenant-copy-macos.git
cd ms365-email-tenant-copy-macos
WEB_PASSWORT='hier-ein-langes-kennwort' python3 -m umzug
```

Die Daten liegen in `~/ms365-email-tenant-copy-macos`, änderbar mit der Variable `DATEN`. Der Rechner darf während des
Kopierens nicht in den Ruhezustand gehen.

### Einstellungen in der `.env`

Nur für den Betreiber. Tenants und Geheimnisse stehen nicht hier, sondern werden in der Weboberfläche eingegeben.

| Variable | Bedeutung |
|---|---|
| `WEB_PASSWORT` | Kennwort der Weboberfläche. Ein Hochkomma darf nicht darin vorkommen. |
| `PARALLEL_POSTFAECHER` | Obergrenze gleichzeitiger Postfächer, `0` = unbegrenzt |
| `DATEN_ORDNER` | Ordner auf dem Host für die Datenbank, muss `99:100` gehören |

**Prüfen:** `http://RECHNER:8095` öffnen, Benutzer `admin`, Kennwort aus der `.env`. Es erscheint «Postfach kopieren».

## 2. App in Entra anlegen

Nur einmal, im **neuen** Tenant. Im alten wird der App später nur zugestimmt.

1. <https://entra.microsoft.com> als Administrator des neuen Tenants öffnen.
2. **App-Registrierungen → Neue Registrierung**
   - Name: `ms365-email-tenant-copy-macos`
   - Unterstützte Kontotypen: **mehrere Entra-ID-Mandanten** (je nach Portalversion «Konten in einem beliebigen Organisationsverzeichnis»)
   - Umleitungs-URI: Plattform **Web**, Wert `https://office.com`
   - **Registrieren**
3. Auf der Übersicht die **Anwendungs-ID (Client)** notieren.
4. **API-Berechtigungen → Berechtigung hinzufügen → Microsoft Graph → Anwendungsberechtigungen** (nicht «Delegierte»), diese vier anhaken und hinzufügen:
   - `MailboxItem.ImportExport.All`
   - `MailboxItem.Read.All`
   - `MailboxFolder.ReadWrite.All`
   - `User.Read.All`
5. **Zertifikate & Geheimnisse → Neuer geheimer Clientschlüssel**. Sofort den **Wert** kopieren, er wird nur einmal
   angezeigt. Die «Geheimnis-ID» daneben wird nicht gebraucht.

## 3. Tenants hinterlegen

In der Weboberfläche auf **Einstellungen**. Für den alten und für den neuen Tenant je einen Eintrag:

| Feld | Tenant 1 (alt) | Tenant 2 (neu) |
|---|---|---|
| Tenant | `t1.onmicrosoft.com` | `t2.onmicrosoft.com` |
| Anwendungs-ID | aus Schritt 2 | dieselbe |
| Clientgeheimnis | Wert aus Schritt 2 | derselbe |

Den `onmicrosoft.com`-Namen zeigt das Microsoft 365 Admin Center unter «Einstellungen → Domänen». Zugeordnete eigene
Domänen spielen keine Rolle.

## 4. Zustimmen und prüfen

Für **beide** Einträge:

1. Den Link **Administratorzustimmung erteilen** kopieren, in einem privaten Fenster öffnen, als Globaler Administrator
   **dieses** Tenants anmelden und die vier Rechte bestätigen. Danach erscheint office.com, das ist richtig.
2. **Zugang prüfen** klicken. Erwartet: «Zugang geprüft, alle Rechte vorhanden.» Direkt nach der Zustimmung kann es
   einige Minuten dauern.

An einzelnen Postfächern muss sich niemand anmelden, der Zugriff läuft über die App.

## 5. Mit einem Testordner beginnen

1. Im alten Postfach einen Ordner `Test` mit einem Unterordner anlegen und in beide je eine Mail kopieren.
2. Unter **Postfächer** Quelle und Ziel wählen, jeweils Tenant und Postfach. Bei «Nur dieser Ordner» `Test` eintragen,
   **Hinzufügen**. Beispiel: `info@example.com` aus `t1.onmicrosoft.com` nach `info@t2.onmicrosoft.com` in
   `t2.onmicrosoft.com`. Unterordner schreibt man mit Schrägstrich, z. B. `Posteingang/Kunden`.
3. **Kopieren** klicken und warten, bis «Fertig» erscheint.
4. In Outlook im Web beim neuen Postfach prüfen, ob beide Ordner mit ihren Mails da sind.

## 6. Ganzes Postfach kopieren

1. Dasselbe Quell- und Zielpostfach noch einmal hinzufügen, «Nur dieser Ordner» leer lassen. Der Testordner wird nicht
   doppelt kopiert.
2. **Prüfen** zeigt Anzahl, Grösse und geschätzte Dauer, ohne zu kopieren.
3. **Kopieren** startet. Die Seite kann geschlossen werden.
4. «Ordner und Fehler» zeigt den Stand je Ordner und die Fehlerliste, auch als CSV.
5. Kurz vor der Umstellung **Weiter kopieren**: holt nur, was fehlt oder neu ist.

## 7. Aufräumen

Wenn alle Postfächer geprüft sind: die App im neuen Tenant unter «App-Registrierungen» und im alten unter
«Unternehmensanwendungen» löschen, dann den Container und den Datenordner entfernen.

## Aktualisieren

**Compose Up** erneut ausführen (`docker compose up -d`). Das Image wird dabei aus dem aktuellen `main` neu gebaut.
Laufende Aufträge machen danach von selbst weiter.

## Sicherheit

- Die App erreicht **alle** Postfächer beider Tenants. Wer das Web-Kennwort kennt, kann jedes davon kopieren und die
  Einstellungen ändern.
- Alle Benutzer teilen sich ein Kennwort und eine Liste.
- Die Seite spricht nur HTTP: im internen Netz lassen oder hinter einen Reverse Proxy mit TLS stellen.
- Geheimnisse liegen unverschlüsselt in `stand.sqlite` (nur für den Dienst lesbar) und werden nie wieder angezeigt.

## Wenn etwas nicht klappt

| Meldung | Ursache und Abhilfe |
|---|---|
| `Datenordner … nicht beschreibbar` im Container-Log | `chown 99:100` auf den Datenordner fehlt (Schritt 1) |
| `… fehlt` bei Compose Up | `.env` ist leer oder nicht gespeichert |
| `invalid_client` (AADSTS7000215) | Geheimnis-ID statt Wert eingetragen |
| `unauthorized_client` (AADSTS700016) | In diesem Tenant wurde noch nicht zugestimmt (Schritt 4), oder die Anwendungs-ID stimmt nicht |
| `Zustimmung fehlt für: …` | Recht in Entra ergänzen (Schritt 2.4), danach erneut zustimmen |
| `HTTP 404` bei einem Postfach | Adresse falsch, oder der Benutzer hat kein Exchange-Online-Postfach |
| Einzelne Elemente fehlen | «Weiter kopieren» versucht sie erneut. Der Grund steht unter «Ordner und Fehler». |

## Gut zu wissen

- **Dauer:** Exchange erlaubt 150 MB Upload je 5 Minuten und Postfach, praktisch rund 1.2 GB pro Stunde.
- **Kopierstand:** `stand.sqlite` im Datenordner. Geht sie verloren, wird alles noch einmal kopiert und liegt doppelt im Ziel.
- **Doppelte** entstehen auch, wenn im alten Postfach nach dem Kopieren Mails verschoben werden, oder für einzelne
  Elemente bei einem Absturz mitten in der Übertragung.
- **Änderungen** an schon kopierten Elementen (gelesen, gelöscht, Termin verschoben) werden nicht nachgezogen.
- **Nicht enthalten:** Online-Archiv, Regeln, Signaturen, Postfachrechte.

## Tests

```sh
python3 -m unittest
```
