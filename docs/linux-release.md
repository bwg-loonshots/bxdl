# GitHub Releases에서 Linux 패키지 설치

대상은 Ubuntu 24.04 LTS x86_64/glibc, systemd 환경이다. 공개 시험판이 게시되면 [BXDL Releases](https://github.com/bwg-loonshots/bxdl/releases)에서 **원하는 태그의 설치 명령**을 복사한다. 첫 공개 태그와 배포 공개키는 발급 대기 중이다.

## 처음 설치할 때

일반 사용자 계정에서 `sh`, `curl`, `python3`와 Ed25519 검증을 지원하는 OpenSSL 3, `sha256sum`을 준비한다. 관리 CLI와 NIGO RC.4, Linux용 Temurin 21 JRE는 미리 빌드한 파일로 받는다. 배포 담당자가 별도로 신뢰할 수 있는 경로로 제공한 Ed25519 공개키 PEM을 준비한다. 릴리스 페이지의 설치 명령에는 태그와 설치 스크립트 SHA-256이 실제 값으로 들어간다. 릴리스 페이지 밖에서 스크립트 해시를 확인하려면 같은 태그의 `SHA256SUMS`와 `SHA256SUMS.sig`를 받아 아래 방법을 사용한다.

아래 예시는 같은 절차를 환경변수로 표시한다. `TAG`와 `INSTALLER_SHA256`은 선택한 릴리스의 값, `BXDL_TRUST_KEY`는 신뢰한 공개키의 절대경로다. 새 작업 디렉터리에서 실행한다.

```sh
(
  set -eu
  : "${TAG:?릴리스 태그}" "${INSTALLER_SHA256:?설치 스크립트 SHA-256}" "${BXDL_TRUST_KEY:?신뢰 공개키의 절대경로}"
  curl -fsSL --proto '=https' --proto-redir '=https' \
    "https://github.com/bwg-loonshots/bxdl/releases/download/$TAG/install-bxdl.sh" -o install-bxdl.sh
  printf '%s  %s\n' "$INSTALLER_SHA256" install-bxdl.sh | sha256sum -c -
  sh ./install-bxdl.sh --version "$TAG" --public-key "$BXDL_TRUST_KEY"
)
```

외부 공개키로 스크립트 자체를 인증할 때는 실행 전에 다음을 확인한다. 파일 목록의 서명, 태그, 설치 스크립트 행이 모두 일치해야 한다.

```sh
(
  set -eu
  : "${TAG:?릴리스 태그}" "${BXDL_TRUST_KEY:?신뢰 공개키의 절대경로}"
  url="https://github.com/bwg-loonshots/bxdl/releases/download/$TAG"
  for asset in SHA256SUMS SHA256SUMS.sig install-bxdl.sh; do
    curl -fsSL --proto '=https' --proto-redir '=https' "$url/$asset" -o "$asset"
  done
  openssl pkeyutl -verify -pubin -inkey "$BXDL_TRUST_KEY" -rawin -in SHA256SUMS -sigfile SHA256SUMS.sig
  test "$(head -n 1 SHA256SUMS)" = "# BXDL release $TAG"
  grep -E '^[0-9a-f]{64}  install-bxdl[.]sh$' SHA256SUMS | sha256sum --check --strict -
  sh ./install-bxdl.sh --version "$TAG" --public-key "$BXDL_TRUST_KEY"
)
```

스크립트는 태그가 적힌 파일 목록의 서명을 확인하고 다운로드한 각 파일의 SHA-256을 대조한다. 검증한 실행기로 CLI 번들과 노드 패키지의 내부 서명도 확인한다. 관리 CLI의 기본 진입점은 `~/.local/bin/bxdl`이다. 노드 설치에 사용할 공급물은 `~/.local/share/BXDL-releases/<태그>/runtime-package/`에 준비한다. CLI가 설치된 디렉터리를 PATH에 추가하거나 출력된 절대경로를 사용한다.

- **파일만 검증**하려면 `--verify-only`를 추가한다.
- **다운로드를 마친 파일로 설치**하려면 같은 태그의 release asset 전체를 한 디렉터리에 모으고 `--from-dir <디렉터리>`를 추가한다. 이때도 동일한 신뢰 공개키를 사용한다.
- **관리자 실행기도 배치**하려면 일반 사용자로 실행하는 위 명령에 `--install-helper`를 추가한다. 시스템 경로 `/usr/local/libexec/bxdl/bxdl`을 준비하는 단계에서 sudo 권한이 필요하다. 옵션을 생략하면 스크립트가 나중에 실행할 명령을 출력한다. 이미 다른 버전의 시스템 실행기가 있으면 설치를 중단하므로 기존 노드의 사용 여부를 확인한다.

## 설치가 중단됐거나 같은 태그로 다시 실행할 때

처음 실행한 일반 사용자 계정에서 같은 태그와 공개키로 설치 명령을 다시 실행한다. 이미 준비한 런타임은 서명된 패키지와 대조하고, 같은 관리 CLI와 같은 시스템 실행기는 재사용한다.

| 설치 출력에서 확인한 상황 | 다음 행동 |
| --- | --- |
| 다운로드 중 `curl` 오류 | 오류에 표시된 태그와 파일명을 릴리스 페이지의 자산 목록에서 확인하고 같은 설치 명령을 다시 실행한다. |
| 사용자 디렉터리에 그룹 쓰기 권한이 있음 (예: `0775`) | 표시된 경로와 소유자를 확인한다. **본인 전용** 디렉터리라면 안내된 `chmod`를 해당 디렉터리 하나에 적용하고 재시도한다. 최초 설치에서 `~/.local/bin`을 공유하는 경우 출력된 `--bin-dir` 명령으로 별도 진입점을 선택할 수 있다. 다른 공유 경로는 관리자와 확인한다. |
| 기존 관리 CLI의 버전이 다름 | 출력된 `cli info`로 현재 선택을 확인한다. 새 CLI로 바꾸기로 했다면 이어서 출력된 `cli update`를 실행하고 설치 명령을 다시 실행한다. 업데이트에는 태그 디렉터리에 보관한 서명된 CLI 번들을 사용한다. [관리 CLI 업데이트](./management-cli.md#업데이트와-복귀) |
| 최초 설치 위치인 `~/.local/bin/bxdl`에 별도 파일이나 링크가 있음 | 출력된 `cli install` 명령으로 개인 전용 디렉터리에 새 진입점을 만든 뒤 원래 설치 명령을 다시 실행한다. 이후에는 설치 출력에 표시된 절대경로로 CLI를 호출한다. |
| 기존 관리 CLI와 새 릴리스의 서명 신뢰 정책이 다름 | 배포 담당자와 기존 CLI의 출처와 공개키를 확인한다. 기존 CLI를 운용하는 동안 새 릴리스를 시험하려면 별도의 일반 사용자 계정에서 설치를 시작한다. |
| 시스템 실행기의 SHA-256이 다름 | 출력된 두 SHA-256을 관리자에게 전달한다. 관리자는 `sha256sum -- /usr/local/libexec/bxdl/bxdl`로 현재 파일을 대조하고 노드 사용 현황을 확인한다. 관리 CLI와 런타임은 이미 준비됐으므로 충돌을 해소한 뒤 출력된 helper 명령만 재실행할 수 있다. |
| 같은 태그의 런타임 재검증 실패 | 오류에 표시된 릴리스 경로와 태그를 보존하고 배포 담당자에게 전달한다. 기존 노드나 DB를 삭제하거나 초기화할 필요가 없다. |

## 노드 설정과 실행

설치 마지막에 출력된 `host check`로 서버 상태를 확인한다. `setup new` 명령에는 내려받은 runtime과 JAR의 절대경로가 들어 있다. 고객 키와 네트워크 가입 권한은 운영자에게 받는다. NIGO native 설정·체인·validator/TLS 자료를 준비한 뒤 새 노드 이름을 선택한다. 아래 예시의 `local`은 그 이름으로 바꾼다. 이미 준비하던 노드는 `bxdl setup list`에서 이름을 찾아 `bxdl setup resume <이름>`으로 이어간다.

```sh
bxdl setup show local
bxdl setup apply local
sudo -v
bxdl init local --confirm-initialize
bxdl start local
bxdl status local --wait
```

설치로 DB나 서비스를 자동으로 시작하지 않는다. 상태와 정상 종료 방법은 [Linux 설치·운용](./linux-operations.md)을 따른다. 기존 노드에서 **관리 CLI만 업데이트**할 때는 별도 CLI 번들과 [관리 CLI 업데이트 절차](./management-cli.md)를 사용한다.
