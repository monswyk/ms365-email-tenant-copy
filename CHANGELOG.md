# Changelog

Versions follow [Semantic Versioning](https://semver.org/). The running version is shown at the bottom of the web interface.

## 1.1.1 - 2026-12-23

- Renamed from `ms365-email-tenant-copy-macos` to `ms365-email-tenant-copy`, the tool was never limited to macOS.
  To keep settings and progress of an existing installation, keep the Compose project name: run `docker compose down`
  (without `--volumes`), replace `compose.yaml` in the same directory and run `docker compose up -d`.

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
