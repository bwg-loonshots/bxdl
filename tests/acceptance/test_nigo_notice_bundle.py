"""Verify the RC.4 notice handoff using only inert, locally generated fixtures."""
import hashlib
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import linux_build_contract as contract
import nigo_notice_bundle as notices


def write_notice_fixture(root, jar_digest):
    """Make the proposed handoff layout without production legal text or keys."""
    payload = {
        "TERMS.txt": b"Fixture distribution terms.\n",
        "SOURCES.txt": b"Fixture source locations.\n",
        "third-party/component/NOTICE.txt": b"Fixture third-party notice.\n",
    }
    files = {}
    for name, contents in payload.items():
        path = root / "files" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        files[name] = hashlib.sha256(contents).hexdigest()
    manifest = {"schemaVersion": 1, "jarSha256": jar_digest, "files": files}
    (root / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


class NigoNoticeTests(unittest.TestCase):
    def setUp(self):
        # Build inputs must be private even when the login shell uses umask 0002.
        self.addCleanup(os.umask, os.umask(0o022))
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "handoff"
        self.output = self.root / "licenses" / "nigo"
        self.output.parent.mkdir()
        self.jar = hashlib.sha256(b"inert fixture engine").hexdigest()
        self.manifest = write_notice_fixture(self.source, self.jar)

    def save_manifest(self):
        (self.source / "manifest.json").write_text(json.dumps(self.manifest))

    def stage(self):
        return notices.stage(self.source, self.output, self.jar)

    def test_stage_and_verify_exact_notice_files(self):
        digest = hashlib.sha256((self.source / "manifest.json").read_bytes()).hexdigest()
        self.assertEqual(self.stage(), digest)
        paths = {file.relative_to(self.output).as_posix()
                 for file in self.output.rglob("*") if file.is_file()}
        self.assertEqual(paths, set(self.manifest["files"]))
        for name, expected in self.manifest["files"].items():
            file = self.output / name
            self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), expected)
            self.assertEqual(stat.S_IMODE(file.stat().st_mode), 0o644)
        self.assertEqual(notices.verify(self.source, self.output, self.jar), digest)

    def test_different_jar_refused(self):
        with self.assertRaises(contract.Failure):
            notices.stage(self.source, self.output, "0" * 64)

    def test_required_terms_sources_and_third_party_notice(self):
        for index, name in enumerate(tuple(self.manifest["files"])):
            with self.subTest(name=name):
                path = self.source / "files" / name
                payload = path.read_bytes()
                digest = self.manifest["files"].pop(name)
                path.unlink()
                self.save_manifest()
                with self.assertRaises(contract.Failure):
                    notices.stage(self.source, self.root / f"stage-{index}", self.jar)
                path.write_bytes(payload)
                self.manifest["files"][name] = digest

    def test_listed_file_missing_on_disk_refused(self):
        (self.source / "files/TERMS.txt").unlink()
        with self.assertRaises((contract.Failure, FileNotFoundError)):
            self.stage()

    def test_empty_terms_refused_even_when_pinned(self):
        (self.source / "files/TERMS.txt").write_bytes(b"")
        self.manifest["files"]["TERMS.txt"] = hashlib.sha256(b"").hexdigest()
        self.save_manifest()
        with self.assertRaises(contract.Failure):
            self.stage()

    def test_unlisted_source_file_refused(self):
        (self.source / "files/third-party/unreviewed.txt").write_text("extra")
        with self.assertRaises(contract.Failure):
            self.stage()

    def test_altered_source_refused(self):
        (self.source / "files/TERMS.txt").write_text("different bytes")
        with self.assertRaises(contract.Failure):
            self.stage()

    def test_duplicate_manifest_path_refused(self):
        manifest = self.source / "manifest.json"
        manifest.write_text(manifest.read_text().replace('"files": {', '"files": {"TERMS.txt": "duplicate",'))
        with self.assertRaises(contract.Failure):
            self.stage()

    def test_parent_path_refused_even_with_matching_hash(self):
        outside = self.root / "outside.txt"
        outside.write_bytes(b"outside fixture")
        self.manifest["files"]["third-party/../../../outside.txt"] = hashlib.sha256(outside.read_bytes()).hexdigest()
        self.save_manifest()
        with self.assertRaises(contract.Failure):
            self.stage()

    def test_source_links_refused_even_with_matching_hash(self):
        original = self.source / "files/TERMS.txt"
        outside = self.root / "outside.txt"
        original.rename(outside)
        original.symlink_to(outside)
        with self.assertRaises(contract.Failure):
            self.stage()
        original.unlink()
        os.link(outside, original)
        with self.assertRaises(contract.Failure):
            notices.stage(self.source, self.root / "stage-hardlink", self.jar)

    def test_existing_stage_files_are_preserved(self):
        self.output.mkdir()
        existing = self.output / "existing.txt"
        existing.write_text("preserve")
        with self.assertRaises((contract.Failure, FileExistsError)):
            self.stage()
        self.assertEqual(existing.read_text(), "preserve")

    def test_verify_detects_extra_and_changed_installed_notices(self):
        self.stage()
        extra = self.output / "third-party/unexpected.txt"
        extra.write_text("unexpected")
        with self.assertRaises(contract.Failure):
            notices.verify(self.source, self.output, self.jar)
        extra.unlink()
        (self.output / "TERMS.txt").write_text("changed")
        with self.assertRaises(contract.Failure):
            notices.verify(self.source, self.output, self.jar)


if __name__ == "__main__":
    unittest.main()
