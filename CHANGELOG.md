# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The running version is shown at the bottom of the web interface.

## 1.1.2 - 2026-12-23

- The data can be stored in a directory of the host (`DATA_DIR`), with a configurable user (`PUID`, `PGID`).

## 1.1.1 - 2026-12-23

- Renamed from `ms365-email-tenant-copy-macos` to `ms365-email-tenant-copy`, the tool was never limited to macOS.
- The Docker volume now has a fixed name, so renaming the Compose project no longer starts with an empty database.
  Existing installations: find the old volume with `docker volume ls` and enter it in `compose.yaml` under
  `volumes: data:` as `name:` together with `external: true`.

## 1.1.0 - 2026-12-23

- Every copied item is compared with its original at the end. The comparison can be repeated with **Validate**.
- Moving deletes only items that passed this validation.
- Optional target folder: copy everything below a folder such as `Migration`.
- Version number in the web interface and this changelog.

## 1.0.0 - 2026-12-23

- Copy mailboxes between two Microsoft 365 tenants with folders, calendars, contacts and tasks.
- Optional move with soft delete in the source.
- Web interface with settings per tenant, mailbox and folder suggestions, progress and error list.
- Any number of mailboxes in parallel, resumes after a stop or restart.
