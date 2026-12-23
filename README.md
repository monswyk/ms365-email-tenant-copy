# ms365-email-tenant-copy

Copies Exchange Online mailboxes from one Microsoft 365 tenant to another, including folders, calendars, contacts and
tasks. Works for user and shared mailboxes. No additional Microsoft license required.

- Copy or move. When copying, the source mailbox is only read, never changed.
- Any number of mailboxes at the same time, but never two jobs on the same mailbox.
- Resumes where it left off after a stop or restart.
- Running it again copies only what is new or missing.
- Validates every copied item against its original.
- Optionally copies everything below one target folder, for example `Migration`.
- Python standard library and SQLite only.

> **Status:** covered by automated tests against an imitation of Microsoft Graph. Not yet tested against real tenants, so
> start with a test folder (step 5).

## Requirements

- Docker with Docker Compose and internet access
- An account with the **Global Administrator** role in both tenants
- The target mailboxes already exist in the new tenant and are large enough. Create shared mailboxes in the Microsoft 365
  admin center under *Teams & groups → Shared mailboxes*.

Microsoft Entra ID is part of every Microsoft 365 tenant. The free edition is sufficient.

## 1. Start the container

You need two files in an empty directory: `compose.yaml` and `.env`. Use either option.

**Option A: download them**

```sh
mkdir ms365-email-tenant-copy
cd ms365-email-tenant-copy
curl -O https://raw.githubusercontent.com/monswyk/ms365-email-tenant-copy/main/compose.yaml
curl -o .env https://raw.githubusercontent.com/monswyk/ms365-email-tenant-copy/main/.env.example
```

**Option B: create them yourself**

`compose.yaml`:

```yaml
services:
  ms365-email-tenant-copy:
    build: https://github.com/monswyk/ms365-email-tenant-copy.git#main
    image: ms365-email-tenant-copy:latest
    pull_policy: build
    container_name: ms365-email-tenant-copy
    restart: unless-stopped
    stop_grace_period: 60s
    user: "${PUID:-1000}:${PGID:-1000}"
    ports:
      - "8095:8095"
    volumes:
      - ${DATA_DIR:-data}:/data
    environment:
      WEB_PASSWORD: ${WEB_PASSWORD:?is missing}
      MAX_PARALLEL_MAILBOXES: ${MAX_PARALLEL_MAILBOXES:-0}
      TZ: ${TZ:-UTC}

volumes:
  data:
    name: ms365-email-tenant-copy-data
```

`.env`:

```sh
WEB_PASSWORD='your-password'
MAX_PARALLEL_MAILBOXES=0
TZ=UTC

# Optional: store the data in a directory of the host instead of a Docker volume
#DATA_DIR=/srv/appdata/ms365-email-tenant-copy
#PUID=1000
#PGID=1000
```

To use a directory of the host, remove the `#` from the last three lines, adjust path and IDs, and create the directory
before the first start:

```sh
mkdir -p /srv/appdata/ms365-email-tenant-copy
chown 1000:1000 /srv/appdata/ms365-email-tenant-copy
```

In both cases, set your own password in `.env`:

| Variable | Meaning |
|---|---|
| `WEB_PASSWORD` | Password for the web interface. Keep the single quotes, do not use a single quote in the password. |
| `MAX_PARALLEL_MAILBOXES` | Maximum number of mailboxes at the same time, `0` = unlimited |
| `DATA_DIR` | Optional: directory on the host for the data. Default is the Docker volume `ms365-email-tenant-copy-data`. The directory must exist and belong to `PUID:PGID`. |
| `PUID`, `PGID` | Optional: user and group ID the container runs as, default `1000` |
| `TZ` | Time zone for displayed times, for example `Europe/Zurich` |

Then start it. The image is built from this repository, no clone is needed:

```sh
docker compose up -d
```

Open <http://localhost:8095>, or use the name of the Docker host instead of `localhost`. Sign in as `admin` with your
password. The page shows *Copy a mailbox*.

## 2. Register the app in Microsoft Entra

Register **one** app, in the **new** tenant. Do not register a second one in the old tenant, it only grants consent to this
app in step 4.

1. Open <https://entra.microsoft.com> as an administrator of the new tenant.
2. Go to **App registrations → New registration**.
   - Name: `ms365-email-tenant-copy`
   - Supported account types: select **Multiple Entra ID tenants**, not *Single tenant only*. Otherwise the old tenant
     cannot grant consent. Older portal versions call it *Accounts in any organizational directory (Multitenant)*.
   - Redirect URI: platform **Web**, value `https://office.com`
   - Click **Register**.
3. Copy the **Application (client) ID** from the overview page.
4. Go to **API permissions → Add a permission**. On the tab **Microsoft APIs**, click the tile **Microsoft Graph**, then
   **Application permissions** (not *Delegated permissions*). Search for the permissions, select them and click
   **Add permissions**:

   | Permission | To copy | To move |
   |---|---|---|
   | `MailboxItem.ImportExport.All` | required | required |
   | `MailboxItem.Read.All` | required | required |
   | `MailboxFolder.ReadWrite.All` | required | required |
   | `User.Read.All` | required | required |
   | `MailboxItem.ReadWrite.All` | not needed | **required** |

   To move means that items are deleted in the source after they were copied, see
   [Moving instead of copying](#moving-instead-of-copying). You can add the fifth permission later.
5. Go to **Certificates & secrets → New client secret**. Copy the **Value** right away, it is shown only once. The
   *Secret ID* next to it is not needed.

## 3. Add both tenants

In the web interface, open **Settings** and add one entry per tenant:

| Field | Tenant 1 (old) | Tenant 2 (new) |
|---|---|---|
| Tenant | `t1.onmicrosoft.com` | `t2.onmicrosoft.com` |
| Application (client) ID | from step 2 | the same |
| Client secret | value from step 2 | the same |

The `onmicrosoft.com` name is listed in the Microsoft 365 admin center under *Settings → Domains*. Custom domains do not
matter here.

## 4. Grant consent and check access

For **both** entries:

1. Copy the link **Grant admin consent** and open it in a private browser window. Sign in as a Global Administrator of
   **that** tenant and accept the permissions. You end up on office.com, which is expected.
2. Click **Check access**. Expected result: *Access checked, all permissions for copying granted.*

> **Note:** Right after granting consent, **Check access** can still report *Consent missing for: …* although everything is
> correct. Microsoft needs a few minutes to apply the permissions. Wait about 5 minutes and check again. If the message is
> still there after 10 minutes, open <https://entra.microsoft.com> as an administrator of that tenant, go to **Enterprise
> applications → ms365-email-tenant-copy → Permissions** and grant admin consent there.

Nobody has to sign in to individual mailboxes. Access works through the app.

## 5. Start with a test folder

1. In the old mailbox, create a folder `Test` with a subfolder and copy one message into each.
2. Under **Mailboxes**, select tenant and mailbox for source and target, for example `info@example.com` in
   `t1.onmicrosoft.com` to `info@t2.onmicrosoft.com` in `t2.onmicrosoft.com`.
3. Select `Test` in *Only this folder* and click **Add to list**. The field suggests the folders of the source mailbox as soon as a
   mailbox is selected. Subfolders are written with a slash, for example `Inbox/Customers`.
4. Click **Start copying** and wait for *Done*.
5. Open the new mailbox in Outlook on the web and check both folders and messages.

## 6. Copy the whole mailbox

1. Add the same source and target again and leave *Only this folder* empty. The test folder is not copied twice.
2. **Count items only** shows the number of items, the size and the estimated duration without copying anything.
3. **Start copying** starts the job. You can close the page.
4. **Folders and errors** shows the progress per folder and the list of errors, also as CSV.
5. Shortly before the switch, click **Copy new items** to transfer what has arrived since. Nothing is copied twice.

The button changes with the state of the job: **Resume copying** after a stop or failure, **Copy missing items** if single
items could not be copied.

## Validation

After each folder, every copied item is looked up in the target and compared with its original: subject, message ID,
received time, attachments present, item type and draft state. The contents of messages and attachments are not compared.

The card shows for example *Validation: 258 of 258 copied items match the source*. Differences are listed under **Folders
and errors**. **Validate again** repeats the comparison at any time without copying anything. Items you have moved or deleted
in the new mailbox in the meantime are then reported as *not in the target folder*.

## Copying into another target folder

By default, folders end up in the same place as in the source, and default folders such as the Inbox are merged with those of
the target. To keep everything separate, enter a folder in *Copy into this target folder*, for example `Migration` or
`Archive/Old mailbox`. It is created if it does not exist. The Inbox then becomes `Migration/Inbox`.

Copies into different target folders are independent of each other: an item that was already copied to its original place is
copied again into `Migration`.

## Moving instead of copying

Select **Move instead of copy** when adding a mailbox. Items are then deleted in the source, folder by folder, after they
were copied. This is off by default.

- An item is deleted only if it was copied **and** passed the [validation](#validation). Everything else stays in the source.
- It is a soft delete. Items leave the folder but remain recoverable for the retention time of the mailbox, by default
  14 days. They count towards the *Recoverable Items* quota, which can fill up with large mailboxes. Further items are then
  not deleted and listed as errors, nothing is lost.
- **Always kept in the source:** calendar items, because deleting a meeting could affect its attendees, and messages whose
  sender requested a read receipt, because deleting them could notify the sender. The number is shown as *kept*.
- Empty folders remain in the source.
- Moving also works after copying: remove the mailbox from the list, add it again with **Move** selected. Items that were
  already copied are not copied again.

This needs the additional permission `MailboxItem.ReadWrite.All`. If you add it later: add it to the app (step 2.4), then
grant consent again in the **source** tenant (step 4). **Check access** shows whether moving is possible. Without the
permission a move job stops before copying anything.

Recommendation: copy first, check the new mailbox, then move.

## 7. Clean up

Once all mailboxes are verified:

1. Delete the app in the new tenant under *App registrations* and in the old tenant under *Enterprise applications*.
2. Remove the container and its data: `docker compose down --volumes`

## Update

```sh
docker compose up -d
```

This rebuilds the image from the current `main` branch. Running jobs resume on their own.

The version is shown at the bottom of the web interface. Changes are listed in the [changelog](CHANGELOG.md).

## Good to know

- **Duration:** Exchange allows uploads of 150 MB per 5 minutes and mailbox, in practice about 1.2 GB per hour. A faster
  computer does not help. Several mailboxes run in parallel without slowing each other down.
- **Progress database:** `state.sqlite` in the Docker volume `ms365-email-tenant-copy-data` or in `DATA_DIR`. If it is lost, everything is copied again and exists
  twice in the target.
- **Duplicates** can also occur when messages are moved in the source after they were copied, or for single items if the
  computer crashes during a transfer. Messages you copied by hand are not recognized.
- **Changes** to items that were already copied (read, deleted, rescheduled) are not transferred.
- **Not included:** online archive, inbox rules, signatures, mailbox permissions.

## Security

- The app can access **all** mailboxes in both tenants. Anyone who knows the web password can copy any of them and change
  the settings.
- All users share one password and one list.
- The web interface uses plain HTTP. Keep it on your internal network or put it behind a reverse proxy with TLS.
- With `MailboxItem.ReadWrite.All` the app can also delete items in all mailboxes of a tenant. Leave it out if you only copy.
- Client secrets are stored unencrypted in `state.sqlite`, readable only by the service, and are never displayed again.

## Troubleshooting

| Message | Cause and solution |
|---|---|
| `WEB_PASSWORD is missing a value` | `.env` is missing or the password is empty |
| `Data directory /data is not writable` in the log | `DATA_DIR` does not belong to `PUID:PGID` |
| `invalid_client` (AADSTS7000215) | The secret ID was entered instead of the value |
| `missing service principal` (AADSTS7000229) | This tenant does not know the app yet. Grant consent as an administrator of **this** tenant, in a private window (step 4) |
| `unauthorized_client` (AADSTS700016) | Consent has not been granted in this tenant (step 4), or the application ID is wrong |
| `Consent missing for: …` | Wait a few minutes after granting consent, see the note in step 4. Otherwise add the permission in Entra (step 2.4) and grant consent again |
| `HTTP 404` for a mailbox | The address is wrong or the user has no Exchange Online mailbox |
| Some items were not copied | Click **Copy missing items** to retry. The reason is listed under **Folders and errors**. |

Container log: `docker compose logs`

## Run without Docker

Python 3.9 or later on macOS or Linux:

```sh
git clone https://github.com/monswyk/ms365-email-tenant-copy.git
cd ms365-email-tenant-copy
WEB_PASSWORD='your-password' python3 -m mailcopy
```

Data is stored in `~/ms365-email-tenant-copy-data`. Set `DATA` to change it. The computer must not go to sleep while
copying.

## Development

```sh
python3 -m unittest
```

## License

[MIT](LICENSE)
