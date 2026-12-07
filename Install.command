#!/usr/bin/python3 -B
"""Install the Safari Quick Action and its local runtime."""
from contextlib import closing
from pathlib import Path
import os
import plistlib
import shlex
import sqlite3
import tempfile
import uuid

from popularity import CACHE, SERVICE_DIR, read_connection

name = "ASO Jet — Apple Ads Popularity"
target = Path.home() / "Library" / "Services" / (name + ".workflow") / "Contents"
source = Path(__file__).resolve().parent
module = SERVICE_DIR / "popularity.py"
SERVICE_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)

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

for filename in ("popularity.py", "service.py", "safari.js"):
    with tempfile.NamedTemporaryFile(dir=SERVICE_DIR, delete=False) as staged:
        staged.write((source / filename).read_bytes())
    os.replace(staged.name, SERVICE_DIR / filename)

bundle = Path("/System/Library/Automator/Run Shell Script.action")
with (bundle / "Contents" / "Info.plist").open("rb") as file:
    action_info = plistlib.load(file)

info = {"NSServices": [{
    "NSMenuItem": {"default": name},
    "NSMessage": "runWorkflowAsService",
    "NSRequiredContext": {"NSApplicationIdentifier": "com.apple.Safari"},
}]}
new_id = lambda: str(uuid.uuid4()).upper()
command = "exec /usr/bin/python3 -B " + shlex.quote(str(module)) + " service"
action = {
    "AMAccepts": action_info["AMAccepts"], "AMProvides": action_info["AMProvides"],
    "AMActionVersion": action_info["CFBundleVersion"], "AMApplication": "Automator",
    "ActionBundlePath": str(bundle), "ActionName": "Run Shell Script",
    "ActionParameters": {
        **action_info["AMDefaultParameters"], "shell": "/bin/sh",
        "COMMAND_STRING": command, "source": command,
    },
    "BundleIdentifier": action_info["CFBundleIdentifier"], "CFBundleVersion": action_info["CFBundleVersion"],
    "Class Name": action_info["NSPrincipalClass"], "UUID": new_id(), "InputUUID": new_id(), "OutputUUID": new_id(),
}
metadata = {
    "applicationBundleIDsByPath": {"/Applications/Safari.app": "com.apple.Safari"},
    "applicationPaths": ["/Applications/Safari.app"],
    "inputTypeIdentifier": "com.apple.Automator.nothing", "serviceInputTypeIdentifier": "com.apple.Automator.nothing",
    "outputTypeIdentifier": "com.apple.Automator.nothing", "serviceOutputTypeIdentifier": "com.apple.Automator.nothing",
    "processesInput": False, "serviceProcessesInput": False, "useAutomaticInputType": False,
    "workflowTypeIdentifier": "com.apple.Automator.servicesMenu",
}
workflow = {"AMDocumentVersion": "2", "actions": [{"action": action}], "connectors": {}, "workflowMetaData": metadata}
target.mkdir(parents=True, exist_ok=True)
for filename, content in [("document.wflow", workflow), ("Info.plist", info)]:
    path = target / filename
    temporary = path.with_suffix("." + new_id() + ".tmp")
    temporary.write_bytes(plistlib.dumps(content))
    temporary.replace(path)
print("Служба установлена:", target.parent)
