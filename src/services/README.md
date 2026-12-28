# `src/services`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `services`

Azure와 Microsoft Learn, 내구 저장소에 접근합니다. 무엇을 조회할지, 결과가 무슨 뜻인지는 정하지 않습니다.

| 파일 | 책임 |
|---|---|
| [`resource_graph.py`](resource_graph.py) | KQL 실행, 1,000행 단위 페이지 처리, 5초당 요청 수 제한, 독자 범위 적용 |
| [`kql.py`](kql.py) | 지원하지 않는 구문을 정리하는 결정론적 KQL 보정 |
| [`arm.py`](arm.py) | ARM REST 읽기(GET만). 허용한 경로 형식만 호출 |
| [`cost_management.py`](cost_management.py) | 구독 하나의 실제 비용 |
| [`microsoft_learn.py`](microsoft_learn.py) | Learn 검색과 공식 문서 본문·링크·이미지 추출. 허용 호스트와 리디렉션을 검사 |
| [`checkpoint.py`](checkpoint.py) | 다이제스트 체크포인트(Blob/파일) |
| [`admin_config.py`](admin_config.py) | Admin 설정 문서와 실제 저장 위치 계산 |
| [`archive.py`](archive.py) | 불변 Archive 문서와 목록용 메타데이터 |
| [`blob_client.py`](blob_client.py) | Entra 토큰과 ETag를 쓰는 공용 Blob REST 클라이언트 |
| [`shared_result.py`](shared_result.py) | 동시에 온 요청이 한 번의 조회 결과를 나눠 쓰게 함 |

## 지켜야 할 것

- Resource Graph 조회는 읽을 수 있는 모든 구독이 대상입니다. `AZBRIEF_SUBSCRIPTION_IDS`가 있을 때만
  그 구독으로 제한합니다. 구독 하나를 전제로 한 코드를 쓰지 않습니다.
- 개수는 `summarize`로 구합니다. 가져온 행의 수를 전체 개수로 쓰지 않습니다.
- Blob 쓰기는 `If-Match` 또는 `If-None-Match: *` 조건을 붙입니다. 체크포인트는 뒤로 가지 않습니다.
- 스토리지 토큰은 검증한 `*.blob.core.windows.net` 주소에만 보냅니다.
- `ARM`에는 GET만 보냅니다. 변경 작업을 하는 도구는 두지 않습니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests/test_resource_graph.py tests/test_arm.py tests/test_learn_document_fetch.py tests/test_checkpoint.py tests/test_archive_store.py -o "addopts=" -q
```
