#!/usr/bin/env python3
"""Check one local rootless Quadlet without staging, restarting or reading tunnel data."""
import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path


def read_command(*args):
    try:
        return subprocess.run(args, check=True, timeout=10, text=True,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"could not query {args[0]} as this user") from exc


def image_id(value):
    clean = value.removeprefix("sha256:")
    if not re.fullmatch("[a-f0-9]{64}", clean):
        raise ValueError("expected a full local image ID")
    return clean


def verify(container, unit, expected):
    properties = read_command("systemctl", "--user", "show",
                              "--property=Id,ActiveState,SourcePath,NeedDaemonReload", unit)
    info = dict(line.split("=", 1) for line in properties.splitlines())
    if (info.get("Id") != unit or info.get("ActiveState") != "active"
            or info.get("NeedDaemonReload") != "no"):
        raise ValueError("unit is inactive, ambiguous or pending a reload")
    source = Path(info.get("SourcePath", ""))
    if not source.is_absolute() or source.suffix != ".container" or not source.is_file():
        raise ValueError("no readable Quadlet source for this unit")
    # Quadlet 4.9 generates --cidfile=%t/%N.cid. A matching tag by itself cannot
    # distinguish two running tunnels built from the very same image.
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}"))
    cidfile = runtime / (unit.removesuffix(".service") + ".cid")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    cid = cidfile.read_text().strip()
    line = read_command("podman", "container", "inspect", "--format",
                        "{{.Name}}|{{.Id}}|{{.Image}}|{{.State.Status}}", container)
    name, running_id, image, status = line.split("|")
    if name != container or not re.fullmatch("[a-f0-9]{64}", cid) or cid != running_id:
        raise ValueError("container does not match the unit's CID file")
    if status != "running":
        raise ValueError("container is not running")
    actual = image_id(image)
    if expected is not None and actual != image_id(expected):
        raise ValueError("running image differs from the requested ID")
    if cidfile.read_text().strip() != cid or hashlib.sha256(source.read_bytes()).hexdigest() != digest:
        raise ValueError("CID or source changed during inspection")
    return dict(unit=unit, container=container, container_id=cid, image_id=actual,
                source=str(source), source_sha256=digest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("container", help="exact container name")
    parser.add_argument("--unit", help="user service (default CONTAINER.service)")
    parser.add_argument("--image-id", help="require this full local image ID")
    args = parser.parse_args()
    unit = args.unit or args.container + ".service"
    if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", args.container)
            or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*\.service", unit)):
        parser.error("specify one container name and one .service unit")
    try:
        print(json.dumps(verify(args.container, unit, args.image_id), sort_keys=True))
    except (ValueError, OSError) as exc:
        parser.exit(1, f"instance unverified: {exc}\n")


if __name__ == "__main__":
    main()
