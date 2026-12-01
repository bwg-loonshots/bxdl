"""Exercise the signed Linux download layout with a native CLI and inert test engine.

Set BXDL_TEST_RELEASE_CLI to the release executable built with BXDL_REVISION set
to the checkout commit. Only temporary user installations are created.
"""
import json
import os
from pathlib import Path
import shlex
import shutil
import stat
import subprocess
import tempfile
from types import SimpleNamespace
import unittest

from test_build_linux_release import release
from test_linux_runtime_supply import Fixture as RuntimeFixture
from test_nigo_notice_bundle import write_notice_fixture
import nigo_notice_bundle


TEST_CLI = os.environ.get("BXDL_TEST_RELEASE_CLI")
TAG = "v0.0.0-smoke.1"


def build_release(root, binary, assets, signing_key, trusted_pub):
    identity = json.loads(subprocess.check_output([binary, "version", "--json"]))["data"]
    assets.mkdir(mode=0o700)
    release.native.copied(binary, assets / release.WORKER, 0o755)
    release.native.elf_check(assets / release.WORKER, release.MIN_GLIBC)
    for script in release.SCRIPTS:
        release.native.copied(release.ROOT / "scripts" / script, assets / script, 0o755)
    subprocess.run(["/usr/bin/openssl", "genpkey", "-algorithm", "ED25519", "-out", signing_key], check=True)
    subprocess.run(["/usr/bin/openssl", "pkey", "-in", signing_key, "-pubout", "-out", trusted_pub], check=True)
    shutil.copyfile(trusted_pub, assets / release.PUBLIC_KEY)

    supply = RuntimeFixture(root)
    args = SimpleNamespace(jar=root / "fixture.jar", jre_archive=supply.archive, signing_key=signing_key,
                           notices=root / "NOTICE", sbom=root / "SBOM.json", nigo_notices=root / "nigo-notices")
    args.jar.write_bytes(b"inert engine for packaging fixture")
    args.notices.write_text("Fixture unsigned inputs for local test only.")
    args.sbom.write_text('{"fixture":true}')
    engine = {"jarSha256": release.contract.digest(args.jar),
              "expected": {"source": {"commit": "b"*40}, "contract": {"fingerprint": "c"*64}}}
    write_notice_fixture(args.nigo_notices, engine["jarSha256"])
    candidate = {"runtimeLock": {"path": str(supply.lock), "sha256": supply.lock_hash}}
    manifests = release.build_archives(args, root, assets, identity["revision"], identity["version"],
                                       candidate, supply.document, engine)
    worker_sha = release.contract.digest(binary)
    release.native.document(assets / "release.json", {"tag": TAG, "sourceCommit": identity["revision"],
                            "workerSha256": worker_sha, "manifestSha256": manifests})
    release.sign_checksums(assets, TAG, signing_key)
    return identity, manifests["runtime"], engine["jarSha256"], supply.document["javaSha256"]


@unittest.skipUnless(TEST_CLI, "set BXDL_TEST_RELEASE_CLI on the native Ubuntu release builder")
class LinuxReleaseSmoke(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        release.native.native_host()
        # The producer requires protected release inputs regardless of the
        # account's login umask. Operator commands below explicitly inherit 0002.
        original_umask = os.umask(0o022)
        cls.addClassCleanup(os.umask, original_umask)
        cls.binary = Path(TEST_CLI).resolve(strict=True)
        temporary = tempfile.TemporaryDirectory(prefix="bxdl-linux-download-test-")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name).resolve()
        cls.assets = cls.root / "assets"
        cls.key = cls.root / "trusted.pem"
        cls.signing_key = cls.root / "ephemeral-test-key.pem"
        cls.identity, cls.manifest, cls.jar_sha, cls.java_sha = build_release(
            cls.root, cls.binary, cls.assets, cls.signing_key, cls.key)

    def setUp(self):
        # A space exercises the copyable shell commands even when PATH excludes ~/.local/bin.
        self.home = Path(tempfile.mkdtemp(prefix="operator ", dir=self.root))
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "LC_ALL": "C"}
        self.store = self.home / ".local/share/BXDL-releases"
        self.runtime = self.store / TAG / "runtime-package"
        self.entry = self.home / ".local/bin/bxdl"

    def invoke(self, *argv, ok=True):
        result = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                env=self.env, timeout=120, text=True, umask=0o002)
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result

    def bootstrap(self, assets=None, tag=TAG, ok=True):
        source = assets or self.assets
        return self.invoke("/bin/sh", source / "install-bxdl.sh", "--version", tag,
                           "--public-key", self.key, "--from-dir", source, ok=ok)

    def cli_info(self):
        return json.loads(self.invoke(self.binary, "cli", "info", "--json").stdout)["data"]

    def test_install_retry_and_reject_tampered_runtime(self):
        self.assertRegex(self.identity["revision"], r"^[0-9a-f]{40}$")
        self.assertEqual(self.identity["primaryTarget"], "linux-amd64")
        installed = self.bootstrap()
        jar = self.runtime / "engine/nigo-node.jar"
        java = self.runtime / "runtime/bin/java"
        receipt = json.loads((self.runtime / ".bxdl-install.json").read_bytes())
        self.assertEqual(receipt["authenticity"], "verified-external-ed25519")
        self.assertEqual(receipt["manifestSha256"], self.manifest)
        self.assertEqual(release.contract.digest(jar), self.jar_sha)
        self.assertEqual(release.contract.digest(java), self.java_sha)
        self.assertEqual(release.contract.digest(self.runtime / "bin/bxdl"), release.contract.digest(self.binary))
        notice_source = self.root / "nigo-notices"
        notice_dir = self.runtime / "licenses/nigo"
        notice_digest = release.contract.digest(notice_source / "manifest.json")
        metadata = json.loads((self.assets / "release.json").read_bytes())
        self.assertEqual(metadata["manifestSha256"]["nigoNotices"], notice_digest)
        self.assertEqual(nigo_notice_bundle.verify(notice_source, notice_dir, self.jar_sha), notice_digest)
        info = self.cli_info()
        self.assertEqual(info["status"], "READY")
        self.assertEqual(info["current"]["revision"], self.identity["revision"])
        for path, mode in ((self.runtime.parent, 0o700), (self.runtime, 0o700), (java, 0o755), (jar, 0o644)):
            self.assertEqual(path.stat().st_uid, os.getuid())
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), mode)

        for argv in (
            ["host", "check"], ["setup", "list"],
            ["setup", "new", "local", "--runtime", str(java.parent.parent), "--jar", str(jar)],
            ["setup", "show", "local"], ["setup", "apply", "local"],
        ):
            self.assertIn(shlex.join([str(self.entry), *argv]), installed.stdout.splitlines())
        self.assertEqual(json.loads(self.invoke(self.entry, "version", "--json").stdout)["data"], self.identity)

        # Node/session data lives beside the release store. Re-running the installer
        # must preserve it as well as the activated CLI and runtime payload.
        node = self.home / ".local/share/BXDL/sessions/local/setup.json"
        node.parent.mkdir(parents=True)
        node.write_bytes(b"existing operator session")
        original = jar.stat()
        terms = notice_dir / "TERMS.txt"
        original_terms = terms.stat()
        self.bootstrap()
        self.assertEqual(nigo_notice_bundle.verify(notice_source, notice_dir, self.jar_sha), notice_digest)
        self.assertEqual((terms.stat().st_ino, terms.stat().st_mtime_ns),
                         (original_terms.st_ino, original_terms.st_mtime_ns))
        self.assertEqual((jar.stat().st_ino, jar.stat().st_mtime_ns), (original.st_ino, original.st_mtime_ns))
        self.assertEqual(self.cli_info()["activation"], info["activation"])
        self.assertEqual(node.read_bytes(), b"existing operator session")

        jar.write_bytes(b"modified after verified install")
        self.bootstrap(ok=False)
        self.assertEqual(jar.read_bytes(), b"modified after verified install")
        self.assertEqual(self.cli_info()["current"], info["current"])
        self.assertEqual(node.read_bytes(), b"existing operator session")

    def test_unmanaged_entry_preserved_and_retry_installs(self):
        self.entry.parent.parent.mkdir(mode=0o700)
        self.entry.parent.mkdir(mode=0o700)
        self.entry.write_bytes(b"existing operator executable\n")
        original = self.entry.stat()
        worker = self.runtime / "bin/bxdl"
        stored = self.store / TAG / release.CLI
        alternative = self.home / ".local/bxdl-bin"
        recovery = [str(worker), "cli", "install", "--from", str(stored), "--public-key",
                    str(self.key), "--bin-dir", str(alternative)]
        self.entry.parent.chmod(0o775)
        unsafe = self.bootstrap(ok=False)
        correction = ["chmod", "--", "go-w", str(self.entry.parent)]
        self.assertIn("CLI_STORAGE_UNSAFE", unsafe.stderr)
        self.assertIn("0775", unsafe.stderr)
        self.assertIn(shlex.join(correction), unsafe.stderr)
        self.assertIn(shlex.join(recovery), unsafe.stderr.splitlines())
        self.assertEqual(stat.S_IMODE(self.entry.parent.stat().st_mode), 0o775)
        self.assertEqual(self.entry.read_bytes(), b"existing operator executable\n")
        self.invoke(*correction)
        failure = self.bootstrap(ok=False)
        self.assertIn("CLI_ENTRY_CONFLICT", failure.stderr)
        self.assertIn(str(self.entry), failure.stderr)
        self.assertNotIn("cli update", failure.stderr)
        self.assertEqual(self.entry.stat().st_ino, original.st_ino)
        self.assertEqual(self.entry.read_bytes(), b"existing operator executable\n")
        self.assertIn(shlex.join(recovery), failure.stderr.splitlines())
        self.invoke(*recovery)
        retried = self.bootstrap()
        for argv in (["host", "check"], ["setup", "list"]):
            self.assertIn(shlex.join([str(alternative / "bxdl"), *argv]), retried.stdout.splitlines())
        self.assertEqual(self.entry.stat().st_ino, original.st_ino)
        self.assertEqual(self.entry.read_bytes(), b"existing operator executable\n")
        self.assertEqual(self.cli_info()["current"]["revision"], self.identity["revision"])

    def test_different_management_release_requires_explicit_update(self):
        self.bootstrap()
        before = self.cli_info()
        tag = "v0.0.0-smoke.2"
        new = self.root / "second-release"
        new.mkdir(mode=0o700)
        for name in release.SIGNED_FILES:
            if name not in (release.CLI, "release.json"):
                shutil.copyfile(self.assets / name, new / name)
        # A different signed manifest exercises the installer's refusal before
        # a candidate can be executed or the current management CLI switched.
        revision = "0" * 40 if self.identity["revision"] != "0" * 40 else "1" * 40
        built = self.invoke(self.binary, "cli", "bundle", "build", "--root", self.root / "cli-stage",
                            "--output", new / release.CLI, "--version", self.identity["version"],
                            "--revision", revision, "--signing-key", self.signing_key, "--json")
        meta = json.loads((self.assets / "release.json").read_bytes())
        meta["tag"] = tag
        meta["manifestSha256"]["management"] = json.loads(built.stdout)["data"]["manifestSha256"]
        release.native.document(new / "release.json", meta)
        release.sign_checksums(new, tag, self.signing_key)
        failure = self.bootstrap(new, tag, ok=False)
        self.assertIn("CLI_ALREADY_INSTALLED", failure.stderr)
        self.assertEqual(self.cli_info()["activation"], before["activation"])
        self.assertEqual(self.cli_info()["current"], before["current"])
        # The offline update command must remain usable after bootstrap cleanup.
        stored = self.store / tag / release.CLI
        worker = self.store / tag / "runtime-package/bin/bxdl"
        self.assertIn(shlex.join([str(worker), "cli", "update", "--from", str(stored),
                                  "--public-key", str(self.key)]), failure.stderr.splitlines())
        self.assertEqual(release.contract.digest(stored), release.contract.digest(new / release.CLI))

    def test_development_cli_keeps_its_trust_policy_and_selection(self):
        archive = self.root / "unsigned-development.tar.gz"
        self.invoke(self.binary, "cli", "bundle", "build", "--root", self.root / "cli-stage",
                    "--output", archive, "--version", self.identity["version"], "--revision",
                    self.identity["revision"], "--allow-unsigned-development", "--json")
        self.invoke(self.binary, "cli", "install", "--from", archive, "--allow-unsigned-development")
        before = self.cli_info()
        failure = self.bootstrap(ok=False)
        self.assertIn("CLI_TRUST_POLICY", failure.stderr)
        self.assertIn("계정", failure.stderr)
        self.assertNotIn("cli update --from", failure.stderr)
        self.assertIn("unsigned", before["current"]["authenticity"])
        self.assertEqual(self.cli_info()["current"], before["current"])
        self.assertEqual(self.cli_info()["activation"], before["activation"])
        self.assertFalse((self.store / TAG / release.CLI).exists())
