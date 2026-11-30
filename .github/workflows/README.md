# `.github/workflows`

[프로젝트 README](../../README.md) > [`.github`](../README.md) > `workflows`

GitHub Actions 자동화를 **결정론적 코드 검증**, **제어면 배포**, **라이브 보고서 품질
평가**로 분리합니다.

## Workflow

| 파일 | 트리거와 책임 |
|---|---|
| [`ci.yml`](ci.yml) | `main` push/PR에서 Linux 코드 포맷·린트·import·pytest coverage(75%+), App Service Bicep 컴파일(`main.bicep` ↔ `main.json` 정합성, `platform.bicep`), 결정론적 App Service ZIP 패키징 검증 수행 |
| [`deploy-appservice.yml`](deploy-appservice.yml) | `main` 브랜치 push(모든 코드 반영 시 자동 실행) 또는 수동 `workflow_dispatch`에서 import·전체 단위 테스트를 먼저 통과한 뒤 Linux 휠이 vendoring된 App Service ZIP(코드 + triggered WebJob)을 빌드하고, Azure OIDC로 로그인해 대상 App Service에 배포 및 `/health`·WebJob·Easy Auth 경계(`/api/analyze`, `/admin`) 검증 수행 |
| [`report-quality.yml`](report-quality.yml) | 야간·수동·prompt 관련 PR에서 실제 Foundry/Azure 데이터를 사용한 품질 평가 |

## 로컬 등가 검사

```powershell
& .\.venv\Scripts\Activate.ps1; black --check --diff src tests scripts
& .\.venv\Scripts\Activate.ps1; isort --check-only --diff src tests scripts
& .\.venv\Scripts\Activate.ps1; flake8 src tests scripts
& .\.venv\Scripts\Activate.ps1; python -c "import src, src.main, src.scheduler, src.hosted_agent"
& .\.venv\Scripts\Activate.ps1; python -m pytest tests\ -o "addopts=" -x
```

Bicep 원본과 `infra/appservice/main.json` 정합성 및 패키징을 확인합니다.

```powershell
az bicep build --file infra\appservice\main.bicep --outfile infra\appservice\main.json
az bicep build --file infra\appservice\platform.bicep --stdout > $null
& .\.venv\Scripts\Activate.ps1; python -m scripts.package_appservice --output dist\azbrief-appservice.zip
```

## GitHub Actions OIDC 설정

개발/운영 구독의 App Service에 GitHub Actions가 비밀키 없이 배포하도록 OIDC 관리 ID와 저장소 변수를 한 번에 설정합니다.

```powershell
pwsh -File .\scripts\setup_github_actions.ps1 `
    -WebAppName app-azbrief-41367 `
    -ResourceGroup RG-AZBRIEF-APPSVC `
    -Location koreacentral `
    -GitHubRepository Networkdog/AzBriefEnterprise `
    -ApplyGitHubVariables
```

## 운영상 중요한 점

- `deploy-appservice.yml`은 `SelectedNetworks`(`ipSecurityRestrictionsDefaultAction=Deny`)가 켜진 App Service에서도 배포 검증이 가능하도록 실행 중 러너 공인 IP(`/32`)를 임시 허용 규칙으로 추가하고 SCM 전파 확인 후 배포한 뒤 `EXIT` trap에서 반드시 회수합니다. `setup_github_actions.ps1`은 기존 `vnetSubnetResourceId` 규칙이 있는 웹앱의 클라이언트 서브넷 범위에 한해 `Network Contributor`를 부여해 ARM `joinViaServiceEndpoint` 권한 검사를 충족합니다. KT 폐쇄망처럼 외부 GitHub 호스티드 러너 접근을 허용하지 않는 환경에서는 저장소 변수를 비워 두면 배포 단계가 안전하게 건너뛰어지며, 사내 배포 호스트에서 `scripts/deploy_appservice.ps1`로 수동 배포합니다.
- workflow 파일이나 로그에 secret 값을 절대 출력하지 않습니다.
