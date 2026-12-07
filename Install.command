#!/usr/bin/python3 -B
"""Build and open the local Safari extension."""
from contextlib import closing
from pathlib import Path
import os
import subprocess
import sqlite3
import tempfile
import sys

from popularity import CACHE, read_connection

source = Path(__file__).resolve().parent
CACHE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)

# Seed only on the first installation. Publish a complete SQLite snapshot
# and keep an existing cache, including one created by a simultaneous install.
previous_cache = source / "data" / "popularity.sqlite3"
if previous_cache.is_file() and not CACHE.exists():
    CACHE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE.parent) as temp:
        snapshot = Path(temp) / CACHE.name
        with closing(read_connection(previous_cache)) as old, closing(sqlite3.connect(snapshot)) as new:
            old.backup(new)
        try:
            os.link(snapshot, CACHE)
        except FileExistsError:
            pass

extension = source / "safari_extension"
subprocess.run([sys.executable, "-B", str(extension / "build.py")], check=True)
subprocess.run(["open", str(extension / "build" / "ASO Jet Apple Ads.app")], check=True)
