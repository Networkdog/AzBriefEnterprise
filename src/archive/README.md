# `src/archive`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `archive`

완성된 해설서를 보관하고 브라우저에서 찾아 읽게 합니다. 분석 한 번이 바뀌지 않는 문서 하나입니다.

| 파일 | 책임 |
|---|---|
| [`models.py`](models.py) | 저장 문서 계약. 스키마 2는 공지와 `UpdateReport`, 스키마 1(이전 형식)은 읽을 때 변환 |
| [`service.py`](service.py) | 저장, 목록, 한 건 읽기 |
| [`page.py`](page.py) | 목록 화면과 서버에서 렌더링한 글 화면 |
| [`router.py`](router.py) | 화면과 JSON·CSV API, 요청별 CSP |
| [`auth.py`](auth.py) | 독자 인가. 관리자는 항상 독자 |

| 경로 | 내용 |
|---|---|
| `GET /archive` | 검색과 필터가 있는 목록 |
| `GET /archive/{id}` | 글 한 편. JavaScript 없이도 읽을 수 있음 |
| `GET /api/archive/analyses` | 커서 방식 목록 |
| `GET /api/archive/analyses/{id}` | 문서 원본 |
| `GET /api/archive/analyses/{id}/resources?q=` | 모든 묶음에서 구독·리소스 이름 검색. `group=G1`이면 그 묶음만 |
| `GET /api/archive/analyses/{id}/resources.csv` | 모든 묶음의 CSV. `group=G1`이면 그 묶음만 |

## 저장 방식

- Blob `entries/<역순 시각>-<uuid>.json`을 `If-None-Match: *`로 한 번만 씁니다. 목록에 필요한 값은 같은
  요청의 메타데이터에 담아 문서와 어긋나지 않게 합니다.
- 묶음마다 리소스 5,000개까지 문서에 담습니다. 더 많으면 `complete=false`로 표시하고 화면에서 알립니다.
  개수와 구독별 분포는 항상 정확한 값입니다.
- 읽을 때 SHA-256과 스키마를 확인합니다.

## 지켜야 할 것

- 구독자의 이름, 이메일, 역할 평가, 번역본, 범위를 줄인 판은 저장하지 않습니다.
- 스키마를 바꾸면 버전을 올리고 이전 버전 변환을 유지합니다. 이미 저장된 문서는 고치지 않습니다.
- CSV 셀이 수식으로 실행되지 않게 앞 글자를 막습니다. 내용은 모두 이스케이프합니다.
- 외부 이미지는 공식 문서 호스트만 CSP에 허용합니다.
- 화면은 메일과 디자인이 같습니다. 색과 크기를 바꿀 때는 `src/ui/assets/archive.css`와 `report_html.EMAIL_STYLES`를 함께
  고칩니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests/test_archive.py tests/test_archive_store.py -o "addopts=" -q
```
