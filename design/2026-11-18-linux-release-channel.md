# NIGO 포함 Ubuntu·Mac 패키지의 다운로드 배포 설계와 구현 계획

## 설치 UX와 배포 단위

Apple Silicon Mac 또는 Ubuntu 24.04 x86_64에서 일반 사용자는 BXDL GitHub Releases에서 해당 플랫폼을 포함한 태그를 선택하고 설치 명령을 복사한다. 설치 스크립트가 실행 중인 장비의 OS와 아키텍처를 감지해 미리 빌드한 해당 플랫폼의 CLI와 NIGO JAR·전용 실행기·JRE가 들어 있는 runtime archive를 내려받는다. 한 번의 설치 요청으로 두 배포물을 준비하며, 관리 CLI 버전과 등록된 노드 실행기의 버전은 독립적으로 유지한다. 사용자가 native 설정과 자격 자료를 선택하고 `setup apply`, `init`, `start`를 각각 승인한다. 명령 예시와 실제 경로는 [다운로드 설치](../docs/linux-release.md)에서 관리한다.

버전별 URL은 `https://github.com/bwg-loonshots/bxdl/releases/download/<tag>/<asset>`이다. 처음 게시할 채널은 Pre-release다. Ubuntu용 파일 구성은 다음과 같다.

| 파일 | 역할 |
| --- | --- |
| `install-bxdl.sh`, `install-linux-helper.sh` | 일반 사용자 설치와 선택한 관리자 실행기 배치 |
| `bxdl-linux-amd64` | 서명된 목록과 대조해 처음 실행하는 Linux 검증 CLI |
| `bxdl-cli-linux-amd64.tar.gz` | 서명된 독립 관리 CLI·자동완성·운용 안내 |
| `bxdl-runtime-linux-amd64.tar.gz` | 서명된 고정 실행기·RC.4 JAR·Temurin JRE 전체·제품 고지와 SBOM·해당 JAR의 NIGO 고지 |
| `release.json`, `release-public.pem` | 태그·소스·구성 식별 정보와 서명 공개키 사본 |
| `SHA256SUMS`, `SHA256SUMS.sig` | 태그와 위 일곱 파일 이름·해시가 포함된 목록, 그 원문에 대한 Ed25519 서명 |

신뢰의 출발점은 배포 담당자가 별도 경로로 제공한 공개키와 버전별 부트스트랩 스크립트다. 최초 스크립트도 실행 전에 검증한다. 공식 릴리스 페이지를 신뢰하는 경로에서는 페이지의 스크립트 SHA-256을 대조한다. 오프라인 배포 담당자는 외부 공개키로 SHA256SUMS 서명을 먼저 검사하고 해당 스크립트 행의 해시를 대조할 수 있다. 묶음의 공개키 사본은 키 배포 수단을 대체하지 않는다. 시스템 helper 교체와 관리 CLI 업데이트의 책임을 구분하며 동일 태그 자산은 보존한다.

## 단계별 구현과 인수 기준

| 단계 | 산출물 | 완료 기준 |
| --- | --- | --- |
| 1. 제작 | [릴리스 제작 도구](../tools/build-linux-release.py) | clean commit의 Linux 실행기·공급 lock·실제 JAR/JRE·고지 자료로 두 archive 제작·검증, 태그와 전체 파일 해시 서명 |
| 2. 설치 | [사용자 스크립트](../scripts/install-bxdl.sh), [helper 설치](../scripts/install-linux-helper.sh), Rust `install` | 서명·추출·재실행 검사, 사용자 권한과 기존 CLI·helper 충돌 진단, 현재 진입점에서 `host check`와 `setup`으로 연결 |
| 3. 배포 | [GitHub Actions](../.github/workflows/linux-release.yml) | 지정 태그에서 draft 제작. 공개 시 인수한 SHA256SUMS와 원격 파일을 재검사하고 같은 draft를 Pre-release로 전환 |
| 4. 최초 공개 | 배포 조건을 승인한 NIGO JAR·제품 NOTICE/SBOM·대응 소스·릴리스 키·실제 장비 결과 | 인수자가 draft 자산으로 설치·초기화·systemd 운용 확인 후 유지관리자가 publish 실행 |
| 5. 설치 경로 확인 | 공개 URL과 새 Ubuntu 사용자 환경 | 릴리스 페이지의 curl 명령으로 공개 자산 다운로드와 동일 설치 결과를 관측해 기록 |

1~3 단계는 이 변경의 구현 범위다. 4~5 단계의 실제 수행 기록과 공개 URL은 첫 릴리스에 기록한다. 기존 비공개 빌드 키트는 그 전달본에 고정한 절차로 시험한다.

### 설치 스크립트 회귀 검증

공개 전에는 Ubuntu 24.04 x86_64 일반 사용자로 시험용 키로 서명한 CLI·runtime을 설치한다. `umask 0002`인 새 환경에서 설치를 마친 뒤 같은 태그를 다시 실행해 CLI 선택과 런타임 파일이 보존되는지 확인한다. 기존 상위 디렉터리가 `0775`이면 오류에 경로·현재 권한·사용자가 취할 조치가 표시되고, 본인 전용 경로의 권한을 바로잡은 뒤 같은 명령으로 이어갈 수 있어야 한다.

기존 관리 CLI가 다른 경우 명시적으로 업데이트할 수 있어야 하며, 관리 대상 밖의 진입점과 시스템 helper 충돌은 별도로 검사한다. helper의 검증된 바이트가 다르면 기존·요청 SHA-256을 대조할 수 있어야 한다. 이 단계의 시험용 서명 패키지를 통과한 뒤에도 최초 공개에는 4단계의 **실제 draft** 설치·초기화·systemd 인수가 필요하다.

2026-11-20 Ubuntu 24.04.5 x86_64 가상 머신의 새 일반 계정에서 시험용 HTTPS 서버와 서명된 자산으로 설치 경로를 검증했다. `umask 0002`에서 최초 설치와 같은 태그 재실행을 마쳤고, 재실행 전후 JAR의 inode와 수정 시각이 일치했다. `~/.local/share`의 `0775` 권한으로 중단된 뒤 안내에 따라 복구했고, 서로 다른 Linux 관리 CLI 빌드(`cadb61b1` → `0a69047`) 사이에서는 출력된 업데이트 명령을 실행한 뒤 설치를 마쳤다. 실제 RC.4 JAR와 공개 GitHub URL을 사용하는 인수는 4~5단계에 기록한다.

## RC.4 첫 공개 후보 준비 상태

2026-11-23 NIGO는 원본 JAR와 내장 Console·native를 포함한 Ubuntu 24.04 x86_64 시험판의 익명 다운로드에 원칙적으로 동의했다. **공개 게시는 별도 최종 서면 승인까지 보류**하며, 기존 비공개 개발·평가·인수는 계속할 수 있다. 이번 회신의 대상 플랫폼은 Ubuntu다. [NIGO REQ-0003 중간 회신](https://github.com/bwg-loonshots/nigo-protocol/pull/258#issuecomment-7087148104)

| 대상 | BXDL `712b774` 기준으로 확인한 자료 | 공개 전에 필요한 결정·자료 |
| --- | --- | --- |
| NIGO RC.4 | 비공개 공급 archive의 원격 크기·SHA-256이 수신 기록과 일치한다. 원본 JAR는 164,133,636바이트, SHA-256 `56887aa12f2386f7211b11d56506aa42ab392c09f46c40f1431893ce77f6fa0a`다. JAR 안에서 라이브러리 118개와 Console 자산 20개의 해시를 추출했다. [수신 기록](../contracts/nigo/engine-rc4-2026-11-15/consumer-receipt.json) | NIGO 권한자가 허용 대상 해시, 공개 범위, 적용 조건과 동봉할 고지·대응 소스를 회신한다. 다른 JAR를 지정하면 새 공급물을 인수한다. |
| Temurin Linux JRE | JRE 원본과 고정한 257개 파일, 대응 OpenJDK 소스 및 Temurin 빌드 스크립트 archive를 대조했다. [JRE 고정 자료](../contracts/runtime/temurin-21.0.13-linux-amd64/README.md) | 공개할 패키지에서 전체 고지와 대응 소스를 어떤 경로로 제공하는지 릴리스 문서에 연결한다. |
| BXDL Rust CLI | Linux 대상의 일반 Cargo 의존성 53개와 빌드·procedural macro 전용 10개를 식별했다. 63개 원본 `.crate`의 SHA-256을 `Cargo.lock`과 대조하고 라이선스·고지 원문 146개를 검토용으로 모았다. | Rust 표준 라이브러리, 생성 코드와 최종 실행 파일의 구성까지 대조하고 제품 전체 NOTICE·SBOM을 확정한다. |

공개 조건과 제품 자료가 확정되면 아래 절차로 GitHub draft를 제작한다. 해당 draft를 실제 Ubuntu 장비에 설치해 초기화·READY·정상 종료·같은 DB 재시작을 확인한 뒤 공개 여부를 결정한다.

## Ubuntu 패키지에 NIGO 고지 동봉

2026-12-01 BXDL은 NIGO의 검토 문서를 수신했다. NIGO가 오프라인으로 재대조한 부록 두 개는 검토본이며, 배포 조건과 승인본 인계는 대기 중이다. 아래 입력 형식은 BXDL 제작기에서 사용한다. NIGO와는 승인된 파일, 해시, 설치 경로를 실제 비공개 후보에서 대조한다. [BXDL의 정식 수신 회신](https://github.com/bwg-loonshots/nigo-protocol/pull/261) · [NIGO의 고지·소스 제공 제안](https://github.com/bwg-loonshots/nigo-protocol/blob/fa41d2336f67130ccfe14a982708d75f7993e346/requirements/REQ-0003-rc4-public-test-decision.md)

1. 배포 담당자는 Ubuntu에 적용할 서면 승인과 함께 원본 JAR의 SHA-256, 동봉할 이용 조건, 소스·빌드 자료 제공 위치, 제3자 고지별 승인 파일과 해시를 확인한다. 제품 전체 NOTICE와 SBOM에는 BXDL CLI·JRE도 포함한다.
2. 비공개 후보를 조립할 때 제작기에 `--nigo-notices <인계 디렉터리>`를 지정한다. GitHub 배포 작업은 검토된 태그의 `packaging/public-releases/<tag>/nigo-notices/`를 사용하므로 공개 소스에 포함할 수 있는 최종 자료만 그곳에 둔다. 인계 디렉터리 구조는 다음과 같다.

   ```text
   manifest.json
   files/TERMS.txt
   files/SOURCES.txt
   files/third-party/<승인된 고지 파일명>
   ```

   `manifest.json`의 `files` 키는 `files/` 기준 상대 경로이고 값은 해당 **파일 원본**의 소문자 SHA-256 64자리다. 예시의 꺾쇠 안은 실제 승인값으로 채운다.

   ```json
   {
     "schemaVersion": 1,
     "jarSha256": "<승인된 원본 JAR의 SHA-256>",
     "files": {
       "TERMS.txt": "<이용 조건 파일의 SHA-256>",
       "SOURCES.txt": "<소스 제공 안내의 SHA-256>",
       "third-party/notices.zip": "<동봉하도록 승인된 파일의 SHA-256>"
     }
   }
   ```

3. 제작기는 원본 JAR 해시와 고지 목록을 대조하고 승인 파일을 `licenses/nigo/` 아래에 같은 상대 경로로 복사한다. ZIP도 승인받은 파일 형태로 동봉한다. 이 파일들은 런타임의 서명 대상이며, 고지 목록 자체의 SHA-256은 서명된 `release.json`의 `manifestSha256.nigoNotices`에 기록한다.
4. draft 제작과 publish 전 검증에서 실제 Ubuntu 설치 폴더의 JAR와 `licenses/nigo/`를 같은 인계 자료와 다시 대조한다. 운영자는 `licenses/nigo/SOURCES.txt`에서 약속한 소스·빌드 자료 위치를 확인하고, 인수자는 공개할 자료에 익명으로 접근할 수 있는지도 확인한다.

2026-12-01 Ubuntu 24.04.5 x86_64 가상 머신에서 시험용 JAR와 고지로 서명된 패키지를 설치했다. 배포 서명 검증 후 세 고지 파일의 해시와 `release.json`의 목록 해시를 대조했다. 같은 태그 재설치 전후 `TERMS.txt`의 inode와 수정 시각이 일치했다. 설치 뒤 이 파일을 변경하자 배포 검증 명령과 같은 태그 재설치가 모두 중단됐다. 고지 검사 12건과 Linux 설치·재설치 등 4건이 통과했다. 승인본 인계 후에는 동일한 절차를 실제 자료로 수행한다.

## 배포 담당자 실행 절차

1. NIGO 담당자에게 공개 허용 **JAR SHA-256과 조건**을 확인한다. 승인한 NIGO JAR·native/Console, Temurin과 Rust CLI를 포괄하는 NOTICE/SBOM과 필요한 대응 소스 제공 방법을 준비한다. RC.4 이후 JAR가 바뀌면 새 공급 lock과 조합 인수를 먼저 반영한다.
2. 공개할 태그(예: `v0.1.0-preview.1`)의 소스에 `packaging/public-releases/<tag>/`를 포함한다. `release-public.pem`은 배포 키에서 내보낸 Ed25519 SPKI PEM, `THIRD_PARTY_NOTICES`와 `SBOM.json`은 해당 제품 전체의 자료다. `RELEASE.md`에는 적용 조건·권리 근거·대응 소스 제공 경로·호환 OS·시험 범위와 제한을 적는다. 공개 저장소에 넣을 수 있는 자료만 사용한다.
3. GitHub Environment `bxdl-linux-release`에 승인된 JAR digest를 변수 `BXDL_PUBLIC_ENGINE_SHA256`으로 등록한다. secret은 RC.4 공급 저장소에만 읽기 권한이 있는 `NIGO_RELEASE_READ_TOKEN`과 Ed25519 PKCS8 PEM `BXDL_RELEASE_SIGNING_KEY_PEM`이다. 태그 보호·배포 가능 태그·검토 담당자를 설정하고 사용자에게 공개키를 별도 경로로 배포한다.
4. 워크플로가 기본 브랜치에 반영되고 검토된 태그가 원격에 존재하면 `gh workflow run linux-release.yml --ref "$TAG" -f operation=draft`를 실행한다. Ubuntu 24.04에서 전체 검사를 실행한다. 배포 CLI는 [제작 스크립트](../tools/build-linux-release-cli.sh)가 고정한 Rust 1.86.0 Linux amd64 빌드 이미지(glibc 2.31)로 링크한다. Ubuntu 호스트에서 실행 파일의 실제 glibc 요구 버전이 2.34 이하인지 검사하고, 고정한 NIGO JAR와 Temurin을 받아 패키지 서명·설치 검사 후 새 draft를 만든다. 작성자와 인수자는 GitHub의 draft 접근 권한을 사용한다.
5. 인수자는 **그 draft**의 자산으로 새 Ubuntu 24.04 서버에서 로컬 파일 설치, helper 배치, 노드 설정·초기화, READY·정상 종료·같은 DB 재시작을 확인하고 `sha256sum SHA256SUMS` 결과를 전달한다. 실패한 draft는 공개하지 않고 수정한 후보에 새 태그를 사용한다.
6. 담당자는 `gh workflow run linux-release.yml --ref "$TAG" -f operation=publish -f accepted_sums_sha256="$ACCEPTED_SHA256"`로 게시한다. 워크플로는 draft를 다시 받아 승인된 해시, 서명·파일 구성, 소스 commit, 설치, 원격 자산 digest를 검사하고 원래 파일을 공개한다. 릴리스 설명에 해당 태그와 스크립트 해시가 들어 있는 curl 명령이 생긴다. 마지막 단계에서 인증 정보 없이 공개 URL로 스크립트를 다시 받고 `--verify-only`로 공개된 모든 자산을 대조한다. 이 다운로드 확인만 실패하면 배포 상태를 먼저 확인하고 같은 공개 URL에서 검사를 다시 수행한다.

준비와 권한 경계는 [NIGO RC.4 수신 기록](../contracts/nigo/engine-rc4-2026-11-15/README.md), [지원 범위](../docs/support-matrix.md), [Linux 인수 계획](./2026-11-16-linux-first-implementation-plan.md)을 따른다. 키 교체·기존 설치 업데이트 시에는 새 공개키를 별도로 배포하고, 기존 노드의 실행기·JAR·DB 변경은 호환성 인수를 거쳐 별도 릴리스로 제공한다.

## 같은 태그에 Apple Silicon Mac 추가

설치기는 하나다. 태그에 `install-bxdl.sh`와 외부 신뢰 공개키 사본 `release-public.pem`을 한 번만 게시한다. Ubuntu는 기존 파일명·서명 목록을 사용한다. Mac은 `SHA256SUMS-darwin-arm64`와 그 서명으로 같은 설치 스크립트, Mac용 검증 CLI·관리 번들·런타임, 원래 런타임 검증키, engine lock, Mac 제품 고지·SBOM과 메타데이터를 인증한다. 설치기는 호스트와 일치하는 파일만 다운로드한다.

Mac 런타임은 RC4-03에서 서명한 archive 원본을 사용한다. 릴리스 서명키는 다운로드 목록과 새 관리 CLI 번들을 인증하고, 원래 런타임 검증키는 archive의 내부 서명을 검증한다. 관리 CLI가 바뀌어도 archive에 담긴 worker와 engine lock은 지정된 조합을 유지한다. 제품 전체 고지와 SBOM은 같은 태그의 별도 서명 자산으로 제공한다. [Mac 원본 패키지 식별 정보](../results/2026-11-15-rc4-runtime-assembly.md) · [Mac 자산 제작 도구](../tools/build-darwin-release.py)

1. NIGO 권한자에게 이 JAR의 **Mac 패키지**도 익명 다운로드 허용 대상인지 확인한다. 기존 REQ-0003 요청의 명시 대상은 Ubuntu다. 허용 회신 후 `bxdl-linux-release` Environment에 `BXDL_PUBLIC_DARWIN_ENGINE_SHA256`을 등록한다.
2. 같은 정책 디렉터리의 `darwin-arm64/`에 Mac 제품 전체 `THIRD_PARTY_NOTICES`, `SBOM.json`, 그리고 원본 archive와 원래 **공개키**를 받을 비공개 GitHub Release 위치 `runtime-source.json`을 둔다. 위치 파일은 `{"repository":"조직/저장소","tag":"공급태그"}` 형식이다. 공급 자산명은 `bxdl-runtime-darwin-arm64.tar.gz`, `runtime-public-darwin-arm64.pem`이다. 원본과 키는 RC4-03 기록의 SHA-256과 대조한다. 해당 저장소의 읽기 권한은 `BXDL_DARWIN_SUPPLY_READ_TOKEN`으로 설정한다. 원본을 확보하지 못하면 복원하거나 새 후보를 만들어 별도로 인수한다.
3. 위와 같은 `operation=draft`를 실행한다. 태그에 Mac 정책 디렉터리가 있을 때 Apple Silicon runner가 같은 소스의 관리 CLI를 빌드하고 Mac 자산을 제작·설치한다. 두 플랫폼에 공통인 파일은 바이트 일치를 확인한 뒤 기존 draft에 Mac 전용 자산을 추가한다. Mac 작업이 중단된 draft는 두 플랫폼의 인수 대상으로 넘기기 전에 완성해야 한다.
4. 각 OS의 일반 계정에서 같은 태그·설치 명령으로 설치한다. Ubuntu는 systemd, Mac은 사용자 LaunchAgent에서 초기화·READY·정상 종료·같은 DB 재시작을 각각 확인한다. 인수한 `SHA256SUMS`와 `SHA256SUMS-darwin-arm64`의 SHA-256을 각각 publish 입력 `accepted_sums_sha256`, `accepted_darwin_sums_sha256`에 지정한다. 게시 작업은 두 목록, 파일 구성, 원격 자산 해시를 대조한 뒤 공개하고 두 플랫폼 다운로드 경로를 확인한다.

### 공통 설치기 검증 기록

2026-11-23 격리 HTTPS 서버에 같은 태그의 시험 자산을 두고 Apple Silicon Mac과 Ubuntu 24.04.5 x86_64 가상 머신에서 같은 URL을 호출했다. 두 장비가 받은 설치 스크립트의 SHA-256은 같았다. Ubuntu는 Linux 자산 9개를 선택했고, 새 계정에서 관리 CLI 설치와 같은 태그 재실행을 확인했다. Mac은 Mac 자산 12개를 선택해 서명과 해시를 확인했다. 유효하게 서명한 대체 런타임도 원본 식별값이 다르면 설치가 중단됐다. 원본 대조 이후의 단계는 별도 시험용 서명 자산으로 관리 CLI 설치·재실행과 `setup new` 문답용 경로 안내를 확인했다. Mac 원본 archive·검증 공개키를 사용한 전체 설치와 공개 URL 인수는 남아 있다.
