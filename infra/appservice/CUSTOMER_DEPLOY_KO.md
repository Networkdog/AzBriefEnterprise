# AzBrief 배포 안내

AzBrief는 Azure 공지를 읽고 우리 환경에 맞춘 해설서를 만들어 웹(Archive)과 메일로 전달합니다. `azbrief-customer-kit.zip`의
압축을 풀면 Azure CLI(`az`)만으로 `sub-az01-og084902-stg-cloudwiz` 구독에 배포할 수 있습니다. Docker, Python, Bicep은
설치하지 않아도 됩니다.

배포 담당자가 1번을 실행하고, 권한 관리자가 3번의 역할을 부여하면 사용할 수 있습니다.

## 1. 빠른 실행 (3단계)

1. Azure CLI로 로그인합니다: `az login`
2. 설정 파일을 복사합니다. KT 공용 환경의 값은 이미 들어 있습니다. 메일을 쓰려면 `emailSenderAddress`(KT M365 사서함)와
   `emailRecipientAddress`만 채우십시오.
3. 압축을 푼 폴더에서 스크립트를 실행합니다. 처음에는 변경 사항만 먼저 확인하는 편이 좋습니다.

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

## 2. 사전 확인 사항

- **배포 권한**: 앱 리소스 그룹과 공용 리소스 그룹(`common`, `network`, `ai`)의 `Contributor`면 됩니다. 스크립트는 역할을
  할당하지 않고 Storage에 직접 쓰지 않습니다.
- **실행 위치**: 사내망이나 Jumpbox에서 실행하십시오. `management.azure.com`, `login.microsoftonline.com`,
  `<웹 앱>.scm.azurewebsites.net`에 연결할 수 있어야 합니다. 외부망에서 실행하면 이 구독에서만 배포하는 PC의 IP를 잠시
  허용했다가 닫습니다.
- **모델**: 스크립트가 Foundry에 `gpt-6-luna` 배포를 만듭니다. 만들지 못했다는 경고가 나오면 AI 리소스 그룹 담당자에게 버전
  `2026-09-22`, Global Standard, 용량 **100 이상**을 요청하십시오. 분당 10만 토큰보다 작으면 문서가 긴 업데이트를 처리하지
  못합니다.
- **키트 전달**: `@kt.com` 메일은 압축 파일 안의 `.ps1`과 `.sh`를 걸러 냅니다. 암호 압축이나 Teams, SharePoint로 전달하십시오.

| 구분 | 리소스 |
|---|---|
| 앱 리소스 그룹에 새로 만듦 | 웹 앱 `app-az01-stg-cloudwiz-msp-azbrief-01`, User-Assigned Managed Identity `umi-az01-stg-cloudwiz-msp-azbrief-01`, 웹 앱의 Private Endpoint |
| 없을 때만 만듦 | Foundry 프로젝트 `proj-az01-stg-cloudwiz-msp-azbrief-01`, 모델 배포, Storage의 Blob Private Endpoint, VNet 통합 서브넷(`/27`) |
| 그대로 재사용 | App Service Plan, Storage Account, Log Analytics, VNet, Foundry 계정 |

VM, 컨테이너, 데이터베이스, 공용 Key Vault는 사용하지 않습니다.

## 3. 배포 완료 후 권한 관리자(Owner / RBAC 관리자) 요청 사항

앱은 User-Assigned Managed Identity 하나만 사용합니다. 배포가 끝나면 화면에 이 ID의 `principalId`가 나옵니다. 권한 관리자에게
아래 역할을 요청하십시오.

| 대상 | 역할 | 범위와 용도 |
|---|---|---|
| 조사할 Azure 구독 | `Reader` | 구독을 모두 포함하는 관리 그룹 또는 각 구독. 앱은 이 ID가 읽을 수 있는 구독만 조사합니다 |
| Foundry `aif-az01-stg-cloudwiz-msp-01` | `Foundry User`(이전 이름 `Azure AI User`) | Foundry 계정. 앱이 에이전트를 게시하고 호출합니다 |
| Storage `staz01stgcloudwizmsp01` | `Storage Blob Data Contributor` | 컨테이너 `azbrief`. 해설서와 실행 상태를 저장합니다. 컨테이너는 앱이 만들며, 없어도 역할을 먼저 부여할 수 있습니다 |
| Microsoft Graph | 애플리케이션 권한 `Mail.Send` | 메일 발송. Exchange Online에서 보내는 사서함으로 제한할 수 있습니다 |

역할을 부여한 뒤 다음 순서로 확인합니다.

1. 앱을 다시 시작합니다.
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
| **Optional** 조사 | `targetSubscriptionIds` | 조사할 구독을 제한합니다. 비우면 관리 ID가 읽을 수 있는 모든 구독입니다 |
| **Optional** 모델 | `foundryEndpoint`, `foundryModelDeployment` | Foundry 프로젝트 주소와 모델 배포 이름. 다른 배포를 쓰려면 이름을 바꿉니다 |
| **Optional** 일정 | `scheduleCronExpression` | 매일 실행하는 시각(UTC). 기본값은 한국 시각 오전 11시입니다 |
| **Optional** 접속 | `allowedIpCidrs`, `webAppPublicNetworkAccess`, `enableWebAppPrivateEndpoint` | 접속을 허용할 공인 IP와 Private Endpoint. 공인 IP 허용은 이 구독에서만 쓸 수 있습니다 |
| **Optional** 네트워크 | `vnetIntegrationSubnetId`, `privateEndpointSubnetId`, `vnetRouteAllEnabled` | 비워 둔 VNet 통합 서브넷은 쓰지 않는 `/27`을 고르거나 새로 만듭니다 |
| **Optional** 로그인 | `authProvider`, `adminUsername`, `adminPasswordHash`, `entraClientId`, `operatorObjectIds` | 기본은 아이디와 비밀번호이며, Microsoft Entra ID로 바꿀 수 있습니다 |

### 비밀번호 바꾸기

```powershell
.\Deploy-AppService.ps1 -AdminPassword (Read-Host '새 비밀번호' -AsSecureString)
```

비밀번호는 해시로만 저장합니다. 다음에 배포할 때도 같은 인자를 지정하십시오. 지정하지 않으면 설정 파일의 `adminPasswordHash`
값, 즉 처음 비밀번호로 돌아갑니다.

## 5. 업데이트 재배포

새 키트를 풀고 쓰던 `deploy.config.json`을 넣은 뒤 같은 명령을 실행합니다. 해설서, 실행 상태, Private Endpoint는 그대로
남습니다.

**Hosted Agent를 쓰던 버전에서 올릴 때**는 다음을 한 번만 하십시오.

1. 3번의 `Reader`를 웹 앱의 관리 ID에 부여합니다. 이전에는 Hosted Agent의 ID가 갖고 있던 역할입니다.
2. 이전 키트가 만든 `gpt-6-luna` 배포의 용량이 50이면 100 이상으로 늘립니다.
3. 진단이 모두 통과하면 Foundry 프로젝트에서 쓰지 않는 에이전트를 지우고, Hosted Agent ID에 부여한 역할을 회수합니다:
   `azbrief-analysis-hosted`, `azbrief-coordinator`, `azbrief-resource-graph`, `azbrief-azure-api`, `azbrief-report-writer`,
   `azbrief-quality-reviewer`
