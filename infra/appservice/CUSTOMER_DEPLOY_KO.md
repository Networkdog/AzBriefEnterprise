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

- **공용 리소스 우선 활용 및 전용 리소스 그룹 격리 (VM · 컨테이너 PaaS · 별도 DB 전면 배제)**:
  - App Service Plan(`asp-az01-stg-cloudwiz-msp-web-01`), 앱 데이터 Storage Account(`staz01stgcloudwizmsp01` — `staz01stgcloudwizmsprt01`은 Logic App 런타임 전용이므로 사용 금지), Key Vault(`kv-az01-stg-cloudwiz-msp`), Log Analytics(`law-az01-stg-cloudwiz-msp`), Microsoft Foundry(`aif-az01-stg-cloudwiz-msp-01` / `proj-az01-stg-cloudwiz-msp-01`), VNet(`vnet-az01-og084902-cloudwiz-msp-01`)은 기존 공용 리소스를 우선 재사용합니다.
  - 본 앱만을 위한 전용 리소스(Web App, User-Assigned Managed Identity, 인바운드 PE `pe-sites-*`)는 공용 RG(`*-common-01`, `*-network-01`, `*-ai-01`)에 섞지 않고 반드시 **앱 전용 리소스 그룹(`rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`)** 에 격리 생성합니다(VM·컨테이너 PaaS·별도 DB 서비스는 일체 사용하지 않으며, 상태·아카이브·임대는 모두 공용 Storage Account 내 전용 컨테이너에 격리 저장합니다).
- **배포 계정 권한 (`Contributor` 전용 · Role Assignment 미수행 · Storage 직접 쓰기 없음)**:
  - 배포 담당자가 Role Assignment 권한을 보유하지 않으므로 배포 템플릿과 스크립트는 **User-Assigned Managed Identity(`id-az01-stg-cloudwiz-msp-azbrief-01`) 생성과 리소스 할당(`System-Assigned` 비활성화)까지만 진행하며, Role Assignment는 일체 수행하지 않습니다**.
  - **배포자가 공용 Storage Account(`staz01stgcloudwizmsp01`)에 파일 업로드나 컨테이너 쓰기를 전혀 수행하지 않으며**, 앱과 내장 스케줄러 WebJob(`azbrief-digest-dispatcher`) 실행 시 할당된 User-Assigned Managed Identity가 전용 컨테이너(`azbrief`)를 자동 생성하고 모든 ARM, Storage, Key Vault, Foundry 호출을 수행합니다.
  - 앱 전용 RG(`rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`), 공용 RG(`rg-az01-og084902-stg-cloudwiz-msp-common-01`), 네트워크 RG(`rg-az01-og084902-stg-cloudwiz-msp-network-01`)에 대한 `Contributor` 권한만으로 전체 배포가 완료됩니다.
- **실행 위치, 허용 IP 제한(`sub-az01-og084902-stg-cloudwiz` 한정) 및 재실행(Resume) 안전성**:
  - 사내망/Jumpbox에서는 Private Endpoint로 Kudu에 직접 업로드합니다. **App Service에 허용 IP를 추가하는 작업(`allowedIpCidrs` 설정 또는 외부 망 배포 시 Kudu SCM `/32` 일시 허용 후 `Disabled` 자동 복원)은 개발/테스트 환경인 `sub-az01-og084902-stg-cloudwiz` (`85917d52-02ad-493b-a2f7-d6180b0750aa`) 구독에서만 허용**되며, 그 외 모든 구독(운영 포함)에서는 전면 금지되므로 반드시 사내망/Jumpbox에서 실행해야 합니다.
  - 배포 도중 네트워크 순단 등으로 중단되더라도 **동일한 명령을 다시 실행하면 이미 생성된 Web App, Private Endpoint, 설정값, VNet 통합을 충돌 없이 그대로 유지한 채 이어서 완료**됩니다.
- **파일 전달 시 참고**: `@kt.com` 메일로 키트를 보낼 때는 스크립트(`.ps1`/`.sh`) 필터링을 피하기 위해 암호 압축으로 전달하거나 Teams/SharePoint를 이용합니다.

---

## 3. 배포 완료 후 권한 관리자(Owner / RBAC 관리자) 요청 사항

배포가 완료되면 화면에 생성·할당된 **User-Assigned Managed Identity(`principalId`, `clientId`)** 와 리소스 이름이 출력됩니다. 권한 관리자가 해당 User-Assigned Managed Identity에 아래 역할을 부여한 뒤 앱을 한 번 재시작(`az webapp restart`)하면 전용 Blob 컨테이너 자동 초기화 및 분석·아카이브 기능이 즉시 활성화됩니다.

| 대상 리소스 | 부여할 역할(Role) | 권장 스코프 |
| --- | --- | --- |
| 공용 Storage (`staz01stgcloudwizmsp01`) | `Storage Blob Data Contributor` | Storage Account 스코프 (앱 기동 후 최초 기록 시 전용 컨테이너 `azbrief`를 자동 생성하여 격리 사용) |
| 공용 Key Vault (`kv-az01-stg-cloudwiz-msp`) | `Key Vault Secrets User` | 공용 메일 Logic App 사용 시 `shared-mail-relay-callback-url` Secret 스코프 (비밀번호 Key Vault 전환 시 `<webAppName>-admin-password` 포함) |
| Microsoft Foundry (`aif-az01-stg-cloudwiz-msp-01`) | `Azure AI User` (`Foundry User`) | 공용 AI RG(`rg-az01-og084902-stg-cloudwiz-msp-ai-01`) 내 Foundry 계정 스코프 |
| 대상 Azure 구독 | `Reader` *(Hosted Agent ID에 부여)* | 분석 대상 구독 스코프 (리소스 그래프 및 상태 조회는 Hosted Agent의 Managed Identity가 수행) |

- **초기 로그인 정보**: 브라우저에서 `/admin` 또는 `/archive` 접속 시 초기 관리자 아이디/비밀번호는 **`admin` / `ktcloud!ab`** 입니다(솔트 적용 OWASP `scrypt` 검증 해시로 보호되며, 비밀번호 변경 시 `-UseKeyVaultSecret $true -AdminPassword <SecureString>`으로 공용 Key Vault Secret 전환 가능).
- **공용 이메일 발송 Logic App 연동**: KT 공용 환경에 메일 발송용 Logic App이 아직 없다면 함께 제공되는 `shared-mail-logicapp-kit.zip`(`logic-az01-stg-cloudwiz-msp-mail-01`, 전용 RG `rg-az01-og084902-stg-cloudwiz-msp-mail-01`에 배포하며 `asp-az01-stg-cloudwiz-msp-logic-01` 및 `staz01stgcloudwizmsprt01` 사용)을 1회 배포한 뒤 `deploy.config.json`에서 `"enableMail": true`, `"emailSenderAddress": "<허용 발신 사서함>"`으로 업데이트합니다.

---

## 4. `deploy.config.json` 항목 요약

모든 항목의 상세 설명은 `deploy.config.example.json` 하단 `_fieldReference`에서도 확인할 수 있습니다.

| 구분 | 항목 | 설명 |
| --- | --- | --- |
| **Required** | `resourceGroup` | Web App 및 인바운드 PE(`pe-sites-*`)를 생성할 리소스 그룹 이름 (기본값 `rg-az01-og084902-stg-cloudwiz-msp-azbrief-01`) |
| **Required** | `webAppName` | 생성할 Linux App Service 이름 (기본값 `app-az01-stg-cloudwiz-msp-azbrief-01`) |
| **Optional** *(공용 환경 유지)* | `subscriptionId`, `location`, `appServicePlan`, `storageAccount`, `keyVault`, `privateEndpointSubnetId` | KT 공용 호스팅 리소스 지정값 (`deploy.config.example.json` 기본값 그대로 유지) |
| **Optional** | `managedIdentityName`, `existingManagedIdentityId` | Web App에 할당할 User-Assigned Managed Identity 이름(기본값 `id-az01-stg-cloudwiz-msp-azbrief-01`) 또는 기존 리소스 ID |
| **Optional** | `logAnalyticsWorkspace`, `pythonVersion`, `autoDiscoverShared` | 공용 Log Analytics Workspace(`law-*`), Python 런타임(`"3.12"`), 공용 리소스 자동 탐색 여부 |
| **Optional** | `vnetIntegrationSubnetId`, `vnetIntegrationSubnetName`, `vnetIntegrationSubnetPrefix`, `vnetRouteAllEnabled` | VNet 통합 서브넷(미지정 시 자동 감지) 및 전체 아웃바운드 VNet 경유 여부(기본값 `false`) |
| **Optional** | `webAppPublicNetworkAccess`, `allowedIpCidrs`, `enableWebAppPrivateEndpoint`, `createMissingSharedPrivateEndpoints` | 기본값 `"Disabled"` 및 `[]` (허용 IP 추가는 개발/테스트 구독 `sub-az01-og084902-stg-cloudwiz`에서만 가능하며 타 구독에서는 금지) |
| **Optional** | `targetSubscriptionIds`, `scheduleCronExpression` | 대상 구독 범위(`[]` 기본값) 및 일일 브리핑 기본 UTC 스케줄(`"0 2 * * *"`) |
| **Optional** | `foundryEndpoint`, `foundryAgentName`, `foundryAgentVersion` | 공용 AI RG 내 Microsoft Foundry 프로젝트 엔드포인트(`proj-az01-stg-cloudwiz-msp-01`) 및 Hosted Agent 이름(`"azbrief-analysis-hosted"`) |
| **Optional** | `enableMail`, `emailSenderAddress`, `emailRecipientAddress`, `mailLogicAppSecretName` | 공용 메일 발송 Logic App(`shared-mail-relay-callback-url`) 연동 및 발신/기본 수신 메일 설정 |
| **Optional** | `authProvider`, `useKeyVaultSecret`, `adminUsername`, `adminPasswordHash`, `entraTenantId`, `entraClientId`, `operatorObjectIds` | 콘솔 로그인 인증(`"password"` 기본값: 초기 `admin` / `ktcloud!ab` | `"entra"` 선택 시 Entra Easy Auth) |
| **Optional** | `tags` | 리소스 거버넌스 태그 병합 (대상 RG 태그 자동 상속) |

---

## 5. 업데이트 재배포

새 버전의 `azbrief-customer-kit.zip`을 풀고 기존 `deploy.config.json`을 유지한 채 동일한 명령(`.\Deploy-AppService.ps1` 또는 `./deploy-appservice.sh`)을 다시 실행하면 기존 비밀번호·Private Endpoint·Storage 아카이브 및 체크포인트 데이터를 그대로 보존하며 안전하게 업데이트됩니다.
