# `.github/workflows`

[프로젝트 README](../../README.ko.md) > [`.github`](../README.md) > `workflows`

| 파일 | 실행 시점 | 하는 일 |
|---|---|---|
| [`ci.yml`](ci.yml) | `main` 푸시, PR | 형식 검사(black, isort, flake8), import, 전체 테스트와 커버리지, Bicep 컴파일과 `azuredeploy.json` 비교, ZIP 생성 |
| [`deploy-appservice.yml`](deploy-appservice.yml) | `main` 푸시, 수동 | 테스트를 통과하면 개발용 App Service에 코드를 배포하고 상태를 확인 |

두 워크플로 모두 Azure 모델을 호출하지 않습니다. 해설서의 품질은 `scripts.test_local analyze --judge`로 따로 확인합니다.

## 배포 준비

저장소에 비밀을 저장하지 않고 OIDC로 로그인합니다. 처음 한 번 실행합니다.

```powershell
./scripts/setup_github_actions.ps1 -ApplyGitHubVariables
```

- 배포 워크플로는 **코드만** 갱신합니다. 앱 설정, 역할, 네트워크를 바꾸려면
  [`Deploy-AppService.ps1`](../../infra/appservice/Deploy-AppService.ps1)을 실행합니다.
- 접근이 제한된 사이트에는 배포하는 동안만 실행기의 IP를 잠시 허용하고, 결과와 관계없이 되돌립니다.
- 배포가 끝나면 `/health`와 WebJob 등록을 확인합니다. Foundry나 Storage 권한은 Admin의 **Run diagnostics**로 확인합니다.
