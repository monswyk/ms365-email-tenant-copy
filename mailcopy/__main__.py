"""Starts the web interface: python -m mailcopy"""
import os
import pathlib
import signal
import sqlite3
import sys
import threading

from .runner import Runner
from .store import Store
from .web import create_server


def main():
    password = os.environ.get("WEB_PASSWORD")
    if not password:
        sys.exit("WEB_PASSWORD is not set (see .env.example).")
    data = os.environ.get("DATA") or str(pathlib.Path.home() / "ms365-email-tenant-copy-macos-data")
    port = int(os.environ.get("PORT") or 8095)
    try:
        store = Store(data)
    except (OSError, sqlite3.Error) as e:
        sys.exit(f"Data directory {data} is not writable ({e}).")
    runner = Runner(store, int(os.environ.get("MAX_PARALLEL_MAILBOXES") or 0))
    server = create_server(store, runner, password, port)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: threading.Thread(target=server.shutdown).start())
    print(f"ms365-email-tenant-copy-macos is listening on port {port}", flush=True)
    server.serve_forever()
    runner.close()


if __name__ == "__main__":
    main()
