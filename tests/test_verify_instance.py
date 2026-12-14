"""Exercise the read-only CLI through two independently managed user units."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / "scripts/verify-instance.py"
CID = "a" * 64
IMAGE = "b" * 64


class VerifyInstance(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.path = Path(root.name)
        self.env = dict(os.environ, XDG_RUNTIME_DIR=root.name,
                        PATH=root.name + os.pathsep + os.environ["PATH"], CID=CID, IMAGE=IMAGE)
        self.cid = self.path / "second-route.cid"
        self.cid.write_text(CID)
        self.unit = self.path / "second-route.container"
        self.unit.write_text("[Container]\nContainerName=second-tunnel\n")
        self.stub("systemctl", """
test "$1 $2" = "--user show" && test "${!#}" = second-route.service || exit 10
echo Id=second-route.service
echo "ActiveState=${ACTIVE:-active}"
echo "SourcePath=$XDG_RUNTIME_DIR/second-route.container"
echo NeedDaemonReload=no
""")
        self.stub("podman", """
test "$1 $2 $3" = "container inspect --format" && test "${!#}" = second-tunnel || exit 11
echo "second-tunnel|$CID|$IMAGE|running"
""")

    def stub(self, name, body):
        exe = self.path / name
        exe.write_text("#!/usr/bin/env bash\nset -eu\n" + body)
        exe.chmod(0o700)

    def invoke(self, *args):
        return subprocess.run([sys.executable, str(CLI), "second-tunnel", "--unit",
                               "second-route.service", *args], env=self.env,
                              text=True, capture_output=True, timeout=10)

    def test_checks_instance_and_rollback_image(self):
        result = self.invoke("--image-id", "sha256:" + IMAGE)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout)
        self.assertEqual(receipt["image_id"], IMAGE)
        self.assertEqual(receipt["container_id"], CID)
        self.assertEqual(receipt["unit"], "second-route.service")
        self.assertEqual(receipt["container"], "second-tunnel")
        self.assertEqual(receipt["source"], str(self.unit))
        self.assertEqual(len(receipt["source_sha256"]), 64)

    def test_unrelated_container_sharing_the_image_is_rejected(self):
        self.cid.write_text("d" * 64)
        result = self.invoke("--image-id", IMAGE)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("CID", result.stderr)
        self.assertEqual(result.stdout, "")

    def test_wrong_truncated_or_empty_image_is_rejected(self):
        for wanted in ("f" * 64, IMAGE[:12], ""):
            with self.subTest(wanted=wanted):
                result = self.invoke("--image-id", wanted)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")

    def test_unknown_manager_or_stopped_service_is_rejected(self):
        self.env["ACTIVE"] = "inactive"
        self.assertNotEqual(self.invoke().returncode, 0)
        self.env["ACTIVE"] = "active"
        self.unit.unlink()
        self.assertNotEqual(self.invoke().returncode, 0)

    def test_container_replaced_during_inspection_is_rejected(self):
        self.stub("podman", """
echo stale > "$XDG_RUNTIME_DIR/second-route.cid"
echo "second-tunnel|$CID|$IMAGE|running"
""")
        result = self.invoke()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")
