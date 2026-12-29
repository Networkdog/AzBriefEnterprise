# `.github/workflows`

[프로젝트 README](../../README.ko.md) > [`.github`](../README.md) > `workflows`

| 파일 | 실행 시점 | 하는 일 |
|---|---|---|
| [`ci.yml`](ci.yml) | `main` 푸시, PR | 형식 검사(black, isort, flake8), import, 전체 테스트와 커버리지(ARM 템플릿이 Bicep 원본과 같은지 포함), ZIP 생성 |
| [`deploy-appservice.yml`](deploy-appservice.yml) | `main` 푸시, 수동 | 테스트를 통과하면 개발용 App Service에 코드를 배포하고 상태를 확인 |

두 워크플로 모두 Azure 모델을 호출하지 않습니다. 해설서의 품질은 `scripts.test_local analyze --judge`로 따로 확인합니다.

## 배포 준비

저장소에 비밀을 저장하지 않고 OIDC로 로그인합니다. 기존 Linux 웹 앱을 대상으로 저장소 루트에서 한 번 실행합니다.
배포 대상이 바뀌면 새 값으로 다시 실행합니다. `main`에 푸시하기 전에 저장소의 **Settings → Secrets and variables →
Actions → Variables**에서 구독, 리소스 그룹, 앱 이름을 확인합니다.

```powershell
.\scripts\setup_github_actions.ps1 -GitHubRepository 'OWNER/REPO' `
    -SubscriptionId '<subscription-id>' -ResourceGroup '<app-resource-group>' `
    -WebAppName '<web-app-name>' -Location koreacentral -ApplyGitHubVariables
```

- 기본 설정에서는 `main` 브랜치만 Azure에 로그인할 수 있습니다. 수동 배포는 **Actions → Deploy to App Service →
  Run workflow**에서 `main`을 선택합니다.
- 배포 워크플로는 **코드만** 갱신합니다. 앱 설정, 역할, 네트워크를 바꾸려면
  [`Deploy-AppService.ps1`](../../infra/appservice/Deploy-AppService.ps1)을 실행합니다.
- GitHub 호스팅 실행기는 선택한 네트워크에서만 접근을 허용한 사이트에 배포하는 동안 실행기의 IP를 임시로 추가합니다.
  공용 접근을 끈 사이트는 이 워크플로로 배포할 수 없습니다.
- 실행 결과에서 **Azure login (OIDC)**과 **Deploy ZIP** 단계가 생략되지 않았는지 확인합니다. 배포 후에는 `/health`의
  `started_at`이 업로드 시작보다 늦은지, WebJob이 등록됐는지 확인합니다. Foundry와 Storage 권한은 Admin의 **Run diagnostics**로 확인합니다.
