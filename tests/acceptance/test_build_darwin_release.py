"""Regression coverage for the fixed Mac runtime, its signing key, and a separate release index."""
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
spec = importlib.util.spec_from_file_location("darwin_release", ROOT / "tools/build-darwin-release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class DarwinReleaseTests(unittest.TestCase):
    def test_changed_rc4_archive_fails_before_any_execution(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(release.native, "run") as run:
            root = Path(temp).resolve()
            (root / "assets").mkdir()
            wrong = root / "unrecognized.tar.gz"
            wrong.write_bytes(b"repacked runtime")
            with self.assertRaisesRegex(release.contract.Failure, "FROZEN_RC4_ARCHIVE_MISMATCH"):
                release.stage_runtime(root / "assets", wrong, root / "unused.pem")
            run.assert_not_called()

    def test_key_lock_and_inner_signature_are_independently_required(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            archive, key, lock = root / "runtime", root / "runtime.pem", root / "lock"
            archive.write_bytes(b"test archive")
            key.write_bytes(b"test runtime key")
            lock.write_bytes(b"test engine lock")
            receipt = {"package": {"archiveSha256": release.contract.digest(archive),
                                   "archiveSizeBytes": archive.stat().st_size,
                                   "externalPublicKeySha256": release.contract.digest(key),
                                   "manifestSha256": "a" * 64, "filesVerified": 269, "bytesVerified": 280},
                       "engine": {"lockSha256": release.contract.digest(lock)}}
            output = {"authenticity": "verified-external-ed25519",
                      **{field: receipt["package"][field] for field in
                         ("archiveSha256", "manifestSha256", "filesVerified", "bytesVerified")}}
            with patch.object(release.native, "read_json", return_value=receipt), \
                 patch.object(release, "ENGINE_LOCK", lock), \
                 patch.object(release.native, "run", return_value=(b"", b"")) as run, \
                 patch.object(release.native, "envelope", return_value=output):
                good = root / "good"
                good.mkdir()
                self.assertEqual(release.stage_runtime(good, archive, key), receipt)
                argv = run.call_args.args[0]
                self.assertEqual(argv, [good / release.WORKER, "package", "verify", good / release.RUNTIME,
                                        "--public-key", good / release.RUNTIME_KEY, "--json"])
                (root / "badkey").mkdir()
                replacement = root / "outer-key"
                replacement.write_bytes(b"release key must never replace runtime key")
                with self.assertRaisesRegex(release.contract.Failure, "FROZEN_RC4_PUBLIC_KEY_MISMATCH"):
                    release.stage_runtime(root / "badkey", archive, replacement)
                (root / "badsig").mkdir()
                output["authenticity"] = "unsigned-development"
                with self.assertRaisesRegex(release.contract.Failure, "FROZEN_RC4_VERIFICATION_FAILED"):
                    release.stage_runtime(root / "badsig", archive, key)
                (root / "badlock").mkdir()
                lock.write_bytes(b"changed lock")
                with self.assertRaisesRegex(release.contract.Failure, "FROZEN_RC4_ENGINE_LOCK_MISMATCH"):
                    release.stage_runtime(root / "badlock", archive, key)

    def test_release_index_requires_darwin_product_materials(self):
        with tempfile.TemporaryDirectory() as temp:
            assets = Path(temp).resolve()
            for name in release.SIGNED_FILES:
                if name != release.SBOM:
                    (assets / name).write_bytes(b"x")
            with self.assertRaisesRegex(release.contract.Failure, "UNEXPECTED_RELEASE_CONTENT"):
                release.signed_index(assets, "v1", assets / "unused-key",
                                     release.SIGNED_FILES, release.SUMS, "unused-openssl")
            self.assertFalse((assets / release.SUMS).exists())

        pkg = ROOT / "packaging"
        with self.assertRaisesRegex(release.contract.Failure, "PRODUCT_LEGAL_INPUT_REQUIRED"):
            release.check_legal_inputs(pkg / "runtime-notices.temurin-21.txt", pkg / "runtime-bom.temurin-21.cdx.json")

    def test_directory_publication_keeps_existing_output(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            assets, output = root / "stage", root / "reviewed"
            assets.mkdir()
            (assets / release.WORKER).write_bytes(b"new worker")
            output.mkdir()
            (output / release.WORKER).write_bytes(b"accepted worker")
            with self.assertRaises(FileExistsError):
                release.publish_directory(assets, output, (release.WORKER,))
            self.assertEqual((output / release.WORKER).read_bytes(), b"accepted worker")
            self.assertEqual((assets / release.WORKER).read_bytes(), b"new worker")
