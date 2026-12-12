# Cloudflare Tunnel settings parity candidate — 2026-12-11

Base: PR #10 head `75409da683d6491d39b31d5e807c669e6fa1d3fe`. Cockpit has no editable package fields; the application Config page remains the log-level interface. Existing `CF_LOGLEVEL` env files and renderer/backend fallback remain unchanged, including the legacy behaviour where GUI `info` uses a non-info env value. No live host or existing user data was changed.

A saved old queued or failed settings operation has no installer in the new manifest: when processed by the new runner, a queued run fails, and a retry may be queued by the shared engine but the new runner fails before running the removed installer. Env values remain. This does not cancel a process already running the old code, which may still complete; upgrade coordination and in-flight jobs remain unverified.

- `PYTHONDONTWRITEBYTECODE=1 python3 -B tests/test_app_settings.py -v`: 14 methods, 9 passed, 5 skipped (no secret, install or runtime settings). Isolated HOME, fake manager.
- `PYTHONDONTWRITEBYTECODE=1 /home/woowtechcluster1/work/cloudflared-podman-optional-access-20261114/.venv/bin/python -B -m pytest -p no:cacheprovider tests/test_log_level.py tests/test_config_api.py tests/test_config_manager.py -q`: 43 passed; existing external venv, no real service.
- `bash -n scripts/install.sh tests/harness/cases-install.sh`; `git diff --check`: passed.

No real Podman/systemd, upgrade, browser, existing installation or production verification. The app GUI `info` fallback is intentionally not changed because that would change an existing user's effective setting.
