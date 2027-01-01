# `scripts`

[프로젝트 README](../README.md) > `scripts`

개발자와 운영자가 직접 실행하는 도구입니다. 애플리케이션은 이 디렉터리를 import하지 않습니다.

| 도구 | 용도 | 바깥에 미치는 영향 |
|---|---|---|
| [`test_local.py`](test_local.py) | 업데이트 목록, 환경 요약, 해설서 생성, 채점 | Azure 조회와 모델 비용. 필요하면 에이전트를 게시. 메일·Archive·체크포인트는 건드리지 않음 |
| [`preview_web.py`](preview_web.py) | 합성 데이터로 실제 웹앱 실행 | 없음. 임시 디렉터리만 사용 |
| [`preview_email.py`](preview_email.py) | 합성 데이터로 다이제스트 HTML과 새 Outlook에서 열어 볼 `digest.eml` 생성 | 없음 |
| [`preview_outlook.ps1`](preview_outlook.ps1) | 그 HTML을 기존 Outlook과 같은 Word 엔진으로 그려 PDF로 저장. Windows와 Word 필요 | 없음 |
| [`crawl_azure_updates.py`](crawl_azure_updates.py) | 피드에서 사라진 과거 업데이트 수집 | Git에서 제외한 `data/`에 기록 |
| [`export_scene_objects.mjs`](export_scene_objects.mjs), [`build_scene_fonts.py`](build_scene_fonts.py) | [그림](../src/illustration/README.md)의 사물과 글꼴을 원본에서 다시 만듦 | `src/illustration/assets`에 기록 |
| [`package_appservice.py`](package_appservice.py) | 배포 ZIP 생성(리눅스 휠, 실행 비트, 재현 가능) | 로컬 파일만 |
| [`provision_appservice_platform.ps1`](provision_appservice_platform.ps1) | 개발 구독에 공용 기반(VNet, 플랜, 사설 Storage)을 만들고 `deploy.config.json` 작성 | 리소스 생성 |
| [`setup_github_actions.ps1`](setup_github_actions.ps1) | GitHub Actions용 OIDC 관리 ID와 저장소 변수 | 관리 ID와 역할 할당 생성 |

App Service 배포는 [`infra/appservice/Deploy-AppService.ps1`](../infra/appservice/README.md)이 맡습니다.

| 지원 파일 | 내용 |
|---|---|
| [`sample_environment.py`](sample_environment.py) | 가상의 회사 두 곳. 하나는 구독 720개와 리소스 10만 개 |
| [`offline_graph.py`](offline_graph.py) | 그 환경에 KQL을 실행하는 오프라인 Resource Graph |
| [`sample_reports.py`](sample_reports.py), [`samples/`](samples) | 실제 에이전트가 가상 환경을 대상으로 쓴 글. 미리보기와 테스트에 사용 |

## 해설서 확인

```powershell
& .\.venv\Scripts\Activate.ps1
python -m scripts.test_local list -n 20
python -m scripts.test_local analyze --id 568586 582748 --judge
python -m scripts.test_local analyze --from 2026-12-14 --to 2026-12-20 --environment enterprise
```

결과는 `out/reports`에 업데이트별 JSON과 `digest.html`로 남습니다. `--environment retail|enterprise`는
로그인한 테넌트 대신 가상 환경을 조사하므로, 고객 데이터 없이 글과 큰 묶음 표시를 확인할 수 있습니다.

`--judge`는 정확성, 초심자의 이해, 환경 통찰, 그림, 집중도, 조치를 1~5점으로 채점하고 가장 큰 약점을 한
문장으로 적습니다. 같은 모델이 채점하고 실행마다 값이 달라지므로, 점수보다 지적한 문장을 원문과 대조하고
글을 직접 읽어 판단합니다. 지침을 고칠 때는 같은 업데이트 열 건쯤을 앞뒤로 비교합니다.

언어는 따로 100점 만점으로 채점합니다. 문장마다 결함과 무게를 판정하고 1,000자당 벌점을 뺍니다
([기준](../.github/skills/language-naturalness/SKILL.md)). 이미 만든 해설서는 다음과 같이 비교하며, 문장별 지적은
각 폴더의 `language.json`에 남습니다. 모델은 자기가 쓴 글의 결함을 덜 찾으므로, 비교할 때는 `--judge-model`로
더 큰 모델의 배포를 지정하는 편이 좋습니다.

```powershell
python -m scripts.test_local language out/before out/after --judge-model <배포 이름>
```

## 원칙

- 모든 명령은 `.venv`를 활성화한 뒤 실행합니다.
- 일회성 스크립트는 이 디렉터리에 남기지 않습니다.
- `samples/`에는 공개 공지와 가상 환경만 넣습니다. 고객 환경에서 만든 글을 넣지 않습니다.
