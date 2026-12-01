"""Stage and check the NIGO files selected by a release's notice manifest."""
import argparse
import hashlib
import os
from pathlib import Path, PurePosixPath
import sys
import tempfile

from release_common import contract, native, require


REQUIRED_TEXT = {"TERMS.txt", "SOURCES.txt"}


def _manifest(source, jar_sha256):
    contract._directory(source)
    require({item.name for item in source.iterdir()} == {"manifest.json", "files"},
            "NIGO_NOTICE_SOURCE_LAYOUT_MISMATCH")
    raw = contract._read(source / "manifest.json")
    record = contract._json(raw)
    require(isinstance(record, dict) and set(record) == {"schemaVersion", "jarSha256", "files"}
            and type(record["schemaVersion"]) is int and record["schemaVersion"] == 1,
            "NIGO_NOTICE_MANIFEST_INVALID")
    require(contract._hash(jar_sha256) and record["jarSha256"] == jar_sha256,
            "NIGO_NOTICE_JAR_MISMATCH")
    files = record["files"]
    require(isinstance(files, dict) and REQUIRED_TEXT <= files.keys()
            and len(REQUIRED_TEXT) < len(files) <= 10_000, "NIGO_NOTICE_FILES_INVALID")
    for name, digest in files.items():
        path = contract._relative(name)
        require((name in REQUIRED_TEXT or (path.parts[0] == "third-party" and len(path.parts) > 1))
                and len(("licenses/nigo/" + name).encode()) <= 255
                and len(path.name.encode()) <= 100 and contract._hash(digest), "NIGO_NOTICE_ENTRY_INVALID")
    return files, hashlib.sha256(raw).hexdigest()


def _check_files(root, files, *, copy_to=None, installed=False):
    """Reject every unlisted path before descending into it."""
    directories = {parent.as_posix() for name in files for parent in PurePosixPath(name).parents}
    require(directories.isdisjoint(files), "NIGO_NOTICE_PATH_CONFLICT")
    remaining = set(files)
    pending = [root]
    while pending:
        directory = pending.pop()
        contract._directory(directory)
        for path in directory.iterdir():
            name = path.relative_to(root).as_posix()
            if name in directories:
                if copy_to is not None:
                    (copy_to / name).mkdir(mode=0o755)
                pending.append(path)
                continue
            require(name in remaining, "NIGO_NOTICE_UNLISTED_PATH")
            if copy_to is None:
                pin = contract.fingerprint(path)
                require(not installed or pin["mode"] == 0o644, "NIGO_NOTICE_INSTALLED_MODE_MISMATCH")
            else:
                pin = native.copied(path, copy_to / name, 0o644)
            require(pin["size"] > 0 and pin["sha256"] == files[name], "NIGO_NOTICE_FILE_MISMATCH")
            if name in REQUIRED_TEXT:
                text_path = path if copy_to is None else copy_to / name
                require(contract._read(text_path, 32 << 20).strip(), "NIGO_NOTICE_TEXT_EMPTY")
            remaining.remove(name)
    require(not remaining, "NIGO_NOTICE_FILE_MISSING")


def stage(source_dir, destination, jar_sha256):
    """Install the complete notice directory into a runtime staging tree."""
    source = contract._absolute(source_dir)
    files, digest = _manifest(source, jar_sha256)
    destination = contract._absolute(destination)
    require(not source.is_relative_to(destination) and not destination.is_relative_to(source),
            "NIGO_NOTICE_DESTINATION_OVERLAP")
    if os.path.lexists(destination):
        contract._directory(destination)
        require(not any(destination.iterdir()), "NIGO_NOTICE_DESTINATION_NOT_EMPTY")
    with tempfile.TemporaryDirectory(prefix=".nigo-notices-", dir=destination.parent) as temporary:
        staged = Path(temporary) / "nigo"
        staged.mkdir(mode=0o755)
        _check_files(source / "files", files, copy_to=staged)
        require(contract.digest(source / "manifest.json") == digest, "NIGO_NOTICE_MANIFEST_CHANGED")
        staged.replace(destination)
    return digest


def verify(source_dir, installed_dir, jar_sha256):
    """Compare the selected sources and installed files with their release manifest."""
    source = contract._absolute(source_dir)
    files, digest = _manifest(source, jar_sha256)
    _check_files(source / "files", files)
    _check_files(contract._absolute(installed_dir), files, installed=True)
    require(contract.digest(source / "manifest.json") == digest, "NIGO_NOTICE_MANIFEST_CHANGED")
    return digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("source", "installed", "jar"):
        parser.add_argument("--" + option, required=True, type=Path)
    args = parser.parse_args()
    try:
        print(verify(args.source, args.installed, contract.digest(args.jar)))
    except (contract.Failure, OSError, ValueError) as error:
        print(f"NIGO notice verification failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
