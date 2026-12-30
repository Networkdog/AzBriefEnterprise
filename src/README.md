# `src`

[프로젝트 README](../README.md) > `src`

App Service 안에서 도는 애플리케이션 전체입니다. 웹앱과 WebJob이 같은 패키지와 같은 관리 ID를 쓰며,
Foundry에는 모델 호출만 보냅니다.

## 흐름

```text
WebJob ─ scheduler.py ─┐
Admin  ─ admin/router ─┼─ orchestrator.py ─ agent/analyzer.py ─ (수집 → 조사 → 작성 → 검사 → 그림)
API    ─ main.py ──────┘        │
                                ├─ archive/service.py   글을 먼저 저장
                                ├─ delivery.py          언어·범위·역할별 판을 만들어 메일 발송
                                └─ services/checkpoint  마지막에 체크포인트 전진
```

## 구성

| 경로 | 책임 |
|---|---|
| [`main.py`](main.py) | FastAPI 앱. `/health`, `/api/analyze`, Admin·Archive 라우터, 시작 시 서비스 조립 |
| [`scheduler.py`](scheduler.py) | WebJob 진입점. 만기 일정을 lease로 선점하고 실행 하나를 끝낸 뒤 종료 코드를 반환 |
| [`orchestrator.py`](orchestrator.py) | 실행 하나의 전체 과정: 대상 선택, 병렬 분석, 저장, 배달, 체크포인트, 실행 이력과 Issues |
| [`delivery.py`](delivery.py) | 완성된 글을 수신자에 맞춥니다: 번역, 범위 축소, 직무 평가, `alert_level` |
| [`report_html.py`](report_html.py) | 글을 HTML로 바꾸는 유일한 렌더러. 웹과 메일이 `Theme`만 다르게 사용 |
| [`agent/`](agent/README.md) | 업데이트 하나를 해설서로 만드는 파이프라인 |
| [`illustration/`](illustration/README.md) | 해설서의 그림. 장면의 내용 모델, 그리기, PNG 변환 |
| [`services/`](services/README.md), [`rss/`](rss/README.md) | Azure·Microsoft Learn·Blob·피드 접근. 판단 로직 없음 |
| [`email/`](email/README.md) | 다이제스트 구성과 메일 전송 |
| [`archive/`](archive/README.md), [`admin/`](admin/README.md), [`ui/`](ui/README.md) | 화면과 그 API |
| [`i18n/`](i18n/README.md) | 언어 등록부와 화면 문구 |
| [`config.py`](config.py) | 환경 변수 → `Settings`, 자격 증명 생성 |
| [`logging_config.py`](logging_config.py), [`error_logging.py`](error_logging.py) | JSON 로그와 오류 마스킹 |

## 지켜야 할 것

- 글을 Archive에 저장하지 못하면 메일과 체크포인트를 진행하지 않습니다(`ArchiveWriteError`).
- 체크포인트는 앞에서부터 끊기지 않고 끝난 구간까지만 전진합니다.
- `agent/`, `illustration/`, `services/`, `rss/`, `i18n/`은 `ui/`, `admin/`, `archive/`를 import하지 않습니다.
- `services/`, `archive/`, `email/`, `illustration/`, `ui/`는 분석 파이프라인을 import하지 않습니다.
- 에이전트 프레임워크(LangGraph, LangChain)를 다시 들이지 않습니다. 모두
  [`test_architecture_boundaries.py`](../tests/test_architecture_boundaries.py)가 확인합니다.
