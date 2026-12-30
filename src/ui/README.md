# `src/ui`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `ui`

Admin, Archive, 로그인 화면의 HTML·CSS·JavaScript와 공용 인증 해석입니다. 화면 코드를 라우터에서 분리합니다.

| 경로 | 책임 |
|---|---|
| [`__init__.py`](__init__.py) | 자산과 템플릿 로더, CSP nonce 치환, 글꼴 정책 |
| [`auth.py`](auth.py) | App Service 인증 헤더 해석, 내장 로그인의 해시와 세션 |
| [`login_page.py`](login_page.py), `templates/login.html`, `assets/login.*` | 내장 로그인 화면 |
| `templates/admin.html`, `assets/admin.*` | Admin 콘솔 |
| `templates/archive.html` | Archive 공통 틀. 본문은 목록 또는 글 |
| `templates/archive_list.html`, `assets/archive.js` | 검색과 필터 |
| `assets/article.js` | 글 화면의 링크 복사와 리소스 검색 |
| `assets/archive.css` | 목록과 글의 스타일. 색 토큰을 메일과 같게 덮어쓰며, `az-*` 클래스는 `report_html.py`가 만듦 |
| `assets/base.*`, `assets/icons.html` | 디자인 토큰, 공통 머리글, 로컬 SVG 아이콘 |

## 지켜야 할 것

- 외부 스크립트, CDN, 웹 글꼴을 쓰지 않습니다. 폐쇄망에서도 떠야 합니다.
- 인라인 `<style>`과 `<script>`에는 요청별 nonce를 붙입니다. `innerHTML`을 쓰지 않습니다.
- `agent/`, `services/`, `rss/`, `i18n/`은 이 패키지를 import하지 않습니다.
- 390px 화면에서 가로로 넘치지 않아야 합니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m scripts.preview_web                 # 합성 데이터, Azure 호출 없음
node tests/browser/check_layout.mjs           # 다섯 가지 폭에서 모든 화면 검사
```
