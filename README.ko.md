<div align="center">

# AzBrief Enterprise

[English](README.md) | **한국어**

**Azure 업데이트를 실제 환경에 맞게 분석해 받은 편지함으로 전달합니다.**

[![Python](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Microsoft Foundry](https://img.shields.io/badge/Microsoft_Foundry-Hosted_Agent-0078D4.svg?style=flat&logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/azure/foundry/agents/concepts/hosted-agents)
[![LangGraph](https://img.shields.io/badge/LangGraph-agent-blue.svg?style=flat)](https://github.com/langchain-ai/langgraph)
[![App Service](https://img.shields.io/badge/App_Service-web%20app%20%2B%20WebJob-0078D4.svg?style=flat&logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/azure/app-service/)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

App Service WebJob (cron) → Microsoft Foundry Hosted Agent → Microsoft Graph `sendMail`
· App Service 웹앱 제어면 + `/admin` + `/archive` · 공용 Plan·Storage·Key Vault·Foundry 재사용

한 번에 배포: [`scripts/deploy_appservice.ps1`](scripts/deploy_appservice.ps1) ([자세히](#배포))

</div>

---

> **Standard 에디션을 찾고 계신가요?** Automation Runbook 배포는
> [Networkdog/AzBrief](https://github.com/Networkdog/AzBrief)에 있습니다. Standard와
> Enterprise는 같은 AzBrief 제품의 두 에디션이며, 동일한 미션과 분석 코어를 공유합니다.

<!-- TABLE OF CONTENTS -->
<details>
<summary>목차</summary>

- [제품 정체성](#제품-정체성)
- [AzBrief Enterprise가 필요한 이유](#azbrief-enterprise가-필요한-이유)
- [제공 기능](#제공-기능)
- [아키텍처](#아키텍처)
- [엔드투엔드 동작](#엔드투엔드-동작)
- [빠른 시작](#빠른-시작)
- [배포](#배포)
  - [한 번에 배포](#한-번에-배포)
  - [지속적 배포 (GitHub Actions)](#지속적-배포-github-actions)
  - [네트워크와 접근 제어](#네트워크와-접근-제어-kt-및-엔터프라이즈-프로필)
  - [Microsoft Graph 직접 메일 발송](#microsoft-graph-직접-메일-발송)
  - [배포 후 단계](#배포-후-단계)
  - [예약 실행 운영](#예약-실행-운영)
- [멀티 에이전트 파이프라인](#멀티-에이전트-파이프라인)
- [관리자 콘솔](#관리자-콘솔)
- [분석 아카이브](#분석-아카이브)
- [웹 미리보기](#웹-미리보기)
- [분석 동작 방식](#분석-동작-방식)
- [구독자별 보고서](#구독자별-보고서)
- [구성](#구성)
- [API](#api)
- [개발](#개발)
- [프로젝트 구조](#프로젝트-구조)
- [디렉터리 가이드](#디렉터리-가이드)
- [기술 스택](#기술-스택)
- [문제 해결](#문제-해결)
- [라이선스](#라이선스)

</details>

## 제품 정체성

AzBrief Enterprise는 [AzBrief](https://github.com/Networkdog/AzBrief)의 Enterprise 에디션이며,
목적이 다른 별도 제품이 아닙니다. 두 에디션은 같은 분석 코어와 제품 정체성을 공유합니다.
이 저장소는 그 기반에 거버넌스가 적용된 Microsoft Foundry 런타임, 프라이빗 네트워킹,
내구성 상태 저장소와 엔터프라이즈 운영 기능을 더합니다.

### 개요

AzBrief는 Azure 관리자를 위한 **Azure Update Intelligence Agent**입니다. Azure 업데이트를
수집하고 테넌트의 실제 리소스와 연계해 각 업데이트의 중요성, 영향도, 직무 연관성을 독립적으로
평가합니다. 그 결과를 근거와 구체적인 조치가 포함된 역할별 일일 digest로 만듭니다.

### 미션

**일반적인 Azure 공지를 현재 환경에 어떤 의미가 있으며 담당 운영자가 다음에 무엇을 해야
하는지로 변환합니다.** AzBrief는 Azure가 바뀌었다는 사실을 아는 단계와 적시에 근거 있는 운영
결정을 내리는 단계 사이의 간극을 메웁니다.

### 제품 방향

| 원칙 | 방향 |
|---|---|
| **일반 요약보다 환경 우선** | 테넌트의 실제 리소스, 구성, 상태, 정책, 비용, 지역 가용성을 근거로 결론을 내립니다 |
| **알림보다 조치 우선** | 변경 설명을 넘어 범위가 명확한 절차, 명령, 기한, 위험 경고를 제공합니다 |
| **암묵적 필터링 없는 전체 범위** | 수집한 모든 업데이트를 분석해 근거 수집 전에 은퇴, 보안 위험, 도입 기회를 버리지 않습니다 |
| **하나의 업데이트, 여러 책임** | 동일한 근거를 인프라, 보안, 아키텍처 등 각 담당자의 역할과 언어에 맞게 조정합니다 |
| **자율성보다 신뢰 우선** | 근거를 추적할 수 있게 하고 실행 가능한 조치를 검증하며, 신원·권한·모델 기능이 불명확하면 fail closed합니다 |
| **설계 단계부터 적용한 엔터프라이즈 거버넌스** | Entra 전용 접근, 관리되는 Prompt Agent, 기본 프라이빗 네트워킹, 관측성, 복구 가능한 상태로 같은 인텔리전스 미션을 수행합니다 |

### 목표

- 많은 Azure 업데이트 피드를 매일 읽고 분류하는 작업을 줄입니다.
- 추론에만 의존하지 않고 테넌트 근거에서 영향을 받는 리소스, 위험, 기회를 식별합니다.
- 서비스, 보안, 비용, 거버넌스 문제를 피할 수 있도록 안전하고 구체적인 다음 조치를 제때
  전달합니다.
- 핵심 조사를 중복하지 않으면서 각 이해관계자의 역할에 맞는 브리핑을 제공합니다.
- 관련성, 실행 가능성, 언어 품질을 낮추지 않고 기존 AzBrief 경험을 규제 환경까지 확장합니다.

### 비전

Azure 변경 인텔리전스를 일상적인 운영 역량으로 정착시킵니다. 모든 Azure 팀이 하루를 시작할
때 **무엇이 바뀌었고, 어디에 영향을 주며, 왜 중요하고, 다음에 무엇을 해야 하는지**를 자기
환경에 맞게 알 수 있어야 합니다. 이 미래에서 Azure 업데이트는 읽어야 할 공지 하나가 아니라,
담당자가 바로 활용할 수 있는 근거 기반 의사결정 정보입니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## AzBrief Enterprise가 필요한 이유

Azure는 매주 수십 건의 업데이트를 게시합니다. 새 기능, 서비스 은퇴, 보안 패치, 가격 변경은
각각 운영 환경에 영향을 줄 수 있지만, 이를 모두 따라가기는 어렵습니다.

- **많은 양.** 매년 수백 건의 업데이트가 나오지만 그중 실제로 관련 있는 항목은 일부뿐입니다.
  이를 찾으려면 매일 피드를 읽어야 합니다.
- **맥락 부족.** Azure는 *무엇이* 바뀌었는지는 알려 주지만, *내 리소스 중 무엇이 영향을
  받는지*, *어떤 조치를 해야 하는지*까지 알려 주지는 않습니다.
- **하나의 설명으로 모두를 만족시킬 수 없음.** 인프라 엔지니어에게는 마이그레이션 단계가,
  보안 담당자에게는 규정 준수 영향이 필요합니다. 같은 공지라도 필요한 관점은 다릅니다.

AzBrief는 Azure 업데이트를 수집하고 Resource Graph를 통해 테넌트의 실제 리소스와 대조합니다.
각 항목을 중요성, 영향도, 직무 연관성으로 분류하고 CLI 명령, 절차, 기한이 포함된 통합 일일
digest를 팀 구성원의 받은 편지함으로 전달합니다.

**Enterprise** 에디션은 이 분석에 규제 환경에 필요한 기능을 더합니다.

| | |
|---|---|
| **거버넌스가 적용된 전문가 팀** | 하나의 Foundry Hosted Agent가 전체 LangGraph 런타임을 소유하고, 서로 다른 다섯 Prompt Agent가 조정, Resource Graph, Azure API, 보고서 작성, 품질 검토 전문성을 제공합니다 |
| **모델 API 키 없음** | Foundry는 Entra 전용(`disableLocalAuth`)으로 동작하며 상태 계정도 Entra 전용입니다. 웹앱의 `/api/analyze` 접근은 Key Vault에 보관한 범위 제한 제어면 키를 사용합니다 |
| **공용 플랫폼 재사용** | 웹앱과 WebJob은 **이미 있는** App Service Plan에 올라가고 기존 Storage Account, Key Vault, Foundry 프로젝트를 사용합니다. 템플릿은 identity, 사이트, 단일 private Blob container(`azbrief`), 최소 권한 역할 할당만 추가합니다 |
| **관리형 분석 컴퓨트** | Foundry가 세션마다 격리된 Hosted Agent sandbox를 프로비저닝하고 endpoint, 수명 주기, 확장, 신원, 관측성을 관리합니다 |
| **관리자 콘솔** | 명시적인 principal 허용 목록과 Entra ID 로그인을 적용한 `/admin`에서 실행 시작, 구성 확인, 실행 이력 검토가 가능합니다 |
| **분석 아카이브** | `/archive`가 canonical 분석의 모든 버전을 private Blob Storage(`entries/*`)에 보존하고, 구독자 PII를 저장하지 않으면서 인증된 검색, 필터, 딥링크, 감사 출처를 제공합니다 |
| **내구성 체크포인트** | "분석 완료 시점" watermark(`state/checkpoint.json`)를 실행 완료 후에만 앞으로 이동시키므로 중단된 실행은 업데이트를 건너뛰지 않고 같은 구간을 반복합니다 |

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 제공 기능

- **모든 업데이트 분석** — 사전 필터링 없이 모든 업데이트를 전체 분석합니다.
- **3축 평가** — 각 업데이트를 서로 독립적인 세 축으로 평가합니다.
  - **중요성(Importance)** — Azure 생태계에서 업데이트 자체가 지니는 중요도
  - **영향도(Impact)** — Resource Graph 조회를 바탕으로 실제 리소스에 미치는 영향
  - **직무 연관성(Job relevance)** — 구독자의 구체적인 역할과의 연관성
- **종류별 환경 연관성** — 기능 변경·은퇴는 적용 여부, 필요한 조치, 공식 기한을 설명합니다.
  새 기능·서비스는 확인된 업무·워크로드나 요구에 주는 가치, 도입 조건과 대가를 설명하며
  평가 작업은 선택 사항입니다. 리소스 미보유만으로 무관함이나 SDK·코드 미사용을 단정하지
  않습니다. 중요한 근거 부족은 명시하고 가정한 활용 사례를 실제 도입 계획으로 꾸미지 않습니다.
  영향 리소스가 없어도 구독자의 역할·관심 서비스를 평가합니다. Archive, 단건·digest 이메일,
  평가 출력은 **환경 연관성**(`Environment Relevance` / `環境との関連性`) 제목을 공유하며,
  기존 `relevance_evidence` 필드와 불변 Archive 원본은 유지합니다. 생성 지침은 Hosted 코드와
  관련 Prompt Agent 버전을 배포한 뒤 새 분석부터 적용됩니다. 제어면 배포는 표시 제목만 바꾸며
  과거 보고서 본문을 고치지 않습니다.
- **테넌트 전체 연계** — 접근 가능한 모든 구독을 대상으로 Resource Graph를 조회합니다.
- **문서에서 검증한 명령** — 업데이트가 가리키는 Learn 페이지를 가져와 `<pre>` 명령 블록을
  본문과 별도로 추출합니다. 실제 `az`/PowerShell 명령이 컨텍스트 예산에서 사라져 단순히
  "Portal에서 확인"하라는 문구로 약화되지 않습니다.
- **세 차례 검증하는 조치 항목** — 독자가 운영 환경에서 그대로 실행할 수 있는 보고서 부분은
  조치 항목뿐이므로 세 단계 안전 gate를 통과합니다. 결정론적 정적 gate는 rollback 없는 파괴적
  명령, 무인 `--yes`/`--force`, 미해결 `<placeholder>`, 근거에 없는 리소스 이름, 조작된 기한을
  검사합니다. 같은 근거를 사용한 독립적인 적대적 LLM 교차 검증과 정책 gate가 이어지며, 실패한
  항목에서는 **명령을 제거**합니다. 각 항목에는 검증 완료 / 주의 필요 / 실행 보류 / 교차 검증
  미수행 badge가 붙습니다. 상태를 변경하지 않는 평가는 `advisory_review`로 검토하므로 CLI나
  rollback이 필수가 아닙니다. go/no-go 확인이 불완전하면 `caution`이 될 수 있지만 명령이 없다는
  이유만으로 차단되지는 않습니다. 명령과 상태를 바꾸는 Portal 절차는 계속 fail closed합니다.
- **편집형 이메일 레이아웃** — 옅은 중성 바탕과 흰 지면에 잉크색 `#182b32`, 청록색 `#08746b`를
  사용하며, 짙은 남색 제목 패널이나 둥근 그림자 카드는 쓰지 않습니다. 단건과 digest 상세는
  제목, 핵심 요약, 독립적인 3축 평가, 2열 운영 정보를 공유합니다. Digest는 분석 완료 항목의
  높음/보통/낮음 집계와 건너뜀을 분리하고 전달받은 모든 항목을 남깁니다. 번호가 있는 목차의
  제목은 자르지 않으며 상세 이동·목차 복귀 링크를 제공합니다. 비례를 지킨 8px 막대와 색면 위의
  48px 건수는 분석 완료 항목만 시각화합니다. 36px 발행물 이름, 별도 번호 열을 가진 17px 목차 제목,
  전체 폭 청록색 장 구분대로 위계를 나눕니다. 데스크톱 본문은 제목 24%·내용 76% 그리드와 21px
  섹션 제목·핵심 문장을 사용하고, 좁은 화면과 CSS 제거 상태에서는 세로로 쌓습니다.
  Inline-only/MSO에서는 전체 너비 제목 아래
  평가축 이름과 값을 놓고, media query 지원 데스크톱에서는 제목과 3축을 나란히 표시합니다.
  모바일에서는 평가 축 이름을
  표시하고 리소스 필드를 쌓되 사유·그룹·Portal 식별 정보를 유지합니다. 본문은 13px를 유지하고
  36px·48px 표시 단계를 별도로 사용합니다. 이메일 글꼴은
  `'Apple SD Gothic Neo', 'Malgun Gothic', 'Dotum', Arial, Helvetica, sans-serif` 순서로 적용하고
  코드 블록은 기존 고정폭 글꼴을 유지합니다. 등급·검증 배지, 핵심 요약, concept box,
  추가 확인에는 공통 4px 세로 강조선을 사용합니다. 상태 텍스트와 기존 색상은 보존하고 중성
  구분선은 얇게 유지합니다.
  640px inline/MSO 기본 너비는 media query 지원 시 화면 800px에서 760px, 1100px에서 900px로
  확장됩니다. 공식 Microsoft Learn 문서에 설명이 있는 PNG/JPEG/GIF가 있으면 단건 보고서에
  원문 링크·대체 텍스트·캡션을 갖춘 스크린샷을 최대 2개 표시할 수 있습니다. Digest는 업데이트당
  1개, 전체 4개로 제한합니다. 렌더러는 Microsoft 외 호스트, 지원하지 않는 형식, 자격 증명·포트,
  HTTPS가 아닌 주소를 거부합니다. 이 시각 자료는 전달 전용이라 불변 Archive v1에 저장하지 않으며,
  메일 client가 원격 이미지를 차단해도 전체 텍스트 보고서는 그대로 읽을 수 있습니다. 렌더링
  불변식은 [src/email/README.md](src/email/README.md)를 참고하십시오.
- **역할 기반 보고서** — 같은 업데이트를 구독자의 역할에 맞는 관점으로 제공합니다.
- **다국어** — 플러그형 registry에서 구독자별 언어를 선택합니다. 한국어, 영어, 일본어는
  엄선된 style guide를 제공하며, 다른 언어도 fallback label과 생성된 style guide로 렌더링합니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 아키텍처

```
App Service triggered WebJob  ──  5분마다, python -m src.scheduler (lease로 보호되는 디스패처)
  │
  ├─ Azure Update RSS ──────── digest 처리 구간 선택
  ├─ Hosted Agent endpoint ─── 업데이트마다 전체 분석 한 번 수행
  ├─ Storage blob (azbrief) ── 불변 분석 아카이브(entries/*) 저장 후 정방향 전용 체크포인트(state/*) 기록
  └─ Microsoft Graph ───────── 구독자별 이메일 (Managed Identity POST /v1.0/users/{sender}/sendMail)

Microsoft Foundry Hosted Agent  ──  hosted_agent_main.py → src/hosted_agent.py
  ├─ LangGraph ──────────────── Plan → Execute → Evaluate → Report
  ├─ Prompt Agents ──────────── coordinator / Resource Graph / Azure API / report / quality
  ├─ Microsoft Learn MCP ────── 기본 공식 문서 출처
  ├─ Web Search ─────────────── 최신 공개 근거 보완
  ├─ Resource Graph + Cost/Advisor/Health/Policy/Region/Billing 근거 도구
  └─ 구독자 맞춤화

App Service 웹앱 (Linux, Python)  ──  제어면 코드와 신원
  ├─ /admin ─────────────────  Entra ID 로그인(Easy Auth) + principal 허용 목록
  ├─ /archive ──────────────── canonical 분석 browser + reader 허용 목록
  └─ /api/analyze ──────────── 단건 업데이트 분석 API (X-API-Key)
```

WebJob과 웹앱은 **하나의 zip 패키지**로 배포되며 같은 managed identity로 같은 제어면 코드를
실행합니다. 피드 선택, canonical archive 영속화, 체크포인트, 이메일 전달, Admin, API를
담당하며 `AzureUpdateAnalyzer`를 만들거나 `langgraph`를 로드하지 않습니다. 둘 다
`HostedAgentAnalyzer`를 사용하며 Hosted Agent endpoint가 구성되지 않으면 fail closed합니다.

AzBrief의 분석 런타임은 **Foundry Hosted Agent**입니다. 소스는 `azure.yaml`에서 직접 배포하고,
Foundry가 이미지를 빌드해 전용 endpoint와 Entra identity를 가진 불변 버전을 생성합니다. Hosted
Agent는 프로젝트 범위 Responses API를 통해 서로 다른 다섯 개의 영속 Prompt Agent를 조정합니다.
Resource Graph와 Azure API 전문가가 병렬로 상호 보완적인 근거를 수집하고, Coordinator가 남은
작업을 계획하며, Report Writer가 브리핑을 작성하고, 독립적인 Quality Reviewer가 근거 완전성과
조치 안전성을 검증합니다. Azure 근거 도구는 Hosted Agent identity로 실행됩니다. KQL 스키마 탐색
캐시는 세션 동안 유지되는 `$HOME/.azbrief` 디렉터리를 사용합니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 엔드투엔드 동작

AzBrief Enterprise는 **제어면(control plane)** 과 **분석 런타임(analysis runtime)** 을
의도적으로 분리합니다. App Service 웹앱과 triggered WebJob은 어떤 업데이트를 언제 처리하고
누구에게 전달할지 결정합니다. Microsoft Foundry Hosted Agent는 업데이트 한 건의 조사,
테넌트 영향 평가, 보고서 생성, 구독자 맞춤화를 담당합니다.

| 경계 | 소유하는 상태와 동작 | 소유하지 않는 것 |
|---|---|---|
| Triggered WebJob (`src.scheduler`) | 예약 프로세스의 수명과 성공/실패 종료 코드 | LangGraph, Prompt Agent, 분석 도구 |
| Orchestrator (`src.orchestrator`) | RSS 처리 구간, 동시성, 실행 기록, digest 조립, 체크포인트 | 개별 업데이트의 분석 판단 |
| Archive (`src.archive`, `src.services.archive`) | 공용 원본 문서, 불변 버전, 목록 metadata, Entra reader API/UI | 구독자별 맞춤본과 이메일 주소 |
| Hosted proxy (`src.agent.hosted_client`) | 버전이 지정된 요청/응답 계약과 원격 호출 제한 시간 | 로컬 분석 대체 경로 |
| Hosted Agent (`src.hosted_agent`) | 계약 검증, 분석기 수명, 분석/맞춤화 작업 분기 | 스케줄, digest 체크포인트, 이메일 전송 |
| Analyzer (`src.agent.analyzer`) | 조사 계획, 도구 실행, 근거 완전성 평가, 보고서, 안전 검증 | 수신자별 전송 결과와 처리 구간 commit |

### 한 번의 예약 실행

```mermaid
sequenceDiagram
  autonumber
  participant Job as App Service WebJob
  participant CP as Orchestrator
  participant RSS as Azure Update RSS
  participant HA as Foundry Hosted Agent
  participant PA as Prompt Agents and tools
  participant Archive as Archive blob (azbrief/entries/*)
  participant Mail as Microsoft Graph sendMail
  participant State as Checkpoint blob (azbrief/state/*)

  Job->>CP: execute_run(run_id)
  CP->>State: 마지막 안전 watermark 조회
  CP->>RSS: 최근 업데이트 조회
  RSS-->>CP: AzureUpdate 목록
  CP->>CP: published_date 기준 필터링 후 오래된 순서로 정렬
  loop 최대 MAX_CONCURRENT_ANALYSES
    CP->>HA: analyze_update(versioned request)
    HA->>PA: Resource Graph + Azure API evidence (parallel)
    HA->>PA: coordinate, execute, evaluate, write, quality-review
    PA-->>HA: 근거가 포함된 AnalysisResult
    HA-->>CP: versioned completed response
    CP->>Archive: canonical AnalysisResult를 불변 문서로 저장
  end
  CP->>HA: 구독자마다 customize_for_subscriber
  HA-->>CP: 역할과 언어에 맞춘 결과
  CP->>Mail: 구독자별 digest 전송
  CP->>State: 연속 완료 구간의 watermark만 전진
  CP-->>Job: completed 또는 failed
```

1. `python -m src.scheduler`가 `HostedAgentAnalyzer`, `EmailService`,
  `AzureUpdateParser`를 만들고 하나의 `RunRecord`를 시작합니다. 실행이 `completed`이면
  scheduler는 프로세스 코드 `0`, 그렇지 않으면 `1`로 종료합니다.
2. Orchestrator는 명시적인 `since` 값이 있으면 이를 사용합니다. 없으면 checkpoint blob,
  로컬 개발용 checkpoint file, 현재 시각에서 24시간 전 순서로 시작점을 선택합니다.
  Checkpoint를 읽지 못해도 실행은 계속되므로 작업이 반복될 수는 있지만 업데이트가 조용히
  누락되지는 않습니다.
3. RSS 항목 중 시작점보다 새 항목만 남기고 `published_date` 오름차순으로 정렬합니다.
  완료 순서가 뒤섞여도 이 순서를 기준으로 안전한 checkpoint를 계산합니다.
4. 업데이트는 `MAX_CONCURRENT_ANALYSES` semaphore 안에서 병렬 처리합니다. 각 작업을 시작하기
  전에 `RUN_TIME_BUDGET_S`와 지금까지 관측한 가장 느린 분석 시간을 비교합니다. 남은 시간이
  부족하면 새 분석을 시작하지 않고 해당 항목을 `deferred`로 남겨 다음 실행으로 넘깁니다.
5. 단건 실패는 다른 업데이트와 격리합니다. 영구적으로 실패하는 한 항목이 checkpoint를
  계속 붙잡지 않도록 실패 항목도 처리 완료로 간주합니다. 다만 연속 실패가 3건에 이르면 새
  원격 분석을 중단하며, 아직 시작하지 않은 항목은 watermark 뒤에 남습니다.
6. Hosted 결과는 구독자 맞춤화 전에 private `azbrief` container(`entries/*`)의 불변 문서로 저장합니다. Archive가
  구성된 환경에서 저장에 실패하면 해당 항목은 watermark 완료로 표시되지 않으며 digest와
  checkpoint도 중단됩니다. 따라서 처리 구간이 archive보다 앞서갈 수 없습니다.
7. 저장된 결과를 하나의 digest 후보 목록으로 모읍니다. 기본 digest는 관련성과 관계없이
  분석한 모든 업데이트를 보여 주며, `should_notify`는 관련 항목 수와 badge 계산에 사용합니다.
  이메일의 공용 canonical 분석 링크는 맞춤화 전에 저장한 문서를 가리킵니다.
8. 구독자가 있으면 같은 근거 기반 결과를 Hosted Agent에 다시 보내 역할과 언어에 맞게 병렬
  맞춤화합니다. 개별 맞춤화가 실패하면 원본 분석을 사용하고, 한 이메일의 실패는 다른
  구독자의 전송을 막지 않습니다. 한 명 이상에게 전달되면 `email_sent`는 true입니다.

### 완료 상태의 정확한 의미

`RunRecord.status == "completed"`는 orchestration 함수가 끝까지 실행됐다는 뜻이며, 모든 단건
분석과 이메일이 성공했다는 뜻은 아닙니다. Scheduler의 프로세스 종료 코드도 이 status만
기준으로 결정하므로 운영 검증에서는 다음 필드를 함께 확인해야 합니다.

| 필드 | 의미 |
|---|---|
| `analyzed` | Hosted Agent가 유효한 결과를 반환한 항목 수 |
| `archived` | canonical 분석 문서가 내구성 저장소에 기록된 항목 수 |
| `archive_failed` | 분석은 끝났지만 archive 저장에 실패해 전체 실행이 fail closed된 항목 수 |
| `failed` | 격리된 단건 실패 수. 영구적인 checkpoint 고정을 막기 위해 실패 항목도 처리된 것으로 간주합니다 |
| `deferred` | 실행 시간 예산 때문에 시작하지 않고 다음 window로 넘긴 항목 수 |
| `pending` | 연속 완료 prefix 뒤에 남아 checkpoint가 아직 포함하지 못한 항목 수 |
| `email_sent` | 구독자가 없을 때 기본 digest가 전송됐는지, 구독자가 있을 때 한 명 이상에게 전달됐는지 여부 |
| `checkpoint_committed` | 계산한 watermark가 durable store에서 실제로 전진했는지 여부 |
| `issues` | 어느 단계에서 무엇이 실패했는지 설명하는 마스킹된 진단 최대 50개(아래 참조) |
| `issues_dropped` | 50개 상한을 넘어 생략된 진단 수 |

드라이런이 아닌 실행이 끝까지 진행됐더라도 실패·대기·연기 항목이 남았거나, 연속 실패로
분석을 멈췄거나, 요청한 digest를 전달하지 못했다면 `partial`로 끝납니다. Scheduler는
`partial`을 `failed`와 같이 프로세스 종료 코드 `1`로 처리합니다. `error`는 카운트 요약 뒤에
첫 번째 진단을 붙입니다. 예: `...; first issue: [analysis] 123456: Hosted Agent request failed: HTTP 424 (...)`.

현재 checkpoint는 **분석 window의 처리 상태**를 추적하며 delivery queue가 아닙니다. Archive
저장 실패는 digest와 checkpoint를 모두 막지만 digest 전송 실패는 별개입니다. 따라서 digest
전송이 실패해 `email_sent=false`여도 분석된 연속 prefix는 commit될 수 있고, 다음 예약 실행은
이메일만 재시도하지 않습니다. 더 강한 전달 보장이 필요하면 별도의 outbox 또는 delivery
checkpoint가 필요합니다. 운영 경보는 `completed` 하나가 아니라 위 카운터와 전송 로그를 함께
사용해야 합니다.

### 실행 진단과 로그

실행마다 문제의 구체적인 원인을 `RunRecord.issues`에 기록하므로 `partial`과 `failed`가 원인
없는 표시로 남지 않습니다. 진단 항목에는 `stage`(`selection`, `analysis`, `deferred`, `halted`,
`archive`, `digest`, `delivery`, `checkpoint`, `run`), `message`, 영향받은 공개
`update_id`/`update_title` 또는 digest `week_range`, `error_type`, `status_code`, Hosted
`trace_id`, 서비스 `request_id`, 기록 시각(UTC)이 들어갑니다. 메시지는 로그와 같은 마스킹을
거치며(이메일 주소, 자격 증명, token, URL query string) 길이도 제한합니다(메시지 500자, 실행당
50개). 수신자는 주소 대신 `the default recipient` 또는 `recipient #N`으로만 표시하고, 원시
tenant evidence나 보고서 본문은 진단에 복사하지 않습니다.

Hosted Agent proxy는 실패한 Responses 호출의 안전한 서비스 오류 코드와 `apim-request-id` header를
보존하지만(`Hosted Agent request failed: HTTP 403 (PermissionDenied)`) 서비스의 자유 텍스트
메시지는 버립니다. `EmailService.last_delivery_error`는 마지막 digest 전송의 transport 실패 유형,
메시지, HTTP 상태를 제공하며 예상하지 못한 예외는 유형만 남깁니다.

같은 실행은 구조화 JSON 로그에서 `run_id`로 추적할 수 있습니다.

| 이벤트 | 수준 | 의미 |
|---|---|---|
| `orchestrator_run_started` / `orchestrator_targets_selected` / `orchestrator_run_empty` | INFO | 실행 옵션, 확정된 대상 window와 개수, 또는 빈 window |
| `orchestrator_update_started` / `orchestrator_update_analyzed` / `orchestrator_update_archived` | INFO | 업데이트별 진행 상황과 경과 시간 |
| `orchestrator_update_deferred` | INFO | 실행 시간 예산이 부족해 다음 실행으로 넘긴 업데이트 |
| `orchestrator_update_failed` / `orchestrator_analysis_halted` | WARNING | 격리된 분석 실패 또는 연속 실패로 인한 중단 |
| `orchestrator_archive_failed` | ERROR | Archive 저장 실패로 전달과 checkpoint를 보류함 |
| `orchestrator_digest_started` / `orchestrator_digest_skipped` / `orchestrator_weekly_digest_complete` | INFO | 주간별 digest 생성과 전달 |
| `orchestrator_recipient_not_delivered` / `orchestrator_recipient_delivery_failed` / `orchestrator_digest_partial` / `orchestrator_digest_failed` | WARNING | 익명화된 수신자에 대한 전달 거부 또는 실패 |
| `checkpoint_read_failed` / `checkpoint_commit_failed` / `checkpoint_not_advanced` / `checkpoint_committed` | WARNING/INFO | Durable watermark 읽기와 commit 결과 |
| `orchestrator_run_complete` / `orchestrator_run_failed` | INFO/ERROR | 최종 카운터, 상태, 오류, 진단 수 |
| `hosted_agent_http_response` / `foundry_hosted_analysis_failed` | INFO/WARNING | Hosted Agent HTTP 상태, `apim-request-id`, 시도 횟수, 실패 유형 |

### 단건 Hosted Agent 호출

웹앱과 WebJob은 도메인 객체를 그대로 직렬화하지 않습니다.
`src.agent.hosted_contract`의 Pydantic 모델이 업데이트, 작업 종류, 계약 버전, trace ID, 결과를
정의합니다. Proxy는 이 내부 계약을 Foundry Responses 요청의 입력 텍스트로 넣고 `store=false`로
호출합니다. 응답은 다음 순서로 검증합니다.

1. Responses API HTTP 요청의 성공 여부를 확인합니다. 분석 요청의 일시적인 HTTP 또는 네트워크
  오류는 지수 backoff로 최대 세 번 시도합니다. 구독자 맞춤화는 overload 증폭을 피하기 위해
  한 번만 시도합니다.
2. 출력 텍스트를 `HostedAgentResponse`로 파싱합니다.
3. 요청과 응답의 trace ID와 operation이 각각 일치하는지 확인합니다.
4. 내부 status가 `completed`이고 result가 존재하는지 확인합니다.
5. Result를 최종 `AnalysisResult`로 다시 검증합니다.

계약 불일치, 비활성 Hosted Agent 버전, 제한 시간 초과, 원격 오류는 모두 호출 실패입니다.
제어면은 이 경우 `AzureUpdateAnalyzer`를 로컬에서 만들지 않습니다. 이 fail-closed 경계는 개발
환경과 운영 환경이 서로 다른 분석 경로를 조용히 사용하지 못하게 합니다.

출시 전 평가는 별도의 `evaluate_update` operation을 사용합니다. 같은 Hosted graph를 실행하고
canonical 분석과 제한된 G-Eval, trajectory, action-verification 요약만 반환합니다. 원시 tenant
evidence와 judge의 비공개 reasoning은 이 wire 경계를 통과하지 않습니다. Campaign artifact는 응답
`trace_id`를 보존하므로 Application Insights의 Hosted/Prompt Agent lifecycle, tool, 점수, 안전성,
latency event와 결과를 연결할 수 있습니다.

Hosted Agent는 요청을 받으면 `AZBRIEF_PROMPT_*` 환경 변수를 Prompt Agent 역할 설정으로
해석하고 내부 설정에서 `FOUNDRY_HOSTED_AGENT_NAME`을 지웁니다. 따라서 Hosted Agent 안의
`AzureUpdateAnalyzer`가 자기 자신을 다시 호출할 수 없습니다. 분석기는 첫 요청에서 지연
생성되며 이후 같은 sandbox 세션에서 재사용됩니다.

### 업데이트 한 건의 분석 상태 머신

```mermaid
flowchart LR
  E[Resource Graph + Azure API specialists] --> P[Coordinator plan]
  P --> X[Execute]
  X --> V[Quality reviewer: evidence completeness]
  V -->|sufficient| R[Report writer]
  V -->|partial| T[Revise tasks]
  T --> X
  V -->|insufficient| P
  V -->|model error| F[Fail closed]
  R --> Q[Quality reviewer]
  Q -->|revise once| R
  Q -->|accept best grounded version| S[Action safety gate]
  S --> O[AnalysisResult]
```

**전문가 근거 수집.** `resource_graph`, `azure_api` Prompt Agent가 서로 다른 근거 영역을 병렬로
조사합니다. Resource Graph 전문가는 KQL 작성과 결과 해석을 담당합니다. Azure API 전문가는 ARM,
Policy, Resource Health, Service Health, Advisor, Cost Management/Billing 근거를 담당합니다. 각
결과는 stable claim ID, evidence URI, confidence, gap을 가진 strict JSON입니다. 한 전문가의
실패는 `partial` gap으로 남아 downstream 단계가 이를 "영향 없음"으로 오인하지 않습니다.
다섯 전문가가 모두 구성되지 않았거나 한 Agent 이름을 여러 역할에 재사용하면 Hosted Agent는
fail closed합니다.

**Plan.** Coordinator가 업데이트 본문과 Microsoft Learn 문서를 먼저 읽고 조사 목표와
`AnalysisTask` 목록을 구조화합니다. Planning 도구는 문서 조사로 제한되므로 근거가 없는
상태에서 테넌트 영향에 관한 결론을 내리지 않습니다.

**Execute.** 계획한 도구를 이름으로 찾아 Pydantic 입력 계약에 따라 호출합니다. 읽기 전용이며
동시 실행에 안전하다고 선언된 도구는 병렬로 처리합니다. 쓰기 도구와 안전 여부를 판정할 수
없는 도구는 직렬로 처리합니다. 업데이트 유형에 따라 Resource Health, Policy, Service Health,
Advisor, 구성 profile, dependency, 지역 가용성처럼 놓치기 쉬운 검사를 첫 실행 pass에서 자동으로
추가합니다.

**Evaluate and revise.** Evaluator는 도구의 성공 여부뿐 아니라 공식 사실, 테넌트 영향,
리소스 식별, 지역/구성 데이터, **근거 완전성**을 각각 검토합니다. 근거가 충분하면 보고서로
진행합니다. 일부만 확보됐으면 필요한 task만 수정해 다시 실행하고, 조사 계획 자체가 부족하면
planning으로 돌아갑니다. 계획 수정, task 수정, 전체 iteration에 각각 상한을 두어 무한 루프를
막습니다.

**Report.** Reporter가 근거를 `AnalysisResult` 스키마로 종합합니다. 중요성은 공지 자체의
중요도, 영향도는 현재 환경에 미치는 효과, 직무 연관성은 구독자의 책임과의 관련성을 나타내며
각각 독립적으로 기록합니다. 이 경계에서 URL 정규화, JSON 복구, 출력 길이 제한에 걸렸을 때의
이어쓰기 복구를 적용합니다.

**안전 및 품질 gate.** 실행 명령이 포함된 조치 항목은 결정론적 규칙, 독립 LLM 검증, 정책
gate를 통과해야 합니다. 파괴적 명령, 미해결 placeholder, 근거에 없는 리소스, rollback 없는
위험 명령은 원문 그대로 전달하지 않습니다. 구성에 따라 trajectory 평가와 G-Eval 품질 평가도
수행하며, runtime G-Eval은 점수가 개선된 경우에만 한 번의 재작성 결과를 채택합니다.

### 큰 도구 결과의 근거 보존

도구 출력이 `TOOL_RESULT_BUDGET_CHARS`를 넘더라도 버리지 않습니다. 전체 문자열은 trace 범위의
`context_store`에 저장하고 prompt에는 preview와 `[ref=Rn]` handle을 넣습니다. Evaluator는
preview만 보고 리소스 부재를 결론 내릴 수 없습니다. `query_tool_result`로 전체 결과를 검색한
뒤에만 부재를 확정할 수 있습니다. 저장소는 항목별 크기, 전체 크기, 오래된 항목 우선 퇴출
정책을 적용하며 분석이 끝나면 해당 trace의 결과를 지웁니다.

### 체크포인트가 보장하는 것

병렬 분석에서는 다섯 번째 업데이트가 두 번째보다 먼저 끝날 수 있습니다. 가장 최근에 끝난
항목의 시간을 저장하면 다음 실행이 아직 끝나지 않은 두 번째 항목 뒤에서 시작해 그 항목을
영구히 건너뜁니다. `_WatermarkCursor`는 그래서 **오래된 순서로 끊김 없이 완료된 prefix**에서만
전진합니다.

- 분석 성공과 격리된 단건 실패는 cursor를 전진시킵니다.
- 시간 부족으로 미룬 항목과 연속 실패 차단 뒤에 시작하지 않은 항목은 cursor를 전진시키지
  않습니다.
- Dry run은 checkpoint를 쓰지 않습니다.
- Blob 저장 값은 기존 값보다 뒤로 갈 수 없으며 조건부 ETag 요청으로 동시 실행 간 경쟁을
  방지합니다.
- Checkpoint 쓰기 실패는 digest 실행 자체를 실패시키지 않습니다. 다음 실행에서 작업을
  반복하는 편이 업데이트를 누락하는 것보다 안전하기 때문입니다.

Admin의 "run now" 실행도 같은 `execute_run()`을 사용하되 수동 선택은 예약 digest checkpoint를
갱신하지 않습니다. 메모리의 실행 기록은 관측을 위한 것이며, 내구성이 필요한 처리 상태는
checkpoint blob만 소유합니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 빠른 시작

Azure 배포는 [배포](#배포) 절의 `scripts/deploy_appservice.ps1`을 따릅니다. 이 절은 로컬 개발용이며
여기서 만드는 루트 `.env`를 배포 설정에 재사용하지 않습니다.

로컬 개발에서는 Azure CLI identity로 Microsoft Foundry 프로젝트에 이미 배포된 Agent를
호출합니다. Azure OpenAI/OpenAI endpoint 또는 API key fallback은 없습니다.

Windows(PowerShell):

```powershell
git clone https://github.com/Networkdog/AzBriefEnterprise.git
Set-Location AzBriefEnterprise
python -m venv .venv
& .\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Linux/macOS에서는 가상환경 생성 후 `source .venv/bin/activate`로 활성화하고 의존성을 설치한 뒤
`.env.example`에서 로컬 `.env`를 만듭니다.

`.env`에는 최소한 다음 값을 설정합니다.

```env
AZURE_TENANT_ID=your-tenant-id
AZURE_CLIENT_ID=
AZURE_SUBSCRIPTION_ID=your-subscription-id
FOUNDRY_PROJECT_ENDPOINT=https://your-resource.services.ai.azure.com/api/projects/your-project
FOUNDRY_HOSTED_AGENT_NAME=azbrief-analysis-hosted
FOUNDRY_COORDINATOR_AGENT_NAME=azbrief-coordinator
FOUNDRY_RESOURCE_GRAPH_AGENT_NAME=azbrief-resource-graph
FOUNDRY_AZURE_API_AGENT_NAME=azbrief-azure-api
FOUNDRY_REPORT_WRITER_AGENT_NAME=azbrief-report-writer
FOUNDRY_QUALITY_REVIEWER_AGENT_NAME=azbrief-quality-reviewer
```

Hosted Agent 내부에서는 다섯 Prompt Agent 이름이 모두 필요하며 서로 달라야 합니다. 웹앱
또는 scheduler를 실행할 때는 `FOUNDRY_HOSTED_AGENT_NAME`이 필요합니다. Hosted Agent가
없을 때 제어면은 로컬 분석으로 fallback하지 않으며, Hosted Agent도 누락된 전문가 역할을 하나의
범용 Agent로 합치지 않습니다.

로컬 개발에서는 `AZURE_CLIENT_ID`를 비워 두고 로그인한 다음 구독을 선택합니다.

```powershell
az login --tenant <tenant-id>
az account set --subscription <subscription-id>
```

그런 다음 실행합니다.

```bash
python -m scripts.test_local list                                    # list recent updates
python -m scripts.test_local analyze --latest                        # analyze the newest one
python -m scripts.test_local analyze --from 2026-02-01 --to 2026-02-10
python -m scripts.test_local analyze --latest --jsonl results.jsonl  # export, skip email
python -m scripts.test_local resources                               # view your resource summary
```

`test_local analyze`는 로컬 analyzer를 구성해 영속 Prompt Agent를 호출하므로 배포된 Hosted
Agent의 동작을 검증하지 않습니다. `python -m scripts.smoke_hosted_agent`는 배포된 Hosted 계약으로
읽기 전용 분석 한 건을 실행합니다. 모델 사용 비용은 발생하지만 이메일은 보내지 않으며 제어면의
archive 저장까지 검증하지는 않습니다.

> **과거 날짜 범위:** 실시간 Azure Update RSS 피드는 최근 약 200개 항목만 제공하므로 오래된 달은
> 직접 조회해도 결과가 없습니다. 날짜 범위 분석(`--from`/`--to`)에서는 AzBrief가 로컬에서
> 수집한 이력 archive(`data/azure_updates_history.jsonl`)를 실시간 피드와 ID 기준으로 중복 제거해
> 병합합니다. `python -m scripts.crawl_azure_updates`로 새로 수집할 수 있습니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 배포

AzBrief Enterprise는 **Azure App Service**에서 동작합니다. Linux Python **웹앱** 하나가
`/api/analyze`, `/admin`, `/archive`를 제공하고, 같은 사이트 안의 **triggered WebJob** 하나가
예약 digest를 실행하며, 메일은 **다중 도구 공용 Logic App Standard 릴레이**([`logicapp/`](logicapp/README.md))
또는 웹앱/WebJob의 Managed Identity를 통한 **Microsoft Graph `sendMail`**로 발송합니다. 이
topology는 Container Apps, 컨테이너 레지스트리, Azure Communication Services를 사용하지 않습니다.

**KT 공용 MSP 환경 배포**(`Contributor` 전용, 배포자 Storage 쓰기 없음, 내장 `admin` / `password` 초기
로그인, 공용 Storage·Foundry 재사용 및 필요 시에만 전용 Key Vault 자동 구성, 오프라인 컴파일
`azuredeploy.json` 포함 단일 아카이브 키트)는 [`infra/appservice/Build-Package.ps1`](infra/appservice/Build-Package.ps1)
(`-IncludeDeployKit`)으로 빌드하고 [`infra/appservice/CUSTOMER_DEPLOY_KO.md`](infra/appservice/CUSTOMER_DEPLOY_KO.md)를
따릅니다.

### 한 번에 배포

다음 공용 리소스가 **이미 있다고 가정**합니다. 이 배포는 아래에 적은 단일 private Blob container,
Key Vault secret, 역할 할당 외에는 이 리소스를 만들거나 수정하지 않습니다.

| 공용 리소스 | 요구 사항 |
|---|---|
| App Service Plan | **Linux**, Basic 이상(예약 WebJob에는 Always On 필요), 사이트와 같은 리전 |
| Storage Account | 사이트에서 Blob endpoint에 접근 가능. 단일 private `azbrief` container(`state/*` + `entries/*`)는 템플릿이 생성 |
| Key Vault | **Azure RBAC** 권한 모델 |
| Microsoft Foundry | 계정 + 프로젝트(Entra 전용 가능) |

```powershell
az login
Copy-Item infra/appservice/main.parameters.example.json infra/appservice/main.parameters.json
# 편집: 공용 리소스 ID 네 개, foundryProjectName, webAppName, adminAllowedPrincipals ...
./scripts/deploy_appservice.ps1 -ResourceGroup rg-azbrief `
    -ParametersFile ./infra/appservice/main.parameters.json `
    -CreateAdminEntraApp -ProvisionFoundryAgents -DeployHostedAgent -RunDispatcherOnce
```

[`scripts/deploy_appservice.ps1`](scripts/deploy_appservice.ps1)(PowerShell 7, Azure CLI)은 전체
과정을 수행하며 다시 실행해도 안전합니다.

1. Azure CLI 세션을 확인하고 `<placeholder>`가 남은 파라미터 파일을 거부합니다.
2. `-CreateAdminEntraApp`이면 브라우저 로그인용 Entra 앱 등록을 만듭니다. 아니면 파라미터 파일에
   `adminEntraClientId`를 지정합니다.
3. 최초 배포 때 API key secret을 Key Vault에 만듭니다(`-RotateApiKey`로 교체). 존재 확인은 관리
   평면으로 하므로 private endpoint 전용 vault에서도 동작하며 키는 출력하지 않습니다.
4. [`infra/appservice/main.bicep`](infra/appservice/main.bicep)을 배포합니다.
5. 선택적으로 다섯 Prompt Agent(`-ProvisionFoundryAgents`)와 Hosted Agent(`-DeployHostedAgent`)를
   배포합니다.
6. [`scripts/package_appservice.py`](scripts/package_appservice.py)로 zip 패키지를 만들어 zip
   배포합니다. Linux wheel은 zip(`.python_packages`)에 포함하며 서버 측 빌드는 없습니다. Oryx는 앱을
   `/tmp`에서 서비스하므로 WebJob이 코드를 볼 수 없기 때문입니다.
7. `/health`, `azbrief-digest-dispatcher` WebJob 등록, `/api/analyze`가 로그인 페이지로
   redirect되지 않는지, `/admin`이 익명 호출을 거부하는지 검증합니다.

| 스위치 | 효과 |
|---|---|
| `-WhatIfOnly` | `az deployment group what-if`만 실행 |
| `-SkipInfrastructure` | 코드만 재배포(패키지 + zip 배포 + 검증) |
| `-InfrastructureOnly` | Bicep 배포 후 중단 |
| `-RunDispatcherOnce` | 배포 후 WebJob을 한 번 시작 |
| `-DispatcherSchedule` | `settings.job`에 기록하는 NCRONTAB 주기(기본 `0 */5 * * * *`) |

**배포되는 항목**([infra/appservice/main.bicep](infra/appservice/main.bicep)):

| 리소스 | 이름 | 비고 |
|----------|------|-------|
| User Assigned Managed Identity | `id-{baseName}` | 웹앱과 WebJob이 하나를 공유 |
| 웹앱 | `webAppName` | Linux, `PYTHON|3.12`, Always On, HTTPS 전용, TLS 1.2, FTPS 끔, 기본 게시 자격 증명 끔, health check `/health` |
| WebJob | `azbrief-digest-dispatcher` | zip 안에 포함(`App_Data/jobs/triggered`). NCRONTAB `0 */5 * * * *`, `is_singleton` |
| Easy Auth (`authsettingsV2`) | `current` | Entra ID 로그인. 클라이언트 ID를 제공했을 때만 생성 |
| Blob container | `azbrief` | **공용** 계정에 private으로 생성(`state/*` + `entries/*`) |
| Key Vault secret | `azbrief-api-key`(+ 선택: Entra client secret) | 값을 제공했을 때만 기록. 앱은 Key Vault reference로 읽음 |
| 역할 할당 | 아래 표 | 계정·구독 전체가 아닌 리소스/container 범위 |

| 역할 | 범위 |
|---|---|
| Storage Blob Data Contributor | 단일 `azbrief` container에만 |
| Key Vault Secrets User | 공용 vault |
| Foundry User | Foundry 계정 |
| Monitoring Metrics Publisher | Application Insights(선택) |

**보안 설계(안전한 기본값):**

- **앱 설정에 secret을 저장하지 않습니다.** `API_KEY`와 Entra client secret은 managed identity로
  해석하는 Key Vault reference입니다.
- **`/health`와 `/api/analyze`를 제외한 모든 경로에서 인증이 필요합니다.** Easy Auth는
  `RedirectToLoginPage` mode이며 `['/health', '/api/analyze']`만 `excludedPaths`입니다. 따라서
  익명 요청은 `/admin`과 `/archive`에 도달할 수 없고 application이 신뢰하는
  `X-MS-CLIENT-PRINCIPAL*` header를 위조할 수 없습니다.
- **관리자 콘솔은 두 조건을 모두 충족해야 열립니다.** Entra 앱 등록과 명시적 허용 목록
  (`adminAllowedPrincipals`)이 필요하며 아니면 `/admin`은 404입니다.
- **배포는 Microsoft Entra로 합니다.** 기본 게시 자격 증명은 꺼져 있습니다
  (`disableBasicPublishingAuth=true`).
- **두 identity를 구분합니다.** 웹앱 identity는 checkpoint, archive, secret, Foundry 호출용입니다.
  Hosted Agent는 별도 identity로 tenant evidence를 조회하므로 구독 Reader와 서비스별 data-plane
  역할은 **그 principal**에 부여합니다.

> **인스턴스 한 개.** Run store와 rate limiter는 프로세스 메모리에 있고 triggered WebJob은 App
> Service가 고른 인스턴스 하나에서 실행됩니다. 템플릿은 `numberOfWorkers: 1`로 고정합니다. 공용
> Plan이 scale out되어도 디스패처 lease가 일정 슬롯당 한 번의 실행을 보장하지만 Admin 실행 이력은
> 인스턴스별이 됩니다.

### 지속적 배포 (GitHub Actions)

[`.github/workflows/deploy-appservice.yml`](.github/workflows/deploy-appservice.yml)은 `main`
브랜치에 코드가 push될 때마다(및 수동 `workflow_dispatch` 실행 시) App Service 제어면을 자동으로
배포합니다.

1. 진입점 import 검사와 결정론적 `pytest` 전체 스위트를 통과한 뒤, Linux 휠이 vendoring된 재현 가능한
   ZIP 패키지(`scripts/package_appservice.py --vendor-dependencies`)를 빌드합니다.
2. 저장된 client secret 없이 Azure OIDC(`azure/login@v2`)로 로그인합니다.
3. `SelectedNetworks` 환경에서는 실행 중인 GitHub 러너 공인 IP(`/32`)를 임시 허용 규칙으로 추가하고
   SCM 전파를 확인한 뒤 비동기 zip 배포를 수행하며, `/health`, `azbrief-digest-dispatcher` WebJob,
   `/api/analyze` Easy Auth 제외, `/admin` 익명 차단을 검증하고 `EXIT` trap에서 임시 IP 규칙을
   반드시 제거합니다.

연합 자격 증명이 연결된 관리 ID(`id-<webAppName>-github`), 최소 권한 RBAC(리소스 그룹의
`Website Contributor` + `Reader`, Selected VNet 클라이언트 서브넷 범위의 `Network Contributor`),
GitHub 저장소 변수(`AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`,
`AZURE_RESOURCE_GROUP`, `AZURE_WEBAPP_NAME`, `AZURE_LOCATION`)는 아래 명령 한 번으로 구성합니다.

```powershell
pwsh -File .\scripts\setup_github_actions.ps1 `
    -WebAppName <web-app-name> `
    -ResourceGroup <resource-group> `
    -Location koreacentral `
    -GitHubRepository <owner>/<repo> `
    -ApplyGitHubVariables
```

### 네트워크와 접근 제어 (KT 및 엔터프라이즈 프로필)

| 파라미터 | 효과 |
|---|---|
| `virtualNetworkSubnetResourceId` | 미리 생성된 `Microsoft.Web/serverFarms` 위임 서브넷에 regional VNet integration으로 연결합니다. 공용 Storage, Key Vault, Microsoft Foundry의 **private endpoint**에 접근합니다(해당 VNet에 Private DNS zone 링크 필수). |
| `routeAllOutboundTraffic` | 기본값 **`true`**(`vnetRouteAllEnabled: true`)로 설정되어 사설 Private Endpoint 통신뿐 아니라 Azure Update RSS·Microsoft Learn **인터넷 아웃바운드**도 연결된 VNet 경로(방화벽/NAT Gateway/UDR)로 나갑니다. |
| `customDnsServers` | 사내 DNS 포워더/방화벽 DNS 프록시 사용 시 지정하는 DNS 서버 IP 목록(최대 2개)입니다. |
| `inboundAccessMode` | 기본값 **`SelectedNetworks`**(`publicNetworkAccess: 'Enabled'` + `ipSecurityRestrictionsDefaultAction: 'Deny'`)로 `allowedSubnetResourceIds`(`Microsoft.Web` 서비스 엔드포인트가 켜진 서브넷)와 `allowedIpRanges`(승인된 IP/CIDR)만 허용합니다. 개발용 전체 개방은 `Public`, 인바운드 Private Endpoint 전용 구성은 `PrivateOnly`(`publicNetworkAccess: 'Disabled'`)를 사용합니다. |
| `scmUseMainIpRestrictions` | 기본값 **`true`**로 설정되어 별도 `scmAllowedSubnetResourceIds`/`scmAllowedIpRanges`를 지정하지 않으면 Kudu 배포 엔드포인트(`*.scm.azurewebsites.net`)도 동일한 Selected VNet + IP 규칙으로 보호됩니다. |

`scripts/deploy_appservice.ps1`은 배포 전에 `scripts/preflight_appservice.py --live`를 자동 실행해
공용 Linux Plan, `Microsoft.Web/serverFarms` 서브넷 위임, 클라이언트 서브넷의 `Microsoft.Web` 서비스
엔드포인트, CIDR 문법, Key Vault RBAC 활성 여부를 읽기 전용으로 검증합니다. 개발/POC 구독에 공용
기반 리소스를 새로 구성할 때는 [`scripts/provision_appservice_platform.ps1`](scripts/provision_appservice_platform.ps1)을,
비밀키 없는 GitHub Actions OIDC 배포(`.github/workflows/deploy-appservice.yml`)를 연결할 때는
[`scripts/setup_github_actions.ps1`](scripts/setup_github_actions.ps1)을 사용합니다.

### 공용 Logic App Standard 릴레이 또는 Microsoft Graph 직접 메일 발송

Azure Communication Services는 사용하지 않습니다. `EmailService`(`src/email/transport.py`)는 두 가지
엔터프라이즈 전송 경로를 지원합니다.

1. **다중 도구 공용 Logic App Standard 릴레이(`LogicAppMailTransport`)** — `AzBriefEnterprise`,
   `azfirewallagent`, `armbackup` 등 여러 내부 도구가 하나의 메일 게이트웨이를 공유하는 KT MSP 환경에
   권장됩니다([`logicapp/`](logicapp/README.md), 공용 RG `rg-az01-og084902-stg-cloudwiz-msp-common-01`에
   `logic-az01-stg-cloudwiz-msp-sendbot-01` 이름으로 배치하며 공용 `asp-az01-stg-cloudwiz-msp-logic-01` 플랜과 런타임 전용 `staz01stgcloudwizmsprt01`을
   재사용). 공용 Logic App의 단일 User-Assigned Managed Identity에만 Microsoft Graph `Mail.Send`(Exchange
   Online Application RBAC로 발신 사서함 제한)를 부여하고, 각 도구는 공용 Key Vault의
   `shared-mail-relay-callback-url` Secret을 참조해 발송합니다.
2. **Microsoft Graph 직접 호출(`GraphMailTransport`)** — 공용 메일 Logic App이 아직 준비되지 않은 KT
   환경의 기본 배포 모드(`enableMail: true`, `mailLogicAppSecretName: ""`, Key Vault 불필요)입니다.
   `MAIL_LOGIC_APP_URL`이 비어 있으면 웹앱과 WebJob이 공유 User-Assigned Managed Identity로
   `POST https://graph.microsoft.com/v1.0/users/{sender}/sendMail`을 직접 호출합니다(M365 E5 사서함 기준
   `Mail.Send` 앱 권한 부여 및 선택적 Exchange Online Application RBAC 범위 제한 지원).

메일을 활성화하기 전에는 `enableMail=false`(`MAIL_ENABLED=false`)이며 보고서는 console 로그에 출력됩니다.

**Office 365 Outlook** 공용 릴레이를 수동 구성하려면
[`logicapp/send-mail-office365/workflow.json`](logicapp/send-mail-office365/workflow.json)과
[수동 구성 안내](logicapp/README.md)를 사용합니다. 기존 호출 계약을 유지하며 기본적으로 모든
호출 앱을 허용하고, 발신자는 `MAIL_DEFAULT_SENDER`로 고정합니다. Graph 앱 권한 대신 Portal에서
로그인한 `office365` 연결을 사용합니다. 같은 VNet의 호출 앱이 접근하도록 Private Endpoint와 DNS를
별도 구성해야 하며, VNet Integration만으로는 인바운드를 제한할 수 없습니다.
기존 `send-mail` 워크플로와 인프라 배포 스크립트는 변경하지 않았습니다.

### 배포 후 단계

1. **Foundry Prompt Agent 생성** — `-ProvisionFoundryAgents`가 `python -m
   scripts.provision_foundry_agents`와 `--check`를 실행합니다. 다섯 Agent 이름은 서로 달라야
   합니다.
2. **Hosted Agent 배포** — `-DeployHostedAgent`가 [`scripts/deploy_hosted_agent.ps1`](scripts/deploy_hosted_agent.ps1)을
   실행합니다. `azd` 환경에 `FOUNDRY_PROJECT_ENDPOINT`, `AZURE_AI_PROJECT_ENDPOINT`와 Prompt Agent
   이름 5개를 설정합니다. `FOUNDRY_MODEL_DEPLOYMENT`를 지정한 경우 프로비저닝에 사용한 배포명과
   일치시킵니다. Foundry는 `azure.yaml`의 `codeConfiguration`에 따라 원격으로 빌드합니다.
   스크립트는 로컬 `.env`를 무시하므로(`AZBRIEF_SKIP_DOTENV=1`) 다른 Foundry 프로젝트로 우회되지
   않습니다. 느린 모델에서는 분석 1건이 4-6분 걸릴 수 있고, Foundry 엔드포인트는 약 5분 뒤
   `500`/`424`를 반환하며 Hosted 클라이언트가 재시도합니다. 전문가 동시 호출을 고려해 모델 배포
   용량(TPM)을 충분히 잡으세요.
3. **Hosted Agent identity에 권한 부여** — `azd ai agent show --output json`의
   `instance_identity.principal_id`를 확인합니다. 먼저 Foundry 계정에 **Azure AI User**
   (`53ca6127-db72-4b80-b1b0-d745d6d5456d`)를 부여해야 하며, 없으면 모든 전문가 호출이 `agents/write`
   403으로 실패해 분석이 명시적 gap으로 축소됩니다. 이어서 분석할 모든 구독에 `Reader`를 부여합니다.
   결제 계정/프로필 조회는 해당 billing 범위의 **Billing Reader**가 따로 필요합니다. 웹앱 managed
   identity에 Reader를 부여하면 잘못된 principal에 권한을 주는 것입니다.
4. **관리자 콘솔(선택)** — `-CreateAdminEntraApp`(또는 기존 `adminEntraClientId`와 secret)과
   `adminAllowedPrincipals`를 설정합니다. Entra 앱에는 output `entraRedirectUri`
   (`https://<site>.azurewebsites.net/.auth/login/aad/callback`)가 redirect URI로 필요하며 스크립트가
   가능하면 추가합니다.

**검증 범위:** Bicep은 오류 없이 컴파일되고 저장소 테스트가 템플릿·패키지·WebJob 계약을
검사합니다. 구독 수준 ARM preflight(`az deployment group validate`)는 대화형 로그인이 필요하므로
첫 배포 전에 `-WhatIfOnly`를 한 번 실행하십시오.

### 예약 실행 운영

| 목적 | 방법 |
|-------------|------|
| 매일 실행 시각 추가 | `/admin`의 **자동 실행**에서 UTC `HH:MM` 시각 추가. Private Admin 구성 Blob에 저장됩니다 |
| 보호된 기본 시각 변경 | `scheduleCronExpression`(UTC cron, 기본 `0 2 * * *`)으로 다시 배포 |
| 디스패처 주기 변경 | `-DispatcherSchedule`(기본 `0 */5 * * * *`)로 다시 배포. WebJob은 만기 일정을 확인하고 선점만 합니다 |
| 즉시 실행 | `/admin`의 실행 버튼, 또는 `-RunDispatcherOnce`(만기 일정이 있을 때만 분석) |
| 한 실행의 최대 시간 조정 | `runTimeBudgetSeconds`(기본 11시간)와 `webJobIdleTimeoutSeconds`(출력 없이 2시간) |
| 예약 실행 일시 중지 | 앱 설정 `WEBJOBS_DISABLE_SCHEDULE=1`(또는 `WEBJOBS_STOPPED=1`) |
| 분석 window 초기화 | `azbrief` container의 `state/checkpoint.json`을 삭제해 기본 24시간 window로 복귀 |
| 실행 이력 확인 | Kudu `https://<site>.scm.azurewebsites.net/api/triggeredwebjobs/azbrief-digest-dispatcher/history`, 웹앱 log stream, Application Insights |

디스패처는 `state/admin-config.json`의 ETag 보호 lease를 사용하므로 WebJob 시작이 겹쳐도 같은 일정 슬롯을
두 번 선점하지 않습니다. Admin의 수동 선택 실행은 예약 digest checkpoint를 갱신하지 않습니다.
따라서 과거 기간이나 단일 업데이트를 조사해도 다음 자동 digest의 항목을 건너뛰지 않습니다.

> 실패한 WebJob 실행은 재시도하지 않습니다. checkpoint를 옮기지 않았으므로 다음 디스패처 tick이
> 같은 window를 다시 처리합니다. 플랫폼 재시작(Plan 유지 관리, 재배포)도 실행을 같은 방식으로
> 끝냅니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 멀티 에이전트 파이프라인

외부 런타임은 `azbrief-analysis-hosted` **Hosted Agent**입니다. 격리된 sandbox 안에서
`AzureUpdateAnalyzer`가 전체 LangGraph 상태 머신, 도구 실행, 재시도, context store, 전달에
안전한 결과 계약을 소유합니다. 다섯 개의 영속 Prompt Agent가 전문가 추론을 제공합니다.
Hosted Agent만 orchestrator이며 Prompt Agent끼리는 서로 호출하거나 작업을 예약하지 않습니다.

```env
FOUNDRY_COORDINATOR_AGENT_NAME=azbrief-coordinator
FOUNDRY_RESOURCE_GRAPH_AGENT_NAME=azbrief-resource-graph
FOUNDRY_AZURE_API_AGENT_NAME=azbrief-azure-api
FOUNDRY_REPORT_WRITER_AGENT_NAME=azbrief-report-writer
FOUNDRY_QUALITY_REVIEWER_AGENT_NAME=azbrief-quality-reviewer
```

| 전문가 | 실행 지점 | 책임과 도구 경계 |
|---|---|---|
| `coordinator` | Planning 및 범위가 제한된 task 수정 | 업데이트와 Microsoft Learn을 먼저 읽고 전문가 결과를 조정하며 최소 근거 계획을 만듭니다. Learn MCP와 선택적 Web Search를 받지만 tenant 변경 도구는 받지 않습니다 |
| `resource_graph` | 병렬 근거 수집 pass, 실행 중 KQL 복구 | 제한된 dialect의 Resource Graph KQL을 작성하고 schema 및 빈 filter를 탐색하며, query를 실행하고 반환된 property 값을 해석합니다. Resource Graph/schema/result-retrieval FunctionTool만 받습니다 |
| `azure_api` | 병렬 근거 수집 pass | Resource Graph에서 얻을 수 없는 사실을 위해 읽기 전용 ARM, Policy, Health, Advisor, Cost Management, Billing 도구를 사용합니다 |
| `report_writer` | 근거 완전성이 승인된 뒤 | 검증된 근거만 사용해 구조화된 보고서와 구독자별 언어·역할 맞춤본을 만듭니다 |
| `quality_reviewer` | 근거 평가, 선택적 G-Eval, 조치 안전성 검토 | 불완전한 근거를 거부하고 선택적으로 faithfulness, actionability, readability, depth 평가 및 최대 한 번의 재작성을 요청하며 실행 가능한 조치를 독립적으로 검사합니다 |

두 근거 전문가는 동시에 실행하며 역할 prefix가 붙은 stable claim ID, evidence URI, confidence,
명시적인 gap을 가진 strict JSON을 반환합니다. Timeout, 권한 오류, 잘못된 response는 사라지거나
영향 없음으로 해석되지 않고 `partial` gap이 됩니다. Coordinator는 그 뒤 누락된 작업을 계획하며,
Execute/Evaluate loop는 이름이 지정된 gap을 닫는 데 필요한 호출만 추가로 수행합니다.

다섯 이름은 모두 필요하며 서로 달라야 합니다. Roster가 불완전하거나 하나의 Prompt Agent를
여러 역할에 재사용하면 `src.hosted_agent.get_analysis_runtime()`은 fail closed합니다. Hosted
Agent는 `azure.yaml`의 예약되지 않은 `AZBRIEF_PROMPT_*` alias를 통해 이름을 받으며, 같은 설정이
정확한 tenant ID와 구성된 subscription ID도 전달합니다. 런타임 준비 상태에는 이 다섯 역할
alias만 참여하며 누락되거나 알 수 없는 설정으로 gate를 충족할 수 없습니다.

다섯 Prompt Agent의 기본 모델은 **GPT-6 Luna**(`gpt-6-luna`)입니다.
[KT 키트](infra/appservice/README.md)는 새 모델 배포가 필요할 때 `2026-09-22` 버전을 사용합니다.
Python 프로비저닝에는 모델 버전이 아니라 프로젝트에서 사용할 수 있는 **기존 온라인 배포명**을
지정합니다. 설정만 바꿔도 운영 중인 Agent가 전환되지는 않습니다. `--dry-run`으로 선택한 모델을
확인한 뒤 Agent를 새 버전으로 갱신하고 같은 설정으로 `--check`를 실행하세요.

```bash
python -m scripts.provision_foundry_agents --dry-run
python -m scripts.provision_foundry_agents
python -m scripts.provision_foundry_agents --roles resource_graph azure_api
python -m scripts.provision_foundry_agents --check
python -m scripts.provision_foundry_agents --delete
```

각 Agent의 기본 standing instruction은 `src/agent/foundry_backend.py`의
`RUNTIME_AGENT_INSTRUCTIONS` 또는 `SPECIALIST_PROMPTS`에서 옵니다. `.github/skills/` 아래 일곱
도메인 문서에도 범위가 제한된 `Foundry Runtime Guidance` 섹션이 있습니다. Provisioning은 이
압축된 섹션만 읽어 역할별 집합을 immutable Foundry Agent instruction으로 컴파일합니다.
Resource Graph에는 KQL guidance, Azure API에는 service-integration guidance, Report Writer에는
report/language/email guidance, Quality Reviewer에는 evaluation rubric을 제공합니다. 개발 절차,
파일 경로, test 명령은 모델 context에 들어가지 않습니다. Runtime guidance 변경은 `--check`에서
instruction drift로 나타나며 새 Prompt Agent version이 필요합니다.

이 결정론적 instruction 컴파일은 public-preview Foundry Skills API에 의존하지 않습니다. Native
versioned Skill과 toolbox MCP discovery는 향후 선택 가능한 전달 경로입니다. 도입할 때는 검증한
Skill version을 고정하고 private-network 지원과 runtime 동작이 운영 준비를 마칠 때까지 컴파일된
instruction을 운영 fallback으로 유지하십시오.

전체 경로는 Azure 리소스에 대해 **읽기 전용**입니다. Model, strict output format, application
FunctionTool 선언, 선택적 managed tool, guardrail, memory는 Foundry Agent definition에 있습니다.
Application FunctionTool은 Hosted Agent identity로 실행합니다. AzBrief는 직접 Azure
OpenAI/OpenAI chat client를 만들지 않습니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 관리자 콘솔

`https://<container-app>/admin`에서 조밀한 구성 상태 목록, 구독자, 자동 실행 일정, 최근 Azure
업데이트와 실행 이력을 확인할 수 있습니다. 수동 분석 대상은 예약 checkpoint, 양 끝 날짜를
포함하는 기간, 최근 N개, 숫자 Update 번호 한 개 또는 Azure Update URL 한 개로 지정합니다.
Admin과 Archive는 밝은 운영 화면, 일정한 높이의 입력란, 반응형 탐색, 로컬 Lucide 아이콘과
시스템 글꼴(`font-src 'self'`)을 공유합니다. 넓은 화면에서는 제한된 본문을 중앙에 둡니다. Admin은 섹션 탐색으로
작업 영역 하나씩 표시하며 선택한 섹션을 URL fragment에 유지합니다. 변경 버튼은 관련
입력과 같은 테두리 작업면 안에 두고, 결과 목록은 별도 하위 제목 아래에 표시합니다. 수동 실행은
기본적으로 분석과 Archive 저장만 수행하고 이메일은 보내지 않습니다. **Digest 이메일 발송**을
선택해야 전달하며, 드라이런은 대상만 확인하므로 발송과 동시에 요청할 수 없습니다. 실행 진단은
처리 수, Archive/checkpoint/전달 상태와 제한된 오류를 표시합니다. 실행을 열면 **Issues (N)**
목록에 기록된 원인이 하나씩 나옵니다. 각 항목에는 단계, 메시지, 영향받은 업데이트 또는 digest 주간,
오류 유형, HTTP 상태, trace ID, request ID, 기록 시각이 있고 50개를 넘어 생략된 항목 수도
알려 줍니다. 최근 업데이트는 URL 입력으로
바로 가져올 수 있습니다. 관리 콘솔에서 만든 구독자는 제자리에서 수정할 수 있고 배포 구독자는
계속 보호됩니다. 관리 표는 작업 열을 첫 열에 두므로 mobile 운영자는 부가 필드를 가로로
스크롤하기 전에도 진단·수정·삭제·선택 명령을 사용할 수 있습니다. 작업 열은 가로 스크롤 중에도
고정됩니다. 구독자, 접근 목록, 업데이트, 실행 이력에는 현재 목록 검색을 제공하며 실행 이력은
상태별 필터도 지원합니다. 새로고침 실패는 해당 영역에 명시합니다. 수동 실행은 다른 대상 모드의
입력란을 비활성화하며, 시작일이 종료일보다 늦으면 제출 전에 차단합니다.

| 경로 | 설명 |
|------|------|
| `GET /admin` | 관리자 콘솔(server-rendered, 원격 스크립트 없음, 고정 글꼴, nonce 기반 CSP) |
| `GET /api/admin/status` | Secret을 제외하고 안전한 설정 값을 포함한 유효 구성 요약 |
| `POST /api/admin/diagnostics` | Identity, Foundry, Storage, Key Vault, 메일, outbound 네트워크 실연결 진단 |
| `GET /api/admin/subscribers` · `POST /api/admin/subscribers` | 구독자 조회 또는 추가 |
| `PUT /api/admin/subscribers/{email}` · `DELETE /api/admin/subscribers/{email}` | 관리형 구독자 수정 또는 삭제 |
| `GET /api/admin/schedules` | 보호된 배포 cron과 Admin이 추가한 매일 UTC 시각 |
| `POST /api/admin/schedules` · `DELETE /api/admin/schedules/{time}` | 매일 UTC 시각 추가 또는 삭제 |
| `GET /api/admin/updates` | 최근 Azure 업데이트 |
| `GET /api/admin/runs` · `GET /api/admin/runs/{id}` | 실행 이력 및 단건 실행 조회 |
| `POST /api/admin/runs` | 범위가 제한된 수동 분석 시작, 동시 실행 한 건으로 제한 |

App Service 기본 제공 인증(Easy Auth)이 로그인을 처리합니다. Entra ID token을 검증하고
`X-MS-CLIENT-PRINCIPAL*` header를 주입하며, admin·archive 경로는 인증이 필수이므로 익명 요청은
application에 도달하지 않습니다.
Application은 해당 identity를 `ADMIN_ALLOWED_PRINCIPALS` 허용 목록과 대조합니다. 목록이 비어
있으면 인증된 사용자도 거부합니다. 콘솔이 꺼져 있을 때 `/admin`은 403이 아니라 **404**를
반환합니다. 잠긴 배포는 해당 surface의 존재도 드러내지 않아야 합니다.

Platform 인증은 **RedirectToLoginPage** mode이며 스스로 인증하는 경로(`/health`, `/api/analyze`)만
`excludedPaths`로 제외합니다. `/admin`, `/archive`와 그 API는 유효한 Entra 세션이 필요하므로
로그인하지 않은 browser는 `/.auth/login/aad`로 보내지고 로그인하지 않은 XHR은 응답 대신
redirect됩니다.

`ADMIN_REQUIRE_AUTH=false`는 로컬 개발 전용입니다. Easy Auth가 없는 사이트에서 이 값을
끄면 header spoofing이 가능해집니다.

### 구성 상태와 실연결 진단

**Configuration Status**의 각 행은 상태 옆에 실제 적용된 설정 값을 보여 줍니다. Hosted Agent
이름·버전·timeout, tenant·subscription·managed identity client ID, checkpoint·Admin 구성·Archive
위치, 메일 전송 방식과 구독자 수, `API_KEY` 설정 여부가 여기에 해당합니다. URL에서는 user info,
query string, SAS token을 지웁니다. Secret 값은 표시하지 않고 `Configured (secret hidden)`,
`Not set`, `Key Vault reference unresolved` 중 하나로만 알립니다. Admin 구성 행에는 store가 실제로
쓰는 위치가 나옵니다. `ADMIN_CONFIG_BLOB_URL`이 비어 있으면 checkpoint blob 옆의
`state/admin-config.json`, 환경 전용 mode에서는 `state/automatic-run-state.json`입니다.

**Passed**는 설정 검사를 통과했다는 뜻이며, 실제 연결을 보장하지 않습니다. 모든 행이 통과해도
권한, 네트워크, Key Vault 참조 문제로 수동 실행이 실패할 수 있습니다. **Run diagnostics**(`POST /api/admin/diagnostics`)는
수동 실행과 같은 경로로, 웹앱의 managed identity를 사용해 각 의존 서비스를 실제로 호출합니다. 결과는
probe마다 HTTP 상태, 오류 코드, request ID, 소요 시간, 조치 방법을 담습니다.

| 그룹 | Probe | 실패가 가리키는 원인 |
|---|---|---|
| Managed identity | Credential 생성, 설정된 audience(Foundry, Storage, Key Vault, Graph, ARM, Logic App)별 token 발급 | `AZURE_CLIENT_ID`가 사이트에 연결된 user-assigned identity가 아니거나 tenant가 다름 |
| Microsoft Foundry | Hosted Agent 정의와 버전, 웹앱에 이름이 설정된 specialist Prompt Agent, Responses 왕복 호출 | `Foundry User`/`Azure AI User` 누락(403), 잘못된 Agent 이름, 비활성 버전, Hosted container 또는 roster 시작 실패 |
| Storage Account | Checkpoint·Admin 구성 blob 읽기, `state/diagnostics-probe.json` 쓰기, Archive container 목록 조회 | Blob data role 누락과 storage firewall(`AuthorizationFailure`/`AuthorizationSourceIPMismatch`) 구분, container 없음, private DNS 실패 |
| Key Vault 접근 | 이미 해석된 참조도 포함해 각 비밀에 GET 요청을 보냅니다. 지정한 버전이 있으면 그대로 사용하고 성공 응답 본문은 읽지 않습니다. | `Key Vault Secrets User` 누락, 방화벽 차단, 비밀 또는 버전 누락, 미해결 참조 |
| 메일 발송 | Logic App 트리거와 선택한 경우의 메일 제출 결과, 또는 Graph 토큰의 `Mail.Send` 역할 | 콜백, 호출자·발신자 정책, 커넥터 또는 권한 오류 |
| 아웃바운드 네트워크 | Azure Update RSS 피드 조회 및 파싱 | 인터넷 연결 차단, 빈 피드, 예기치 않은 프록시 응답 |

실패와 경고, 건너뛴 검사를 구분합니다. **Skipped는 정상으로 확인한 항목이 아닙니다.**
수동 실행이 계속 실패하면 **Manual runs → View → Issues**에서 해당 업데이트, 실패 단계와 추적 ID를
확인하세요. 진단만으로는 전체 분석이나 Hosted Agent 자체의 테넌트 리소스 조회 권한을 검증하지 않습니다.

- **Foundry:** `store=false`로 요청하면 유료 컴퓨팅이 시작될 수 있습니다. 모델을 호출하지 않고
  Responses 요청이 완료되어 `invalid-request`에 해당하는 계약 오류를 정확히 반환하는지 확인합니다.
- **Key Vault:** App Service 템플릿이 `AZBRIEF_KEY_VAULT_REFERENCES`에 설정 이름과 참조 경로를
  JSON으로 저장합니다. 비밀값은 넣지 않습니다. 기존 배포에 이 설정이 없으면 ARM에서 참조를
  조회합니다. 권한 부족으로 조회하지 못하면 정상으로 간주하지 말고 새 템플릿을 배포하세요.
  대상을 찾지 못하면 Vault 검사를 건너뜁니다.
- **Logic App:** 기본 진단은 메일을 보내지 않습니다. 트리거가 불완전한 요청을 HTTP 400과
  `TriggerInputSchemaMismatch`로 거부할 때만 이 검사를 통과합니다. **Send one test email via
  Logic App**(`{"send_test_email":true}`)을 선택하면 트리거 검사 통과 후 `EMAIL_RECIPIENT_ADDRESS`에
  설정된 한 주소로만 한 통을 제출합니다. 구독자 목록이나 임의 주소를 사용하지 않고 재시도하지
  않습니다. 요청과 일치하는 `202 accepted`는 제출 수락을 뜻하며, 도착 여부는 받은편지함에서
  확인하세요. 결과가 불분명하면 다시 보내기 전에 워크플로 실행 기록을 확인하세요. Graph 직접
  발송 모드에서는 테스트 메일을 보내지 않습니다.
- **Storage:** Blob 속성, 목록 XML, 쓰기 응답(`201`과 ETag)을 확인합니다. 프록시가 HTTP 200으로
  페이지를 반환해도 정상으로 판정하지 않습니다. 진단용으로 지정한 Blob 하나만 덮어씁니다.
- **제한:** Probe마다 20초(왕복 호출은 150초) 뒤에 timeout됩니다. 진단은 한 번에 하나만 실행하며,
  실행 중에 들어온 요청은 409를 받습니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 분석 아카이브

`https://<web-app>.azurewebsites.net/archive`는 Hosted Agent가 만든 **공용 canonical 분석 원본**을 검색하고
다시 읽는 운영 화면입니다. 구독자별 번역 또는 역할 맞춤본, 이름, 이메일 주소는 저장하지
않습니다. 같은 Azure Update를 다시 분석해도 이전 문서를 덮어쓰지 않고 새 버전으로 보존합니다.

직무연관성은 구독자별 전달 맥락이므로 이메일 발송에만 사용합니다. Archive 문서, Blob metadata,
목록·상세 API 응답, browser 화면과 query filter에서는 제외합니다.

Archive 상세 화면은 이메일과 같은 제한 Markdown 범위로 canonical 본문을 렌더링합니다. 문단,
heading, 목록, `> **용어**:` 형식의 용어 설명 박스, fenced/inline code, 굵은 글씨, 허용된 링크를
지원합니다. Browser는 `innerHTML` 없이 DOM node를 생성하므로 보고서 구조는 보존하되 본문에
포함된 HTML을 실행하지 않습니다.

검색 도구 모음은 고급 필터를 필요할 때 펼치고, 적용한 필터를 개별 제거할 수 있습니다. 검색 조건은
URL에 저장되어 새로고침, 로그인 후 복귀, 상세에서 목록으로 돌아갈 때 유지됩니다. 같은 페이지에서
복귀하면 불러온 행과 포커스도 복원합니다. 목록·상세 요청은 별도로 관리해 늦은 응답이 현재 화면을
덮지 않게 합니다. 목록에는 열 이름, 분석 시각, 불러온 건수, 빈 결과·로딩·재시도 상태를 표시합니다.
건수는 확인하지 않은 저장소 전체 건수가 아닌 현재 불러온 기록 수입니다. 상세에는 목차와 링크 복사가
있으며, `?lang=ko` 또는 `?lang=ja`는 저장된 보고서를 번역하지 않고 화면 레이블만 변경합니다.

| 경로 | 설명 |
|---|---|
| `GET /archive` · `GET /archive/{archive_id}` | Nonce 기반 CSP를 적용한 반응형 browser shell |
| `GET /api/archive/analyses` | 제목, 요약, 서비스, 범주, 중요성, 영향도, 관련성, 출처, 날짜를 대상으로 하는 cursor 검색. 개인화 항목인 직무연관성은 제외 |
| `GET /api/archive/analyses/{archive_id}` | Schema와 hash를 검증한 canonical 문서 상세 |

저장소는 기존 Entra 전용 Storage account의 private `azbrief` container(`entries/*`)입니다. 각 분석
버전은 `entries/{reverse_timestamp}-{uuid}.json` 경로의 Block Blob 하나이며,
`If-None-Match: *`를 사용해 create-only로 씁니다. 같은 PUT의 Blob metadata에 목록 projection이
들어가므로 상세 문서와 검색 index가 서로 어긋날 수 없습니다. Metadata limit을 넘는 projection은
표시한 뒤 목록 조회 중 full document로 복원하므로 제목, 요약, 서비스 검색이 누락되지 않습니다.
Timeout 후 재시도할 때 동일한 byte가 이미 존재하면 멱등 성공으로 처리하고, 같은 ID에 다른
byte가 있으면 충돌로 실패합니다. 상세 조회는 SHA-256과 update, report, resource, action,
reference nested 계약까지 고정한 strict schema v1을 검증합니다.

Archive Page는 App Service Easy Auth가 검증한 identity만 허용합니다. Reader는
`ARCHIVE_ALLOWED_PRINCIPALS`에 있는 UPN, object ID, group ID와 모든 Admin principal의
합집합이며 빈 합집합은 모두 거부합니다. `publicNetworkAccess=Disabled`이면 이메일 deep link도
해당 네트워크 안에서만 열립니다. Blob URL, SAS token, storage credential은 API response에 노출하지
않습니다. Storage bearer token은 검증된 Azure Blob container endpoint에만 전송합니다. 합성
evaluator는 금지 PII key와 nested free text의 email-like 값을 모두 검사합니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 웹 미리보기

Azure 호출이나 이메일 발송 없이 Admin과 Archive 화면을 미리 확인합니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m scripts.preview_web --port 8765
```

`http://127.0.0.1:8765/admin`과 `/archive`에서 확인합니다. 루프백 전용 **SYNTHETIC** 미리보기는
이메일 합성 예제를 재사용하고 Archive v1을 검증합니다. 관리 변경은 메모리에만 반영하며 실분석은
차단합니다. [브라우저 검증](tests/browser/control_surfaces.cjs)은 탐색·요청 경합과
1440/768/390/320px 레이아웃을 검사합니다. 실행 방법은 [테스트 문서](tests/README.md)에 있습니다.

디자인 참고: [IBM Carbon 데이터 표](https://carbondesignsystem.com/components/data-table/usage/),
[Red Hat PatternFly 도구 모음](https://www.patternfly.org/components/toolbar/design-guidelines/),
[GitHub 이슈 필터](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/filtering-and-searching-issues-and-pull-requests).
아이콘 출처와 라이선스는 [서드파티 고지](src/THIRD_PARTY_NOTICES.md)에 있습니다.

## 분석 동작 방식

각 업데이트는 Hosted Agent가 소유하는 [LangGraph](https://github.com/langchain-ai/langgraph)
상태 머신을 통과합니다.

1. **Specialists** — Resource Graph, Azure API 근거 수집 pass를 병렬로 실행합니다.
2. **Plan** — Coordinator가 업데이트와 전문가 gap을 읽고 조사 계획을 만듭니다.
3. **Execute** — Resource Graph query, Learn 검색, 비용 조회, Advisor 권고, resource health,
  policy compliance, 지역 가용성 등 남은 도구를 병렬로 실행합니다.
4. **Evaluate** — Quality Reviewer가 완전성을 검사하고 Coordinator가 범위가 제한된 gap을
  수정합니다.
5. **Report** — Report Writer가 구조화된 분석과 조치 항목을 만듭니다.
6. **Improve** — Quality Reviewer가 근거 기반 재작성을 한 번 요청할 수 있으며, 점수가 개선된
  결과만 유지합니다.
7. **Protect** — 전달하기 전에 실행 가능한 조치를 독립적으로 검증합니다.
8. **Customize** — Report Writer가 같은 근거를 구독자와 언어별로 조정합니다.

Resource Graph query가 실패하면 Agent가 query를 다시 작성하고 최대 20회 재시도합니다. 너무
엄격한 filter 때문에 성공한 query가 빈 결과를 반환하면 이를 "영향받는 리소스 없음"으로
받아들이지 않고 실제 데이터로 probe해 수정합니다. Service builder는 의사결정에 필요한
property를 명시적으로 project합니다. AKS의 Azure Files/Disk CSI 상태는
`storageProfile.fileCSIDriver` / `diskCSIDriver`에서 가져옵니다. Key Vault secrets-provider
add-on은 별도로 유지하며 storage CSI 상태의 대리 신호로 사용하지 않습니다.

Prompt 예산보다 큰 도구 결과도 버리지 않습니다. 전체 텍스트를 주소로 접근 가능한 저장소에
보관하고 Agent가 `query_tool_result`로 나머지를 조회합니다. 따라서 cutoff 뒤의 항목도 찾을 수
있으며 부재를 가정하지 않고 *확인*할 수 있습니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 구독자별 보고서

각 구독자는 자신의 역할과 언어에 맞게 다시 작성된 같은 업데이트를 받습니다.

```json
[
  {"email": "infra@co.com", "name": "Alice", "role": "VM and networking", "language": "en"},
  {"email": "sec@co.com",   "name": "Bob",   "role": "Security & compliance", "language": "en"},
  {"email": "ops@co.com",   "name": "Carol", "role": "Cloud Architect", "language": "ko"}
]
```

이 값을 `SUBSCRIBERS` 환경 변수로 설정합니다. ARM template에서는 `subscribers` parameter로
받습니다.

### 언어 추가

`src/i18n/`은 단일 source of truth이며, 코드베이스의 다른 곳에서는 언어 code를 열거하지
않습니다. Registry 한 줄만 추가하면 새 언어를 사용할 수 있고 나머지는 선택 사항입니다.

1. `src/i18n/__init__.py`에 **등록합니다.**
  ```python
  register_language(LanguageSpec(code="fr", english_name="French", native_name="Français"))
  ```
  이제 `REPORT_LANGUAGE` 또는 구독자의 `language` field에서 해당 언어를 선택할 수 있습니다.
2. **UI label을 번역합니다(선택).** `LABELS` dict가 있는 `src/i18n/labels/fr.py`를 추가합니다.
  일부만 번역해도 안전합니다. 누락된 key는 fallback chain을 따르므로 rendering 중 누락된
  key 때문에 `KeyError`가 발생하지 않습니다.
3. **Style guide를 작성합니다(선택).** `STYLE_GUIDE`와 필요한 경우 `TRANSLATION_NOTES`가 있는
  `src/agent/prompts/languages/fr.py`를 추가합니다.

지역 tag는 자동으로 정규화되며(`fr-FR` → `fr`), `missing_label_keys("fr")`로 아직 번역하지 않은
항목을 확인할 수 있습니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 구성

<details>
<summary>환경 변수</summary>

| 변수 | 설명 | 필수 | 기본값 |
|----------|-------------|:--------:|---------|
| `AZURE_TENANT_ID` | Tenant ID | 예 | — |
| `AZURE_CLIENT_ID` | User-assigned managed identity client ID. 로컬 `az login`에서는 비워 둡니다 | | — |
| `AZURE_SUBSCRIPTION_ID` | Subscription. 설정하지 않으면 전체를 대상으로 합니다 | | — |
| `FOUNDRY_PROJECT_ENDPOINT` | Foundry project endpoint | 예 | — |
| `FOUNDRY_HOSTED_AGENT_NAME` | 웹앱과 WebJob이 호출하는 전체 분석 런타임 | 예¹ | — |
| `FOUNDRY_HOSTED_AGENT_TIMEOUT_S` | Hosted Agent 작업 한 건의 제한 시간 | | `1800` |
| `AZBRIEF_DATA_DIR` | Hosted Agent 이력, pattern, KQL runtime cache 디렉터리. `$HOME/.azbrief`로 자동 설정됩니다 | | runtime-managed |
| `FOUNDRY_COORDINATOR_AGENT_NAME` | 근거 계획 및 범위가 제한된 task 수정 Prompt Agent | 예² | — |
| `FOUNDRY_RESOURCE_GRAPH_AGENT_NAME` | Resource Graph KQL 작성, 복구, 결과 분석 Prompt Agent | 예² | — |
| `FOUNDRY_AZURE_API_AGENT_NAME` | ARM, Health, Policy, Advisor, Cost Management/Billing Prompt Agent | 예² | — |
| `FOUNDRY_REPORT_WRITER_AGENT_NAME` | 구조화된 보고서 및 구독자 맞춤화 Prompt Agent | 예² | — |
| `FOUNDRY_QUALITY_REVIEWER_AGENT_NAME` | 근거, 보고서 품질, 조치 안전성 Prompt Agent | 예² | — |
| `FOUNDRY_MODEL_DEPLOYMENT` | 선택한 모든 Prompt Agent에 공통으로 지정할 배포명 | | — |
| `FOUNDRY_CORE_MODEL_DEPLOYMENT` | 추론 설정을 관리하는 기본 프로필의 배포명 | | `gpt-6-luna` |
| `FOUNDRY_CORE_REASONING_EFFORT` | 기본 프로필의 추론 수준(`low`, `medium`, `high`) | | `medium` |
| `FOUNDRY_COORDINATOR_WEB_SEARCH_ENABLED` | Coordinator의 기본 Microsoft Learn MCP 출처 뒤에 Web Search 추가 | | `false` |
| `FOUNDRY_AGENT_TIMEOUT_S` | Agent별 제한 시간 | | `180` |
| `CHECKPOINT_BLOB_URL` | Digest checkpoint를 저장하는 blob (`.../azbrief/state/checkpoint.json`) | | — |
| `CHECKPOINT_FILE_PATH` | Blob URL이 없을 때만 사용하는 로컬 checkpoint file | | — |
| `ARCHIVE_BLOB_CONTAINER_URL` | 불변 canonical 분석 버전(`entries/*`)용 private container (`.../azbrief`) | Enterprise | — |
| `ARCHIVE_FILE_PATH` | Blob URL이 없을 때 사용하는 로컬 archive 디렉터리 | | — |
| `ARCHIVE_BASE_URL` | 인증된 이메일 deep link에 사용하는 웹앱 base URL | | — |
| `ARCHIVE_UI_ENABLED` | `/archive`와 `/api/archive/*` 제공 여부 | | `false` |
| `ARCHIVE_REQUIRE_AUTH` | Easy Auth principal 요구 여부. `false`는 로컬 개발 전용입니다 | | `true` |
| `ARCHIVE_ALLOWED_PRINCIPALS` | 쉼표로 구분한 reader UPN/object/group ID. Admin도 포함됩니다 | | — |
| `RUN_TIME_BUDGET_S` | 한 실행의 wall-clock 예산. 플랫폼 재시작이 WebJob을 끝내므로 그 전에 미완료 업데이트를 이월합니다 | | `39600` |
| `MAX_CONCURRENT_ANALYSES` | 병렬로 분석하는 업데이트 수 | | `3` |
| `SCHEDULE_DISPATCH_ENABLED` | WebJob이 만기 일정이 있을 때만 실행하도록 함 | | `false`(App Service에서는 `true`) |
| `API_KEY` | `/api/analyze`용 key (`X-API-Key`) | | — |
| `ADMIN_UI_ENABLED` | `/admin`과 `/api/admin/*` 제공 여부 | | `false` |
| `ADMIN_REQUIRE_AUTH` | 인증된 principal 요구 여부. `false`는 로컬 개발 전용입니다 | | `true` |
| `ADMIN_ALLOWED_PRINCIPALS` | 쉼표로 구분한 UPN/object ID 허용 목록. 비어 있으면 모두 거부합니다 | | — |
| `MAIL_ENABLED` | Managed Identity 기반 Microsoft Graph `sendMail` 활성화(`false` = console 출력) | | `false` |
| `MAIL_TIMEOUT_S` | Microsoft Graph `sendMail` 요청 한 건의 HTTP 제한 시간 | | `60` |
| `EMAIL_SENDER_ADDRESS` / `EMAIL_RECIPIENT_ADDRESS` | 보내는 주소 / fallback 받는 주소 | | — |
| `SUBSCRIBERS` | 구독자 목록(JSON) | | — |
| `REPORT_LANGUAGE` | 기본 보고서 언어 | | `ko` |
| `CUSTOM_SYSTEM_PROMPT` | 추가 분석 instruction | | — |
| `LOG_LEVEL` | Log level | | `INFO` |
| `REPORT_FILTERING_ENABLED` | Email에서 `not_relevant` 보고서 제외(`false`면 모두 전달) | | `false` |
| `GEVAL_ENABLED` | G-Eval 품질 judge 활성화 | | `true` |
| `GEVAL_TARGET_SCORE` | 1~5 척도의 통과 점수 | | `4.5` |
| `GEVAL_RUNTIME_ENABLED` | `analyze_update` 안에서 선택적 Quality Reviewer + 재작성 활성화(일일 digest 기본은 비활성) | | `false` |
| `TRAJECTORY_EVAL_ENABLED` | 각 분석 뒤 규칙 기반 Agent process 품질 평가 | | `true` |
| `ACTION_VERIFICATION_ENABLED` | 세 단계 조치 항목 안전 gate | | `true` |
| `OTEL_ENABLED` | Application Insights로 보내는 OpenTelemetry tracing | | `false` |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Span export용 App Insights connection string | | — |

배포명은 `--model` → `FOUNDRY_MODEL_DEPLOYMENT` → `FOUNDRY_CORE_MODEL_DEPLOYMENT` → `gpt-6-luna`
순으로 결정합니다. 앞의 두 옵션 중 하나를 지정하면 프로비저닝 도구가 추론 수준을 관리하지 않습니다.
기본 프로필의 추론 설정을 적용하려면 `--model`을 생략하고 `FOUNDRY_MODEL_DEPLOYMENT`를 비워 두세요.

¹ 웹앱과 WebJob에 필요합니다. ² 다섯 값 모두 Hosted Agent 내부에서 필요하고 서로
다른 Agent 이름으로 확인돼야 하며, 직접 로컬 분석을 실행하는 script에도 필요합니다.

</details>

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## API

```
POST /api/analyze                  Azure Update URL 분석 (API_KEY 설정 시 X-API-Key 필요)
GET  /health                       상태 확인
GET  /                             서비스 정보

GET  /archive                      인증된 canonical 분석 browser
GET  /archive/{archive_id}         분석 버전 한 건의 browser deep link
GET  /api/archive/analyses         Cursor pagination metadata 검색
GET  /api/archive/analyses/{id}    검증된 canonical 분석 문서

GET  /admin                        관리자 콘솔(Entra ID 로그인)
GET  /api/admin/status             Secret을 제외한 유효 구성
GET  /api/admin/subscribers        구독자 목록
PUT  /api/admin/subscribers/{email} 관리형 구독자 수정
GET  /api/admin/updates            최근 Azure 업데이트
GET  /api/admin/runs               실행 이력
GET  /api/admin/runs/{id}          단건 실행
POST /api/admin/runs               실행 시작(동시에 한 건)
```

`/api/analyze`는 `API_KEY`가 설정된 경우 `X-API-Key`를 요구합니다.
`/api/admin/*`와 `/api/archive/*`는 대신 Easy Auth principal과 명시적인 허용 목록을 사용합니다.

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 개발

### 테스트 실행

```bash
python -m pytest tests/ -o "addopts=" -q      # full suite
python -c "import src"                        # import check — must pass before committing
```

### 오프라인 이메일 디자인 미리보기

[scripts/preview_email.py](scripts/preview_email.py)는 **SYNTHETIC 합성 데이터**로 ko/en/ja의
단건·digest를 렌더링합니다. 전체 스타일 버전과 `<style>` 블록을 제거한 inline-only 버전을
각각 만들어 HTML 12개를 저장합니다. 전송 설정과 종료 이력을 mock하고 이메일 전송 client를
초기화하지 않으므로 Azure 호출이나 이메일 발송이 없습니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m scripts.preview_email --output-dir out/email-editorial-preview --language all
```

[tests/test_email_editorial.py](tests/test_email_editorial.py)는 공통 구조, 탐색 링크, 집계,
전체 제목, 리소스 식별 정보, 액션 검증 표시, 색상 대비와 오프라인 미리보기를 검사합니다.
이 검사가 전체 suite, 브라우저 또는 실제 이메일 client 검증을 대신하지는 않습니다.

[tests/browser/email_reports.cjs](tests/browser/email_reports.cjs)는 이 로컬 미리보기의 72개
Playwright 레이아웃을 반복 검사합니다. 실제 뷰포트 크기, 문서·배지 경계, 정보 보존과
목차·상세 왕복을 확인하고 대표 스크린샷을 미리보기 파일 옆에 저장합니다. 전후 미리보기를
`out/`에 보존하고 화면을 평가한 뒤 발견한 결함을 수정해 `passed=true`가 될 때까지 반복합니다.
브라우저 검사는 실제 Outlook/Gmail이나 독해 속도 측정을 대신하지 않습니다.
디자인 근거와 루프는 [src/email/README.md](src/email/README.md)에 설명되어 있습니다.

### 제어면 로컬 실행

```bash
python -m uvicorn src.main:app --port 8000        # API + Admin + Archive (로컬에서는 ADMIN_REQUIRE_AUTH=false)
python -m src.scheduler                           # 제어면 실행 한 번. 분석은 원격
python -m scripts.package_appservice              # 배포 스크립트와 같은 dist/azbrief-appservice.zip 생성
```

Foundry Agent adapter를 통해 Hosted Agent를 로컬에서 실행합니다.

```powershell
$env:AZURE_DEV_USER_AGENT='microsoft_foundry_skill'
azd ai agent run azbrief-analysis-hosted --no-client
azd ai agent invoke azbrief-analysis-hosted --local --input-file <request.json>
```

`azd ai agent invoke`에서 `<request.json>`에는 외부 OpenAI Responses envelope가 아니라
AzBrief의 내부 versioned contract(`operation`, `update`, `trace_id`)를 넣습니다. 운영 환경에서는
App Service 제어면 proxy가 외부 envelope를 구성합니다.

### 인프라

`infra/appservice/main.json`은 `infra/appservice/main.bicep`의 **컴파일 산출물**입니다. 변경 후에는
다음으로 재컴파일하고 검증하십시오.

```bash
az bicep build --file infra/appservice/main.bicep --outfile infra/appservice/main.json
python -m pytest tests/test_appservice_deployment.py -o "addopts=" -q
```

### 보고서 품질

```bash
# Generate a real-data report, score it, and iterate toward the target
python -m scripts.evaluate_report --latest --with-html --iterate 3

# Rule-based mechanical scoring only (no LLM judge)
python -m scripts.evaluate_report --latest --no-geval
```

전체 집합 측정은 고정된 seed로 여러 범주의 업데이트를 층화 추출합니다. 같은 seed는 같은
업데이트를 선택하므로 변경 전후를 유효하게 비교할 수 있습니다.

```bash
python -m scripts.evaluate_batch --months 6 --sample 12 --seed 42
```

출시 전 장기 개선은 source를 바꾸기 전에 기간과 untouched holdout을 고정합니다. 변경하지 않은
A/A 두 run으로 judge/model noise를 측정하고 candidate를 case별로 비교합니다. 평균 점수가 올라도
critical flaw, failed trajectory, generation error, blocked action이 늘면 후보를 거부합니다.

```bash
python -m scripts.quality_campaign prepare --from 2026-06-01 --to 2026-08-29 \
  --sample 24 --seed 42 --holdout-ratio 0.25 --output eval_runs/campaign-q3
python -m scripts.quality_campaign run --campaign eval_runs/campaign-q3 \
  --tag baseline-a --runtime local --split diagnosis --concurrency 1 --use-azd-env
python -m scripts.quality_campaign run --campaign eval_runs/campaign-q3 \
  --tag baseline-a --runtime local --split diagnosis --concurrency 1 --use-azd-env \
  --resume-run eval_runs/campaign-q3/runs/<interrupted-baseline-a>
python -m scripts.quality_campaign compare --baseline <baseline-run> \
  --candidate <candidate-run> --noise-floor 0.15 --output eval_runs/comparison.json
```

`local`은 배포 전 현재 source와 실제 다섯 Prompt Agent roster를 평가합니다. 각 완료 case는
각 시도는 `attempts/`에 보존하고 최종 case 결과만 `records/` 아래에 원자적으로 checkpoint됩니다.
`run.json`은 case 순서, concurrency, source hash,
immutable Agent version을 고정하고 `progress.json`은 완료 상태를 기록합니다. 각 분석이 이미 두
evidence specialist를 병렬 호출하므로 별도 capacity 측정 전 campaign concurrency는 1로 유지합니다.
분석 여러 건을 겹치면 Prompt Agent rate limit이 증폭될 수 있습니다. Source hash는 HEAD commit,
tracked binary diff, Git이 ignore하지 않은 모든 untracked 파일의 경로와 byte를 포함합니다.
`--resume-run`은 누락 case만 실행하며 고정한 lineage가 하나라도 달라지면 fail closed합니다.
일시적인 연결/rate-limit 오류와 report-generation placeholder는 전체 첫 pass 뒤 한 번 재시도하므로
짧은 장애 때문에 성공 case까지 다시 실행하지 않습니다. 재시도 후에도 남은 case 오류와 G-Eval
dimension 오류는 release blocker이며 평균 점수로 상쇄할 수 없습니다.
Runner schema, rubric, threshold, Hosted contract가 달라졌다면 campaign을 새로 준비해야 합니다.
승인된 Hosted 배포 뒤에는
`--runtime hosted`로 다시 실행합니다. 표본 run은 진단용이며, 출시 판정은 전체 기간
(`--sample 0 --split all`)의 deployed Hosted summary가 `release_eligible=true`여야 합니다. 루브릭과
연구 근거는 [품질 campaign reference](.github/skills/report-evaluation/references/quality-campaign-rubric.md)에
있습니다.

Archive 정확성과 규모는 Azure를 호출하지 않고 평가합니다. 기본 corpus는 불변 버전 10,000개를
만들고 cursor 중복/누락, 정렬 drift, filter 오류, schema/hash 유실, PII key, 과도한 response,
높은 로컬 P95 latency가 있으면 실패합니다.

```bash
python -m scripts.evaluate_archive --records 10000
```

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 프로젝트 구조

리포지토리 루트에는 `azure.yaml`, `hosted_agent_main.py` 같은 표준 프로젝트
metadata와 배포 entry point만 둡니다. 재사용 가능한 개발 도구는 `scripts/`에 두고, 일회성 로그
parser, 테스트 screenshot, 브라우저 dump, session log와 배포 log는 commit하지 않습니다.

```
AzBriefEnterprise/
├── src/
│   ├── config.py               # pydantic-settings (env → Settings)
│   ├── main.py                 # App Service control plane — API + /admin + /archive
│   ├── hosted_agent.py         # Foundry Hosted Agent entry point (full analysis runtime)
│   ├── scheduler.py            # App Service WebJob control-plane entry point
│   ├── orchestrator.py         # Run registry, watermark cursor, checkpoint commit
│   ├── middleware.py           # API key auth + per-IP rate limiting
│   ├── admin/                  # Admin console (auth, configuration, readiness, page, router)
│   ├── archive/                # versioned contracts, reader auth, API, responsive browser
│   ├── agent/                  # LangGraph agent, tools, prompts
│   │   ├── models.py           # 공통 Pydantic 도메인 모델 및 은퇴 카운트다운 추출
│   │   ├── analyzer.py         # Plan-Execute-Evaluate state machine
│   │   ├── foundry_backend.py  # Prompt Agent adapter + specialist collaboration
│   │   ├── hosted_client.py    # App Service → Hosted Agent proxy
│   │   ├── hosted_contract.py  # strict versioned request/response wire models
│   │   ├── tools.py            # Tool definitions (LangChain BaseTool)
│   │   ├── context_store.py    # Addressable store for oversized tool results
│   │   ├── action_verification.py  # Three-layer action-item safety gate
│   │   ├── geval.py            # G-Eval LLM-as-a-Judge report quality
│   │   ├── resilience.py       # Retry, circuit breaker, run deadline
│   │   └── prompts/            # Phase-specific prompt assembly package
│   ├── i18n/                   # Language registry 및 UI label bundle
│   ├── rss/                    # Azure Update RSS parser
│   ├── ui/                     # 외부화된 HTML 템플릿, CSS/JS 디자인 자산, 공통 Easy Auth 파서
│   ├── email/                  # EmailService, HTML 템플릿, CSS 자산, Graph sendMail transport
│   └── services/               # Azure data access (blob_client.py, checkpoint.py, archive.py 포함)
├── appservice/                 # startup.sh + zip에 포함되는 triggered WebJob
├── infra/
│   └── appservice/             # App Service topology (main.bicep/main.json, platform.bicep, modules)
├── scripts/                    # deploy_appservice.ps1, preflight_appservice.py, setup_github_actions.ps1, package_appservice.py, Foundry 및 평가 CLI
├── tests/
├── hosted_agent_main.py        # root bootstrap referenced by azure.yaml
├── azure.yaml                  # Foundry Hosted Agent direct-code deployment
├── .agentignore                # Hosted Agent deployment package exclusions
├── pyproject.toml
└── requirements.txt
```

## 디렉터리 가이드

각 README는 해당 디렉터리의 목적, runtime 연결, 실제 사용 예, 변경할 때 지켜야 할 불변식,
집중 검증 명령을 설명합니다. Git에서 유지하는 first-party 경계만 개별 가이드를 둡니다. Secret,
dependency, cache, 실행 산출물 디렉터리는 아래 별도 정책을 따릅니다.

### 애플리케이션과 테스트

| 디렉터리 | 가이드 | 핵심 책임 |
|---|---|---|
| `src` | [`src/README.md`](src/README.md) | 제어면과 Hosted Agent Python package 지도 |
| `src/admin` | [`src/admin/README.md`](src/admin/README.md) | Easy Auth, 허용 목록, nonce CSP, 수동 실행 |
| `src/archive` | [`src/archive/README.md`](src/archive/README.md) | 불변 canonical 문서, 인가된 검색과 보고서 상세 |
| `src/agent` | [`src/agent/README.md`](src/agent/README.md) | LangGraph, Foundry adapter, 도구, 복원력, 안전성, 평가 |
| `src/agent/prompts` | [`src/agent/prompts/README.md`](src/agent/prompts/README.md) | 단계별 prompt 조립 |
| `src/agent/prompts/languages` | [`src/agent/prompts/languages/README.md`](src/agent/prompts/languages/README.md) | 언어별 style guide와 translation note |
| `src/agent/prompts/report` | [`src/agent/prompts/report/README.md`](src/agent/prompts/report/README.md) | Report schema와 category frame |
| `src/ui` | [`src/ui/README.md`](src/ui/README.md) | 외부화된 HTML 템플릿, CSS/JS 디자인 자산, CSP 글꼴 정책, 공통 Easy Auth 파서 |
| `src/email` | [`src/email/README.md`](src/email/README.md) | 반응형 HTML/plain text, 이메일 CSS 자산과 Microsoft Graph `sendMail` 전달 |
| `src/i18n` | [`src/i18n/README.md`](src/i18n/README.md) | Language registry와 fallback chain |
| `src/i18n/labels` | [`src/i18n/labels/README.md`](src/i18n/labels/README.md) | Canonical 및 번역된 UI label bundle |
| `src/rss` | [`src/rss/README.md`](src/rss/README.md) | Live RSS, 이력 병합, URL 정규화 |
| `src/services` | [`src/services/README.md`](src/services/README.md) | Azure/public API data access, 공통 Blob REST 클라이언트, checkpoint, archive |
| `scripts` | [`scripts/README.md`](scripts/README.md) | 고객 설정, 두 런타임 배포, 로컬 분석, provisioning과 evaluation |
| `tests` | [`tests/README.md`](tests/README.md) | 영역별 pytest suite와 fixture |

### 인프라와 저장소 운영

| 디렉터리 | 가이드 | 핵심 책임 |
|---|---|---|
| `infra` | [`infra/README.md`](infra/README.md) | App Service 인프라 및 KT 네트워크/고객 배포 가이드 색인 |
| `infra/appservice` | [`infra/appservice/README.md`](infra/appservice/README.md) | 제어면 Bicep 원본(`main.bicep`, `main.json`, `platform.bicep`, `modules/`) |
| `.github` | [`.github/README.md`](.github/README.md) | 저장소 정책, 자동화, prompt, skill |
| `.github/prompts` | [`.github/prompts/README.md`](.github/prompts/README.md) | 장시간 작업용 VS Code Chat prompt |
| `.github/workflows` | [`.github/workflows/README.md`](.github/workflows/README.md) | CI와 품질 workflow |
| `.github/skills` | [`.github/skills/README.md`](.github/skills/README.md) | 작업 유형별 저장소 지식 색인 |
| `.vscode` | [`.vscode/README.md`](.vscode/README.md) | 공유 editor, task, debug, MCP 구성과 현재 제약 |

### 도메인 Skill 가이드

| Skill | 가이드 | 사용 시점 |
|---|---|---|
| Azure service integration | [README](.github/skills/azure-service-integration/README.md) | Data-access service와 Agent tool 추가 |
| Email template | [README](.github/skills/email-template/README.md) | Email layout, label, 메일 transport 변경 |
| Foundry architecture | [README](.github/skills/foundry-agent-architecture/README.md) | Hosted/Prompt Agent 및 identity 경계 감사 |
| Foundry references | [README](.github/skills/foundry-agent-architecture/references/README.md) | 시점별 평가와 live evidence 검토 |
| KQL Resource Graph | [README](.github/skills/kql-resource-graph/README.md) | ARG query 작성·복구·완전성 개선 |
| Language naturalness | [README](.github/skills/language-naturalness/README.md) | Corpus 근거로 ko/en/ja 문체 개선 |
| Report evaluation | [README](.github/skills/report-evaluation/README.md) | G-Eval과 holdout 평가 실행 |
| Report quality | [README](.github/skills/report-quality/README.md) | 결정론적 구조와 완전성 검사 |

### 로컬 및 생성 디렉터리

다음 디렉터리는 설치, 실행, 평가 중에 만들어지며 Git이 유지하는 문서 경계가 아닙니다.
README를 추가하면 현재 `.gitignore` 정책에 따라 추적되지 않거나 생성 산출물을 source로
오인하게 할 수 있으므로 해당 목적은 여기에서만 설명합니다.

| 경로 | 내용 | 관리 방법 |
|---|---|---|
| `.venv/` | Python virtual environment | 삭제하고 requirements에서 다시 생성 |
| `.azure/` | 로컬 `azd` environment state | Secret이 포함될 수 있으므로 commit 금지 |
| `data/` | Update 이력과 로컬 analysis/pattern/retirement state | Crawler/runtime이 생성하며 필요한 source data만 별도 정책으로 관리 |
| `logs/` | 구조화된 로컬 실행 log | 진단 뒤 보존 정책에 따라 삭제 |
| `eval_runs/` | Report, HTML, G-Eval score artifact | 재현 가능한 평가 output이며 commit 금지 |
| `out/` | 합성 웹·이메일 미리보기, screenshot, 테스트 log, 검토된 배포 package | 생성 산출물로 commit하지 않음. 고객 배포·전달 성공의 증거와 구분 |
| `.pytest_cache/`, `__pycache__/`, `.coverage`, `htmlcov/` | Test/interpreter cache와 coverage | 언제든 다시 생성 가능 |
| `*.egg-info/`, `build/`, `dist/` | Packaging artifact | Source distribution 중 다시 생성 |
| `docs/` | 현재 무시되는 로컬 문서/실험 공간 | 제품 문서는 추적되는 README 또는 명시적인 docs 정책으로 이동 |

## 기술 스택

| 영역 | 기술 |
|------|-----------|
| 언어 | Python 3.10+ |
| AI framework | `langchain-core`, `langgraph`, `azure-ai-projects` 2.5+ Responses API |
| Agent runtime | Microsoft Foundry Hosted Agent + 5 persisted Prompt Agents |
| Web framework | FastAPI + Uvicorn |
| 설정 | pydantic-settings |
| Logging | structlog(JSON) + OpenTelemetry / 오류 원격 분석 → Application Insights |
| Azure SDK | `azure-identity`, `azure-mgmt-resourcegraph`, `azure-mgmt-costmanagement` |
| HTTP | httpx(async) |
| HTML parsing | `html.parser`를 사용하는 BeautifulSoup4(stdlib, **lxml 아님**) |
| IaC | Bicep → ARM |
| Compute | Foundry Hosted Agent(분석) + App Service triggered WebJob(schedule/control) + App Service 웹앱(API/Admin/Archive) |
| Mail | Managed Identity 직접 HTTP POST → Microsoft Graph `sendMail` |
| CI/CD | GitHub Actions |

<p align="right">(<a href="#azbrief-enterprise">맨 위로</a>)</p>

## 문제 해결

| 증상 | 원인 | 해결 방법 |
|---------|-------|-----|
| 분석 보고서에 영향받는 리소스가 없음 | Hosted Agent identity에 subscription Reader가 없음 | 웹앱 managed identity가 아니라 Hosted Agent 전용 principal에 Reader 부여 |
| `/admin`이 404 반환 | 콘솔이 비활성화됨 | `adminEntraClientId` + secret과 `adminAllowedPrincipals`를 모두 제공한 뒤 재배포 |
| 웹앱 시작 시 Hosted Agent 구성 오류 | `FOUNDRY_HOSTED_AGENT_NAME` 또는 project endpoint 누락 | Hosted Agent를 배포하고 두 값을 정확히 설정. 로컬 analyzer fallback은 없음 |
| Hosted Agent가 completed response를 반환하지 않음 | Agent version, 전용 identity RBAC, network 또는 specialist Prompt Agent dependency 실패 | Roster `--check` 실행, `azd ai agent show`/monitor 확인, Hosted identity에 필요한 역할 부여 |
| `azd ai agent eval generate`가 `Data generation is not supported in this region` 반환 | Korea Central에서 Foundry 평가 데이터 생성을 지원하지 않음 | 지원하는 평가 region을 사용하거나 기존 dataset 등록. Hosted runtime에는 영향 없음 |
| Configuration Status를 모두 통과했는데 수동 실행 실패 | 설정이 있어도 앱에 리소스 접근 권한이 없을 수 있음 | Admin > Overview에서 **Run diagnostics**를 실행하고 **Manual runs → View → Issues**와 대조 |
| Resource Graph specialist 사용 불가 | `FOUNDRY_RESOURCE_GRAPH_AGENT_NAME`이 없는 Agent/version을 가리킴 | 해당 Agent를 수정해 provisioning. Hosted 분석은 KQL을 범용 fallback으로 보내지 않고 fail closed함 |
| Billing 근거가 403을 반환하거나 account가 보이지 않음 | Hosted Agent identity에 billing 범위 접근 권한이 없거나 account 유형에서 해당 profile 작업을 제공하지 않음 | 관련 billing account에 Billing Reader를 부여하고 지원하지 않는 account 유형은 명시적인 gap으로 유지 |
| 예약 digest가 시작되지 않음 | WebJob이 없거나 Always On이 꺼짐, 또는 `WEBJOBS_STOPPED`/`WEBJOBS_DISABLE_SCHEDULE` 설정 | Admin readiness를 확인하고 패키지를 다시 배포. WebJob은 웹앱과 같은 zip에 포함됨 |
| 웹앱은 뜨지만 import 오류 | `scripts/package_appservice.py --vendor-dependencies`로 만들지 않은 패키지(`.python_packages` 없음) | `scripts/deploy_appservice.ps1`로 재배포하고 `az webapp log tail` 확인 |
| WebJob API가 409 "not configured to run the web job" | `WEBSITE_SKIP_RUNNING_KUDUAGENT`가 `false`가 아님 | 설정(Bicep이 설정함) |
| 역할이 있는데도 Blob/Key Vault가 403 | 공용 Storage/Key Vault의 공용 네트워크 접근이 (정책 등으로) 꺼져 있음 | `virtualNetworkSubnetResourceId`(`Microsoft.Web/serverFarms` 위임 서브넷)를 지정하고 그 VNet에 blob·vault private endpoint와 private DNS zone을 추가 |
| Key Vault reference가 해석되지 않음 | Key Vault Secrets User 누락, secret 없음, 또는 사이트 VNet에서 vault 접근 불가 | 역할 할당, secret 이름, VNet integration 확인(포털에 reference 상태 표시) |
| `/api/*` 호출이 로그인 redirect를 받음 | Easy Auth `excludedPaths`에 경로 누락 | `main.bicep`의 `globalValidation.excludedPaths`에 추가 후 재배포 |
| Email이 전송되지 않고 console에 출력됨 | `enableMail`(`MAIL_ENABLED`)이 false이거나 수신자가 미설정됨 | 웹앱의 Managed Identity에 Microsoft Graph `Mail.Send`를 부여하고 `enableMail=true`로 재배포 |
| Graph `sendMail`이 403 반환 | 웹앱의 Managed Identity에 Microsoft Graph `Mail.Send`가 없거나 Application Access Policy가 발신 사서함을 차단함 | `identityPrincipalId`에 `Mail.Send`(Application) 권한을 부여하고 `emailSenderAddress`를 허용 |
| 같은 window가 두 번 분석됨 | 이전 실행이 commit 전에 실패 | 예상된 동작. Checkpoint는 완료된 실행 뒤에만 전진함 |

## 라이선스

MIT — [LICENSE](LICENSE)를 참고하십시오.