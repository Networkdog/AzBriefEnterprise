# `infra/appservice`

[프로젝트 README](../../README.ko.md) > [`infra`](../README.md) > `appservice`

설정 파일 하나와 스크립트 하나로 AzBrief를 배포합니다. 개발 구독과 고객 환경이 같은 경로를 씁니다.

```powershell
Copy-Item deploy.config.example.json deploy.config.json   # 필요한 값만 수정
.\Deploy-AppService.ps1 -WhatIfPreview                    # 변경 사항만 확인
.\Deploy-AppService.ps1
```

## 파일

| 파일 | 역할 |
|---|---|
| `Deploy-AppService.ps1`, `deploy-appservice.sh` | 배포 스크립트. 기능이 같으며 Azure CLI만 있으면 됩니다 |
| `deploy.config.example.json` | KT 공용 환경의 값이 들어 있는 설정 예시. 항목 설명은 파일 끝의 `_fieldReference`에 있습니다 |
| `main.bicep` | 웹 앱과 관리 ID. 지정하지 않은 Plan과 Storage, 비밀을 쓸 때의 Key Vault, Private Endpoint |
| `azuredeploy.json` | `main.bicep`을 컴파일한 ARM 템플릿. Bicep CLI가 없는 환경에서도 배포하도록 함께 보관합니다 |
| `storage-setup.bicep`, `keyvault-setup.bicep`, `shared-private-endpoints.bicep` | 모듈. `storage-setup`과 `shared-private-endpoints`는 [메일 Logic App](../../logicapp/README.md)도 씁니다 |
| `Build-Package.ps1`, `build-package.sh` | 배포 패키지를 만듭니다. `-IncludeDeployKit`을 주면 고객용 키트도 만듭니다 |
| `CUSTOMER_DEPLOY_KO.md` | 키트에 들어가는 고객 안내 |
| `platform.bicep` | 고객의 플랫폼팀이 갖고 있을 VNet, Plan, 사설 Storage와 Key Vault를 개발 구독에 만듭니다. `scripts/provision_appservice_platform.ps1`이 사용합니다 |

## 배포 스크립트가 하는 일

1. 설정과 공용 리소스를 확인합니다. 비워 둔 VNet 통합 서브넷은 쓰지 않는 `/27`을 고르거나 새로 만듭니다.
2. Foundry 프로젝트와 모델 배포가 없으면 만듭니다. 권한이나 할당량이 부족하면 경고하고 계속합니다.
3. what-if 결과를 보여 준 뒤 템플릿을 배포합니다. 구성을 바꾸는 동안 공용 접근을 끄고, 끝나면 설정한 IP 규칙으로
   되돌립니다(KT Azure Policy).
4. ZIP 패키지를 Kudu에 바로 올립니다. 직접 연결, Private Endpoint IP 지정 순서로 시도합니다. 둘 다 안 되면
   허용된 구독에서만 배포하는 PC의 IP를 잠시 열었다가 닫습니다.
5. 남은 권한을 안내합니다. `-AssignRoleAssignments`(`--assign-rbac`)를 주면 Reader, Foundry User, Blob, Key Vault
   역할을 직접 할당합니다.

중간에 끊겨도 같은 명령을 다시 실행하면 이어서 진행합니다.

## 패키지

`scripts/package_appservice.py`가 `src/`, `requirements.txt`, `startup.sh`, WebJob, Linux용 Python 휠을 ZIP 하나로
묶습니다.

- App Service에서 빌드하지 않습니다. Oryx 빌드는 앱을 `/tmp`로 옮겨 실행하므로 WebJob이 `wwwroot`에서 코드를 찾지
  못합니다.
- 휠은 `.python_packages/lib/site-packages`에 있고, `startup.sh`와 `run.sh`가 이 경로를 `PYTHONPATH` 맨 앞에 둡니다.
  플랫폼에 미리 설치된 패키지와 섞이지 않게 하려는 것입니다.
- ZIP 안의 수정 시각은 파일 내용의 SHA-256에서 계산합니다. Kudu는 크기와 시각만 비교하므로, 시각이 고정되어 있으면
  크기가 같은 변경을 건너뜁니다.
- `.sh` 파일은 LF 줄바꿈과 실행 권한을 갖습니다. Windows에서 만든 ZIP은 둘 다 잃기 쉽습니다.

## 템플릿을 고칠 때

`main.bicep`이 원본입니다. 고친 뒤 컴파일한 파일을 함께 커밋합니다. CI가 둘을 비교합니다.

```powershell
az bicep build --file infra/appservice/main.bicep --outfile infra/appservice/azuredeploy.json
python -m pytest tests/test_appservice_deployment.py -o "addopts="
```

- 앱 설정 이름은 `Settings`의 필드와 같아야 합니다(테스트가 확인).
- 매개변수를 추가하면 두 배포 스크립트와 `deploy.config.example.json`의 `_fieldReference`도 고칩니다.
- `numberOfWorkers`는 1입니다. 실행 기록, 로그인 세션, 요청 제한이 프로세스 메모리에 있습니다.
- `entra` 로그인에서 API 키를 쓰는 경로는 Easy Auth의 `excludedPaths`에 넣고, 브라우저 화면 경로는 넣지 않습니다.
- 공용 리소스는 `existing`으로만 참조합니다. 역할은 `assignDataPlaneRbac`를 켰을 때만 할당합니다.
