#!/usr/bin/python3 -I
"""scripts/settings.py: the app settings contract (protocol v2) of this Podman package.

The Cockpit page (Tools > Applications > <app> > Settings) runs it as the app's owner through its service helper:

    /usr/bin/python3 -I <package>/scripts/settings.py get | apply | action <id> | doc guide|changelog

It only runs the shared engine, vendored byte-identical at scripts/lib/woow_app_settings.py (canonical copy:
WOOWTECH/Woow_cockpit app-settings/). The settings themselves are described in config/settings.json.
Copied unchanged from Woow_cockpit app-settings/settings-stub.py; do not edit it here.
"""
import os
from pathlib import Path
import sys

ENGINE = Path(__file__).resolve().parent / 'lib' / 'woow_app_settings.py'


def main():
    if not ENGINE.is_file():
        # The one JSON line the caller reads, like every answer of the engine (never exit code 3: the Cockpit
        # launcher uses it for "this package has no scripts/settings.py").
        message = '{"ok": false, "code": "engine-missing", "error": "套件缺少 scripts/lib/woow_app_settings.py。"}\n'
        sys.stdout.buffer.write(message.encode('utf-8'))
        sys.stdout.buffer.flush()
        return 1
    python = sys.executable or '/usr/bin/python3'
    os.execv(python, [python, '-I', str(ENGINE), *sys.argv[1:]])
    return 1  # not reached


if __name__ == '__main__':
    sys.exit(main())
