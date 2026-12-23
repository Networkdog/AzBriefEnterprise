# `src/admin`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `admin`

App Service Easy Auth가 검증한 Entra principal을 인가하고, 원격 스크립트 없이 server-rendered
관리 콘솔과 제한된 운영 API를 제공합니다. 고정 Pretendard 글꼴 외에는 로컬 자산만 사용합니다.
Archive와 Feedback UI가 활성화되면 공통 header에서 각 화면으로
이동할 수 있지만, reader 인가는 `src/archive/auth.py`의 별도 allow-list 계약을 따릅니다.

## 파일

| 파일 | 책임 |
|---|---|
| [`auth.py`](auth.py) | EasyAuth header parsing, principal/group 식별, allow-list 인가 |
| [`configuration.py`](configuration.py) | Subscriber/admin/매일 UTC 일정과 실행 lease를 ETag 보호 저장소에서 관리 |
| [`diagnostics.py`](diagnostics.py) | Managed identity token, Foundry, Storage, Key Vault 참조, 메일, RSS egress를 실제로 호출하는 on-demand 진단 |
| [`page.py`](page.py) | 외부 dependency 없는 HTML/CSS/JavaScript shell 렌더링 |
| [`readiness.py`](readiness.py) | 설정과 Admin 저장소 상태를 검사하고 안전한 적용값(`value`)과 테스트 메일 가능 여부를 반환 |
| [`router.py`](router.py) | status, diagnostics, subscriber, schedule, update, run 조회와 제한된 mutation route |

## 요청 흐름

1. App Service Easy Auth가 Entra 세션을 검증합니다. admin·archive 경로는 인증이 필수(`RedirectToLoginPage`)이므로 익명 요청은 이 코드에 도달하지 못해 header를 위조할 수 없습니다.
2. `extract_principal()`이 `X-MS-CLIENT-PRINCIPAL*`에서 object ID, UPN/email, group을 읽습니다.
3. `require_admin()`이 기능 활성화, 인증 여부, 명시적 allow-list를 차례로 검사합니다.
4. `/admin`은 요청마다 CSP nonce를 만들고 `Cache-Control: no-store`로 HTML을 반환합니다.
5. 수동 실행은 기간, 최근 N개, 번호, URL을 `RunSelection`으로 검증한 뒤 공용
  `orchestrator.start_run()`을 호출하며 예약 checkpoint는 갱신하지 않습니다. 기본값은 이메일
  미발송이고 명시적으로 선택한 경우에만 digest를 전달합니다. 드라이런과 전달은 상호 배타적입니다.
6. 추가한 매일 UTC 시각은 private Admin 구성에 저장됩니다. Scheduler WebJob은 ETag lease로 만기
  슬롯 하나를 선점한 경우에만 분석 런타임을 초기화합니다.
7. `AdminReadinessCollector`는 `/api/admin/status`에서 설정과 Admin 구성 읽기 상태를 확인합니다.
  `Passed`는 ARM·Foundry 연결 성공을 뜻하지 않습니다.
8. **Run diagnostics**를 선택하면
  `POST /api/admin/diagnostics`는 `AdminDiagnostics.run()`으로 웹앱 managed identity token을
  audience별로 발급한 뒤 identity, Foundry, Storage, Key Vault, 메일, network 그룹의 probe를
  병렬 실행합니다. 한 서비스가 실패해도 다른 결과를 표시합니다. `ok=true`는 `failed`가 없다는
  뜻이며 경고나 미검증 항목은 별도로 확인해야 합니다. 실행별 원인은 **Manual runs → View → Issues**에서 확인합니다.

Easy Auth는 browser session cookie로 인증한 상태 변경 요청(`POST`/`PUT`/`DELETE`)에 CSRF 검사를
적용합니다. Enterprise
template은 현재 웹앱 HTTPS origin을 `login.allowedExternalRedirectUrls`에 명시해 같은
origin의 분석 실행, 구독자·관리자 변경 요청만 통과시킵니다. Application의 principal
allow-list와 입력 검증은 그 뒤에도 그대로 적용됩니다.

## 상태 코드 계약

| 상태 | 의미 |
|---|---|
| `404` | Admin UI가 비활성화되어 surface 존재 자체를 숨김 |
| `302` | 로그인하지 않은 browser를 `/.auth/login/aad`로 이동 |
| `401` | Admin API 호출에 인증 principal이 없음 |
| `403` | 인증됐지만 object ID/UPN/group이 allow-list에 없음 |
| `409` | 같은 종류의 작업이 진행 중임. 진단은 다른 진단과만 동시 실행을 제한함 |

## 사용 예시

인증 상태와 nonce CSP 및 run API는 mock request로 검증합니다.

```powershell
& .\.venv\Scripts\Activate.ps1; python -m pytest tests\test_admin.py tests\test_admin_readiness.py tests\test_admin_diagnostics.py -o "addopts=" -q
```

로컬 개발에서만 `ADMIN_REQUIRE_AUTH=false`를 사용할 수 있습니다. 이 경우에도
`ADMIN_UI_ENABLED=true`가 필요하며 production ingress에서는 인증을 끄지 않습니다.

## 불변식

- 빈 `ADMIN_ALLOWED_PRINCIPALS`는 allow-all이 아니라 deny-all입니다.
- status response의 `value`는 이름, 버전, ID, 경로와 `safe_url()`로 user info·query·fragment를
  제거한 URL만 담습니다. Logic App callback URL은 host만, secret은 `secret_state()`의 상태
  문구만 표시하며 secret 값이나 connection string은 반환하지 않습니다.
- Admin 구성 체크와 진단은 `resolve_admin_config_location()`이 계산한 실제 저장 위치를 사용합니다.
  `ADMIN_CONFIG_BLOB_URL`이 비어 있으면 checkpoint 옆 blob(환경 전용 mode에서는
  `automatic-run-state.json`)이며, 잘못된 명시 URL은 사라지지 않고 실패로 표시됩니다.
- Hosted 왕복 호출은 `store=false`로 계약 위반 요청을 보내고 모델 호출 없이 예상한 `invalid-request`
  오류 계약을 검증합니다. Storage 쓰기는 `state/diagnostics-probe.json`만 덮어씁니다.
- Key Vault는 `AZBRIEF_KEY_VAULT_REFERENCES`의 참조(기존 배포는 ARM 조회)와 미해결 설정을
  합쳐 비밀별 GET을 검사합니다. 성공 본문은 읽지 않으며, 미해결 참조는 GET 성공과 무관하게 실패입니다.
- Logic App은 `400 TriggerInputSchemaMismatch`만 예상한 트리거 거절로 판정합니다. 요청 본문을
  생략하면 발송하지 않습니다. `{"send_test_email":true}`일 때에만 트리거 검사 후 단일
  `EMAIL_RECIPIENT_ADDRESS`로 한 번 제출합니다. 임의 수신자·본문을 받지 않으며, 일치하는
  `202 accepted`는 받은편지함 도착이 아닌 제출 수락입니다.
- 진단 결과는 `renderDiagnostics()`가 DOM API와 `textContent`로만 렌더링합니다.
- 사용자 입력을 inline script/style에 삽입하지 않으며 CSP nonce와 `frame-ancestors 'none'`을
  유지합니다.
- Main content는 `width: 100%`와 `max-width`를 함께 사용하고 넓은 viewport에서 좌우 중앙에 둡니다.
- 각 운영 영역은 고유 heading이 있는 full-width panel입니다. Mutation 버튼은 관련 입력과 같은
  `action-surface`의 작업 띠에 두고, 결과 table은 이름이 있는 subsection으로 분리합니다.
  섹션 탐색은 URL hash에 저장하며 한 번에 하나의 작업 영역만 표시합니다.
- 구독자·접근 목록·업데이트·실행 이력은 현재 로드한 행을 검색하며 실행 이력은 상태 필터도 지원합니다.
  초기 조회 실패를 무한 로딩으로 남기지 않고 전체 새로고침으로 재시도합니다.
- 수동 실행은 실제 form의 native validation을 사용합니다. 다른 대상 모드의 input은 숨김과 함께
  `disabled` 처리하여 이전 min/max/URL 검증이 현재 제출을 막지 않게 합니다.
- 가로 스크롤이 필요한 관리 table은 작업 열을 첫 열에 고정하여 mobile에서도 명령을 먼저 노출합니다.
- run 기록은 메모리 관측 정보입니다. 처리 완료의 내구성 source of truth는 checkpoint입니다.
- Admin 수동 선택은 예약 checkpoint와 격리되며 고정된 대상 개수 상한은 없습니다. 최근 N개는
  1 이상의 정수이며 실제 RSS에 있는 항목만 선택합니다. 기간 선택은 날짜로 제한한 공개 API를
  사용하며 선택적 로컬 이력 archive가 있으면 이를 우선합니다. 실행 시간 예산과 동시 실행 제한은
  그대로 유지합니다. 미완료 수동 대상은 자동 재개되지 않습니다.
- 실행 이력의 진단은 safe `RunRecord` projection만 사용해 Archive 실패, 전달, checkpoint, bounded
  error를 표시합니다. 원시 tenant evidence나 secret은 표시하지 않습니다.
- 실행 상세의 **Issues (N)** 목록은 `RunRecord.issues`를 `textContent`로만 렌더링합니다. 각 항목은
  단계, 메시지, 공개 Update ID/제목 또는 digest 주간, 오류 유형, HTTP 상태, trace ID, request ID,
  기록 시각을 보여 줍니다. 서버가 마스킹과 길이 제한을 적용하고 최대 50개만 보관하며, 초과분은
  `issues_dropped`로 알립니다. 수신자는 주소 대신 `recipient #N`으로만 표시합니다.
- Console-managed 구독자는 ETag 보호 `PUT`으로 수정할 수 있지만 배포 구독자는 수정·삭제할 수
  없습니다. 이메일 변경은 모든 배포/관리 구독자와 중복되지 않아야 합니다.
- 배포 cron은 보호된 기본 일정이고 Admin 일정은 추가 항목입니다. 같은 일정 occurrence는
  `automatic_run_active` lease와 마지막 occurrence 기록으로 한 번만 선점합니다.
- Archive 상태 카드는 backend 위치(query와 SAS를 제거한 container URL 또는 파일 경로)와 UI 설정
  여부만 보여 주며 credential은 노출하지 않습니다.
- readiness response는 safe projection만 반환하며 raw ARM/Agent 객체, token, secret, resource ID를
  노출하지 않습니다. Enterprise Bicep의 `ADMIN_READINESS_*` 값이 expected topology의 원본입니다.
- 복합 `ADMIN_READINESS_*` 값은 JSON 또는 Base64 JSON을 허용합니다. Bicep과 CLI deployment는
  Windows/Azure CLI의 quote 제거를 피하도록 Base64 JSON을 사용하며 malformed 값은 빈 inventory로
  fail closed합니다.