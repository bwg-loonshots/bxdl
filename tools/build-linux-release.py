#!/usr/bin/env python3
"""Assemble signed, downloadable Linux CLI and NIGO runtime assets from pinned inputs.

Run on the Ubuntu builder using its locally built, revision-identified BXDL CLI.
The caller supplies product notices, the SBOM and the NIGO notice bundle for the selected JAR. Packaged bytes are
checked here; decisions about redistribution are recorded by the release owner.
"""
import argparse
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
import linux_build_contract as contract
import nigo_notice_bundle
from release_common import (
    ROOT, PACKAGING, PUBLIC_KEY, COMMAND_ENV, require, native, load_sibling,
    validate_tag, revision, check_legal_inputs, verified_assets, build_verified,
    management_bundle, signed_index, publish_directory,
)

CLI = "bxdl-cli-linux-amd64.tar.gz"
RUNTIME = "bxdl-runtime-linux-amd64.tar.gz"
WORKER = "bxdl-linux-amd64"
SCRIPTS = ("install-bxdl.sh", "install-linux-helper.sh")
SIGNED_FILES = (CLI, RUNTIME, WORKER, *SCRIPTS, PUBLIC_KEY, "release.json")
MIN_GLIBC = "2.34"
OPENSSL = "/usr/bin/openssl"
jre = load_sibling("prepare-linux-runtime.py")


def selected_supply(jar):
    candidate = native.read_json(PACKAGING / "linux-rc4-candidate.json")
    def locked(key):
        lock = candidate[key]
        path = ROOT / lock["path"]
        require(contract.digest(path) == lock["sha256"], "SUPPLY_LOCK_PIN_MISMATCH")
        return native.read_json(path)
    runtime, engine = locked("runtimeLock"), locked("engineLock")
    require(native.pin(jar) == {"size": engine["jarSizeBytes"], "sha256": engine["jarSha256"]}
            and candidate["engine"]["jarSha256"] == engine["jarSha256"]
            and runtime["javaSha256"] == engine["javaSha256"], "LINUX_RC4_SUPPLY_PIN_MISMATCH")
    return candidate, runtime, engine


def build_archives(args, work, assets, commit, version, candidate, runtime, engine):
    runtime_stage = work / "runtime-stage"
    lock = candidate["runtimeLock"]
    jre.prepare(args.jre_archive, ROOT / lock["path"], lock["sha256"], runtime_stage)
    for name, src, mode in (("bin/bxdl", assets / WORKER, 0o755),
                            ("engine/nigo-node.jar", args.jar, 0o644),
                            ("licenses/THIRD_PARTY_NOTICES", args.notices, 0o644),
                            ("licenses/SBOM.json", args.sbom, 0o644)):
        native.copied(src, runtime_stage / name, mode)
    require(contract.digest(runtime_stage / "engine/nigo-node.jar") == engine["jarSha256"], "JAR_CHANGED")
    notice_manifest = nigo_notice_bundle.stage(args.nigo_notices, runtime_stage / "licenses/nigo", engine["jarSha256"])
    for row in runtime["files"]:
        file = runtime_stage / "runtime" / row["path"]
        with file.open("rb") as stream:
            if stream.read(4) == b"\x7fELF":
                native.elf_check(file, MIN_GLIBC)
    spec = {"schemaVersion": 1, "kind": "bxdl-package", "channel": "development",
            "product": {"name": "BXDL", "version": version, "revision": commit},
            "platform": {"os": "linux", "arch": "amd64", "libc": "glibc", "minGlibc": MIN_GLIBC,
                         "javaMajor": 21, "backend": "rocksdb"},
            "runtime": {key: runtime[key] for key in ("vendor", "version", "javaSha256")},
            "engine": {"revision": engine["expected"]["source"]["commit"], "jarSha256": engine["jarSha256"],
                       "contractStatus": "proposed", "contractRevision": engine["expected"]["contract"]["fingerprint"]}}
    spec_path = work / "runtime.json"
    native.document(spec_path, dict(spec, files=[]))
    cli = assets / WORKER
    runtime_manifest = build_verified(cli, ["package"], runtime_stage, assets / RUNTIME,
                                      args.signing_key, assets / PUBLIC_KEY, ["--spec", spec_path], spec)
    cli_manifest = management_bundle(cli, work / "cli-stage", assets / CLI, args.signing_key,
                                     assets / PUBLIC_KEY, version, commit, "linux-amd64")
    return {"runtime": runtime_manifest, "management": cli_manifest, "nigoNotices": notice_manifest}


def sign_checksums(assets, tag, key):
    signed_index(assets, tag, key, SIGNED_FILES, "SHA256SUMS", OPENSSL)


def assemble(args):
    native.native_host()
    validate_tag(args.tag)
    commit = revision()
    for name in ("cli", "signing_key", "jar", "jre_archive", "notices", "sbom", "nigo_notices", "output"):
        setattr(args, name, contract._absolute(getattr(args, name)))
    key = args.signing_key
    require(not key.is_relative_to(ROOT) and not contract.fingerprint(key)["mode"] & 0o077,
            "EXTERNAL_PRIVATE_SIGNING_KEY_REQUIRED")
    require(key not in (args.notices, args.sbom), "KEY_INPUT_OVERLAP")
    require(not os.path.lexists(args.output), "NEW_OUTPUT_REQUIRED")
    candidate, runtime, engine = selected_supply(args.jar)
    with tempfile.TemporaryDirectory(prefix=".bxdl-release-", dir=args.output.parent) as temporary:
        work = Path(temporary)
        assets = work / "assets"
        assets.mkdir(mode=0o700)
        worker = native.copied(args.cli, assets / WORKER, 0o755)
        native.elf_check(assets / WORKER, MIN_GLIBC)
        version = native.version(assets / WORKER, ROOT, commit, COMMAND_ENV, None)
        # Snapshot exactly the source material reviewed for incorporation.
        for name in ("notices", "sbom"):
            local = work / name
            native.copied(getattr(args, name), local, 0o600)
            setattr(args, name, local)
        check_legal_inputs(args.notices, args.sbom)
        subprocess.run([OPENSSL, "pkey", "-in", key, "-pubout", "-out", assets / PUBLIC_KEY],
                       stdin=subprocess.DEVNULL, check=True)
        manifests = build_archives(args, work, assets, commit, version, candidate, runtime, engine)
        for script in SCRIPTS:
            native.copied(ROOT / "scripts" / script, assets / script, 0o755)
        native.document(assets / "release.json", {
            "schemaVersion": 1, "tag": args.tag, "sourceCommit": commit, "managementVersion": version,
            "workerSha256": worker["sha256"], "platform": "linux-amd64", "engine": candidate["engine"],
            "runtime": {field: runtime[field] for field in ("vendor", "version", "javaSha256")},
            "runtimeLockSha256": candidate["runtimeLock"]["sha256"], "engineLockSha256": candidate["engineLock"]["sha256"],
            "manifestSha256": manifests, "noticesSha256": contract.digest(args.notices), "sbomSha256": contract.digest(args.sbom)})
        require(revision() == commit, "SOURCE_CHANGED")
        sign_checksums(assets, args.tag, key)
        publish_directory(assets, args.output, (*SCRIPTS, WORKER))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", required=True)
    for option in ("jar", "jre-archive", "cli", "notices", "sbom", "signing-key", "output"):
        parser.add_argument("--" + option, required=True, type=Path)
    parser.add_argument("--nigo-notices", required=True, type=Path,
                        help="NIGO notice handoff directory containing manifest.json and files/")
    args = parser.parse_args(argv)
    os.umask(0o077)
    try:
        assemble(args)
    except (contract.Failure, jre.SupplyError, OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        print(f"Linux release assembly failed: {error}", file=sys.stderr)
        return 1
    print(f"Signed Linux assets prepared for {args.tag}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
