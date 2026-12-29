# `src/rss`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `rss`

Microsoft Azure Update feed와 상세 API를 `AzureUpdate` domain model로 정규화합니다. live rolling
feed, 날짜로 제한한 history API, 선택적 local archive, SafeLinks/tracking 제거가 이 경계에 모여 있습니다.

## 파일과 공개 API

[`parser.py`](parser.py)는 다음 기능을 제공합니다.

| API | 용도 |
|---|---|
| `AzureUpdateParser.get_updates()` | live RSS의 최신 항목 |
| `get_updates_since()` | 특정 시점 이후의 항목. 피드가 그보다 늦게 시작하면 API로 보충 |
| `get_updates_by_date_range()` | live feed와 범위 API 또는 local history를 ID로 deduplicate해 기간 필터 |
| `parse_feed()` | 이미 받은 RSS XML을 순수 parsing; 단위 테스트에 적합 |
| `find_update()` / `fetch_update_by_id()` | 단건 update 조회 |
| `fetch_update_detail()` | 본문 전체, 링크, 단계별 시기를 상세 API에서 보강 |
| `clean_url()` | 중첩 SafeLinks unwrap과 tracking query parameter 제거 |
| `AzureUpdate.to_dict()` | Archive와 샘플 파일에 저장하는 dict 생성 |

## 사용 예시

네트워크 없이 XML 문자열을 parsing할 수 있습니다.

```python
from src.rss import AzureUpdateParser

xml = """<rss><channel><item><title>Example</title><link>https://azure.microsoft.com/updates?id=1</link><guid>1</guid></item></channel></rss>"""
updates = AzureUpdateParser().parse_feed(xml)
assert updates[0].title == "Example"
```

live feed 목록은 CLI를 통해 확인합니다.

```powershell
& .\.venv\Scripts\Activate.ps1; python -m scripts.test_local list -n 10
```

## 데이터 의미

- live RSS는 최신 약 200건의 rolling window이므로 오래된 월이 사라지는 것은 정상입니다. 예약 실행은
	`get_updates_since()`를 사용하며, 체크포인트가 피드보다 오래되었으면 날짜 범위로 API를 조회합니다.
- date-range 경로는 `data/azure_updates_history.jsonl`이 있으면 사용하고, 없으면 공개 API를
	`created`와 `modified` 범위로 제한해 100건씩 페이지 조회합니다.
- local history archive는 반복 가능하거나 오프라인인 개발 실행을 위한 선택적 fallback입니다.
- `published_date`는 **지금 내용으로 공지된 날**입니다. preview가 GA로 바뀌거나 지원 종료일이 연기되면 같은 ID와
	`pubDate`를 둔 채 본문만 바뀌므로, 게시 7일 뒤에 바뀐 공지는 수정 시각(`atom:updated`, `modified`)을 씁니다.
	게시일만 보면 이런 소식은 체크포인트 뒤에 숨어 다이제스트에서 빠집니다.
- canonical ID로 live/history 중복을 제거하고 날짜는 timezone-aware UTC로 정규화합니다.
- 상세 API 실패는 RSS 항목 자체를 버리지 않고 짧은 description으로 degrade합니다.

## 불변식

- HTML 정리는 BeautifulSoup의 `html.parser`를 사용하고 `lxml` dependency를 추가하지 않습니다.
- SafeLinks를 재귀적으로 풀되 `view`, `tabs`, fragment 같은 functional URL 요소는 보존합니다.
- malformed RSS entry 하나가 전체 feed parsing을 중단시키지 않습니다.
- 공지 내용은 데이터로만 다루며 에이전트에 대한 지시로 취급하지 않습니다.

## 검증

```powershell
& .\.venv\Scripts\Activate.ps1; python -m pytest tests\test_rss_parser.py tests\test_url_validation.py -o "addopts=" -q
```
