# `src/ui`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `ui`

AzBrief 웹 제어면(`Admin`, `Archive`)의 **디자인·템플릿·클라이언트 자산 및 Easy Auth 신원 추출 계층**입니다.
HTML 문서 구조, CSS 스타일시트, 브라우저 JavaScript를 Python 라우터/도메인 로직과 완전히 분리합니다.

## 구성

| 경로 | 책임 |
|---|---|
| [`__init__.py`](__init__.py) | 시스템 글꼴/CSP 정책(`font-src 'self'`), 공통 아이콘·기본 스타일 상수, `@lru_cache` 자산/템플릿 로더, CSP nonce 치환기(`render_ui_page`) |
| [`auth.py`](auth.py) | App Service Easy Auth(`X-MS-CLIENT-PRINCIPAL*`) 기반 `EasyAuthPrincipal`(`AdminPrincipal`) 파싱 공통 모듈 |
| [`templates/admin.html`](templates/admin.html) | `/admin` 운영 콘솔 HTML 문서 골격 |
| [`templates/archive.html`](templates/archive.html) | `/archive` 정본 분석 아카이브 브라우저 HTML 문서 골격 |
| [`assets/base.css`](assets/base.css) | 공통 디자인 토큰(`:root`), 레이아웃 헤더, 접근성(`focus-visible`, `skip-link`), 반응형 셸 |
| [`assets/base.js`](assets/base.js) | 로컬 Lucide SVG 아이콘 복제(`uiIcon`, `decorateIcons`) |
| [`assets/icons.html`](assets/icons.html) | 원격 스크립트 의존성 없는 인라인 SVG `<template>` 스프라이트 |
| [`assets/admin.css`](assets/admin.css), [`assets/admin.js`](assets/admin.js) | Admin 콘솔 전용 스타일과 상태/실행/스케줄/구독자 관리 스크립트 |
| [`assets/archive.css`](assets/archive.css), [`assets/archive.js`](assets/archive.js) | Archive 검색·상세 마크다운 안전 DOM 렌더러(`innerHTML` 미사용) |

## 아키텍처 불변 조건

- **Admin 진단**: Overview에서 설정 검사와 실연결 결과를 구분합니다. 테스트 메일은 서버가
  `mail_test_available=true`를 반환할 때만 선택할 수 있고, 진단을 시작할 때 선택을 해제합니다.
  트리거와 발송 결과는 별도 행에 표시하고, 새 검사 중에는 이전 결과를 숨깁니다.
- **코어 역참조 금지**: `src/agent/`, `src/rss/`, `src/services/`, `src/i18n/`은 `src/ui/`를 절대 import하지 않습니다 (`tests/test_architecture_boundaries.py`가 AST로 검증).
- **기능 간 결합 금지**: `src/admin/`, `src/archive/`의 `page.py`는 80줄 이하의 얇은 어댑터로 유지하며, 서로의 `auth.py`나 `page.py`를 참조하지 않고 `src/ui/`만 사용합니다.
- **폐쇄망·CSP 호환**: 외부 JS 번들러나 외부 CDN 스크립트/웹폰트를 쓰지 않으며(`font-src 'self'`), 요청별 CSP `nonce`로 인라인 `<style>`/`<script>`를 바인딩합니다.
