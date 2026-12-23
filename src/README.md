# `src`

[프로젝트 README](../README.md) > `src`

AzBrief Enterprise의 Python application package입니다. 하나의 패키지 안에 **App Service
제어면**과 **Foundry Hosted Agent 분석 런타임**이 함께 있지만, 두 런타임은 서로 다른 process와
identity에서 실행됩니다.

## 진입점과 소유권

| 파일/디렉터리 | 실행 위치 | 책임 |
|---|---|---|
| [`main.py`](main.py) | App Service 웹앱 | FastAPI, `/api/analyze`, `/admin`, `/archive`, service lifespan |
| [`scheduler.py`](scheduler.py) | App Service triggered WebJob | 5분 cadence로 시작해 만기 일정의 내구성 lease를 선점하고 예약 digest를 시작하며 종료 코드 반환 |
| [`orchestrator.py`](orchestrator.py) | 웹앱/WebJob | checkpoint/기간/최근 N/번호/URL 선택, concurrency, digest, watermark |
| [`hosted_agent.py`](hosted_agent.py) | Foundry Hosted Agent | 범위 지정이 가능한 v3 contract 처리, 기존 v2 비범위 요청 호환, `AzureUpdateAnalyzer` 소유 |
| [`agent/`](agent/) | Hosted Agent 중심 | 공통 도메인 모델(`models.py`), LangGraph, Prompt Agent adapter, tools, resilience, evaluation |
| [`admin/`](admin/) | 웹앱 | Easy Auth 기반 관리 콘솔과 run API |
| [`archive/`](archive/) | 웹앱/WebJob | canonical 문서 계약, reader 인가, 검색 API와 browser shell |
| [`email/`](email/) | 웹앱/WebJob | report/digest 렌더링과 Microsoft Graph `sendMail` 직접 전달 |
| [`i18n/`](i18n/) | 공용 | 언어 registry와 fallback |
| [`rss/`](rss/) | 공용 | Azure Update 수집·정규화 |
| [`services/`](services/) | Hosted Agent/제어면 | Azure 및 공개 API data access, 공통 Blob REST 클라이언트, durable checkpoint/archive |
| [`config.py`](config.py) | 공용 | 환경변수를 `Settings`로 검증합니다. 배포 시 `AZBRIEF_SKIP_DOTENV=1`을 지정하면 dotenv와 Pydantic 모두 로컬 `.env`를 읽지 않습니다. |
| [`middleware.py`](middleware.py) | 웹앱 | API key와 bounded in-memory rate limiter |
| [`logging_config.py`](logging_config.py) | 모든 entry point | structlog/stdout/file/Application Insights logging 구성 |
| [`ui/`](ui/README.md) | 웹 화면 | 외부화된 HTML 템플릿(`templates/`), CSS/JS 디자인 자산(`assets/`), CSP 글꼴 정책, 공통 Easy Auth 신원 추출(`ui/auth.py`) |
| [`report_presentation.py`](report_presentation.py) | 웹/이메일 공용 | 개요 내 번호 목록 정규화 및 영향 분석 차원 표시 데이터 변환 |

## 실행 흐름

```text
App Service WebJob -> schedule dispatcher/lease -> scheduler -> orchestrator -> HostedAgentAnalyzer
                                              -> Foundry Hosted Agent
                                              -> evidence specialists (parallel)
                                              -> coordinator / writer / reviewer
                                              -> AzureUpdateAnalyzer
                                              -> AnalysisResult
                   <- canonical archive -> digest customization/email -> checkpoint
```

FastAPI lifespan도 같은 `HostedAgentAnalyzer`, `ArchiveService`, `EmailService`,
`AzureUpdateParser`를 만들어 orchestrator에 등록합니다. 제어면은 `AzureUpdateAnalyzer`나
`langgraph`를 직접 import하지 않습니다.

새 고객 배포의 Job은 기본적으로 Manual이며 자동으로 이 흐름을 시작하지 않습니다.
[고객 배포 가이드](../infra/CUSTOMER_DEPLOYMENT.md)의 인수 검증 후 정기 실행을 활성화합니다.
Hosted v3를 먼저 게시한 뒤 호환되는 제어면을 배포하며, 구독자별 범위 분석 결과는 이메일 전용으로
취급해 공유 canonical Archive에 섞지 않습니다.

## 사용 예시

패키지 import 계약을 확인합니다.

```powershell
& .\.venv\Scripts\Activate.ps1; python -c "import src"
```

FastAPI 제어면을 로컬에서 시작합니다. Hosted Agent 환경 변수가 없으면 lifespan 초기화가
fail closed합니다.

```powershell
& .\.venv\Scripts\Activate.ps1; python -m uvicorn src.main:app --reload
```

예약 실행과 같은 제어 흐름을 강제로 한 번 실행합니다. 배포된 Job은
`SCHEDULE_DISPATCH_ENABLED=true`이므로 만기 일정이 있을 때만 이 경로를 호출합니다.

```powershell
& .\.venv\Scripts\Activate.ps1; python -m src.scheduler
```

## 불변식

- 환경 설정은 `get_settings()`를 통해 읽고 새 setting은 `src/config.py`와 문서/배포 설정을 함께
  연결합니다.
- structlog를 사용하며 웹앱/WebJob은 파일 대신 stdout logging(App Service log stream)을 기본으로 합니다.
- machine-facing 분석 API(`/api/analyze`)는 `API_KEY`를 사용하고, `/admin`과 `/archive`는 EasyAuth allow-list를 사용합니다.
- Archive가 구성된 run은 canonical 문서 저장 뒤에만 digest와 checkpoint를 진행합니다.
- rate limiter의 proxy header 신뢰는 검증된 reverse proxy 뒤에서만 활성화합니다.
- Python 3.10 문법 범위를 지키고 dependency를 `pyproject.toml`과 `requirements.txt`에 동시에
  반영합니다.

## 검증

```powershell
& .\.venv\Scripts\Activate.ps1; python -m pytest tests\test_api.py tests\test_scheduler.py tests\test_orchestrator.py -o "addopts=" -q
```
