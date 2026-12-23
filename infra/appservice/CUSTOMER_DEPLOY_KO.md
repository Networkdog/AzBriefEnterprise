# AzBrief Enterprise — 간편 배포 가이드

`azbrief-customer-kit.zip` 하나만 압축 해제하면 **Azure CLI(`az`)만으로** KT 공용 환경(`/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa`)에 즉시 배포할 수 있습니다(Docker·Node.js·Python·Bicep 별도 설치 불필요).

---

## 1. 빠른 실행 (3단계)

1. 작업 PC 또는 Jumpbox에서 KT 테넌트 Azure CLI 로그인을 완료합니다.
   ```bash
   az login
   ```
2. `azbrief-customer-kit.zip`의 압축을 풀고 설정 파일을 복사합니다(KT 공용 환경 기본값 및 `rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`이 이미 기입되어 있어 별도 수정 없이 바로 사용할 수 있습니다).
   ```powershell
   # PowerShell (Windows / macOS / Linux)
   Copy-Item .\deploy.config.example.json .\deploy.config.json
   ```
   ```bash
   # Bash (Linux / macOS)
   cp ./deploy.config.example.json ./deploy.config.json
   ```
3. 압축을 푼 폴더에서 인자 없이 스크립트를 실행합니다.
   ```powershell
   # PowerShell (사전 변경 점검만 수행할 때는 .\Deploy-AppService.ps1 -WhatIfPreview)
   .\Deploy-AppService.ps1
   ```
   ```bash
   # Bash (사전 변경 점검만 수행할 때는 ./deploy-appservice.sh --what-if)
   chmod +x deploy-appservice.sh && ./deploy-appservice.sh
   ```

---

## 2. 사전 확인 사항

- **공용 리소스 우선 활용 · 전용 Key Vault 원칙 · 전용 리소스 그룹 격리 (VM · 컨테이너 PaaS · 별도 DB 전면 배제)**:
  - App Service Plan(`asp-az01-stg-cloudwiz-msp-web-01`), 앱 데이터 Storage Account(`staz01stgcloudwizmsp01` — `staz01stgcloudwizmsprt01`은 Logic App 런타임 전용이므로 사용 금지), Log Analytics(`law-az01-stg-cloudwiz-msp`), 공용 Microsoft Foundry(`aif-az01-stg-cloudwiz-msp-01`, 하위 AzBrief 전용 프로젝트 `proj-az01-stg-cloudwiz-msp-azbrief-01` 미생성 시 배포 스크립트가 자동 생성 시도), VNet(`vnet-az01-og084902-cloudwiz-msp-01`)은 기존 공용 리소스를 우선 재사용합니다.
  - **Microsoft Graph API(M365 E5) 직접 이메일 발송 기본 구성**: `enableMail: true`, `mailLogicAppSecretName: ""`(기본값)로 설정되어 있어 **별도 메일용 Logic App이나 Key Vault 생성 없이** App Service/WebJob의 User-Assigned Managed Identity(`umi-az01-stg-cloudwiz-msp-azbrief-01`)가 `POST https://graph.microsoft.com/v1.0/users/{emailSenderAddress}/sendMail`을 직접 호출하여 발송합니다.
  - **Key Vault는 필요한 경우에만 공용 호스팅 환경(`kv-az01-stg-cloudwiz-msp`)이 아닌 앱 전용 Key Vault를 사용**합니다. 기본 초기 로그인(`admin` / `password`, `ADMIN_PASSWORD_HASH`) 및 기본 Microsoft Graph 이메일 발송은 Key Vault가 전혀 필요하지 않으며, 비밀번호를 Key Vault로 분리(`useKeyVaultSecret: true`)하거나 추후 Logic App 시크릿(`mailLogicAppSecretName`)을 연동할 때만 앱 전용 RG(`rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`) 내에 전용 RBAC Key Vault와 Private Endpoint(`pe-vault-*`)를 자동 구성합니다.
  - 본 앱만을 위한 전용 리소스(Web App, User-Assigned Managed Identity `umi-az01-stg-cloudwiz-msp-azbrief-01`, 인바운드 PE `pe-sites-*`, 필요 시 전용 Key Vault)는 공용 RG(`*-common-01`, `*-network-01`, `*-ai-01`)에 섞지 않고 반드시 **앱 전용 리소스 그룹(`rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`)** 에 격리 생성합니다(VM·컨테이너 PaaS·별도 DB 서비스는 일체 사용하지 않으며, 상태·아카이브·임대는 모두 공용 Storage Account 내 전용 컨테이너에 격리 저장합니다).
- **배포 계정 권한 (`Contributor` 전용 · Role Assignment 미수행 · Storage 직접 쓰기 없음)**:
  - 배포 담당자가 Role Assignment 권한을 보유하지 않으므로 배포 템플릿과 스크립트는 **User-Assigned Managed Identity(`umi-az01-stg-cloudwiz-msp-azbrief-01`) 생성과 리소스 할당(`System-Assigned` 비활성화)까지만 진행하며, Role Assignment는 일체 수행하지 않습니다**.
  - **배포자가 공용 Storage Account(`staz01stgcloudwizmsp01`)에 파일 업로드나 컨테이너 쓰기를 전혀 수행하지 않으며**, 앱과 내장 스케줄러 WebJob(`azbrief-digest-dispatcher`) 실행 시 할당된 User-Assigned Managed Identity가 전용 컨테이너(`azbrief`)를 자동 생성하고 모든 ARM, Storage, Foundry(및 필요 시 전용 Key Vault) 호출을 수행합니다.
  - 앱 전용 RG(`rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`), 공용 RG(`rg-az01-og084902-stg-cloudwiz-msp-common-01`), 네트워크 RG(`rg-az01-og084902-stg-cloudwiz-msp-network-01`)에 대한 `Contributor` 권한만으로 전체 배포가 완료됩니다.
- **실행 위치, 허용 IP 제한(`sub-az01-og084902-stg-cloudwiz` 한정) 및 재실행(Resume) 안전성**:
  - 사내망/Jumpbox에서는 Private Endpoint로 Kudu에 직접 업로드합니다. **App Service에 허용 IP를 추가하는 작업(`allowedIpCidrs` 설정 또는 외부 망 배포 시 Kudu SCM `/32` 일시 허용 후 `Disabled` 자동 복원)은 개발/테스트 환경인 `sub-az01-og084902-stg-cloudwiz` (`85917d52-02ad-493b-a2f7-d6180b0750aa`) 구독에서만 허용**되며, 그 외 모든 구독(운영 포함)에서는 전면 금지되므로 반드시 사내망/Jumpbox에서 실행해야 합니다.
  - 배포 도중 네트워크 순단 등으로 중단되더라도 **동일한 명령을 다시 실행하면 이미 생성된 Web App, Private Endpoint, 설정값, VNet 통합을 충돌 없이 그대로 유지한 채 이어서 완료**됩니다.
- **파일 전달 시 참고**: `@kt.com` 메일로 키트를 보낼 때는 스크립트(`.ps1`/`.sh`) 필터링을 피하기 위해 암호 압축으로 전달하거나 Teams/SharePoint를 이용합니다.

---

## 3. 배포 완료 후 권한 관리자(Owner / RBAC 관리자) 요청 사항

배포가 완료되면 화면에 생성·할당된 **User-Assigned Managed Identity(`principalId`, `clientId`)** 와 리소스 이름이 출력됩니다. 권한 관리자가 해당 User-Assigned Managed Identity에 아래 역할을 부여한 뒤 앱을 한 번 재시작(`az webapp restart`)하면 전용 Blob 컨테이너 자동 초기화 및 분석·아카이브 기능이 즉시 활성화됩니다.

| 대상 리소스 / 서비스 | 부여 대상 ID | 부여할 역할(Role) / 권한 | 권장 스코프 및 비고 |
| --- | --- | --- | --- |
| 공용 Storage (`staz01stgcloudwizmsp01`) | App Service UAMI (`umi-az01-stg-cloudwiz-msp-azbrief-01`) | `Storage Blob Data Contributor` | Storage Account 또는 전용 컨테이너 `azbrief` 스코프 |
| 공용 Microsoft Foundry (`aif-az01-stg-cloudwiz-msp-01`) | App Service UAMI (`umi-az01-stg-cloudwiz-msp-azbrief-01`) | `Azure AI User` (`Foundry User`) | 공용 AI RG(`rg-az01-og084902-stg-cloudwiz-msp-ai-01`) 내 Foundry 계정 스코프 (Hosted Agent 호출 권한) |
| Microsoft Graph (`00000003-0000-0000-c000-000000000000`) | App Service UAMI (`umi-az01-stg-cloudwiz-msp-azbrief-01`) | Application 권한 `Mail.Send` (`b633e1c5-b582-4048-a93e-9f11b44c7e96`) | KT M365(E5) 발신 사서함(`emailSenderAddress`) 발송용. 필요 시 Exchange Online Application RBAC로 단일 발신 사서함만 허용 제한 가능 |
| 공용 Microsoft Foundry (`aif-az01-stg-cloudwiz-msp-01`) | **Hosted Agent ID** (`azbrief-analysis-hosted` `instance_identity`) | `Azure AI User` (`Foundry User`) | Hosted Agent가 5개 Specialist Prompt Agent를 호출하기 위한 권한 |
| 대상 Azure 구독 | **Hosted Agent ID** (`azbrief-analysis-hosted` `instance_identity`) | `Reader` | 분석 대상 구독 스코프 (Resource Graph 및 ARM/Health/Policy/Advisor 상태 읽기 전용 조회) |
| 전용 Key Vault *(선택 사항)* | App Service UAMI (`umi-az01-stg-cloudwiz-msp-azbrief-01`) | `Key Vault Secrets User` | `useKeyVaultSecret: true` 또는 `mailLogicAppSecretName` 지정 시에만 생성됨 |

- **초기 로그인 정보**: 브라우저에서 `/admin` 또는 `/archive` 접속 시 초기 관리자 아이디/비밀번호는 **`admin` / `password`** 입니다(솔트 적용 PBKDF2-SHA256 / `scrypt` 검증 해시로 보호되어 기본 배포 시 Key Vault가 불필요하며, 비밀번호를 Key Vault로 분리하려면 `-UseKeyVaultSecret $true -AdminPassword <SecureString>`으로 전용 Key Vault Secret 전환 가능).
- **공용 Foundry 내 AzBrief 프로젝트 및 에이전트 배포(`scripts/deploy_kt_foundry.ps1`)**:
  - 사설망(Private Link `privatelink.services.ai.azure.com` 해석 가능한 Jumpbox/VDI)에서 소스 저장소의 `pwsh .\scripts\deploy_kt_foundry.ps1`을 실행하면 공용 `aif-az01-stg-cloudwiz-msp-01` 하위에 `proj-az01-stg-cloudwiz-msp-azbrief-01` 프로젝트를 생성(멱등)하고, 배포된 모델을 자동 감지하여 **5개 Specialist Prompt Agent + `azbrief-analysis-hosted` Hosted Agent(`codeConfiguration: remote_build`, Docker/ACR 불필요)** 를 한 번에 배포합니다.
  - **모델만 전환할 때**는 기존 프로젝트에서 `pwsh .\scripts\deploy_kt_foundry.ps1 -PromptsOnly`를 실행하세요. 준비된 `gpt-6-luna` 온라인 배포를 찾아 다섯 Prompt Agent를 갱신하고 검증합니다. 배포명이 달라도 자동으로 찾습니다. 다른 배포를 사용하려면 `-ModelDeployment <배포명>`을 지정하세요.
  - 배포 직후 출력되는 Hosted Agent의 `instance_identity.principal_id`에 위 표의 `Azure AI User`와 구독 `Reader`를 부여한 뒤 `pwsh .\scripts\deploy_kt_foundry.ps1 -RunSmokeTest`로 종단 간 분석을 검증할 수 있습니다.
  - **사설 Foundry 계정 `networkInjections` / `Capability Host` / `Private DNS VNet 연결` 및 허용 IP 기반 에이전트 일괄 배포(`Recreate-KtFoundry.ps1`)**:
    - `azbrief-customer-kit.zip` 내 동봉된 `.\Recreate-KtFoundry.ps1`(또는 저장소의 `.\scripts\recreate_kt_foundry.ps1`) 하나로 Python `.venv`·`git`·`azd` 설치 없이(`az` + `curl`만으로) 전체 구성을 완료할 수 있습니다.
    - 기본적으로 기존 `gpt-6-luna` 온라인 배포를 재사용합니다. 없으면 `2026-09-22` 버전으로 새 배포를 시도합니다(`GlobalStandard`, 최초 요청 용량 `50`). 먼저 구독 할당량을 확인하세요. 같은 이름을 다른 모델이 사용 중이면 덮어쓰지 않고 중단합니다. **모델 변경만을 위해 이 스크립트를 실행하지 마세요.** 인프라 구성에 따라 공용 계정을 삭제하고 다시 만들 수 있습니다.
    - 스크립트는 ① 기존 태그·허용 IP(`networkAcls.ipRules`)·모델 배포·PE 백업 → ②(미충족 시에만) 역순 정리·계정 삭제 및 Soft-Delete Purge → ③ 최소 크기(`/27`) `sbn-az01-og084902-cloudwiz-msp-foundry-01` 서브넷 생성 → ④ 동일 이름(`aif-az01-stg-cloudwiz-msp-01`) VNet Injection 활성화 생성 → ⑤ `pe-account-aif-az01-stg-cloudwiz-msp-01` 생성 및 3개 Private DNS Zone(`privatelink.services.ai.azure.com`, `privatelink.openai.azure.com`, `privatelink.cognitiveservices.azure.com`)이 **`vnet-az01-og084902-cloudwiz-msp-01`에 연결(`virtualNetworkLinks`)되도록 보장·재바인딩** → ⑥ Cosmos DB·Storage·Foundry IQ를 일절 지정하지 않은 순수 `{ capabilityHostKind: "Agents" }` Capability Host 및 `proj-az01-stg-cloudwiz-msp-azbrief-01` 생성 → ⑦ Foundry 네트워킹을 **Selected Networks and Private Endpoints**(`defaultAction: Deny`, 기존 허용 IP + KT 아웃바운드 IP + 현재 배포 담당자 IP 허용)로 설정하여 **배포 담당자가 Private Endpoint 없이 허용 IP를 통해 모델·5개 Specialist Prompt Agent·`azbrief-analysis-hosted` Hosted Agent까지 일괄 배포·활성화**합니다.
- *(선택)* **추후 공용 이메일 발송 Logic App 전환**: 향후 KT 환경에 공용 메일 Logic App(`shared-mail-logicapp-kit.zip`)이 준비되면 `deploy.config.json`의 `mailLogicAppSecretName`에 `"shared-mail-relay-callback-url"`을 입력하고 재배포하여 코드 변경 없이 전환할 수 있습니다.

---

## 4. `deploy.config.json` 항목 요약

모든 항목의 상세 설명은 `deploy.config.example.json` 하단 `_fieldReference`에서도 확인할 수 있습니다.

| 구분 | 항목 | 설명 |
| --- | --- | --- |
| **Required** | `resourceGroup` | Web App, UAMI, 인바운드 PE(`pe-sites-*`) 및 필요 시 전용 Key Vault를 생성할 앱 전용 리소스 그룹 이름 (기본값 `rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`) |
| **Required** | `webAppName` | 생성할 Linux App Service 이름 (기본값 `app-az01-stg-cloudwiz-msp-azbrief-01`) |
| **Optional** *(공용 환경 유지)* | `subscriptionId`, `location`, `appServicePlan`, `storageAccount`, `logAnalyticsWorkspace`, `privateEndpointSubnetId` | KT 공용 호스팅 리소스 지정값 (`deploy.config.example.json` 기본값 그대로 유지) |
| **Optional** *(전용 Key Vault)* | `keyVault` | Key Vault가 필요한 경우에만 지정하는 앱 전용 Key Vault 이름/ID (기본값 `""`: 공용 `kv-az01-stg-cloudwiz-msp`는 사용 금지) |
| **Optional** | `managedIdentityName`, `existingManagedIdentityId` | Web App에 할당할 User-Assigned Managed Identity 이름(기본값 `umi-az01-stg-cloudwiz-msp-azbrief-01`) 또는 기존 리소스 ID |
| **Optional** | `pythonVersion`, `autoDiscoverShared` | Python 런타임(`"3.12"`) 및 공용 리소스 자동 탐색 여부 |
| **Optional** | `vnetIntegrationSubnetId`, `vnetIntegrationSubnetName`, `vnetIntegrationSubnetPrefix`, `vnetRouteAllEnabled` | VNet 통합 서브넷(미지정 시 미사용 `/27` 탐색·자동 생성) 및 전체 아웃바운드 VNet 경유 여부(기본값 `false`) |
| **Optional** | `webAppPublicNetworkAccess`, `allowedIpCidrs`, `enableWebAppPrivateEndpoint`, `createMissingSharedPrivateEndpoints` | 기본값 `"Enabled"` 및 KT 아웃바운드 IP `["211.47.20.25/32", "211.47.20.26/32"]` (구성 변경 중에는 `Disabled` 전환 후 자동 복원) |
| **Optional** | `targetSubscriptionIds`, `scheduleCronExpression` | 대상 구독 범위(`[]` 기본값) 및 일일 브리핑 기본 UTC 스케줄(`"0 2 * * *"`) |
| **Optional** | `foundryEndpoint`, `foundryAgentName`, `foundryAgentVersion` | 공용 AI RG(`aif-az01-stg-cloudwiz-msp-01`) 내 AzBrief 전용 Foundry 프로젝트 엔드포인트(`proj-az01-stg-cloudwiz-msp-azbrief-01`, 미생성 시 자동 생성 시도) 및 Hosted Agent 이름(`"azbrief-analysis-hosted"`) |
| **Optional** | `enableMail`, `emailSenderAddress`, `emailRecipientAddress`, `mailLogicAppSecretName` | Microsoft Graph API(M365 E5) 직접 발송 기본 활성화(`enableMail: true`, `mailLogicAppSecretName: ""` — Key Vault/Logic App 불필요) 및 발신 사서함(`emailSenderAddress`)/기본 수신자 설정 |
| **Optional** | `authProvider`, `useKeyVaultSecret`, `adminUsername`, `adminPasswordHash`, `entraTenantId`, `entraClientId`, `operatorObjectIds` | 콘솔 로그인 인증(`"password"` 기본값: 초기 `admin` / `password` | `"entra"` 선택 시 Entra Easy Auth) |
| **Optional** | `tags` | 리소스 거버넌스 태그 병합 (대상 RG 태그 자동 상속) |

---

## 5. 업데이트 재배포

새 버전의 `azbrief-customer-kit.zip`을 풀고 기존 `deploy.config.json`을 유지한 채 동일한 명령(`.\Deploy-AppService.ps1` 또는 `./deploy-appservice.sh`)을 다시 실행하면 기존 비밀번호·Private Endpoint·Storage 아카이브 및 체크포인트 데이터를 그대로 보존하며 안전하게 업데이트됩니다.
