# `src/admin`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `admin`

운영자가 설정을 확인하고, 실행을 시작하고, 문제의 원인을 찾는 화면과 API입니다.

| 파일 | 책임 |
|---|---|
| [`router.py`](router.py) | `/admin`과 `/api/admin/*` |
| [`readiness.py`](readiness.py) | 설정이 **있는지** 확인하고 비밀이 아닌 적용값을 표시 |
| [`diagnostics.py`](diagnostics.py) | 설정이 **동작하는지** 앱의 관리 ID로 실제 호출해 확인 |
| [`configuration.py`](configuration.py) | 구독자, 관리자, 추가 일정, 조직 소개, 실행 lease를 ETag로 보호해 저장 |
| [`auth.py`](auth.py), [`auth_routes.py`](auth_routes.py) | 허용 목록 인가와 내장 로그인 |
| [`page.py`](page.py) | 화면 조립. 마크업과 스크립트는 [`src/ui`](../ui/README.md)에 있음 |

## 진단

`POST /api/admin/diagnostics`는 관리 ID 토큰, Foundry, Azure 환경, Storage, Key Vault, 메일, 피드를 각각
호출하고 HTTP 상태, 오류 코드, 요청 ID, 해결 힌트를 돌려줍니다. 한 번에 하나만 실행합니다(409).

- **Foundry:** 다섯 에이전트가 앱 버전의 정의와 같은지 보고, 없거나 다르면 실행 때와 똑같이 게시합니다.
  그다음 짧은 질문 하나로 모델 응답을 확인합니다. 글을 쓰는 에이전트에 다른 배포를 지정했으면 그 배포도 확인합니다.
- **Azure 환경:** 읽을 수 있는 구독 수와 Resource Graph에 보이는 리소스 수입니다. 0이면 Reader 역할이
  없는 것입니다.
- **Storage:** `state/diagnostics-probe.json`만 덮어씁니다. **Key Vault:** 성공 응답의 본문은 읽지 않습니다.
- **메일:** 기본은 발송하지 않습니다. `send_test_email=true`일 때만 `EMAIL_RECIPIENT_ADDRESS`로 한 번 보냅니다.
- **네트워크:** 피드를 읽고, 앱이 여는 모든 공개 사이트에 연결해 응답하지 않는 곳을 알려 줍니다. Learn, `aka.ms`,
  Graph가 막히면 실패, 나머지는 경고입니다.
- 건너뜀(`skipped`)은 확인하지 않았다는 뜻이며 정상이라는 뜻이 아닙니다.

## 지켜야 할 것

- 빈 허용 목록은 모두 거부입니다. 비활성화된 화면은 403이 아니라 404입니다.
- `entra` 로그인에서는 App Service 인증이 모든 경로를 막고 `/health`, `/api/health`, `/api/analyze`만
  예외입니다. 화면 경로를 예외에 넣으면 `X-MS-CLIENT-PRINCIPAL*` 헤더를 위조할 수 있습니다.
- 응답에 비밀, 토큰, SAS, Logic App 콜백 주소를 넣지 않습니다. URL은 `safe_url()`, 비밀은
  `secret_state()`를 거칩니다.
- 설정 저장 위치는 `resolve_admin_config_location()`으로만 구합니다.
- 실행 실패 원인은 `RunRecord.add_issue()`로 남깁니다. 수신자는 주소 대신 `recipient #N`으로 적습니다.
- 수동 실행은 예약 체크포인트를 옮기지 않고, 메일은 선택했을 때만 보냅니다.
- 배포 설정으로 넣은 구독자와 기본 일정은 화면에서 고칠 수 없습니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests/test_admin.py tests/test_admin_readiness.py tests/test_admin_diagnostics.py -o "addopts=" -q
```
