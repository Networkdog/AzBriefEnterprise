# `infra`

[프로젝트 README](../README.ko.md) > `infra`

AzBrief의 Azure 인프라와 배포 자산입니다. 앱 배포와 선택형 메일 릴레이를 이곳에서 관리합니다.

| 경로 | 내용 |
|---|---|
| [`appservice/`](appservice/README.md) | Bicep 템플릿, 배포 스크립트, 고객용 키트 |
| [`appservice/CUSTOMER_DEPLOY_KO.md`](appservice/CUSTOMER_DEPLOY_KO.md) | 키트에 들어가는 고객 배포 안내 |
| [`appservice/startup.sh`](appservice/startup.sh), [`appservice/webjobs/`](appservice/webjobs) | App Service 시작 스크립트와 예약 WebJob |
| [`logicapp/`](logicapp/README.md) | 선택형 공용 메일 릴레이의 워크플로, Bicep, 배포 스크립트 |
| [`NETWORK_REQUIREMENTS.md`](NETWORK_REQUIREMENTS.md) | 앱이 연결하는 주소, 포트, DNS 영역 |

실제 구독 ID와 네트워크 정보가 들어가는 `deploy.config.json`은 커밋하지 않습니다.
