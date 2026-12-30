# `tests`

[프로젝트 README](../README.md) > `tests`

Azure와 Foundry를 호출하지 않는 단위 테스트입니다. 가짜 에이전트와 문서 서비스는
[`conftest.py`](conftest.py)에 있습니다.

| 영역 | 파일 |
|---|---|
| 해설서 파이프라인 | `test_documents`, `test_research`, `test_writing`, `test_illustrating`, `test_analyzer`, `test_foundry` |
| 그림 | `test_illustration`: 장면을 모든 언어로 그리고 설명하는지, 넘치는 글자를 알아채는지 |
| 실행과 배달 | `test_orchestrator`, `test_scheduler`, `test_delivery`, `test_checkpoint` |
| 화면과 메일 | `test_report_html`, `test_digest`, `test_archive`, `test_admin*`, `test_previews`, `test_mail_transport` |
| Azure와 문서 접근 | `test_resource_graph`, `test_kql_sanitize`, `test_arm`, `test_learn_document_fetch`, `test_rss_parser`, `test_archive_store` |
| 설정·보안·로그 | `test_config`, `test_enterprise_config`, `test_api`, `test_rate_limiter_proxy`, `test_logging_config`, `test_kt_password_and_storage_readiness` |
| 배포 | `test_appservice_deployment`: 패키지, WebJob, Bicep, 고객 키트, GitHub Actions |
| 구조 | `test_architecture_boundaries`, `test_repository_hygiene`, `test_i18n` |

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests -o "addopts=" -x
```

## 화면 검사

[`browser/check_layout.mjs`](browser/check_layout.mjs)는 목록, 글, Admin, 메일을 다섯 가지 폭으로 열어 가로
넘침, 스크립트 오류, 차단된 리소스, 설명 없는 이미지, 도착 지점이 없는 링크를 찾습니다. 화면은 `out/layout`에
저장하므로 직접 열어 봅니다. Node 22 이상과 Edge 또는 Chrome이 필요합니다.

```powershell
python -m scripts.preview_web                     # 다른 터미널
python -m scripts.preview_email
node tests/browser/check_layout.mjs http://127.0.0.1:8765 out/email-preview/digest.html
```

## 원칙

- 바뀐 동작이 깨졌을 때 실패하는 테스트만 둡니다. 구현을 그대로 옮긴 테스트나 상수 확인은 쓰지 않습니다.
- `get_settings()`는 캐시됩니다. 환경 변수를 바꾸면 캐시를 비웁니다. `conftest`가 개발자 `.env`를 막습니다.
- 가짜 서비스는 실제 서비스의 제약도 흉내 냅니다. 예: `reviewer` 요청에 "JSON"이 없으면 실패합니다.
- 수집 오류는 파일 전체가 검증되지 않았다는 뜻이므로 바로 고칩니다.
- 이 테스트는 실제 권한, 네트워크, 모델 품질을 증명하지 않습니다. 배포 뒤에는 Admin 진단을 실행합니다.
