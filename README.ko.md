<div align="center">

# AzBrief Enterprise

[English](README.md) | **한국어**

**Azure Update를 우리 환경에 맞춰 설명합니다.**

[![Python](https://img.shields.io/badge/python-3.10+-3776AB.svg?style=flat&logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Microsoft Foundry](https://img.shields.io/badge/Microsoft_Foundry-Prompt_Agents-0078D4.svg?style=flat&logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/azure/foundry/agents/overview)
[![App Service](https://img.shields.io/badge/App_Service-web%20app%20%2B%20WebJob-0078D4.svg?style=flat&logo=microsoftazure&logoColor=white)](https://learn.microsoft.com/azure/app-service/)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

</div>

AzBrief는 Azure Updates 피드를 읽고 공지마다 짧은 해설서를 씁니다. 무엇이 바뀌었는지, 그 서비스가 무슨
일을 하는지, **우리** Azure 리소스에는 어떤 의미가 있는지, 할 일이 있다면 무엇인지 설명합니다.
해설서는 검색할 수 있는 Archive에 쌓이고 메일 다이제스트로도 전달됩니다.

> Automation Runbook 에디션은 [Networkdog/AzBrief](https://github.com/Networkdog/AzBrief)에 있습니다.
> Enterprise는 같은 목표에 Entra 전용 접근, 사설 네트워크, Admin 콘솔, Archive를 더한 에디션입니다.

- [해설서의 구성](#해설서의-구성)
- [동작 방식](#동작-방식)
- [대규모 환경](#대규모-환경)
- [빠른 시작](#빠른-시작)
- [배포](#배포)
- [권한](#권한)
- [네트워크](#네트워크)
- [운영](#운영)
- [Admin 콘솔과 진단](#admin-콘솔과-진단)
- [Archive](#archive)
- [구독자](#구독자)
- [설정](#설정)
- [API](#api)
- [개발](#개발)
- [Hosted Agent 버전에서 업그레이드](#hosted-agent-버전에서-업그레이드)
- [문제 해결](#문제-해결)

## 해설서의 구성

Azure 공지는 몇 문장으로 짧고, 독자가 그 서비스를 이미 안다고 가정합니다. AzBrief는 우리 조직을 잘 아는
Cloud Solution Architect가 기술 블로그에 쓰듯 공지를 다시 풀어 씁니다. 독자는 Azure에서 워크로드를 설계하거나
구축하고 운영하는 담당자입니다.

| 구성 | 내용 |
|---|---|
| **해설** | 1~2분이면 읽는 기술 블로그 형식의 글입니다. 서비스가 하는 일, 지금까지의 방식, 달라진 점, 사용 여부를 가르는 조건을 설명합니다. 그 서비스를 써 본 적이 없어도 읽을 수 있습니다 |
| **그림** | 말로 설명하기 어려운 것을 한 장에서 세 장까지 그립니다. 트래픽이 이제 어디로 가는지, 어떤 버전이 언제까지 지원되는지, 장애가 나면 무엇이 대신하는지 보여 주고, 사용 여부를 가르는 조건 하나를 함께 적습니다. 도움이 되면 비교표나 공식 구성도를 곁들입니다 |
| **우리 환경** | 관련 워크로드가 지금 어떻게 구성되어 있고 무엇이 달라지는지 설명합니다. 리소스는 영향의 종류별로 묶고 구독별로 보여 줍니다. 담당 팀이 구독 이름으로 자기 워크로드를 알아보기 때문입니다 |
| **할 일** | 동작이 멈추거나 지원이 끝나거나 보안이 약해지거나 기한이 있을 때만 씁니다. 기한, 대상, 단계, 주의 사항, 되돌리는 방법을 담습니다. 대부분의 업데이트에는 없습니다 |
| **참고 문서** | 해설의 근거가 된 공식 문서입니다 |

글, 섹션, 그림, 할 일의 제목은 문장이 아니라 명사로 끝나는 개조식입니다. 예: *Java 8·11·17 지원 종료*.

## 동작 방식

```text
App Service (Linux, 사이트 하나, 관리 ID 하나)
  WebJob, 5분마다            시간이 된 일정을 선점하고 다이제스트를 실행
  웹 앱                      /admin  /archive  /api/analyze, 수동 실행

  업데이트마다
    1 수집    코드           공지, 링크된 문서, 그 문서 안의 링크
    2 조사    에이전트       읽을 문서를 고르고(링크 2단계, Learn 검색 포함)
                             영향받는 리소스의 구성을 조회
    3 작성    에이전트       문서 전문을 근거로 글과 할 일을 작성
    4 검사    코드           링크, 날짜, 숫자, 리소스 이름, 분량; 필요하면 한 번 다시 작성
    5 그림    에이전트       그림이 필요한 개념마다 장면의 내용을 채움; 그리기는 코드가 하고,
                             코드와 reviewer가 그림을 출처와 대조
    6 교열    에이전트       모든 문장을 판정하고 어색한 문장을 고쳐 씀; 숫자, 이름, 링크가 그대로인
                             수정만 코드가 받아들임
    7 발행    코드           Archive 저장 후 메일 발송, 그다음 체크포인트

Microsoft Foundry            Prompt Agent 5개: researcher, writer, illustrator, reviewer, editor
Azure Resource Graph / ARM   앱의 관리 ID로 읽기만 수행
Blob 컨테이너 azbrief        entries/ (해설서)  state/ (체크포인트, Admin 설정)
```

- **분석은 App Service 안에서 돕니다.** Foundry에는 Prompt Agent 5개만 둡니다. 별도 런타임이나 에이전트
  프레임워크가 없고, 에이전트를 따로 배포하는 단계도 없습니다.
- **앱이 자기 에이전트를 직접 게시합니다.** 모델, 지침, 도구, 응답 스키마는 Foundry의 에이전트 버전에
  들어 있습니다. 각 역할을 처음 부를 때 실행 중인 앱 버전의 정의가 프로젝트에 없으면 새로 게시하고, 항상 그
  버전을 지정해 호출합니다. Foundry 포털에서 고친 내용은 덮어쓰므로
  [`instructions.py`](src/agent/instructions.py)를 수정하십시오.
- **요청은 상태를 남기지 않습니다**(`store=false`). 환경 정보가 담긴 대화가 Foundry 프로젝트에 쌓이지 않습니다.
- **그림은 생성하지 않고 그립니다.** illustrator는 *지원이 끝난다*, *트래픽이 어떤 길로 간다* 같은 장면 열두 개
  가운데 하나를 고르고 이름, 숫자, 날짜를 채웁니다. 그리기는 프로그램이 맡아
  ([`src/illustration`](src/illustration/README.md)) Archive에는 SVG로, 메일에는 PNG로 넣습니다. 그래서 그림 속 글자도
  본문과 똑같이 검사하고, 철자가 깨지지 않습니다.
- **reviewer**는 코드로 판단할 수 없는 것만 봅니다. 그림 전체가 말하는 내용이 출처와 같은지, 할 일의 명령이
  문서로 확인되는지(확인되지 않으면 싣지 않습니다), 업데이트가 구독자의 직무에 얼마나 중요한지 평가합니다.
- **editor**는 그림까지 완성된 해설서를 읽고 문장만 봅니다. 찾은 결함으로 100점 만점의 언어 점수를 계산해
  로그(`language_reviewed`)에 남깁니다. 해설서 20편을 비교했을 때, 새 작성 지침과 이 단계를 거치자 한국어
  독자가 읽다가 멈추는 문장이 한 편에 3.7개에서 1.2개로 줄었습니다.
- **검사는 또 다른 모델의 의견이 아니라 코드입니다.** 영향받는 리소스 묶음이 비었거나 일부만 담고 있으면 조사
  결과를 한 번 돌려보냅니다. 출처에 없는 숫자, 날짜, 링크, 리소스 이름이 있으면 초안을 한 번 돌려보내고, 그래도
  근거가 없으면 제거합니다.

업데이트 하나에 보통 1분 30초~3분, 입력 토큰 5만~20만 개를 쓰며 그중 절반가량은 캐시됩니다.

## 대규모 환경

구독 수백 개와 리소스 10만 개 이상을 전제로 설계했습니다.

- 개수는 `summarize` 쿼리로 세므로 해당 리소스가 아무리 많아도 정확합니다.
- 영향받는 리소스는 `Java 11: 2027년 9월 1일 지원 종료`처럼 **리소스에 생기는 일**을 기준으로 묶고, 묶음마다 정확한
  개수를 표시합니다. 구독 이름에 `prd`·`stg`·`dev`가 있으면 환경별 개수도 표시합니다.
- 그 아래에는 모든 묶음을 합친 **구독(워크로드)별 목록 하나**를 둡니다. 구독 이름, 묶음별 개수, 합계를 한 줄에 적어 담당
  팀이 자기 구독을 한 번만 찾으면 됩니다. 운영 구독을 먼저, 그다음 리소스가 많은 순서로 보여 줍니다. 12개까지의 묶음은
  리소스를 모두 구독 아래에 나열합니다.
- Archive의 해설서 화면에서는 모든 묶음의 리소스를 구독이나 이름으로 한 번에 찾고, 목록을 CSV로 내려받고, 같은 쿼리를
  Resource Graph Explorer에서 열 수 있습니다. 해설서에는 묶음마다 최대 5,000개를 저장하며, 이보다 많으면
  화면에 표시합니다.
- 동시에 분석하더라도 Resource Graph의 호출 한도(5초에 15회)를 넘지 않습니다.

## 빠른 시작

Python 3.10 이상, Azure CLI, Microsoft Foundry 프로젝트와 분당 10만 토큰 이상의 `gpt-6-luna` 배포가 필요합니다.
계정에는 Foundry 프로젝트의 **Foundry User**와 조사할 구독의 **Reader** 역할이 있어야 합니다.

```powershell
git clone https://github.com/Networkdog/AzBriefEnterprise.git
cd AzBriefEnterprise
python -m venv .venv; & .\.venv\Scripts\Activate.ps1     # Linux: source .venv/bin/activate
pip install -r requirements.txt
Copy-Item .env.example .env
az login --tenant <tenant-id>
```

`.env`에 `AZURE_TENANT_ID`와 `FOUNDRY_PROJECT_ENDPOINT`를 넣고 실행합니다.

```powershell
python -m scripts.test_local list                                 # 최근 공지
python -m scripts.test_local environment                          # 조사가 출발점으로 쓰는 환경 요약
python -m scripts.test_local analyze --latest                     # 가장 최근 업데이트 해설
python -m scripts.test_local analyze --from 2026-12-14 --to 2026-12-20
python -m scripts.test_local analyze --id 568586 --environment enterprise
```

`analyze`는 JSON 파일과 다이제스트 화면 하나를 `out/reports`에 만듭니다. 메일을 보내지 않고 Archive와
체크포인트도 건드리지 않습니다. `--environment retail|enterprise`를 지정하면 실제 테넌트 대신 가상의 회사를
사용합니다. `enterprise`는 구독 720개, 리소스 10만 개 규모입니다.

Azure 없이 화면만 보려면 다음을 실행합니다.

```powershell
python -m scripts.preview_web          # http://127.0.0.1:8765/archive, /admin
```

> 실시간 피드에는 업데이트가 약 200개만 있습니다. 더 오래된 날짜를 `--from`/`--to`로 지정하면
> `python -m scripts.crawl_azure_updates`로 만든 로컬 이력도 함께 사용합니다.

## 배포

[`infra/appservice/Deploy-AppService.ps1`](infra/appservice/Deploy-AppService.ps1)과
[`deploy-appservice.sh`](infra/appservice/deploy-appservice.sh)는 설정 파일 하나를 읽어 Bicep 템플릿과
패키지를 배포하고, Foundry 프로젝트와 모델 배포가 없으면 함께 만듭니다. 여러 번 실행해도 안전합니다. 배포자는
**Contributor**면 됩니다. 필요한 역할은 권한 관리자가 실행할 명령으로 출력하고, 요청할 때만 스크립트가 직접 할당합니다.

```powershell
az login
Copy-Item infra/appservice/deploy.config.example.json infra/appservice/deploy.config.json
# 아래 표를 보고 deploy.config.json 수정
./infra/appservice/Deploy-AppService.ps1 -WhatIfPreview      # 변경 사항만 확인(리소스 그룹이 없으면 만듦)
./infra/appservice/Deploy-AppService.ps1
```

| 상황 | 설정 |
|---|---|
| **KT 공용 환경** | 예시 파일을 그대로 씁니다. `Build-Package.ps1 -IncludeDeployKit`으로 키트를 만들고 [CUSTOMER_DEPLOY_KO.md](infra/appservice/CUSTOMER_DEPLOY_KO.md)를 따릅니다. 고객에게는 Azure CLI만 있으면 됩니다 |
| **기존 공용 리소스 사용** | `appServicePlan`(Linux, Basic 이상), `storageAccount`, `foundryEndpoint`를 지정합니다. 리소스가 사설망에만 열려 있으면 서브넷도 지정합니다 |
| **새 환경, 단독 구성** | 공용 리소스 항목을 비워 두면 Plan과 Storage Account를 만듭니다. 역할을 할당할 권한이 있으면 `-AssignRoleAssignments`를 추가합니다 |

Foundry **계정**은 미리 있어야 합니다. Foundry의 나머지 구성은 스크립트와 앱이 처리합니다.

만들어지는 리소스는 Linux 웹 앱(`PYTHON|3.12`, HTTPS 전용, FTPS와 기본 인증 게시 차단), 사용자 할당 관리 ID,
패키지에 포함된 WebJob, 선택 사항인 Private Endpoint입니다. 비밀을 쓸 때만 전용 Key Vault를 만듭니다.

스크립트는 새 버전이 실제로 시작했는지 확인한 뒤에만 성공이라고 알립니다. 그다음 [권한](#권한)을 할당하고 앱을 다시
시작한 뒤, `/admin`에서 **Run diagnostics**를 선택합니다. 모든 연결을 확인하고 에이전트를 게시합니다.

**GitHub Actions.** [`deploy-appservice.yml`](.github/workflows/deploy-appservice.yml)은 `main`에 푸시할 때마다
테스트와 패키징을 거친 뒤 OIDC로 로그인해 코드만 배포합니다. [배포 준비](.github/workflows/README.md)에 따라
구독과 기존 웹 앱을 한 번 지정합니다. 수동으로 배포할 때는 **Actions → Deploy to App Service → Run workflow**에서
`main`을 선택합니다.

**개발용 기반.** [`scripts/provision_appservice_platform.ps1`](scripts/provision_appservice_platform.ps1)은 고객의
플랫폼팀이 갖고 있을 VNet, Plan, 사설 Storage Account, Private Endpoint를 만들고 알맞은 `deploy.config.json`을
작성합니다.

## 권한

웹 앱과 WebJob은 사용자 할당 관리 ID 하나를 함께 씁니다. 다른 ID는 필요하지 않습니다.

| 역할 | 범위 | 용도 |
|---|---|---|
| **Reader** | 조사할 구독 또는 상위 관리 그룹 | Resource Graph와 ARM 조회. 이 ID가 읽을 수 있는 리소스만 해설에 나옵니다 |
| **Foundry User**(이전 이름 Azure AI User) | Foundry 프로젝트. 계정에 주면 다른 앱의 프로젝트까지 열립니다 | 에이전트 게시와 호출 |
| **Storage Blob Data Contributor** | 컨테이너 `azbrief` | Archive, 체크포인트, Admin 설정 |
| **Mail.Send**(Microsoft Graph 애플리케이션 권한) | 테넌트, 보내는 사서함으로 제한 가능 | Logic App 없이 직접 메일을 보낼 때 |
| **Key Vault Secrets User** | 전용 Key Vault | Key Vault 참조를 쓸 때만 |
| **Cost Management Reader** | 조사할 구독 | 선택 사항. 영향받는 리소스의 실제 비용 |

에이전트는 앱이 게시하므로 배포자에게는 Foundry 데이터 권한이 필요하지 않습니다.

## 네트워크

| 설정(`deploy.config.json`) | 효과 |
|---|---|
| `vnetIntegrationSubnetId` | 아웃바운드 VNet 통합. Storage, Key Vault, Foundry의 Private Endpoint에 연결할 때 씁니다 |
| `vnetRouteAllEnabled` | `true`(기본값)면 인터넷 트래픽도 VNet과 방화벽을 거칩니다. `false`면 App Service에서 바로 나가며, KT에서는 쓸 수 없습니다 |
| `webAppPublicNetworkAccess`, `allowedIpCidrs` | 인바운드 접근을 차단하거나, 지정한 주소에만 엽니다 |
| `privateEndpointSubnetId`, `enableWebAppPrivateEndpoint` | 사이트의 인바운드 Private Endpoint |

앱은 Azure Resource Manager, Resource Graph, Foundry, Blob Storage, Microsoft Entra ID,
`www.microsoft.com`(피드), `learn.microsoft.com`, 그리고 공지가 링크하는 호스트에 연결합니다. 이름, 포트, DNS
영역은 [NETWORK_REQUIREMENTS.md](infra/NETWORK_REQUIREMENTS.md)에 있습니다. 첫 실행 전에 방화벽에서 허용하십시오.
응답하지 않는 사이트는 진단이 모두 알려 줍니다.

## 운영

**일정.** `scheduleCronExpression`(기본값 `0 2 * * *`, UTC)은 보호된 일정입니다. 매일 실행할 시각은
**Admin → Schedules**에서 추가합니다. WebJob은 5분마다 시작해 시간이 된 일정만 선점합니다. 임대(lease)로 보호하므로
실행이 겹쳐도 같은 다이제스트를 두 번 만들지 않습니다. 앱이 내려가 있어 놓친 시각은 앱이 돌아오면 바로 실행하고,
실행하는 도중에 앱이 다시 시작되어 끊기면 20분 안에 처음부터 다시 실행합니다(최대 두 번).

**실행.** 체크포인트 이후에 공지된 업데이트를 골라 한 번에 `MAX_CONCURRENT_ANALYSES`개씩 해설하고, 해설서마다
Archive에 저장한 뒤 게시 주차와 수신자별로 다이제스트를 하나씩 보냅니다. 마지막으로 체크포인트를 옮깁니다. 첫 실행은
직전 24시간부터 시작합니다. preview가 정식 출시로 바뀌거나 지원 종료일이 미뤄져 공지 내용이 달라지면 그날의 새
소식으로 다시 다룹니다.

| 상태 | 의미 |
|---|---|
| `completed` | 고른 업데이트를 모두 해설했고 요청한 메일이 모두 접수되었습니다 |
| `partial` | 일부 업데이트나 메일이 실패했거나 미뤄졌습니다. 이유는 **Issues** 목록에 있습니다 |
| `failed` | 실행이 중단되었습니다. 처리하지 못한 업데이트 앞에서 체크포인트가 멈춥니다 |

- 업데이트 하나만 실패하면 다이제스트에 공지 링크와 함께 표시합니다. 세 번 연속 실패하면 실행을 멈추고, 다음 실행에서
  그 업데이트를 다시 처리합니다.
- 해설서를 Archive에 저장하지 못하면 메일을 보내지 않고 체크포인트도 옮기지 않습니다.
- 체크포인트는 빠짐없이 처리한 구간까지만 움직이고 뒤로 가지 않습니다. 피드에는 최근 공지 200건만 있으므로, 오래
  멈췄다가 다시 시작하면 그보다 앞선 공지는 공지 API에서 가져옵니다.
- `RUN_TIME_BUDGET_S`(11시간)를 넘기면 플랫폼이 프로세스를 중단하기 전에 나머지를 다음 실행으로 미룹니다.

**메일.** `MAIL_ENABLED=true`면 관리 ID로 Microsoft Graph에서 보냅니다. `MAIL_LOGIC_APP_URL`이 있으면 공용
Logic App을 거칩니다. Office 365 Outlook 방식을 포함한 릴레이는 [infra/logicapp/README.md](infra/logicapp/README.md)를
보십시오. 메일을 끄면 다이제스트를 로그로만 남깁니다.
GitHub Actions는 코드만 배포합니다. 공용 릴레이를 쓰려면 앱 전용 Key Vault에 콜백 URL을 저장하고
`mailLogicAppSecretName`에 비밀 이름을 지정하세요. 트리거 접근과 발신 계정 연결은 따로 확인합니다.

**메일 속 그림**은 메일에 첨부해 함께 보냅니다. Outlook과 Gmail은 SVG를 표시하지 않고, 외부에서 불러와야 하는
그림도 막기 때문입니다. 이전 버전의 릴레이 워크플로는 첨부를 버립니다. 앱은 릴레이가 그림을 전달하는지 먼저 물어보고,
[infra/logicapp](infra/logicapp/README.md)의 워크플로를 다시 배포할 때까지 그림 내용을 글로 대신합니다. 진단의
**Mail** 항목에서 확인할 수 있습니다. 사서함 하나는 5분에 150MB까지만 보낼 수 있습니다. 그림이 많은 다이제스트를 100명에게
보내면 10분가량 걸릴 수 있으며, 앱은 Microsoft Graph가 요청한 시간만큼 기다렸다가 이어서 보냅니다.

**다이제스트.** 첫 화면은 신문 1면처럼 배치합니다. 제호 아래 한 줄에 업데이트 수, 조치가 필요한 건수, 첫 기한을 적습니다. 가장
중요한 업데이트가 머리기사이고, 조치가 필요한 나머지를 이어서 크게, 그 밖의 소식을 여러 단으로 싣습니다. 소식마다 해당 리소스
수를 표시합니다. 구독자의 직무와 거리가 먼 업데이트는 빼지 않고 첫 화면 끝에 한 줄로 접어 둡니다. 누군가 조치해야 하는
글이면 그 줄에 표시합니다.

제목을 누르면 같은 메일의 아래쪽에 있는 해설로 이동합니다. 해설마다 번호를 적은 머리띠로 시작하며, 조치가 필요하면 머리띠가
빨간색입니다. 끝에는 어느 해설이 끝났는지 적고 첫 화면으로 돌아가는 링크를 둡니다. 접어 둔 업데이트의 해설은 맨 뒤에 옵니다.
메일 한 통에 해설을 30편까지 싣고, 그보다 많으면 할 일이 있는 해설만 더 싣습니다. 나머지는 Archive로 연결합니다. 배치는 메일을
읽는 창의 폭을 따라 휴대폰의 1단부터 최대 828픽셀의 3단까지 바뀝니다. Gmail은 메일이 약 102KB를 넘으면 뒷부분을 자릅니다.
해설 네 편쯤 뒤가 여기에 해당하며, 전체 메일을 열면 나머지가 보이고 제목 링크도 동작합니다.

새 Outlook처럼 지원하는 앱에서는 접어 둔 업데이트의 요약과 나머지 구독을 제자리에서 펼칠 수 있습니다. 영향도 같은 평가에
마우스를 올리면 뜻을 보여 주고, 앞쪽 그림은 몇 초 동안 움직입니다. 모두 덤이므로 기존 Outlook에서는 이런 기능 없이 같은 메일이
보이며, 빠지는 내용은 없습니다.

메일과 Archive는 디자인이 같습니다. 흰 바탕에 먹색 글자를 쓰고, 급한 것과 링크만 짙은 빨강으로 표시합니다. 글꼴은 Noto Sans KR과
Apple SD Gothic Neo만 씁니다(일본어는 Noto Sans JP). 둘 다 없는 Windows에서만 맑은 고딕으로 보입니다.

**로그.** JSON 로그가 App Service 로그 스트림에 남습니다. `OTEL_ENABLED=true`면 Application Insights로도 보냅니다.
분석 하나에서 나온 이벤트는 모두 `trace_id`가 같습니다. `analysis_complete`에는 소요 시간, 토큰, 문서와 쿼리 수가
있습니다. 프롬프트와 리소스 내용은 기록하지 않습니다.

## Admin 콘솔과 진단

`/admin`에서 구성 상태, 수동 실행(체크포인트, 기간, 최근 N개, ID나 URL 하나), 일정, 조직 소개, 구독자, 관리자, 최근
업데이트를 다룹니다. 수동 실행은 선택했을 때만 메일을 보내며 예약 실행의 체크포인트를 옮기지 않습니다.

**조직 소개(Organization).** 조직이 Azure에서 무엇을 운영하는지, 어떤 워크로드가 중요한지, 어떤 규정을 따르는지 몇 문장으로 적습니다.
작성 에이전트가 업데이트의 의미를 업무에 맞춰 설명할 때 씁니다. 선택 사항이며 4,000자까지 넣을 수 있습니다.

**로그인**은 `entra`(App Service 인증과 허용 목록) 또는 `password`(내장 로그인 화면, KT 키트의 기본값)입니다. 허용
목록이 비어 있으면 아무도 들어올 수 없고, 콘솔을 끄면 404로 응답합니다.

**Run diagnostics**는 앱의 ID로 모든 의존 서비스를 호출해 상태, 오류 코드, 요청 ID, 해결 방법을 보여 줍니다.

| 구분 | 확인 내용 |
|---|---|
| 관리 ID | 서비스별 토큰 발급 |
| Microsoft Foundry | 에이전트 5개가 이 버전과 같은지 확인하고(없거나 다르면 게시), 모델 배포마다 짧은 응답을 받아 봅니다 |
| Azure 환경 | 읽을 수 있는 구독 수와 보이는 리소스 수 |
| Storage, Key Vault | 읽기, 쓰기, 목록 권한과 참조하는 모든 비밀 |
| 메일, 네트워크 | Logic App 트리거 또는 `Mail.Send`, 그림을 그리고 전달할 수 있는지, Azure Updates 피드와 앱이 여는 모든 공개 사이트 |

**Configuration status**가 정상이면 설정값이 있다는 뜻일 뿐입니다. 실제로 동작하는지는 진단으로 확인하고, 실행이 실패한
이유는 **Manual runs → View → Issues**에서 확인하십시오.

## Archive

`/archive`에서 모든 해설서를 보고, 검색하고, 거릅니다. 분석 하나는 바뀌지 않는 Blob 하나(`entries/<id>.json`)이고 검색
정보는 Blob 메타데이터에 있습니다. 같은 업데이트를 다시 분석하면 새 버전이 추가됩니다. 이전 형식의 보고서는 읽을 때
새 형식으로 바꿔 보여 줍니다.

Archive에는 모두가 함께 보는 해설서만 저장합니다. 구독자별 번역, 범위를 좁힌 판, 역할 평가는 저장하지 않습니다.
`entra` 로그인에서는 `ARCHIVE_ALLOWED_PRINCIPALS`에 독자를 지정합니다. 관리자는 언제나 읽을 수 있습니다.

## 구독자

**Admin → Subscribers**나 `SUBSCRIBERS` 설정에서 관리합니다.

```json
[{"email": "infra@co.com", "name": "김인프라", "role": "AKS와 네트워크 운영", "language": "ko",
  "management_groups": [], "subscriptions": ["<id>"], "resource_groups": [],
  "focus_services": ["AKS", "Front Door"], "alert_level": "important_and_above"}]
```

| 항목 | 효과 |
|---|---|
| `language` | 언어마다 한 번씩 번역합니다. `ko`, `en`, `ja`에는 전용 글쓰기 규칙이 있습니다 |
| `role`, `focus_services` | 이 직무에 업데이트가 얼마나 중요한지 평가합니다. 중요한 글은 이유 한 문장과 함께 맨 앞에 싣습니다. 직무와 거리가 먼 글은 빼지 않고 첫 화면에 제목만 남기며, 해설은 맨 뒤에 싣습니다 |
| `management_groups`, `subscriptions`, `resource_groups` | 범위 밖의 리소스를 빼고 개수를 다시 셉니다. 공용 Archive 링크는 넣지 않습니다 |
| `alert_level` | `all`, `important_and_above`, `critical_only`(할 일이 있거나 영향이 큰 업데이트) |

**언어 추가:** [`src/i18n/__init__.py`](src/i18n/__init__.py)에 등록합니다. `src/i18n/labels/<code>.py`의 화면 문구와
`src/agent/instructions.py`의 글쓰기 규칙은 선택 사항입니다. 없는 문구는 `fallback`에 지정한 언어로 표시하며 기본값은
한국어입니다. 영어로 보이게 하려면 `fallback="en"`을 지정하십시오.

## 설정

프로세스를 시작하는 데 필요한 설정은 `AZURE_TENANT_ID` 하나이고, 해설서를 쓰려면 `FOUNDRY_PROJECT_ENDPOINT`가 더
필요합니다. App Service에서는 템플릿이 필요한 값을 설정합니다. 그 밖의 설정은 `deploy.config.json`의 `appSettings`에
넣으십시오. 배포할 때마다 앱 설정을 모두 새로 쓰므로 Portal에서 바꾼 값은 사라집니다.

<details>
<summary>전체 설정</summary>

| 변수 | 설명 | 기본값 |
|---|---|---|
| `AZURE_TENANT_ID` | Microsoft Entra 테넌트 | 필수 |
| `AZURE_CLIENT_ID` | 사용자 할당 관리 ID의 클라이언트 ID. 로컬 `az login`에서는 비워 둡니다 | |
| `AZBRIEF_SUBSCRIPTION_IDS` | 조사할 구독을 쉼표로 나열합니다. 비우면 읽을 수 있는 모든 구독입니다 | |
| `FOUNDRY_PROJECT_ENDPOINT` | `https://<account>.services.ai.azure.com/api/projects/<project>` | |
| `FOUNDRY_MODEL_DEPLOYMENT` | 에이전트가 쓰는 모델 배포 | `gpt-6-luna` |
| `FOUNDRY_WRITING_MODEL_DEPLOYMENT` | writer와 editor만 쓸 다른 모델 배포. `gpt-6.1-terra` 같은 더 큰 모델은 글이 더 자연스럽고, 비교해 보니 사실 오류도 적었습니다. 해설서 한 편에 약 0.05달러가 더 듭니다. 이 배포도 분당 10만 토큰 이상이어야 합니다 | |
| `FOUNDRY_AGENT_TIMEOUT_S` | 에이전트 요청 하나의 제한 시간 | `300` |
| `MAX_CONCURRENT_ANALYSES` | 동시에 분석하는 업데이트 수. 토큰 할당량이 작으면 낮춥니다 | `3` |
| `RUN_TIME_BUDGET_S` | 실행 한 번의 제한 시간. `0`이면 제한하지 않습니다 | `39600` |
| `ORGANIZATION_PROFILE` | 기본 조직 소개 | |
| `REPORT_LANGUAGE` | Archive의 언어이자 구독자의 기본 언어 | `ko` |
| `SUBSCRIBERS` | 구독자 JSON | |
| `SCHEDULE_CRON_EXPRESSION` | 보호된 일정, UTC | `0 2 * * *` |
| `SCHEDULE_DISPATCH_ENABLED` | WebJob이 시간이 된 일정만 실행합니다 | App Service에서 `true` |
| `ADMIN_CONFIGURATION_SOURCE` | `managed`(Admin에서 편집) 또는 `environment`(설정값만 사용) | `managed` |
| `AUTOMATIC_RUN_TIMES_UTC` | `environment` 방식의 추가 시각. 예: `["14:30"]` | `[]` |
| `CHECKPOINT_BLOB_URL`, `ADMIN_CONFIG_BLOB_URL`, `ARCHIVE_BLOB_CONTAINER_URL` | Blob Storage에 두는 상태 | |
| `CHECKPOINT_FILE_PATH`, `ARCHIVE_FILE_PATH` | 개발용 로컬 파일 | |
| `ARCHIVE_BASE_URL` | 메일에 넣는 Archive 링크의 기본 주소 | |
| `ADMIN_UI_ENABLED`, `ARCHIVE_UI_ENABLED` | `/admin`과 `/archive` 제공 | `false` |
| `AUTH_PROVIDER` | `entra` 또는 `password` | `entra` |
| `ADMIN_ALLOWED_PRINCIPALS`, `ARCHIVE_ALLOWED_PRINCIPALS` | 허용할 UPN, 개체 ID, (Archive는) 그룹 ID | |
| `ADMIN_USERNAME`, `ADMIN_PASSWORD_HASH`, `ADMIN_PASSWORD` | 내장 로그인. 비밀번호는 Key Vault 참조로도 넣을 수 있습니다 | `admin` |
| `AUTH_SESSION_HOURS` | 내장 로그인 세션의 유지 시간 | `8` |
| `API_KEY` | `/api/analyze`의 키. 없으면 이 API를 쓸 수 없습니다. Key Vault 참조로 넣는 편이 좋습니다 | |
| `MAIL_ENABLED` | 로그 대신 메일로 보냅니다 | `false` |
| `EMAIL_SENDER_ADDRESS`, `EMAIL_RECIPIENT_ADDRESS` | 보내는 사서함과 기본 수신자 | |
| `MAIL_LOGIC_APP_URL`, `MAIL_LOGIC_APP_AUDIENCE` | 공용 Logic App 릴레이 | |
| `LOG_LEVEL`, `LOG_FILE_ENABLED` | 로그 | `INFO`, `true` |
| `OTEL_ENABLED`, `APPLICATIONINSIGHTS_CONNECTION_STRING` | Application Insights로 내보내기 | `false` |

</details>

## API

```http
POST /api/analyze
X-API-Key: <key>
Content-Type: application/json

{"update_url": "https://azure.microsoft.com/updates?id=568586", "send_email": false}
```

`API_KEY`를 설정해야 쓸 수 있습니다. 키가 없어도 Admin 콘솔에 로그인하면 같은 분석을 실행할 수 있습니다. 해설서를
Archive에 저장한 뒤 응답합니다.

```json
{"status": "success", "update_id": "568586", "headline": "...", "summary": "...",
 "is_relevant": true, "relevance": "relevant", "affected_resources_count": 2, "action_count": 1,
 "email_sent": false, "archive_id": "...", "archive_url": "..."}
```

분석은 보통 1분 30초~3분 걸립니다. App Service는 230초가 지나면 요청을 끊지만 분석은 계속되고, 해설서는 Archive에 남습니다.
`GET /health`는 프로세스가 준비되었는지 알려 줍니다. `/api/admin/*`와 `/api/archive/*`는 화면에서 쓰는 API이고 로그인
세션이 필요합니다.

## 개발

```powershell
python -m pytest tests -o "addopts=" -x                 # 단위 테스트, Azure 불필요
python -c "import src, src.main, src.scheduler"         # 커밋 전에 반드시 통과
python -m scripts.test_local analyze --latest 5 --judge # 실제 해설서와 점수
python -m scripts.preview_email                         # 샘플 해설서로 만든 다이제스트
node tests/browser/check_layout.mjs                     # 다섯 가지 폭의 화면 검사, preview_web 필요
az bicep build --file infra/appservice/main.bicep --outfile infra/appservice/azuredeploy.json
```

`--judge`는 reviewer 에이전트로 정확성, 처음 읽는 사람의 이해도, 환경에 대한 통찰, 그림, 간결함, 할 일을 채점하고
editor 에이전트로 언어를 채점합니다. 점수는 참고용이므로 글도 직접 읽으십시오. 이미 만든 해설서의 언어는
`python -m scripts.test_local language <폴더>`로 채점하며, `--judge-model`로 더 큰 모델을 지정할 수 있습니다.

| 디렉터리 | 내용 |
|---|---|
| [`src/agent`](src/agent/README.md) | 파이프라인: 문서, 조사, 작성, 검사, 그림, 에이전트, 지침 |
| [`src/illustration`](src/illustration/README.md) | 장면: 그림이 말하는 내용, 그리는 코드, PNG 변환 |
| [`src/services`](src/services/README.md), [`src/rss`](src/rss/README.md) | Resource Graph, ARM, 비용, Microsoft Learn, Blob 저장소, 피드 |
| `src/orchestrator.py`, `src/delivery.py`, `src/scheduler.py` | 실행, 수신자별 판, WebJob 진입점 |
| `src/report_html.py`, [`src/email`](src/email/README.md) | 웹과 메일의 해설서 화면, 다이제스트, 전송 |
| [`src/archive`](src/archive/README.md), [`src/admin`](src/admin/README.md), [`src/ui`](src/ui/README.md) | 화면과 API |
| [`src/i18n`](src/i18n/README.md) | 언어와 화면 문구 |
| [`infra`](infra/README.md), [`infra/appservice`](infra/appservice/README.md), [`infra/logicapp`](infra/logicapp/README.md) | Bicep, 배포 키트, 시작 스크립트와 WebJob, 메일 릴레이 |
| [`scripts`](scripts/README.md), [`tests`](tests/README.md) | 도구와 테스트 |

기여 규칙은 [`.github/copilot-instructions.md`](.github/copilot-instructions.md)에 있습니다.

## Hosted Agent 버전에서 업그레이드

이전 버전은 Foundry Hosted Agent와 Prompt Agent 5개로 분석했습니다.

1. 기존 `deploy.config.json`으로 전과 같이 배포합니다. `foundryAgentName`과 `foundryAgentVersion`은 무시합니다.
   `foundryModelDeployment`의 기본값은 `gpt-6-luna`입니다. 코드만 배포하는 환경에서 모델 배포 이름이 다르면 앱 설정
   `FOUNDRY_MODEL_DEPLOYMENT`를 지정합니다. 이전 키트는 이 배포를 용량 50으로 만들었으므로 100 이상으로 늘립니다.
2. 조사할 구독의 **Reader**를 **웹 앱의 관리 ID**에 할당합니다. 이전에는 Hosted Agent의 ID가 갖고 있던 역할입니다.
3. 진단을 실행합니다.
4. Foundry 프로젝트를 정리합니다. 에이전트 `azbrief-analysis-hosted`, `azbrief-coordinator`,
   `azbrief-resource-graph`, `azbrief-azure-api`, `azbrief-report-writer`, `azbrief-quality-reviewer`와 Hosted Agent
   ID의 역할 할당이 대상입니다.

기존 Archive 항목은 그대로 읽을 수 있습니다. `AZBRIEF_SUBSCRIPTION_IDS`가 없으면 이제 읽을 수 있는 모든 구독을
조사하며, `AZURE_SUBSCRIPTION_ID`는 더 이상 쓰지 않습니다. `/api/analyze` 응답에서 `relevance_reason`과
`recommendations_count`가 빠졌습니다. 조직 소개를 저장한 뒤에는 이전 버전이 `state/admin-config.json`을 읽지 못합니다.

## 문제 해결

| 증상 | 원인과 해결 |
|---|---|
| 모든 해설서가 우리 환경과 관련 없다고 나옵니다 | 관리 ID가 구독을 읽지 못합니다. 진단의 **Azure environment** 항목을 확인하십시오 |
| Foundry 진단이 403입니다 | Foundry 프로젝트에 **Foundry User**가 없거나, 할당한 지 10분이 지나지 않았습니다 |
| Foundry 진단이 404입니다 | 프로젝트 엔드포인트가 다르거나 `FOUNDRY_MODEL_DEPLOYMENT`에 적은 배포가 없습니다 |
| 실행이 느리거나 429로 끝납니다 | 모델 배포의 분당 토큰이 부족합니다. 한도보다 큰 요청은 항상 거절되므로 10만 이상이어야 합니다. 그래도 느리면 용량을 늘리거나 `MAX_CONCURRENT_ANALYSES`를 낮춥니다 |
| 역할이 있는데도 연결하지 못합니다 | Private DNS 영역이 통합 VNet에 연결되지 않았거나, Storage 방화벽이 막고 있거나, 네트워크가 공개 사이트를 막고 있습니다. 진단에서 어느 쪽인지 알 수 있습니다 |
| 사이트가 `403 Ip Forbidden`으로 답합니다 | 응답 헤더 `x-ms-forbidden-ip`의 주소를 `allowedIpCidrs`에 넣고 다시 배포합니다. 프록시를 거치면 IP 확인 사이트에 나오는 주소와 다를 수 있습니다 |
| `/admin`이 404입니다 | 콘솔이 꺼져 있거나, `entra` 로그인에 클라이언트 ID나 허용 목록이 없습니다 |
| 로그인이나 `/api/analyze`가 503이고 Key Vault 참조를 읽지 못했다고 나옵니다 | **Key Vault Secrets User**가 없거나, 역할을 할당한 뒤 참조를 새로 고치지 않았습니다. 다시 시작하는 것만으로는 다시 읽지 않습니다: `az rest --method post --url "https://management.azure.com/<웹 앱 리소스 ID>/config/configreferences/appsettings/refresh?api-version=2023-12-01"` |
| 다이제스트가 시작되지 않습니다 | Always On이 꺼져 있거나, WebJob이 멈췄거나, `WEBSITE_SKIP_RUNNING_KUDUAGENT`가 `false`가 아닙니다 |
| 메일이 로그에만 남습니다 | `MAIL_ENABLED`가 `false`이거나 보내는 사서함 또는 수신자가 없습니다 |
| 메일에 그림 대신 글이 나옵니다 | 릴레이 워크플로가 앱보다 오래되었거나 패키지에 그림 변환기가 없습니다. 진단의 **Pictures in mail**에서 어느 쪽인지 확인합니다 |
| 같은 업데이트를 두 번 처리합니다 | 체크포인트가 움직이기 전에 실행이 멈췄습니다. 업데이트를 건너뛰지 않으려는 동작입니다 |

## 라이선스

MIT 라이선스입니다. [LICENSE](LICENSE)를 보십시오.
