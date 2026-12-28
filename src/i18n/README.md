# `src/i18n`

[프로젝트 README](../../README.ko.md) > [`src`](../README.md) > `i18n`

해설서와 화면이 쓰는 언어를 한곳에 등록합니다. 설정 검증, 화면 문구, 글쓰기 규칙이 같은 언어 코드를 씁니다.

| 경로 | 책임 |
|---|---|
| [`__init__.py`](__init__.py) | `LanguageSpec`, 등록, 코드 정규화(`ko-KR` → `ko`), 대체 순서 |
| [`labels/`](labels/README.md) | 화면과 메일의 언어별 문구 |
| [`../agent/instructions.py`](../agent/instructions.py) | 언어별 글쓰기 규칙(`_LANGUAGE_RULES`) |

`ko`(기본), `en`, `ja`가 등록되어 있습니다. 등록하지 않은 언어도 오류가 나지 않습니다. 글은 일반 규칙으로 쓰고 문구는 대체
언어로 표시합니다.

## 언어 추가

1. `__init__.py`에 `LanguageSpec(code="fr", english_name="French", native_name="Français", fallback="en")`처럼
   등록합니다. `fallback`을 생략하면 없는 문구를 한국어로 표시합니다.
2. 검토할 사람이 있으면 `labels/<code>.py`와 `_LANGUAGE_RULES`에 문구와 규칙을 추가합니다.
3. 단어가 아니라 글자 수로 분량을 재는 언어라면 `src/agent/checks.py`의 `_LENGTHS`에도 추가합니다.

언어 코드 목록을 다른 파일에 다시 적지 않습니다. 코드, 명령어, 리소스 이름은 번역하지 않습니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests/test_i18n.py -o "addopts=" -q
```
