"""Shared packaging and Ed25519 release-index checks for BXDL download assets."""
import importlib.util
import json
from pathlib import Path
import re
import subprocess

import linux_build_contract as contract

ROOT = Path(__file__).resolve().parents[1]
PACKAGING = ROOT / "packaging"
PUBLIC_KEY = "release-public.pem"
CLI_FILES = ("share/zsh/site-functions/_bxdl", "docs/management-cli.md", "docs/completion.md")
COMMAND_ENV = {"LANG": "C", "LC_ALL": "C", "PATH": "/usr/bin:/bin"}
require = contract.require


def load_sibling(filename):
    spec = importlib.util.spec_from_file_location(filename[:-3].replace("-", "_"), ROOT / "tools" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


native = load_sibling("build-linux-candidate.py")


def validate_tag(tag):
    require(isinstance(tag, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", tag)
            and ".." not in tag and not tag.endswith((".", ".lock")), "RELEASE_TAG_INVALID")


def revision():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()

    require(not git("status", "--porcelain", "--untracked-files=all"), "COMMITTED_SOURCE_REQUIRED")
    commit = git("rev-parse", "HEAD")
    require(re.fullmatch(r"[a-f0-9]{40}", commit), "SOURCE_COMMIT_INVALID")
    return commit


def check_legal_inputs(notices, sbom):
    text = contract._read(notices, 32 << 20).decode()
    document = json.loads(contract._read(sbom, 64 << 20))
    require(text.strip() and "-----BEGIN PRIVATE KEY-----" not in text, "PRODUCT_NOTICES_REQUIRED")
    require(isinstance(document, dict) and
            ((document.get("bomFormat") == "CycloneDX" and document.get("components"))
             or (str(document.get("spdxVersion", "")).startswith("SPDX-") and document.get("packages"))),
            "PRODUCT_SBOM_REQUIRED")
    # Reject the repository's known runtime-only materials as substitutes for
    # the operator-approved notices and BOM of the complete release.
    for supplied, partial in ((notices, "runtime-notices.temurin-21-linux-amd64.txt"),
                              (sbom, "runtime-bom.temurin-21-linux-amd64.cdx.json"),
                              (notices, "runtime-notices.temurin-21.txt"),
                              (sbom, "runtime-bom.temurin-21.cdx.json")):
        require(contract.digest(supplied) != contract.digest(PACKAGING / partial), "PRODUCT_LEGAL_INPUT_REQUIRED")


def verified_assets(cli, command, archive, key, expected_metadata, stage):
    output, _ = native.run([cli, *command, "verify", archive, "--public-key", key, "--json"],
                           ROOT, COMMAND_ENV, "verify", timeout=600)
    report = native.envelope(output, " ".join([*command, "verify"]))
    require(report.get("authenticity") == "verified-external-ed25519", "RELEASE_SIGNATURE_INVALID")
    manifest = dict(report["manifest"])
    rows = manifest.pop("files")
    expected = native.tree(stage)
    require(len(rows) == len(expected) and {row["path"]: row for row in rows} ==
            {name: dict(entry, path=name) for name, entry in expected.items()}, "RELEASE_INVENTORY_MISMATCH")
    require(all(manifest.get(key) == value for key, value in expected_metadata.items()),
            "RELEASE_MANIFEST_MISMATCH")
    return report["manifestSha256"]


def build_verified(cli, command, stage, archive, key, public_key, extra, expected):
    native.run([cli, *command, "build", "--root", stage, "--output", archive, *extra,
                "--signing-key", key, "--json"], ROOT, COMMAND_ENV, "build", timeout=600)
    return verified_assets(cli, command, archive, public_key, expected, stage)


def management_bundle(cli, stage, archive, key, public_key, version, commit, target):
    native.copied(cli, stage / "bin/bxdl", 0o755)
    for name in CLI_FILES:
        source = ROOT / ("completions/_bxdl" if name == CLI_FILES[0] else name)
        native.copied(source, stage / name, 0o644)
    return build_verified(cli, ["cli", "bundle"], stage, archive, key, public_key,
                          ["--version", version, "--revision", commit],
                          {"revision": commit, "version": version, "target": target})


def signed_index(assets, tag, key, files, index_name, openssl):
    validate_tag(tag)
    require({p.name for p in assets.iterdir()} == set(files), "UNEXPECTED_RELEASE_CONTENT")
    content = [f"# BXDL release {tag}"] + [f"{contract.digest(assets / name)}  {name}" for name in sorted(files)]
    manifest, signature = assets / index_name, assets / (index_name + ".sig")
    native.write_bytes(manifest, ("\n".join(content) + "\n").encode("ascii"))
    for options in (["-sign", "-inkey", key, "-out", signature],
                    ["-verify", "-pubin", "-inkey", assets / PUBLIC_KEY, "-sigfile", signature]):
        subprocess.run([openssl, "pkeyutl", *options, "-rawin", "-in", manifest],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, check=True)
    require(signature.stat().st_size == 64, "ED25519_SIGNATURE_REQUIRED")


def publish_directory(assets, output, executables):
    for item in assets.iterdir():
        item.chmod(0o755 if item.name in executables else 0o644)
    # Reserve a new directory, then replace our empty reservation atomically.
    # No reader can observe half a release, and concurrent builders cannot mix files.
    output.mkdir(mode=0o700)
    try:
        assets.rename(output)
    except OSError:
        output.rmdir()
        raise
