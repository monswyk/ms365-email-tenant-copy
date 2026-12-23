# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The running version is shown at the bottom of the web interface.

## 1.2.0 - 2026-12-23

- Data is always stored in the host directory `DATA_DIR` from `.env`, no longer in a Docker volume. The container runs as
  `PUID:PGID`.
  Existing installations: stop the container, copy `state.sqlite` from the old volume to `DATA_DIR` and change its owner.

## 1.1.1 - 2026-12-23

- Renamed from `ms365-email-tenant-copy-macos` to `ms365-email-tenant-copy`, the tool was never limited to macOS.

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
