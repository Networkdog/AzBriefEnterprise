# 네트워크 요구사항

[프로젝트 README](../README.ko.md) > [`infra`](README.md) > 네트워크 요구사항

웹 앱과 WebJob은 App Service 사이트 하나에서 돕니다. 모든 연결이 이 사이트에서 시작하므로 방화벽 규칙의
출발지도 하나입니다.

## 1. 아웃바운드 경로

| 설정 | 사설 주소로 가는 트래픽 | 인터넷 트래픽 |
|---|---|---|
| VNet 통합, `vnetRouteAllEnabled: true`(기본값, KT에서는 고정) | VNet 통합 서브넷 | VNet의 UDR, 방화벽, NAT Gateway. 지정한 경로가 없으면 App Service의 아웃바운드 IP |
| VNet 통합, `vnetRouteAllEnabled: false` | VNet 통합 서브넷 | App Service의 아웃바운드 IP |
| VNet 통합 없음 | 연결할 수 없음 | App Service의 아웃바운드 IP |

## 2. 서브넷

| 용도 | 설정 | 조건 |
|---|---|---|
| 아웃바운드 VNet 통합 | `vnetIntegrationSubnetId` | `Microsoft.Web/serverFarms` 위임, `/28` 이상(KT는 `/27`), App Service 전용. Plan 하나에 [두 개까지](https://learn.microsoft.com/azure/app-service/overview-vnet-integration) 연결할 수 있으므로 같은 Plan의 앱은 서브넷을 함께 씁니다 |
| Private Endpoint | `privateEndpointSubnetId` | 위임 없음 |

## 3. Private Endpoint로 연결하는 서비스

앱이 쓰는 이름만 적었습니다. VNet 통합 서브넷에서 이 이름을 조회하면 사설 IP가 나와야 합니다.

| 서비스 | 이름 | Private DNS 영역 |
|---|---|---|
| Blob Storage | `<storage>.blob.core.windows.net` | `privatelink.blob.core.windows.net` |
| Microsoft Foundry | `<account>.services.ai.azure.com` | `privatelink.services.ai.azure.com` |
| Key Vault(쓸 때만) | `<vault>.vault.azure.net` | `privatelink.vaultcore.azure.net` |
| 앱 접속(인바운드) | `<app>.azurewebsites.net`, `<app>.scm.azurewebsites.net` | `privatelink.azurewebsites.net` |

영역 이름은 [Private Endpoint의 DNS 구성](https://learn.microsoft.com/azure/private-link/private-endpoint-dns)을
따릅니다. 배포 스크립트는 영역이 같은 VNet에 연결되어 있으면 레코드를 등록합니다. 허브 구독의 영역을 Azure Policy로
관리하는 KT 환경에서는 정책이 등록합니다.

## 4. 인터넷 주소 (TCP 443)

인터넷 트래픽이 방화벽을 거치면 첫 실행 전에 허용하십시오.

| 주소 | 용도 | 막혔을 때 |
|---|---|---|
| `management.azure.com` | Resource Graph, ARM 조회 | 우리 환경을 조사하지 못합니다 |
| `www.microsoft.com` | Azure Updates 피드와 공지 원문 | 실행할 수 없습니다 |
| `learn.microsoft.com`, `aka.ms` | 기술 문서와 Microsoft Learn MCP 검색, 공지가 문서를 가리키는 짧은 링크 | 해설의 근거가 크게 줄어듭니다. 공지 10건 중 4건이 `aka.ms`로 문서를 연결합니다 |
| `azure.microsoft.com`, `go.microsoft.com`, `techcommunity.microsoft.com`, `devblogs.microsoft.com`, `developer.microsoft.com`, `dotnet.microsoft.com`, `blog.fabric.microsoft.com`, `community.fabric.microsoft.com`, `azure.github.io`, `microsoft.github.io`, `github.com`, `code.visualstudio.com`, `docs.databricks.com`, `www.postgresql.org` | 공지와 문서가 링크하는 페이지 | 그 페이지만 빼고 씁니다 |
| `graph.microsoft.com` | 메일 발송(Logic App을 쓰지 않을 때) | 메일을 보내지 못합니다 |
| 메일 Logic App의 호스트 | 메일 발송(Logic App을 쓸 때) | 메일을 보내지 못합니다 |
| `login.microsoftonline.com` | `authProvider: entra` 로그인 | 로그인하지 못합니다 |
| `*.in.applicationinsights.azure.com` | `OTEL_ENABLED=true`일 때 추적과 오류 전송 | 원격 분석이 빠집니다 |

관리 ID 토큰은 App Service 안의 엔드포인트에서 받으므로 별도 규칙이 필요 없습니다. Python 패키지는 배포 파일에 들어
있어 `pypi.org`도 열지 않습니다.

## 5. 인바운드

| 설정 | 접근 |
|---|---|
| `webAppPublicNetworkAccess: Disabled` | Private Endpoint로만 접속 |
| `webAppPublicNetworkAccess: Enabled`, `allowedIpCidrs` 지정 | 지정한 공인 IP만 허용하고 나머지는 거부. Kudu(SCM)에도 같은 규칙을 적용 |

`allowedIpCidrs`가 비어 있으면 누구나 접속할 수 있으므로 `Enabled`와 함께 쓸 때는 반드시 지정하십시오.

## 6. 배포하는 PC

`management.azure.com`, `login.microsoftonline.com`, `<app>.scm.azurewebsites.net`에 TCP 443으로 연결할 수 있어야
합니다. Foundry에 직접 연결할 필요는 없습니다. 에이전트는 앱이 게시합니다.

## 7. 연결 확인

`/admin`에서 **Run diagnostics**를 실행합니다. DNS, 방화벽, 권한 문제를 서비스별로 구분해 보여 줍니다. **Public sites**
항목은 4번의 주소 가운데 응답하지 않는 곳을 모두 알려 줍니다.
