# `src/agent`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `agent`

Azure Update 하나를 조직의 환경에 맞춘 해설서(`UpdateReport`)로 만듭니다. 순서는 정해져 있고 반복은
조사 에이전트가 도구를 부르는 동안뿐입니다. 조사 결론과 초안은 문제가 있을 때 각각 한 번, 그림은 세 번까지
되돌려 보냅니다.

## 단계

| 단계 | 파일 | 하는 일 |
|---|---|---|
| 1. 수집 | [`documents.py`](documents.py) | 공지 원문, 링크 문서, 그 안의 링크 목록을 가져옵니다. 같은 문서의 변형 URL은 하나로 봅니다 |
| 1. 환경 | [`environment.py`](environment.py) | 리소스 유형별 구성과 큰 구독을 요약합니다. 한 시간 동안 모든 분석이 함께 씁니다 |
| 2. 조사 | [`research.py`](research.py) | `researcher`가 문서를 두 단계까지 골라 읽고, Resource Graph·ARM·비용을 조회합니다. 영향 묶음은 쿼리로 다시 세어 정확한 수와 구독별 분포를 만듭니다. 묶음이 비었거나 대상의 일부만 담으면 `review()`가 되돌려 보냅니다 |
| 3. 작성 | [`writing.py`](writing.py) | 문서 전문과 조사 결과를 `writer`에게 주고 초안을 `UpdateReport`로 바꿉니다. 번역도 여기에 있습니다 |
| 4. 검사 | [`checks.py`](checks.py) | 날짜·수치·이름·링크·분량을 코드로 대조하고, 문장으로 쓴 제목과 주제나 할 일만 적은 소제목(`지원 대상과 조건`, `제약 확인`)을 찾습니다. 문제가 있으면 한 번 다시 쓰게 하고, 남은 것은 지우거나 밝힙니다. 끝까지 문장으로 남은 제목은 `as_title()`이 명사형으로 바꿉니다(`종료됩니다` → `종료됨`) |
| 5. 그림 | [`illustrating.py`](illustrating.py) | `illustrator`가 글에서 그림이 필요한 개념을 고르고 [장면](../illustration/README.md)의 내용을 채웁니다. 인용·이름·숫자·글자 폭은 코드로, 그림 전체의 뜻은 `reviewer`로 대조합니다. 끝까지 틀린 그림은 빼고, 이 단계가 실패하면 그림 없이 발행합니다 |
| 6. 교열 | [`editing.py`](editing.py) | `editor`가 그림 속 문구까지 모든 문장을 판정하고 어색한 문장을 고쳐 씁니다. 구어처럼 코드가 확실히 찾는 표현은 문장 번호로 짚어 줍니다. 코드는 숫자·이름·링크·코드·부정문과 켜짐·꺼짐이 그대로인 수정만 받아들이고 언어 점수를 계산합니다. 번역본도 거치며, 실패하면 고치지 않은 글을 발행합니다 |
| 조립 | [`analyzer.py`](analyzer.py) | 위 단계를 순서대로 실행하는 `UpdateAnalyzer`. 명령 검증과 역할 평가도 맡습니다 |

| 보조 파일 | 책임 |
|---|---|
| [`models.py`](models.py) | 해설서 도메인 모델과 엄격한 JSON 스키마 변환 |
| [`instructions.py`](instructions.py) | 다섯 에이전트의 지침, 언어별 글쓰기·라벨 규칙과 교열 기준 |
| [`definitions.py`](definitions.py) | Foundry에 게시할 정의와 게시본의 차이 비교 |
| [`foundry.py`](foundry.py) | 에이전트 게시와 호출, 도구 호출 반복 |
| [`audience.py`](audience.py), [`scope.py`](scope.py) | 완성된 글을 독자의 범위로 좁힘 |
| [`telemetry.py`](telemetry.py) | Application Insights 추적 |

## 에이전트

| 역할 | 호출 시점 | 출력 |
|---|---|---|
| `researcher` | 업데이트마다 1회(도구 왕복 여러 번) | `ResearchNotes` 스키마 |
| `writer` | 업데이트마다 1~2회, 다른 언어마다 1회 | `Draft` 스키마 |
| `illustrator` | 업데이트마다 1~4회 | `Illustrations` 스키마 |
| `reviewer` | 그림을 출처와 대조할 때, 조치에 명령이 있을 때, 구독자의 직무로 평가할 때 | 요청이 정한 JSON |
| `editor` | 업데이트마다 1회, 다른 언어마다 1회 | `Verdicts` 스키마 |

- 모델, 지침, 도구, 스키마는 에이전트 버전에 들어 있어 요청으로 바꿀 수 없습니다. 앱은 역할을 처음
  부를 때 프로젝트의 최신 버전과 자기 정의를 비교하고, 다르면 새 버전을 게시한 뒤 그 버전을 지정해
  부릅니다. 따로 실행할 게시 절차는 없습니다.
- `reviewer`는 `json_object` 형식입니다. 서비스는 요청 본문에 "JSON"이라는 말이 없으면 400으로
  거절하므로, 새 과제를 추가할 때 반드시 넣습니다.
- 요청은 `store=false`입니다. 도구 왕복 기록은 앱이 직접 이어 붙입니다.

## 바꿀 때

- 글의 방향은 `instructions.py`만 고칩니다. 규칙을 더하기보다 기존 규칙을 다듬습니다.
- 코드로 확인할 수 있는 것은 지침이 아니라 `checks.py`에 둡니다. 뜻이 바뀌지 않는 형식 문제는
  `_tidy()`에서 고치고, 뜻이 걸린 문제는 `find_issues()`가 작성자에게 돌려보냅니다.
- `editor`를 `reviewer`에 합치지 않습니다. `reviewer`는 확신이 없으면 거절하도록 지시받아서, 같은 교열 요청을
  주면 고치는 문장이 줄었습니다.
- `FOUNDRY_WRITING_MODEL_DEPLOYMENT`를 지정하면 `writer`와 `editor`만 그 모델로 게시합니다. 어느 에이전트가 어떤
  배포를 쓰는지는 `definitions.py`의 `model_deployment()`가 정합니다.
- 글과 그림을 한 에이전트에 다시 합치지 않습니다. 작성 지침이 길어지면 관계없는 문장의 품질까지 떨어집니다.
- 그림의 답변 스키마는 `src/illustration/models.py`입니다. 필드 설명이 지침 역할을 하므로, 같은 말을
  `instructions.py`에 다시 쓰지 않습니다. `$ref` 옆에 설명을 붙이면 서비스가 스키마를 거절합니다.
- 도구를 더하려면 `research.py`의 인자 모델과 `RESEARCH_TOOLS`, `ResearchSession`에 추가합니다. 도구
  오류는 예외가 아니라 문장으로 돌려줘야 에이전트가 스스로 고칩니다.
- 쿼리 결과는 앞부분만 모델에 보이지만 전체 행은 세션에 남습니다. 리소스 목록과 개수는 모델이 쓴 값이
  아니라 쿼리에서 가져옵니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests/test_documents.py tests/test_research.py tests/test_writing.py tests/test_illustrating.py tests/test_editing.py tests/test_analyzer.py tests/test_foundry.py -o "addopts=" -q
python -m scripts.test_local analyze --latest 3 --judge
```
