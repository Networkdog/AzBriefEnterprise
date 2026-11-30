# `infra`

[프로젝트 README](../README.md) > `infra`

AzBrief Enterprise의 Azure 인프라입니다. **유일한 제어면 배포 topology는 [`appservice/`](appservice/README.md)**
(공용 Linux App Service Plan 위의 Python 웹앱 + triggered WebJob, VNet Integration `vnetRouteAllEnabled=true`,
Selected VNet + IP 인바운드 제어, 공용 Storage·Key Vault·Foundry Private Endpoint 연동)입니다.
과거 Container Apps 기반 템플릿은 모두 제거되었습니다.

## 구성

| 경로 | 목적 |
|---|---|
| [`appservice/main.bicep`](appservice/main.bicep) | **원본 Bicep.** 웹앱 + WebJob 설정, VNet Integration, Selected VNet/IP 접근 제한, Easy Auth, 단일 `azbrief` 컨테이너·Key Vault·Foundry 권한 모듈 |
| [`appservice/main.json`](appservice/main.json) | `main.bicep`에서 컴파일된 ARM 템플릿 (CI에서 drift 자동 검증) |
| [`appservice/platform.bicep`](appservice/platform.bicep) | 개발/POC 구독용 공용 기반 리소스(VNet 3개 서브넷, Linux Plan, 사설 Storage·Key Vault·Private Endpoint·Private DNS) 부트스트랩 |
| [`appservice/main.parameters.example.json`](appservice/main.parameters.example.json) | KT Selected VNet + IP 및 VNet Integration 기준 파라미터 예시 |
| [`CUSTOMER_DEPLOYMENT.md`](CUSTOMER_DEPLOYMENT.md) | KT 및 엔터프라이즈 고객 환경 단계별 배포·인수 가이드 |
| [`NETWORK_REQUIREMENTS.md`](NETWORK_REQUIREMENTS.md) | KT 프라이빗 VNet Integration·Selected VNet/IP·Private Endpoint·인터넷 아웃바운드 방화벽/DNS 명세 |

## 사용 예시

Bicep 원본에서 ARM JSON을 다시 컴파일합니다.

```powershell
az bicep build --file infra\appservice\main.bicep --outfile infra\appservice\main.json
az bicep build --file infra\appservice\platform.bicep --stdout > $null
```

읽기 전용 사전 검증(오프라인 파라미터 + 실시간 Azure 리소스/서브넷 위임/서비스 엔드포인트 확인) 후 배포합니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m scripts.preflight_appservice --parameters-file infra\appservice\main.parameters.json --live
pwsh -File .\scripts\deploy_appservice.ps1 -ResourceGroup rg-azbrief -ParametersFile .\infra\appservice\main.parameters.json
```

## Source of truth

- `infra/appservice/main.bicep`이 제어면 인프라의 단일 원본이며 `infra/appservice/main.json`을 수동 편집하지 않습니다.
- 실제 구독 ID·네트워크 정보가 담긴 `infra/appservice/*.parameters.json`은 `.gitignore`로 제외하며 `*.parameters.example.json`만 추적합니다.
