# `src/email`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `email`

수신자 한 명의 글 묶음을 메일 한 통으로 만들어 보냅니다.

| 파일 | 책임 |
|---|---|
| [`digest.py`](digest.py) | 제목, 목록, 지원 종료까지 남은 날, 전문의 구성과 텍스트 본문 |
| [`../report_html.py`](../report_html.py) | 글, 그림, 리소스 묶음, 조치의 HTML. Archive와 같은 렌더러 |
| [`service.py`](service.py) | 전송 수단 선택과 발송. 메일이 꺼져 있으면 로그만 남김 |
| [`transport.py`](transport.py) | 공용 Logic App 릴레이 또는 Microsoft Graph `sendMail` |
| [`assets/`](assets) | 메일 앱 보정과 좁은 화면용 CSS |

## 구성

1. 목록: **조치가 필요한 업데이트**, **우리 환경과 관련된 업데이트**, **그 밖의 소식**
2. 지원 종료까지 남은 날: 우리 환경에 영향이 있는 것만
3. 전문: 조치가 있거나 환경과 관련 있거나 중요한 글. 최대 12편이며 조치가 있는 글은 모두 싣습니다.
   나머지는 Archive로 연결합니다. 세 건 이하면 모두 싣습니다.

설명을 만들지 못한 업데이트도 목록에 남기고 원문으로 연결합니다.

## 메일 앱 규칙

- 스타일은 요소마다 인라인으로 넣습니다. `<style>`은 없어도 읽을 수 있어야 하는 보정일 뿐입니다.
- 배치는 표로 합니다. Outlook은 `max-width`와 미디어 쿼리를 무시하므로 고정 폭 표로 감쌉니다.
- 한 행의 일부 칸만 `display:block`으로 바꾸지 않습니다. 한글이 한 글자씩 꺾입니다. 행 전체를 바꿉니다.
- SVG와 원격 글꼴을 쓰지 않습니다. 이미지는 공식 문서 호스트의 PNG·JPEG·GIF만 넣고 대체 텍스트를 답니다.
- 링크는 `safe_link()`를 거칩니다. 큰 묶음은 구독 다섯 개까지만 싣고 Archive로 연결합니다.
- 본문이 너무 길면 Gmail이 잘라 냅니다. 합성 예제 기준 약 74KB입니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests/test_digest.py tests/test_report_html.py tests/test_mail_transport.py -o "addopts=" -q
python -m scripts.preview_email        # out/email-preview, 발송하지 않음
```
