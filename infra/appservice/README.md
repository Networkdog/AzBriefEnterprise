# `infra/appservice`

[프로젝트 README](../../README.ko.md) > [`infra`](../README.md) > `appservice`

설정 파일 하나와 스크립트 하나로 AzBrief를 배포합니다. 개발 구독과 고객 환경이 같은 경로를 씁니다.

```powershell
Copy-Item deploy.config.example.json deploy.config.json   # 필요한 값만 수정
.\Deploy-AppService.ps1 -WhatIfPreview                    # 변경 사항만 확인(리소스 그룹이 없으면 만듦)
.\Deploy-AppService.ps1
```

## 파일

| 파일 | 역할 |
|---|---|
| `Deploy-AppService.ps1`, `deploy-appservice.sh` | 배포 스크립트. 기능이 같으며 Azure CLI만 있으면 됩니다 |
| `deploy.config.example.json` | KT 공용 환경의 값이 들어 있는 설정 예시. 항목 설명은 파일 끝의 `_fieldReference`에 있습니다 |
| `main.bicep` | 웹 앱과 관리 ID. 지정하지 않은 Plan과 Storage, 비밀을 쓸 때의 Key Vault, Private Endpoint |
| `azuredeploy.json` | `main.bicep`을 컴파일한 ARM 템플릿. Bicep CLI가 없는 환경에서도 배포하도록 함께 보관합니다 |
| `storage-setup.bicep`, `keyvault-setup.bicep`, `shared-private-endpoints.bicep` | 모듈. `storage-setup`과 `shared-private-endpoints`는 [메일 Logic App](../logicapp/README.md)도 씁니다 |
| `Build-Package.ps1`, `build-package.sh` | 배포 패키지를 만듭니다. `-IncludeDeployKit`을 주면 고객용 키트도 만듭니다 |
| `CUSTOMER_DEPLOY_KO.md` | 키트에 들어가는 고객 안내 |
| `platform.bicep` | 고객의 플랫폼팀이 갖고 있을 VNet, Plan, 사설 Storage와 Key Vault를 개발 구독에 만듭니다. `scripts/provision_appservice_platform.ps1`이 사용합니다 |
| `startup.sh`, `webjobs/triggered/azbrief-digest-dispatcher/` | 패키지에 포함하는 Linux 시작 스크립트와 예약 WebJob |

## 배포 스크립트가 하는 일

1. 설정과 공용 리소스를 확인합니다. 비워 둔 VNet 통합 서브넷은 쓰지 않는 `/27`을 고르거나 새로 만듭니다.
2. Foundry 프로젝트와 모델 배포가 없으면 만듭니다. 권한이나 할당량이 부족하면 경고하고 계속합니다.
3. what-if 결과를 보여 준 뒤 템플릿을 배포합니다. 구성을 바꾸는 동안 공용 접근을 끄고, 끝나면 설정한 IP 규칙으로
   되돌립니다(KT Azure Policy).
4. ZIP 패키지를 Kudu에 바로 올립니다. 직접 연결, Private Endpoint IP 지정 순서로 시도합니다. 둘 다 안 되면
   허용된 구독에서만 배포하는 PC의 IP를 잠시 열었다가 닫습니다. 프록시를 거치면 IP 확인 서비스의 답과 App Service에
   보이는 주소가 다르고 여러 개일 수 있으므로, 거절 응답의 `x-ms-forbidden-ip` 주소도 함께 엽니다. 앱 설정이 바뀌면
   Kudu가 몇 분 뒤 한 번 더 다시 시작할 수 있습니다. 그때 압축을 풀던 배포는 끝나지 않으므로, 결과가 없으면 다시 올립니다.
5. 새 버전이 시작했는지 확인합니다. 올린 뒤에 시작한 프로세스가 `/api/health`에 응답하면 성공입니다. 새 버전이 실패하는
   동안 이전 버전이 1분쯤 계속 응답하므로, HTTP 200만으로 판단하지 않고 응답의 `started_at`을 비교합니다. 배포하는 PC에서
   앱에 연결할 수 없으면 ARM의 배포 상태로 판단합니다. ARM은 망가진 버전을 고친 배포도 실패로 표시하는 때가 있습니다.
   어느 쪽으로도 확인하지 못하면 성공 대신 `NOT verified`로 표시합니다.
6. 관리 ID에 필요한 역할을 할당하는 명령을 출력합니다. `-AssignRoleAssignments`(`--assign-rbac`)를 주면 직접
   할당합니다. Foundry User는 계정이 아니라 프로젝트에 줍니다. Key Vault를 쓰면 역할을 할당한 뒤 참조를 새로 고쳐야
   합니다. App Service는 읽지 못한 참조를 24시간 동안 그대로 두며, 앱을 다시 시작해도 다시 읽지 않습니다.

명령줄 옵션은 설정 파일보다 우선합니다. 다시 배포해도 바꾼 관리자 비밀번호는 유지됩니다.

[공용 메일 릴레이](../logicapp/README.md)는 별도로 구성합니다. `mailLogicAppSecretName`을 비워 두면
릴레이 대신 Microsoft Graph를 직접 호출합니다. 릴레이를 쓰는 환경은 발신자 인증을 마친 뒤 `enableMail`을
켜고 앱 전용 Key Vault의 콜백 비밀 이름을 배포 설정에도 명시하세요.
`Build-Package.ps1 -IncludeDeployKit`이 만드는 별도 메일 키트에는 수동 구성용 Outlook 워크플로도
들어 있습니다. 자동 배포용 ZIP에는 Graph/ACS 워크플로만 들어갑니다.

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
- 배포 스크립트는 `clean=true`로 게시합니다. 새 패키지에 없는 이전 버전의 파일은 `wwwroot`에서 지워집니다. 앱은
  `wwwroot`에 파일을 쓰지 않습니다.

## 템플릿을 고칠 때

`main.bicep`이 원본입니다. 고친 뒤 컴파일한 파일을 함께 커밋합니다. CI가 둘을 비교합니다.

```powershell
az bicep build --file infra/appservice/main.bicep --outfile infra/appservice/azuredeploy.json
python -m pytest tests/test_appservice_deployment.py -o "addopts="
```

- 앱 설정 이름은 `Settings`의 필드와 같아야 합니다(테스트가 확인).
- 앱 설정 하나를 바꾸려고 매개변수를 추가하지 않습니다. `deploy.config.json`의 `appSettings`가 템플릿의 값보다
  우선합니다. 템플릿에는 코드의 기본값과 다른 설정만 둡니다. Key Vault 참조는 배포가 함께 만드는 비밀에만 연결합니다.
- 매개변수를 추가하면 두 배포 스크립트와 `deploy.config.example.json`의 `_fieldReference`도 고칩니다.
- `numberOfWorkers`는 1입니다. 실행 기록, 로그인 세션, 요청 제한이 프로세스 메모리에 있습니다.
- `entra` 로그인에서 API 키를 쓰는 경로는 Easy Auth의 `excludedPaths`에 넣고, 브라우저 화면 경로는 넣지 않습니다.
- 공용 리소스는 `existing`으로만 참조합니다.
- 역할은 요청할 때만 스크립트가 Azure CLI로 할당합니다. ARM 배포는 권한 관리자가 이미 만든 할당을 만나면 전체가
  실패합니다. 템플릿의 `assignDataPlaneRbac`는 스크립트 없이 처음 배포할 때만 씁니다.
