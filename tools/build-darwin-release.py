#!/usr/bin/env python3
"""Build the Darwin download assets around the accepted, byte-pinned RC.4 runtime.

The runtime and its original verification key are supplied by the release owner.
The new release key signs the independent management bundle and the asset index.
"""
import argparse
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
from release_common import (
    COMMAND_ENV, PUBLIC_KEY, ROOT, check_legal_inputs, contract, management_bundle, native,
    publish_directory, require, revision, signed_index, validate_tag,
)

TARGET = "darwin-arm64"
WORKER = "bxdl-darwin-arm64"
CLI = "bxdl-cli-darwin-arm64.tar.gz"
RUNTIME = "bxdl-runtime-darwin-arm64.tar.gz"
RUNTIME_KEY = "runtime-public-darwin-arm64.pem"
LOCK = "engine-lock-darwin-arm64.json"
NOTICES = "THIRD_PARTY_NOTICES-darwin-arm64"
SBOM = "SBOM-darwin-arm64.json"
METADATA = "release-darwin-arm64.json"
SUMS = "SHA256SUMS-darwin-arm64"
INSTALLER = "install-bxdl.sh"
SIGNED_FILES = (WORKER, CLI, RUNTIME, RUNTIME_KEY, LOCK, NOTICES, SBOM, METADATA, PUBLIC_KEY, INSTALLER)
RECEIPT = ROOT / "results/2026-11-15-rc4-runtime-assembly.json"
ENGINE_LOCK = ROOT / "packaging/engine-lock.rc4-temurin-development.json"


def openssl3():
    for program in (shutil.which("openssl"), "/opt/homebrew/opt/openssl@3/bin/openssl"):
        if program and Path(program).is_file():
            version = subprocess.run([program, "version"], capture_output=True, check=True).stdout
            if version.startswith(b"OpenSSL 3."):
                return program
    raise contract.Failure("OPENSSL_3_REQUIRED")


def manager_version(cli, commit):
    with cli.open("rb") as stream:
        # cargo's aarch64-apple-darwin release is a little-endian 64-bit ARM Mach-O.
        require(stream.read(8) == bytes.fromhex("cffaedfe0c000001"), "DARWIN_ARM64_CLI_REQUIRED")
    raw, _ = native.run([cli, "version", "--json"], ROOT, COMMAND_ENV, "version")
    data = native.envelope(raw, "version")
    version = re.search(r'^version\s*=\s*"([^"]+)"', (ROOT / "Cargo.toml").read_text().split("[dependencies]")[0], re.M)
    require(version and data.get("version") == version[1] and data.get("revision") == commit
            and data.get("primaryTarget") == TARGET and "executor.rc4-v1" in data.get("capabilities", []),
            "DARWIN_CLI_IDENTITY_MISMATCH")
    return version[1]


def stage_runtime(assets, archive, key):
    receipt = native.read_json(RECEIPT)
    package = receipt["package"]
    require(native.copied(archive, assets / RUNTIME, 0o644) ==
            {"sha256": package["archiveSha256"], "size": package["archiveSizeBytes"]},
            "FROZEN_RC4_ARCHIVE_MISMATCH")
    require(native.copied(key, assets / RUNTIME_KEY, 0o644)["sha256"] == package["externalPublicKeySha256"],
            "FROZEN_RC4_PUBLIC_KEY_MISMATCH")
    require(native.copied(ENGINE_LOCK, assets / LOCK, 0o644)["sha256"] == receipt["engine"]["lockSha256"],
            "FROZEN_RC4_ENGINE_LOCK_MISMATCH")
    output, _ = native.run([assets / WORKER, "package", "verify", assets / RUNTIME,
                            "--public-key", assets / RUNTIME_KEY, "--json"],
                           ROOT, COMMAND_ENV, "verify-runtime", timeout=600)
    report = native.envelope(output, "package verify")
    require(report.get("authenticity") == "verified-external-ed25519"
            and all(report.get(field) == package[field] for field in
                    ("archiveSha256", "manifestSha256", "filesVerified", "bytesVerified")),
            "FROZEN_RC4_VERIFICATION_FAILED")
    return receipt


def assemble(args):
    require(platform.system() == "Darwin" and platform.machine() == "arm64", "NATIVE_DARWIN_ARM64_REQUIRED")
    validate_tag(args.tag)
    commit = revision()
    for name in ("cli", "runtime_archive", "runtime_public_key", "signing_key", "notices", "sbom", "output"):
        setattr(args, name, contract._absolute(getattr(args, name)))
    key = args.signing_key
    require(not key.is_relative_to(ROOT) and not contract.fingerprint(key)["mode"] & 0o077,
            "EXTERNAL_PRIVATE_SIGNING_KEY_REQUIRED")
    require(key not in (args.cli, args.runtime_archive, args.runtime_public_key, args.notices, args.sbom),
            "KEY_INPUT_OVERLAP")
    require(not os.path.lexists(args.output), "NEW_OUTPUT_REQUIRED")
    openssl = openssl3()
    with tempfile.TemporaryDirectory(prefix=".bxdl-darwin-release-", dir=args.output.parent) as temporary:
        work = Path(temporary)
        assets = work / "assets"
        assets.mkdir(mode=0o700)
        cli = assets / WORKER
        worker_sha = native.copied(args.cli, cli, 0o755)["sha256"]
        version = manager_version(cli, commit)
        receipt = stage_runtime(assets, args.runtime_archive, args.runtime_public_key)
        package = receipt["package"]
        notice_sha = native.copied(args.notices, assets / NOTICES, 0o644)["sha256"]
        sbom_sha = native.copied(args.sbom, assets / SBOM, 0o644)["sha256"]
        check_legal_inputs(assets / NOTICES, assets / SBOM)
        subprocess.run([openssl, "pkey", "-in", key, "-pubout", "-out", assets / PUBLIC_KEY], check=True)
        cli_manifest = management_bundle(cli, work / "cli-stage", assets / CLI, key, assets / PUBLIC_KEY,
                                         version, commit, TARGET)
        native.copied(ROOT / "scripts" / INSTALLER, assets / INSTALLER, 0o755)
        native.document(assets / METADATA, {
            "schemaVersion": 1, "tag": args.tag, "platform": TARGET, "sourceCommit": commit,
            "managementVersion": version, "workerSha256": worker_sha,
            "runtimeArchiveSha256": package["archiveSha256"], "runtimePublicKeySha256": package["externalPublicKeySha256"],
            "runtimeExecutorSha256": package["executorSha256"], "runtimeExecutorRevision": receipt["internalExecutor"]["revision"],
            "engineJarSha256": package["engineJarSha256"], "engineLockSha256": receipt["engine"]["lockSha256"],
            "manifestSha256": {"runtime": package["manifestSha256"], "management": cli_manifest},
            "noticesSha256": notice_sha, "sbomSha256": sbom_sha,
        })
        require(revision() == commit, "SOURCE_CHANGED")
        signed_index(assets, args.tag, key, SIGNED_FILES, SUMS, openssl)
        publish_directory(assets, args.output, (WORKER, INSTALLER))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    for option in ("cli", "runtime-archive", "runtime-public-key", "notices", "sbom", "signing-key", "output"):
        parser.add_argument("--" + option, required=True, type=Path)
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        assemble(args)
    except (contract.Failure, OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"Darwin release assembly failed: {error}", file=sys.stderr)
        return 1
    print(f"Signed Darwin assets prepared for {args.tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
