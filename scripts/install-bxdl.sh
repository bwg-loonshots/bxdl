#!/bin/sh
# Save this versioned release asset and verify it before invoking it with sh.
# Python 3 supplies the same bootstrap on both platforms.
set -eu
command -v python3 >/dev/null 2>&1 || { echo 'BXDL 설치에는 Python 3이 필요합니다.' >&2; exit 1; }
exec python3 -I - "$0" "$@" <<'PY'
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

INSTALLER = "install-bxdl.sh"
HELPER = "install-linux-helper.sh"
KEY = "release-public.pem"
MAC_KEY = "runtime-public-darwin-arm64.pem"
MAC_LOCK = "engine-lock-darwin-arm64.json"
MAC_NOTICES = "THIRD_PARTY_NOTICES-darwin-arm64"
MAC_SBOM = "SBOM-darwin-arm64.json"
# This standalone script has no checkout at install time. The values identify
# the three original RC4-03 inputs used by the Mac setup and executor profile.
MAC_PROFILE = {
    "bxdl-runtime-darwin-arm64.tar.gz": "a9f67988e785260b35504bd79a19df4a4820e72eafbf537328ca2e31f7e16f60",
    MAC_KEY: "330c6c6e19d0e353b1001b9a4c84266765e8d4defcf04317771ab8977f72e1ee",
    MAC_LOCK: "d07b35ee5a630ef459bb26a492a1511547e47e483c40120b7474b67a90e1326d",
}
MIB = 1024 * 1024
REPOSITORY = "https://github.com/bwg-loonshots/bxdl/releases/download"


class ReleaseAssets:
    def __init__(self, target):
        self.target = target
        self.mac = target == "darwin-arm64"
        self.verifier = f"bxdl-{target}"
        self.cli = f"bxdl-cli-{target}.tar.gz"
        self.runtime = f"bxdl-runtime-{target}.tar.gz"
        suffix = f"-{target}" if self.mac else ""
        self.metadata = f"release{suffix}.json"
        self.sums = f"SHA256SUMS{suffix}"
        self.signature = self.sums + ".sig"
        self.limits = {INSTALLER: MIB, self.verifier: 128 * MIB, self.cli: 256 * MIB,
                       self.runtime: 1024 * MIB, KEY: 16384, self.metadata: MIB,
                       self.sums: 16384, self.signature: 64}
        if self.mac:
            self.limits.update({MAC_KEY: 16384, MAC_LOCK: MIB, MAC_NOTICES: 32 * MIB, MAC_SBOM: 64 * MIB})
        else:
            self.limits[HELPER] = MIB


def check(condition, message):
    if not condition:
        raise ValueError(message)


def host_target():
    system, machine = platform.system(), platform.machine()
    if system == "Darwin":
        if machine == "arm64":
            return "darwin-arm64"
        if machine == "x86_64":
            arm = subprocess.run(["/usr/sbin/sysctl", "-n", "hw.optional.arm64"],
                                 capture_output=True, text=True)
            if arm.returncode == 0 and arm.stdout.strip() == "1":
                return "darwin-arm64"
    if system == "Linux" and machine == "x86_64":
        with Path("/etc/os-release").open() as source:
            os_info = dict(line.rstrip().split("=", 1) for line in source if "=" in line)
        if (os_info.get("ID", "").strip('"') == "ubuntu"
                and os_info.get("VERSION_ID", "").strip('"') == "24.04"
                and platform.libc_ver()[0] == "glibc" and "microsoft" not in platform.release().lower()):
            return "linux-amd64"
    raise ValueError(f"감지한 환경은 {system} {machine}입니다. "
                     "Apple Silicon Mac 또는 네이티브 Ubuntu 24.04 x86_64/glibc에서 설치하세요.")


def openssl_command():
    candidates = [shutil.which("openssl")]
    if platform.system() == "Darwin":
        candidates.extend(("/opt/homebrew/opt/openssl@3/bin/openssl", "/usr/local/opt/openssl@3/bin/openssl"))
    for command in dict.fromkeys(candidates):
        if command and os.path.isfile(command) and os.access(command, os.X_OK):
            result = subprocess.run([command, "version"], capture_output=True, text=True)
            version = re.match(r"OpenSSL (\d+)\.", result.stdout)
            if result.returncode == 0 and version and int(version[1]) >= 3:
                return command
    raise ValueError("서명 검증에 필요한 OpenSSL 3 실행 파일을 설치하고 PATH를 확인하세요. "
                     "Homebrew를 사용하는 Mac에서는 brew install openssl@3 명령으로 설치할 수 있습니다.")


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
    limit = args.assets.limits[name]
    if name == INSTALLER:
        copy_regular(args.script, path, limit)
    elif args.from_dir:
        copy_regular(args.from_dir / name, path, limit)
    else:
        url = f"{REPOSITORY}/{args.version}/{name}"
        result = subprocess.run(["curl", "--disable", "--fail", "--silent", "--show-error", "--location",
                                 "--proto", "=https", "--proto-redir", "=https", "--retry", "2",
                                 "--connect-timeout", "15", "--max-time", "1800",
                                 "--max-filesize", str(limit), "--output", str(path), url])
        check(result.returncode == 0, f"{args.assets.target} 다운로드 실패 (curl 종료 코드 {result.returncode}). {url}")
        check(0 < path.stat().st_size <= limit, f"다운로드 크기 오류: {name}")
    return path


def verify_release(args, temp):
    assets = args.assets
    sums = get_asset(args, temp, assets.sums)
    signature = get_asset(args, temp, assets.signature)
    trusted = temp / "trusted.pem"
    copy_regular(args.public_key, trusted, assets.limits[KEY])
    subprocess.run([args.openssl, "pkeyutl", "-verify", "-pubin", "-inkey", str(trusted),
                    "-rawin", "-in", str(sums), "-sigfile", str(signature)], check=True)
    lines = sums.read_text(encoding="ascii").splitlines()
    check(lines and lines[0] == "# BXDL release " + args.version, "서명된 릴리스 태그가 다릅니다.")
    expected = set(assets.limits) - {assets.sums, assets.signature}
    hashes = {}
    for line in lines[1:]:
        row = re.fullmatch(r"([0-9a-f]{64})  ([-._a-zA-Z0-9]+)", line)
        check(row and row[2] in expected and row[2] not in hashes, "서명한 파일 목록 형식 오류")
        hashes[row[2]] = row[1]
    check(hashes.keys() == expected, "서명한 릴리스 구성 파일이 누락되었습니다.")
    for name, wanted in hashes.items():
        check(sha256(get_asset(args, temp, name)) == wanted, f"SHA-256 불일치: {name}")
    check((temp / KEY).read_bytes() == trusted.read_bytes(), "신뢰 공개키와 릴리스 공개키가 다릅니다.")
    metadata = json.loads((temp / assets.metadata).read_bytes())
    check(isinstance(metadata, dict) and metadata.get("tag") == args.version
          and metadata.get("workerSha256") == hashes[assets.verifier], "릴리스 태그 또는 실행기 정보 불일치")
    if assets.mac:
        check(metadata.get("platform") == assets.target and all(metadata.get(field) == hashes[name] for field, name in (
            ("runtimeArchiveSha256", assets.runtime), ("runtimePublicKeySha256", MAC_KEY),
            ("engineLockSha256", MAC_LOCK), ("noticesSha256", MAC_NOTICES), ("sbomSha256", MAC_SBOM))),
            "Mac 릴리스 대상 또는 패키지 정보가 서명된 파일 목록과 다릅니다.")
    else:
        check(metadata.get("platform", "linux-amd64") == assets.target, "Linux 릴리스 대상이 다릅니다.")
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
                     f"본인 전용 디렉터리라면 chmod -- {change} {quoted} 후 같은 명령을 다시 실행하세요. "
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


def data_parent(mac):
    return Path("Library/Application Support") if mac else Path(".local/share")


def release_store(assets):
    path = Path.home()
    check(path.is_absolute() and str(path).isprintable() and path.resolve() == path,
          "실제 절대 홈 경로가 필요합니다.")
    check_directory(path)
    for part in (*data_parent(assets.mac).parts, "BXDL-releases"):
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
    cli_root = Path.home() / data_parent(args.assets.mac) / "BXDL-CLI"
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
    cli = args.assets.cli
    saved = keep_verified_asset(temp / cli, release, hashes[cli])
    print("별도 실행 위치로 최초 설치하려면 아래 명령을 실행한 뒤 같은 설치 명령을 다시 실행하세요.",
          file=sys.stderr)
    print(shlex.join([str(worker), "cli", "install", "--from", str(saved),
                      "--public-key", str(args.public_key.absolute()),
                      "--bin-dir", str(local / "bxdl-bin")]), file=sys.stderr)


def install_management_cli(args, worker, release, temp, hashes, trust):
    # Human errors carry directory-specific permission advice omitted from --json.
    cli = args.assets.cli
    result = subprocess.run([worker, "cli", "install", "--from", temp / cli, *trust],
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
            saved = keep_verified_asset(temp / cli, release, hashes[cli])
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


def install_linux(args, temp, cli, release, hashes, trust):
    runtime = release / "runtime-package"
    command = [cli, "install", temp / args.assets.runtime, "--destination", runtime, *trust]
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
    worker_sha = hashes[args.assets.verifier]
    check(sha256(worker) == worker_sha, "설치된 실행기와 릴리스 SHA-256 불일치")

    local_helper = keep_verified_asset(temp / HELPER, release, hashes[HELPER])
    entry = install_management_cli(args, worker, release, temp, hashes, trust)
    helper_command = ["/bin/sh", str(local_helper), str(worker), worker_sha]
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
    return entry


def install_mac(args, temp, cli, release, hashes, trust):
    assets = args.assets
    # The frozen node archive has its own signing key and embedded executor.
    # Its unmodified bytes and the runtime key are authenticated by the release manifest.
    subprocess.run([cli, "package", "verify", temp / assets.runtime, "--public-key", temp / MAC_KEY],
                   check=True)
    for name in (assets.runtime, MAC_KEY, MAC_LOCK, MAC_NOTICES, MAC_SBOM):
        keep_verified_asset(temp / name, release, hashes[name])
    worker = keep_verified_asset(cli, release, hashes[assets.verifier])
    check(os.access(worker, os.X_OK), f"검증된 관리 CLI 실행 파일의 실행 권한을 확인하세요. {worker}")
    entry = install_management_cli(args, worker, release, temp, hashes, trust)
    print("준비한 노드 이름을 확인한 뒤 새 이름으로 문답을 시작하세요. 예시 이름은 local입니다.")
    print(shlex.join([entry, "setup", "list"]))
    print(shlex.join([entry, "setup", "new", "local"]))
    print("문답에서 다음 값을 순서대로 입력하세요. 경로 전체를 따옴표 없이 붙여넣습니다.")
    print(f"패키지 archive: {release / assets.runtime}")
    print("패키지 검증 방법: 1 (독립적으로 신뢰한 공개키)")
    print(f"패키지 공개키: {release / MAC_KEY}")
    print(f"engine lock: {release / MAC_LOCK}")
    print("이어서 운영자가 제공한 네트워크 설정과 validator/TLS 자료를 준비하세요.")
    return entry


def install(args, temp, store, hashes):
    assets = args.assets
    if assets.mac:
        for name, expected in MAC_PROFILE.items():
            check(hashes[name] == expected, f"Mac RC.4 고정 패키지와 SHA-256이 다릅니다. {name}")
    cli = temp / assets.verifier
    cli.chmod(0o700)
    trust = ["--public-key", str(temp / "trusted.pem")]
    subprocess.run([cli, "cli", "bundle", "verify", temp / assets.cli, *trust], check=True)
    release = store / args.version
    ensure_directory(release, tag_dir=True)
    if assets.mac:
        entry = install_mac(args, temp, cli, release, hashes, trust)
    else:
        entry = install_linux(args, temp, cli, release, hashes, trust)
    print("기존 이름의 준비 내용을 조회하세요. 진행 중인 문답은 setup resume으로 이어갑니다.")
    print(shlex.join([entry, "setup", "show", "local"]))
    print(shlex.join([entry, "setup", "resume", "local"]))
    print("준비 내용을 검토하고 노드를 설치할 때 실행하세요.")
    print(shlex.join([entry, "setup", "apply", "local"]))


def main():
    parser = argparse.ArgumentParser(prog=INSTALLER, description="Apple Silicon Mac 및 Ubuntu 24.04 x86_64용 BXDL 서명 릴리스 설치")
    parser.add_argument("script", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--version", required=True, help="GitHub Releases의 정확한 태그")
    parser.add_argument("--public-key", required=True, type=Path, help="별도로 신뢰한 Ed25519 공개키 PEM")
    parser.add_argument("--from-dir", type=Path, help="이미 내려받은 릴리스 파일 디렉터리")
    parser.add_argument("--platform", choices=("darwin-arm64", "linux-amd64"),
                        help="--verify-only에서 검증할 대상으로 지정 (기본값: 현재 환경)")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--verify-only", action="store_true", help="다운로드·외부 서명·해시만 검사")
    mode.add_argument("--install-helper", action="store_true", help="검증한 시스템 helper도 sudo로 설치")
    args = parser.parse_args()
    check(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,95}", args.version) and ".." not in args.version
          and not args.version.endswith((".", ".lock")), "허용되지 않는 릴리스 태그")
    os.umask(0o077)
    check(not args.platform or args.verify_only, "--platform은 --verify-only와 함께 사용하세요.")
    args.assets = ReleaseAssets(args.platform or host_target())
    check(not (args.assets.mac and args.install_helper), "--install-helper는 Ubuntu에서만 사용할 수 있습니다.")
    args.openssl = openssl_command()
    print(f"BXDL {args.version} · {args.assets.target}", flush=True)
    store = None
    if not args.verify_only:
        check(os.getuid() != 0, "BXDL 설치 스크립트를 일반 사용자로 실행하세요.")
        store = release_store(args.assets)
        if os.path.lexists(store / args.version):
            check_directory(store / args.version, tag_dir=True)
    with tempfile.TemporaryDirectory(prefix=".bxdl-download-", dir=store) as work:
        temp = Path(work)
        hashes = verify_release(args, temp)
        print(f"BXDL {args.version} 서명 및 파일 SHA-256 확인 완료", flush=True)
        if not args.verify_only:
            install(args, temp, store, hashes)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as error:
        sys.exit(f"BXDL 설치를 중단했습니다. {Path(error.cmd[0]).name} 종료 코드 {error.returncode}")
    except (OSError, ValueError) as error:
        sys.exit(f"BXDL 설치를 중단했습니다. {error}")
PY
