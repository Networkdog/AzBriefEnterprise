# Network Requirements (KT App Service Topology)

**AzBrief Enterprise — KT 공용 App Service Plan · VNet Integration · Selected VNet/IP 네트워크 요구사항**

[프로젝트 README](../README.md) · [인프라 색인](README.md) · [`infra/appservice`](appservice/README.md) · [고객 배포 가이드](CUSTOMER_DEPLOYMENT.md)

## 1. 토폴로지 요약

AzBrief Enterprise 제어면은 **공용 Linux App Service Plan**에 배포되는 App Service 웹앱(`app,linux`)과
동일 사이트 내부의 **Triggered WebJob**(`azbrief-digest-dispatcher`)으로 동작합니다.

- **아웃바운드 (VNet Integration + Route All)**: 미리 생성된 `Microsoft.Web/serverFarms` 위임 서브넷(`virtualNetworkSubnetResourceId`)에 연결하고 `vnetRouteAllEnabled = true`(`routeAllOutboundTraffic = true`)를 활성화합니다. 따라서 공용 Storage Account·Key Vault·Microsoft Foundry의 **Private Endpoint(사설 IP)** 통신과 Azure Update RSS·Microsoft Learn **인터넷 아웃바운드**가 모두 연결된 VNet의 라우팅(UDR/방화벽/NAT Gateway) 및 DNS를 따릅니다.
- **인바운드 (Selected VNet & IP)**: `inboundAccessMode = "SelectedNetworks"`(기본값)는 `publicNetworkAccess = "Enabled"` 및 `ipSecurityRestrictionsDefaultAction = "Deny"`를 설정합니다. `allowedSubnetResourceIds`(`Microsoft.Web` 서비스 엔드포인트가 활성화된 서브넷)와 `allowedIpRanges`(승인된 IPv4/IPv6 CIDR)만 접근할 수 있으며 그 외 모든 인바운드는 거부됩니다. `scmUseMainIpRestrictions = true`일 때 Kudu 배포 엔드포인트(`*.scm.azurewebsites.net`)에도 동일 규칙이 적용됩니다.
- **분석 런타임**: 실제 LangGraph 분석과 6개 전문가 Prompt Agent 실행은 Microsoft Foundry **Hosted Agent**(`azbrief-analysis-hosted`)에서 수행됩니다.

## 2. 서브넷 요구사항 (사전 준비)

AzBrief Bicep 템플릿은 고객 VNet이나 서브넷을 생성·수정하지 않습니다. 플랫폼/네트워크 담당자가 아래 서브넷을 미리 준비합니다.

| 역할 | 파라미터 | 위임 / 서비스 엔드포인트 | 비고 |
|---|---|---|---|
| **App Service 아웃바운드 통합 서브넷** | `virtualNetworkSubnetResourceId` | 위임: `Microsoft.Web/serverFarms` 필수 | 공용 App Service Plan의 지역 VNet 통합 서브넷. 인바운드 클라이언트 서브넷으로 겸용 불가 |
| **인바운드 허용 클라이언트 서브넷** | `allowedSubnetResourceIds` | 서비스 엔드포인트: `Microsoft.Web` 필수 | 관리자 프록시/점프 호스트/연동 워크로드 서브넷 |
| **Private Endpoint 서브넷** | (공용 리소스 보유 측) | 위임 없음 (`privateEndpointNetworkPolicies: Disabled`) | 공용 Storage Blob, Key Vault, Foundry Private Endpoint 배치 |
| **Foundry 네트워크 주입 서브넷** | (Foundry 보유 측) | Foundry 구성 기준 | Hosted Agent 및 프로젝트 데이터 프록시 경로 |

## 3. 사설 연결 (Private Endpoints & Private DNS)

App Service VNet 통합 서브넷(출발지 **A**)과 Foundry 런타임(출발지 **B**)에서 아래 서비스 FQDN이 Private DNS를 통해 사설 IP(TCP 443)로 해석되어야 합니다.

| 대상 리소스 | FQDN | Private DNS Zone | 호출 주체 및 용도 |
|---|---|---|---|
| **공용 Storage Account (Blob)** | `<storage>.blob.core.windows.net` | `privatelink.blob.core.windows.net` | **A**: 단일 private `azbrief` 컨테이너(`state/*` 체크포인트·설정·스케줄 lease, `entries/*` 불변 분석 원본) |
| **공용 Key Vault** | `<vault>.vault.azure.net` | `privatelink.vaultcore.azure.net` | **A**: App Service 플랫폼의 `@Microsoft.KeyVault(...)` 비밀 참조 해결 |
| **Microsoft Foundry** | `<foundry>.services.ai.azure.com`, `<foundry>.openai.azure.com`, `<foundry>.cognitiveservices.azure.com` | `privatelink.services.ai.azure.com`, `privatelink.openai.azure.com`, `privatelink.cognitiveservices.azure.com` | **A → Foundry**: Hosted Agent Responses 호출 / **B**: Prompt Agent 및 모델 호출 |

- 커스텀 DNS 포워더/방화벽 DNS 프록시를 사용하는 경우 `customDnsServers`(최대 2개 IP)에 지정하고 UDP/TCP 53 통신을 허용합니다. VNet 기본 Azure DNS(`168.63.129.16`)를 사용하는 경우 Private DNS Zone이 해당 VNet에 링크되어 있어야 합니다.

## 4. 인터넷 아웃바운드 방화벽 규칙 (TCP 443)

`vnetRouteAllEnabled = true`로 인해 App Service 웹앱/WebJob(출발지 **A**)의 외부 HTTPS 호출도 VNet 방화벽/NAT 경로로 나갑니다.

### 4.1 필수 아웃바운드

| 출발지 | 목적지 FQDN | 포트 | 목적 |
|---|---|---|---|
| **A, B** | `login.microsoftonline.com`, `*.login.microsoftonline.com`, `*.login.microsoft.com`, `*.identity.azure.net` | TCP 443 | Managed Identity Entra 토큰 발급 및 Easy Auth OIDC 메타데이터 검증 |
| **B** | `management.azure.com` | TCP 443 | **B**: Resource Graph, Policy, Health, Advisor, Cost, Billing 읽기 전용 조회 |
| **A** | `www.microsoft.com` | TCP 443 | `/releasecommunications/api/v2/azure/...` Azure Update RSS 및 상세 수집 |
| **B** | `learn.microsoft.com` | TCP 443 | 공식 기술 문서 검색·본문 조회 및 Microsoft Learn MCP(`/api/mcp`) |

### 4.2 선택 기능별 아웃바운드

| 출발지 | 목적지 FQDN | 포트 | 조건 |
|---|---|---|---|
| **B** | `azure.microsoft.com`, `techcommunity.microsoft.com`, `devblogs.microsoft.com`, `github.com`, `aka.ms` | TCP 443 | 공지 원문 링크 및 추가 기술 문서 본문 추적 시 |
| **A, B** | 설정된 Application Insights 고정 FQDN (`*.in.applicationinsights.azure.com`) | TCP 443 | OpenTelemetry(`OTEL_ENABLED=true`) 또는 Application Insights 오류 원격 분석 구성 시 |
| **A** | `graph.microsoft.com` | TCP 443 | `enableMail=true`(`MAIL_ENABLED=true`)로 웹앱/WebJob 관리 ID가 Microsoft Graph `sendMail`을 직접 호출할 때 (SMTP 25/587 및 별도 Logic App 불필요) |

## 5. 배포 호스트 요구사항

- 배포 호스트(사내 관리 VM 또는 승인된 배포 러너)는 `management.azure.com`, `login.microsoftonline.com`, 대상 웹앱의 `https://<webapp>.scm.azurewebsites.net`(Kudu OneDeploy ZIP 업로드), `https://<webapp>.azurewebsites.net/health`, 그리고 Agent 게시 시 Foundry 프로젝트 엔드포인트(`https://<foundry>.services.ai.azure.com`)에 TCP 443으로 접근할 수 있어야 합니다.
- App Service 패키지는 배포 호스트(또는 CI)에서 Linux용 Python 휠을 `.python_packages/lib/site-packages`에 미리 vendoring하므로 **App Service 런타임 서브넷(A)에는 `pypi.org`나 `files.pythonhosted.org`를 개방할 필요가 없습니다.**
