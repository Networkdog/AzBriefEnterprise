# AzBrief 배포 안내

AzBrief는 Azure 공지를 읽고 우리 환경에 맞춘 해설서를 만들어 웹(Archive)과 메일로 전달합니다. `azbrief-customer-kit.zip`의
압축을 풀면 Azure CLI(`az`)만으로 `sub-az01-og084902-stg-cloudwiz` 구독에 배포할 수 있습니다. Docker, Python, Bicep은
설치하지 않아도 됩니다.

네트워크 담당자가 2번의 도메인을 방화벽에서 허용하고, 배포 담당자가 1번을 실행하고, 권한 관리자가 3번의 역할을
부여하면 사용할 수 있습니다.

## 1. 빠른 실행 (3단계)

1. Azure CLI로 로그인합니다: `az login`
2. 설정 파일을 복사합니다. 메일을 쓰려면 `emailSenderAddress`(발신 사서함)와 `emailRecipientAddress`(기본 수신자)를
   입력합니다. 기본 방식은 Microsoft Graph입니다. 공용 릴레이를 쓰려면 4번의 릴레이 설정도 입력하십시오.
3. 압축을 푼 폴더에서 스크립트를 실행합니다. 처음에는 변경 사항만 먼저 확인하는 편이 좋습니다(앱 리소스 그룹이 없으면
   이때 만듭니다).

```powershell
Copy-Item .\deploy.config.example.json .\deploy.config.json
.\Deploy-AppService.ps1 -WhatIfPreview     # 변경 사항만 확인
.\Deploy-AppService.ps1
```

```bash
cp ./deploy.config.example.json ./deploy.config.json
chmod +x deploy-appservice.sh
./deploy-appservice.sh --what-if           # 변경 사항만 확인
./deploy-appservice.sh
```

중간에 끊기면 같은 명령을 다시 실행하십시오. 이미 만든 리소스는 그대로 두고 이어서 진행합니다.

`Deployment succeeded`는 앱이 시작한 것까지 확인했다는 뜻입니다. `NOT verified`가 나오면 파일은 올라갔지만 앱이
시작했는지 확인하지 못한 것이니, 함께 나오는 `/api/health` 주소를 사내망에서 열어 보십시오. 앱이 시작하지 못하면
스크립트가 원인과 로그를 보는 명령을 알려 주고 멈춥니다.

## 2. 사전 확인 사항

- **배포 권한**: 앱 리소스 그룹과 공용 리소스 그룹(`common`, `network`, `ai`)의 `Contributor`면 됩니다. 스크립트는 역할을
  할당하지 않고 Storage에 직접 쓰지 않습니다.
- **실행 위치**: 사내망이나 Jumpbox에서 실행하십시오. `management.azure.com`, `login.microsoftonline.com`,
  `<웹 앱>.scm.azurewebsites.net`에 연결할 수 있어야 합니다. 외부망에서 실행하면 이 구독에서만 배포하는 PC의 IP를 잠시
  허용했다가 닫습니다.
- **방화벽**: 앱에서 인터넷으로 나가는 트래픽은 모두 VNet과 Hub Firewall을 거칩니다. 아래 도메인(TCP 443)을 **배포하기 전에**
  허용해 달라고 네트워크 담당자에게 요청하십시오.
- **모델**: 스크립트가 Foundry에 모델 `gpt-6-luna`를 `azbrief-gpt-6-luna`라는 이름으로 배포합니다. 만들지 못했다는 경고가
  나오면 AI 리소스 그룹 담당자에게 버전 `2026-09-22`, Global Standard, 용량 **100 이상**을 요청하십시오. 분당 10만 토큰보다
  작으면 문서가 긴 업데이트를 처리하지 못합니다.
- **키트 전달**: `@kt.com` 메일은 압축 파일 안의 `.ps1`과 `.sh`를 걸러 냅니다. 암호 압축이나 Teams, SharePoint로 전달하십시오.

| 허용할 도메인 | 용도 | 구분 |
|---|---|---|
| `management.azure.com` | Azure 환경 조사 | 필수 |
| `www.microsoft.com` | Azure 공지 | 필수 |
| `learn.microsoft.com`, `aka.ms` | 공지가 링크하는 기술 문서 | 필수 |
| `graph.microsoft.com` | Microsoft Graph로 직접 발송 | 직접 발송할 때만 필수 |
| 공용 Logic App의 호스트 | 릴레이로 메일 발송 | 릴레이를 쓸 때만 필수. 앱에서 사설 IP로 연결해야 합니다 |
| `azure.microsoft.com`, `go.microsoft.com`, `techcommunity.microsoft.com`, `devblogs.microsoft.com`, `developer.microsoft.com`, `dotnet.microsoft.com`, `blog.fabric.microsoft.com`, `community.fabric.microsoft.com`, `azure.github.io`, `microsoft.github.io`, `github.com`, `code.visualstudio.com`, `docs.databricks.com`, `www.postgresql.org` | 공지가 링크하는 블로그와 예제. 막혀 있으면 그 페이지만 빼고 씁니다 | 권장 |

| 구분 | 리소스 |
|---|---|
| 앱 리소스 그룹에 새로 만듦 | 웹 앱 `app-az01-stg-cloudwiz-msp-azbrief-01`, User-Assigned Managed Identity `umi-az01-stg-cloudwiz-msp-azbrief-01`, 웹 앱의 Private Endpoint |
| 없을 때만 만듦 | Foundry 프로젝트 `proj-az01-stg-cloudwiz-msp-azbrief-01`, 모델 배포, Storage의 Blob Private Endpoint, VNet 통합 서브넷(`/27`) |
| 그대로 재사용 | App Service Plan, Storage Account, Log Analytics, VNet, Foundry 계정 |

VM, 컨테이너, 데이터베이스, 공용 Key Vault는 사용하지 않습니다.

## 3. 배포 완료 후 권한 관리자(Owner / RBAC 관리자) 요청 사항

앱은 User-Assigned Managed Identity 하나만 사용합니다. 배포가 끝나면 이 ID(`principalId`)에 아래 역할을 할당하는 명령이 화면에
나옵니다. 그대로 권한 관리자에게 전달하십시오. 관리 그룹 이름만 채우면 실행할 수 있습니다.

| 대상 | 역할 | 범위와 용도 |
|---|---|---|
| 조사할 Azure 구독 | `Reader` | 구독을 모두 포함하는 관리 그룹 또는 각 구독. 앱은 이 ID가 읽을 수 있는 구독만 조사합니다 |
| Foundry 프로젝트 `proj-az01-stg-cloudwiz-msp-azbrief-01` | `Foundry User`(이전 이름 `Azure AI User`) | 이 프로젝트에만 부여합니다. 앱이 에이전트를 게시하고 호출합니다. 계정에 부여하면 다른 앱의 프로젝트까지 열립니다 |
| Foundry 계정 `aif-az01-stg-cloudwiz-msp-01` | `Reader` | 위에서 이 구독에 `Reader`를 부여했다면 따로 필요 없습니다 |
| Storage `staz01stgcloudwizmsp01` | `Storage Blob Data Contributor` | 컨테이너 `azbrief`. 해설서와 실행 상태를 저장합니다. 컨테이너는 역할을 받은 앱이 만들기 때문에 Portal에는 아직 없습니다. 화면에 나온 명령으로 할당하십시오 |
| Microsoft Graph | 애플리케이션 권한 `Mail.Send` | 직접 발송할 때만 필요합니다. Exchange Online에서 보내는 사서함으로 제한할 수 있습니다 |
| 앱 전용 Key Vault | `Key Vault Secrets User` | 공용 릴레이를 쓸 때 앱이 콜백 URL을 읽습니다 |

역할을 부여한 뒤 다음 순서로 확인합니다.

1. 앱을 다시 시작합니다. Key Vault를 쓰도록 설정했다면 화면에 함께 나온 참조 새로 고침 명령을 먼저 실행하십시오. 다시
   시작하는 것만으로는 비밀을 다시 읽지 않습니다.
   `az webapp restart -g rg-az01-og084902-stg-cloudwiz-msp-azbrief-01 -n app-az01-stg-cloudwiz-msp-azbrief-01`
2. `https://app-az01-stg-cloudwiz-msp-azbrief-01.azurewebsites.net/admin`에 로그인합니다. 처음 아이디와 비밀번호는
   `admin` / `password`이므로 [바로 바꾸십시오](#비밀번호-바꾸기).
3. **Run diagnostics**를 선택합니다. 앱이 에이전트를 게시하고 모든 연결을 확인합니다. 실패한 항목에는 원인과 해결 방법이
   나옵니다. 역할을 방금 부여했다면 10분쯤 뒤에 다시 실행하십시오.
4. **Manual runs**에서 최근 업데이트 1건을 메일 없이 실행합니다. 몇 분 안에 `/archive`에 해설서가 나타납니다.

**Organization**에 회사의 주요 워크로드와 지켜야 할 규정을 몇 문장 적어 두면 해설서가 우리 상황에 더 맞게 나옵니다.

## 4. `deploy.config.json` 항목 요약

자주 바꾸는 항목입니다. 모든 항목의 설명은 `deploy.config.example.json` 끝의 `_fieldReference`에 있습니다.

| 구분 | 항목 | 설명 |
|---|---|---|
| **Required** | `resourceGroup`, `webAppName` | 앱 전용 리소스 그룹과 웹 앱 이름 |
| **Optional** 메일 | `enableMail`, `emailSenderAddress`, `emailRecipientAddress` | 발송 여부, 보내는 사서함, 기본 수신자. 수신자별 언어와 담당 범위는 Admin의 Subscribers에서 정합니다 |
| **Optional** 릴레이 | `keyVault`, `mailLogicAppSecretName` | 앱 전용 Key Vault와 콜백 URL을 저장한 비밀 이름입니다. URL 자체는 입력하지 마십시오. 릴레이 담당자가 워크플로와 발신 계정 연결을 확인한 뒤 발송을 켭니다 |
| **Optional** 조사 | `targetSubscriptionIds` | 조사할 구독을 제한합니다. 비우면 관리 ID가 읽을 수 있는 모든 구독입니다 |
| **Optional** 모델 | `foundryEndpoint`, `foundryModelDeployment` | Foundry 프로젝트 주소와 모델 배포 이름. 다른 배포를 쓰려면 이름을 바꿉니다 |
| **Optional** 일정 | `scheduleCronExpression` | 매일 실행하는 시각(UTC). 기본값은 한국 시각 오전 11시입니다 |
| **Optional** 접속 | `allowedIpCidrs`, `webAppPublicNetworkAccess`, `enableWebAppPrivateEndpoint` | 접속을 허용할 공인 IP와 Private Endpoint. 공인 IP 허용은 이 구독에서만 쓸 수 있습니다. 사이트가 `403 Ip Forbidden`으로 답하면 응답 헤더 `x-ms-forbidden-ip`의 주소를 추가하십시오 |
| **Optional** 네트워크 | `vnetIntegrationSubnetId`, `privateEndpointSubnetId`, `vnetRouteAllEnabled` | 비워 둔 VNet 통합 서브넷은 쓰지 않는 `/27`을 고르거나 새로 만듭니다. 이 구독에서는 `vnetRouteAllEnabled`를 항상 `true`로 처리합니다 |
| **Optional** 그 밖의 설정 | `appSettings` | 앱 설정을 이름과 값으로 지정합니다. 동시에 분석하는 수(`MAX_CONCURRENT_ANALYSES`), 해설서 언어(`REPORT_LANGUAGE`: `ko`, `en`, `ja`), 글을 쓰는 에이전트만 사용할 더 큰 모델의 배포 이름(`FOUNDRY_WRITING_MODEL_DEPLOYMENT`) 같은 값입니다. 배포할 때마다 앱 설정을 새로 쓰므로 Portal에서 바꾼 값은 사라집니다 |
| **Optional** 로그인 | `authProvider`, `adminUsername`, `adminPasswordHash`, `entraClientId`, `operatorObjectIds` | 기본은 아이디와 비밀번호이며, Microsoft Entra ID로 바꿀 수 있습니다 |

### 비밀번호 바꾸기

```powershell
.\Deploy-AppService.ps1 -AdminPassword (Read-Host '새 비밀번호' -AsSecureString)
```

비밀번호는 해시로만 저장합니다. 다음에 이 인자 없이 배포해도 바꾼 비밀번호가 유지됩니다.

## 5. 업데이트 재배포

새 키트를 풀고 쓰던 `deploy.config.json`을 넣은 뒤 같은 명령을 실행합니다. 해설서, 실행 상태, Private Endpoint는 그대로
남습니다.

**이전 키트에서 올릴 때**는 2번의 도메인이 Hub Firewall에서 허용되었는지 먼저 확인하십시오. 이전 키트의 앱은 App Service에서
인터넷으로 바로 나갔지만, 이제는 방화벽을 거칩니다.

**Hosted Agent를 쓰던 버전에서 올릴 때**는 다음을 한 번만 하십시오.

1. 3번의 `Reader`를 웹 앱의 관리 ID에 부여합니다. 이전에는 Hosted Agent의 ID가 갖고 있던 역할입니다.
2. 쓰던 설정 파일은 이전 키트가 만든 `gpt-6-luna` 배포를 그대로 씁니다. 용량이 50이면 100 이상으로 늘립니다.
3. 진단이 모두 통과하면 Foundry 프로젝트에서 쓰지 않는 에이전트를 지우고, Hosted Agent ID에 부여한 역할을 회수합니다:
   `azbrief-analysis-hosted`, `azbrief-coordinator`, `azbrief-resource-graph`, `azbrief-azure-api`, `azbrief-report-writer`,
   `azbrief-quality-reviewer`
