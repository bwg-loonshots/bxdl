#!/bin/sh
# Save this versioned release asset and verify it before invoking it with sh.
# Python is part of the Ubuntu bootstrap prerequisites. Only its standard library is used.
set -eu
exec python3 -I - "$0" "$@" <<'PY'
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import stat
import subprocess
import sys
import tempfile

INSTALLER = "install-bxdl.sh"
HELPER = "install-linux-helper.sh"
VERIFIER = "bxdl-linux-amd64"
CLI = "bxdl-cli-linux-amd64.tar.gz"
RUNTIME = "bxdl-runtime-linux-amd64.tar.gz"
KEY = "release-public.pem"
METADATA = "release.json"
SUMS = "SHA256SUMS"
SIG = "SHA256SUMS.sig"
MIB = 1024 * 1024
LIMIT = {INSTALLER: MIB, HELPER: MIB, VERIFIER: 128 * MIB, CLI: 256 * MIB,
         RUNTIME: 1024 * MIB, KEY: 16384, METADATA: MIB, SUMS: 16384, SIG: 64}
REPOSITORY = "https://github.com/bwg-loonshots/bxdl/releases/download"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(MIB), b""):
            digest.update(chunk)
    return digest.hexdigest()


def copy_regular(source, destination, limit):
    with source.open("rb") as stream:
        info = os.fstat(stream.fileno())
        check(stat.S_ISREG(info.st_mode) and 0 < info.st_size <= limit,
              f"파일 형식 또는 크기를 확인하세요: {source.name}")
        with destination.open("xb") as output:
            remaining = info.st_size
            while remaining:
                chunk = stream.read(min(MIB, remaining))
                check(chunk, f"읽는 중 파일이 변경됐습니다: {source.name}")
                output.write(chunk)
                remaining -= len(chunk)
            check(not stream.read(1), f"읽는 중 파일이 변경됐습니다: {source.name}")


def get_asset(args, temp, name):
    path = temp / name
    if name == INSTALLER:
        copy_regular(args.script, path, LIMIT[name])
    elif args.from_dir:
        copy_regular(args.from_dir / name, path, LIMIT[name])
    else:
        url = f"{REPOSITORY}/{args.version}/{name}"
        result = subprocess.run(["curl", "--disable", "--fail", "--silent", "--show-error", "--location",
                                 "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
                                 "--connect-timeout", "15", "--max-time", "1800",
                                 "--max-filesize", str(LIMIT[name]), "--output", str(path), url])
        check(result.returncode == 0, f"다운로드 실패 (curl 종료 코드 {result.returncode}). {url}")
        check(0 < path.stat().st_size <= LIMIT[name], f"다운로드 크기 오류: {name}")
    return path


def verify_release(args, temp):
    sums = get_asset(args, temp, SUMS)
    signature = get_asset(args, temp, SIG)
    trusted = temp / "trusted.pem"
    copy_regular(args.public_key, trusted, LIMIT[KEY])
    subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", str(trusted),
                    "-rawin", "-in", str(sums), "-sigfile", str(signature)], check=True)
    lines = sums.read_text(encoding="ascii").splitlines()
    check(lines and lines[0] == "# BXDL release " + args.version, "서명된 릴리스 태그가 다릅니다.")
    expected = set(LIMIT) - {SUMS, SIG}
    hashes = {}
    for line in lines[1:]:
        row = re.fullmatch(r"([0-9a-f]{64})  ([-.a-zA-Z0-9]+)", line)
        check(row and row[2] in expected and row[2] not in hashes, "서명한 파일 목록 형식 오류")
        hashes[row[2]] = row[1]
    check(hashes.keys() == expected, "서명한 릴리스 구성 파일이 누락되었습니다.")
    for name, wanted in hashes.items():
        check(sha256(get_asset(args, temp, name)) == wanted, f"SHA-256 불일치: {name}")
    check((temp / KEY).read_bytes() == trusted.read_bytes(), "신뢰 공개키와 릴리스 공개키가 다릅니다.")
    metadata = json.loads((temp / METADATA).read_bytes())
    check(isinstance(metadata, dict) and metadata.get("tag") == args.version
          and metadata.get("workerSha256") == hashes[VERIFIER], "릴리스 태그 또는 실행기 정보 불일치")
    return hashes


def check_directory(path, *, tag_dir=False, writable=False):
    info = path.lstat()
    mode = stat.S_IMODE(info.st_mode)
    quoted = shlex.quote(str(path))
    observed = f"{quoted} (권한 {mode:04o}, 소유자 UID {info.st_uid}, 실행 UID {os.getuid()})"
    check(stat.S_ISDIR(info.st_mode), f"실제 디렉터리가 필요합니다. 경로 종류를 확인하세요. {observed}")
    check(info.st_uid == os.getuid(), f"본인 소유의 설치 경로가 필요합니다. 소유자와 확인하세요. {observed}")
    if tag_dir and mode != 0o700:
        # GNU chmod preserves directory setgid/setuid bits with a three-digit mode.
        change = "00700" if mode & 0o7000 else "700"
    elif mode & 0o022:
        change = "go-w"
    elif not mode & 0o100:
        change = "u+x"
    elif writable and not mode & 0o200:
        change = "u+w"
    else:
        return
    raise ValueError(f"릴리스 설치 경로의 권한을 확인하세요. {observed}\n"
                     f"본인 전용 디렉터리라면 chmod {change} -- {quoted} 후 같은 명령을 다시 실행하세요. "
                     "공유 디렉터리라면 소유자와 사용 범위를 먼저 확인하세요.")


def ensure_directory(path, *, tag_dir=False, writable=False):
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        pass
    except PermissionError:
        check_directory(path.parent, writable=True)
        raise
    check_directory(path, tag_dir=tag_dir, writable=writable)


def release_store():
    path = Path.home()
    check(path.is_absolute() and str(path).isprintable() and path.resolve() == path,
          "실제 절대 홈 경로가 필요합니다.")
    check_directory(path)
    for part in (".local", "share", "BXDL-releases"):
        path = path / part
        ensure_directory(path, writable=part == "BXDL-releases")
    return path


def keep_verified_asset(source, release, digest):
    saved = release / source.name
    try:
        os.link(source, saved)
    except FileExistsError:
        info = saved.lstat()
        check(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
              and not info.st_mode & 0o022 and info.st_size == source.stat().st_size
              and sha256(saved) == digest,
              f"보관된 파일의 내용 또는 권한이 다릅니다. 기존 파일을 확인하세요. {shlex.quote(str(saved))}")
    return saved


def advise_entry_recovery(args, worker, release, temp, hashes, occupied):
    local = Path.home() / ".local"
    cli_root = local / "share/BXDL-CLI"
    if os.path.lexists(cli_root):
        if occupied:
            print(f"기존 관리 CLI의 설치 기록 {shlex.quote(str(cli_root / '.bxdl-cli.json'))}에서 "
                  "binDir를 확인하고 그 안의 bxdl 파일 또는 링크의 출처를 확인하세요.", file=sys.stderr)
            print(shlex.join([str(worker), "cli", "info"]), file=sys.stderr)
        return
    bin_dir = local / "bin"
    if occupied:
        print(f"기본 실행 경로 {shlex.quote(str(bin_dir / 'bxdl'))}에 있는 파일의 출처를 확인하세요.",
              file=sys.stderr)
    else:
        try:
            mode = bin_dir.lstat().st_mode
        except FileNotFoundError:
            return
        if not (stat.S_ISDIR(mode) and mode & 0o022):
            return
    saved = keep_verified_asset(temp / CLI, release, hashes[CLI])
    print("별도 실행 위치로 최초 설치하려면 아래 명령을 실행한 뒤 같은 설치 명령을 다시 실행하세요.",
          file=sys.stderr)
    print(shlex.join([str(worker), "cli", "install", "--from", str(saved),
                      "--public-key", str(args.public_key.absolute()),
                      "--bin-dir", str(local / "bxdl-bin")]), file=sys.stderr)


def install_management_cli(args, worker, release, temp, hashes, trust):
    # Human errors carry directory-specific permission advice omitted from --json.
    result = subprocess.run([worker, "cli", "install", "--from", temp / CLI, *trust],
                            stderr=subprocess.PIPE, text=True, encoding="utf-8")
    first_line = result.stderr.partition("\n")[0]
    if result.returncode and first_line.endswith("[CLI_TRUST_POLICY]"):
        raise ValueError("[CLI_TRUST_POLICY] 기존 관리 CLI의 신뢰 정책과 이 릴리스의 공개키가 일치하지 않습니다. "
                         "최초 설치의 출처와 공개키를 배포 담당자에게 확인하세요. "
                         "별도 일반 사용자 계정에서 이 릴리스를 새로 설치할 수 있습니다.")
    if result.stderr:
        sys.stderr.write(result.stderr)
    if result.returncode:
        if first_line.endswith("[CLI_ALREADY_INSTALLED]"):
            saved = keep_verified_asset(temp / CLI, release, hashes[CLI])
            print("현재 관리 CLI를 확인하세요.", file=sys.stderr)
            print(shlex.join([str(worker), "cli", "info"]), file=sys.stderr)
            print(f"{args.version}의 관리 CLI로 전환하려면 아래 명령을 실행한 뒤 같은 설치 명령을 다시 실행하세요.",
                  file=sys.stderr)
            print(shlex.join([str(worker), "cli", "update", "--from", str(saved),
                              "--public-key", str(args.public_key.absolute())]), file=sys.stderr)
        elif first_line.endswith(("[CLI_ENTRY_CONFLICT]", "[CLI_STORAGE_UNSAFE]")):
            advise_entry_recovery(args, worker, release, temp, hashes,
                                  occupied=first_line.endswith("[CLI_ENTRY_CONFLICT]"))
        raise ValueError("관리 CLI 설치 단계를 완료하지 못했습니다.")
    report = subprocess.check_output([worker, "cli", "info", "--json"])
    data = json.loads(report).get("data")
    entry = data.get("executable") if isinstance(data, dict) else None
    check(isinstance(entry, str) and entry.isprintable() and Path(entry).is_absolute(),
          "설치한 관리 CLI의 실행 진입점을 확인할 수 없습니다.")
    return entry


def install(args, temp, store, hashes):
    cli = temp / VERIFIER
    cli.chmod(0o700)
    trust = ["--public-key", str(temp / "trusted.pem")]
    subprocess.run([cli, "cli", "bundle", "verify", temp / CLI, *trust], check=True)

    release = store / args.version
    ensure_directory(release, tag_dir=True)
    runtime = release / "runtime-package"
    command = [cli, "install", temp / RUNTIME, "--destination", runtime, *trust]
    if os.path.lexists(runtime):
        print(f"같은 태그의 기존 런타임을 재검증합니다. {shlex.quote(str(runtime))}", flush=True)
        command.append("--verify-existing")
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError:
        if os.path.lexists(runtime):
            print(f"설치 폴더를 보존했습니다. 기존 설치 내용과 권한을 확인하세요: {runtime}",
                  file=sys.stderr)
        raise
    worker = runtime / "bin/bxdl"
    check(sha256(worker) == hashes[VERIFIER], "설치된 실행기와 릴리스 SHA-256 불일치")

    local_helper = keep_verified_asset(temp / HELPER, release, hashes[HELPER])
    entry = install_management_cli(args, worker, release, temp, hashes, trust)
    helper_command = ["/bin/sh", str(local_helper), str(worker), hashes[VERIFIER]]
    if args.install_helper:
        if subprocess.run(helper_command).returncode:
            print("관리 CLI와 런타임 준비를 마쳤습니다. 관리자 확인 후 helper 단계만 재시도할 수 있습니다.",
                  file=sys.stderr)
            print(shlex.join(helper_command), file=sys.stderr)
            raise ValueError("관리자 실행기 설치 단계를 완료하지 못했습니다.")
    else:
        print("노드 설치 전에 관리자 실행기를 준비하세요. 이미 같은 실행기가 있으면 재사용합니다.")
        print(shlex.join(helper_command))
    print("호스트 준비 상태와 기존 설치 준비 이름을 확인하세요.")
    print(shlex.join([entry, "host", "check"]))
    print(shlex.join([entry, "setup", "list"]))
    print("새 이름으로 설치 준비를 시작하세요. 예시 이름은 local입니다. "
          "네트워크 설정과 validator/TLS 자료가 필요합니다.")
    print(shlex.join([entry, "setup", "new", "local", "--runtime", str(runtime / "runtime"),
                      "--jar", str(runtime / "engine/nigo-node.jar")]))
    print("기존 이름의 준비 내용을 조회하세요. 진행 중인 문답은 setup resume으로 이어갑니다.")
    print(shlex.join([entry, "setup", "show", "local"]))
    print(shlex.join([entry, "setup", "resume", "local"]))
    print("준비 내용을 검토하고 노드를 설치할 때 실행하세요.")
    print(shlex.join([entry, "setup", "apply", "local"]))


def main():
    parser = argparse.ArgumentParser(prog=INSTALLER, description="BXDL Linux x86_64용 서명 릴리스 설치")
    parser.add_argument("script", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--version", required=True, help="GitHub Releases의 정확한 태그")
    parser.add_argument("--public-key", required=True, type=Path, help="별도로 신뢰한 Ed25519 공개키 PEM")
    parser.add_argument("--from-dir", type=Path, help="이미 내려받은 릴리스 파일 디렉터리")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-only", action="store_true", help="다운로드·외부 서명·해시만 검사")
    mode.add_argument("--install-helper", action="store_true", help="검증한 시스템 helper도 sudo로 설치")
    args = parser.parse_args()
    check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", args.version) and ".." not in args.version
          and not args.version.endswith((".", ".lock")), "허용되지 않는 릴리스 태그")
    os.umask(0o077)
    store = None
    if not args.verify_only:
        check(platform.system() == "Linux" and platform.machine() == "x86_64" and os.getuid() != 0,
              "Ubuntu 24.04 x86_64의 일반 사용자로 실행하세요.")
        # Service readiness is checked when the operator prepares a node. Download
        # and installation of user-owned files also work on a fresh Ubuntu builder.
        with Path("/etc/os-release").open() as source:
            os_info = dict(line.rstrip().split("=", 1) for line in source if "=" in line)
        check(os_info.get("ID", "").strip('"') == "ubuntu"
              and os_info.get("VERSION_ID", "").strip('"') == "24.04"
              and platform.libc_ver()[0] == "glibc"
              and "microsoft" not in platform.release().lower(),
              "지원하는 배포판은 네이티브 Ubuntu 24.04 x86_64/glibc입니다.")
        store = release_store()
        if os.path.lexists(store / args.version):
            check_directory(store / args.version, tag_dir=True)
    with tempfile.TemporaryDirectory(prefix=".bxdl-download-", dir=store) as work:
        temp = Path(work)
        hashes = verify_release(args, temp)
        print(f"BXDL {args.version} 서명 및 파일 SHA-256 확인 완료", flush=True)
        if not args.verify_only:
            install(args, temp, store, hashes)


try:
    main()
except subprocess.CalledProcessError as error:
    sys.exit(f"BXDL 설치를 중단했습니다. {Path(error.cmd[0]).name} 종료 코드 {error.returncode}")
except (OSError, ValueError) as error:
    sys.exit(f"BXDL 설치를 중단했습니다. {error}")
PY
