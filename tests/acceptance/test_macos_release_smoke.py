"""Run the download bootstrap with a native Apple Silicon management CLI in a disposable HOME.

BXDL_TEST_RELEASE_CLI points to a revision-identified release build. Supply both
BXDL_TEST_MAC_RC4_ARCHIVE and BXDL_TEST_MAC_RC4_PUBLIC_KEY to also exercise the
original admitted runtime. The public CI exercises the no-private-input cases.
"""
from contextlib import redirect_stdout
import importlib.util
import io
import json
import os
from pathlib import Path
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_release_install import bootstrap_module


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
spec = importlib.util.spec_from_file_location("darwin_release", ROOT / "tools/build-darwin-release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)

TEST_CLI = os.environ.get("BXDL_TEST_RELEASE_CLI")
EXACT_ARCHIVE = os.environ.get("BXDL_TEST_MAC_RC4_ARCHIVE")
EXACT_KEY = os.environ.get("BXDL_TEST_MAC_RC4_PUBLIC_KEY")
TAG = "v0.0.0-smoke.1"


@unittest.skipUnless(TEST_CLI and platform.system() == "Darwin" and platform.machine() == "arm64",
                     "run with BXDL_TEST_RELEASE_CLI on a native Apple Silicon host")
class MacReleaseSmoke(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="bxdl-mac-release-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "operator home"
        self.home.mkdir(mode=0o700)
        self.assets = self.root / "assets"
        self.assets.mkdir(mode=0o700)
        self.worker = self.assets / release.WORKER
        shutil.copy2(Path(TEST_CLI).resolve(strict=True), self.worker)
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LC_ALL": "C"}
        self.identity = json.loads(self.invoke(self.worker, "version", "--json").stdout)["data"]
        self.assertEqual(self.identity["primaryTarget"], release.TARGET)
        self.assertRegex(self.identity["revision"], r"^[0-9a-f]{40}$")
        self.openssl = release.openssl3()
        self.key = self.root / "release-key.pem"
        self.trusted = self.root / "trusted.pem"
        self.keypair(self.key, self.trusted)
        shutil.copyfile(self.trusted, self.assets / release.PUBLIC_KEY)
        self.cli_manifest = release.management_bundle(
            self.worker, self.root / "cli-stage", self.assets / release.CLI, self.key, self.trusted,
            self.identity["version"], self.identity["revision"], release.TARGET)
        shutil.copy2(ROOT / "scripts" / release.INSTALLER, self.assets / release.INSTALLER)
        (self.assets / release.NOTICES).write_text("Packaging test fixture only.")
        (self.assets / release.SBOM).write_text('{"fixture":true}')

    def invoke(self, *args, ok=True):
        result = subprocess.run(args, env=self.env, stdin=subprocess.DEVNULL, text=True,
                                capture_output=True, timeout=300)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def keypair(self, key, pub):
        self.invoke(self.openssl, "genpkey", "-algorithm", "ED25519", "-out", key)
        self.invoke(self.openssl, "pkey", "-in", key, "-pubout", "-out", pub)

    def index(self, runtime_manifest):
        def digest(name):
            return release.contract.digest(self.assets / name)
        release.native.document(self.assets / release.METADATA, {
            "schemaVersion": 1, "tag": TAG, "platform": release.TARGET,
            "sourceCommit": self.identity["revision"], "managementVersion": self.identity["version"],
            "workerSha256": digest(release.WORKER), "runtimeArchiveSha256": digest(release.RUNTIME),
            "runtimePublicKeySha256": digest(release.RUNTIME_KEY), "engineLockSha256": digest(release.LOCK),
            "noticesSha256": digest(release.NOTICES), "sbomSha256": digest(release.SBOM),
            "manifestSha256": {"runtime": runtime_manifest, "management": self.cli_manifest},
        })
        release.signed_index(self.assets, TAG, self.key, release.SIGNED_FILES, release.SUMS, self.openssl)

    def bootstrap(self, *options, ok=True):
        return self.invoke("/bin/sh", self.assets / release.INSTALLER, "--version", TAG,
                           "--public-key", self.trusted, "--from-dir", self.assets, *options, ok=ok)

    def fixture_runtime(self):
        stage = self.root / "runtime-stage"
        for name, mode in (("bin/bxdl", 0o755), ("engine/nigo-node.jar", 0o644),
                           ("runtime/bin/java", 0o755), ("licenses/THIRD_PARTY_NOTICES", 0o644),
                           ("licenses/SBOM.json", 0o644)):
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("inert runtime fixture: " + name)
            path.chmod(mode)
        key = self.root / "runtime-key.pem"
        self.keypair(key, self.assets / release.RUNTIME_KEY)
        manifest = json.loads((ROOT / "packaging/package-spec.rc4-temurin.example.json").read_text())
        manifest["engine"]["jarSha256"] = release.contract.digest(stage / "engine/nigo-node.jar")
        manifest["runtime"]["javaSha256"] = release.contract.digest(stage / "runtime/bin/java")
        spec_path = self.root / "fixture-spec.json"
        release.native.document(spec_path, manifest)
        result = self.invoke(self.worker, "package", "build", "--root", stage, "--spec", spec_path,
                             "--output", self.assets / release.RUNTIME, "--signing-key", key, "--json")
        shutil.copyfile(release.ENGINE_LOCK, self.assets / release.LOCK)
        self.index(json.loads(result.stdout)["data"]["manifestSha256"])

    def test_macos_selection_and_rejection_of_replacement_runtime(self):
        # A valid inner signature and release signature cannot authorize replacement bytes.
        self.fixture_runtime()
        verified = self.bootstrap("--verify-only")
        self.assertIn(release.TARGET, verified.stdout)
        self.assertEqual(list(self.home.iterdir()), [])
        failed = self.bootstrap(ok=False)
        self.assertIn("RC.4", failed.stderr)
        self.assertIn(release.RUNTIME, failed.stderr)
        self.assertFalse((self.home / ".local/bin/bxdl").exists())
        self.assertNotIn("setup new local", failed.stdout)
        self.assertFalse((self.home / "Library/LaunchAgents").exists())

    def test_native_mac_staging_and_management_cli_with_signed_fixture(self):
        # Exercise the step AFTER profile admission in isolation. The full bootstrap
        # rejects this fixture above. No exact-profile constant is patched here.
        self.fixture_runtime()
        bootstrap = bootstrap_module()
        args = SimpleNamespace(assets=bootstrap["ReleaseAssets"](release.TARGET),
                               version=TAG, public_key=self.trusted)
        hashes = {name: release.contract.digest(self.assets / name) for name in release.SIGNED_FILES}
        entry = self.home / ".local/bin/bxdl"
        with patch.dict(os.environ, self.env, clear=True):
            folder = bootstrap["release_store"](args.assets) / TAG
            folder.mkdir(mode=0o700)

            def stage():
                guide = io.StringIO()
                with redirect_stdout(guide):
                    chosen = bootstrap["install_mac"](args, self.assets, self.worker, folder, hashes,
                                                      ["--public-key", str(self.trusted)])
                self.assertEqual(chosen, str(entry))
                return guide.getvalue()

            guide = stage()
            for name in (release.RUNTIME, release.RUNTIME_KEY, release.LOCK, release.NOTICES, release.SBOM):
                self.assertEqual(bootstrap["sha256"](folder / name), hashes[name])
            for name in (release.RUNTIME, release.RUNTIME_KEY, release.LOCK):
                self.assertIn(str(folder / name), guide)
            self.assertIn(shlex.join([str(entry), "setup", "new", "local"]), guide)
            before = json.loads(self.invoke(entry, "cli", "info", "--json").stdout)["data"]
            original = (folder / release.RUNTIME).stat()
            stage()
            current = (folder / release.RUNTIME).stat()
        after = json.loads(self.invoke(entry, "cli", "info", "--json").stdout)["data"]
        self.assertEqual(after["current"]["revision"], self.identity["revision"])
        self.assertEqual((current.st_ino, current.st_mtime_ns), (original.st_ino, original.st_mtime_ns))
        self.assertEqual(after["activation"], before["activation"])
        self.invoke(entry, "setup", "list")
        self.assertFalse((self.home / "Library/LaunchAgents").exists())

    @unittest.skipUnless(EXACT_ARCHIVE or EXACT_KEY,
                         "set BXDL_TEST_MAC_RC4_ARCHIVE and BXDL_TEST_MAC_RC4_PUBLIC_KEY for exact runtime")
    def test_frozen_runtime_install_and_retry(self):
        self.assertTrue(EXACT_ARCHIVE and EXACT_KEY, "both the original runtime and its external key are required")
        receipt = release.stage_runtime(self.assets, Path(EXACT_ARCHIVE), Path(EXACT_KEY))
        self.index(receipt["package"]["manifestSha256"])
        installed = self.bootstrap()
        release_dir = self.home / "Library/Application Support/BXDL-releases" / TAG
        entry = self.home / ".local/bin/bxdl"
        self.assertIn(shlex.join([str(entry), "setup", "new", "local"]), installed.stdout)
        for name in (release.RUNTIME, release.RUNTIME_KEY, release.LOCK, release.NOTICES, release.SBOM):
            self.assertEqual(release.contract.digest(release_dir / name), release.contract.digest(self.assets / name))
        original = (release_dir / release.RUNTIME).stat()
        self.bootstrap()
        current = (release_dir / release.RUNTIME).stat()
        self.assertEqual((original.st_ino, original.st_mtime_ns), (current.st_ino, current.st_mtime_ns))
        self.assertEqual(json.loads(self.invoke(entry, "cli", "info", "--json").stdout)["data"]["current"]["revision"],
                         self.identity["revision"])
        self.assertFalse((self.home / "Library/LaunchAgents").exists())
