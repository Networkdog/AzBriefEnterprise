# `infra`

[프로젝트 README](../README.ko.md) > `infra`

AzBrief의 Azure 인프라입니다. 배포 경로는 [`appservice/`](appservice/README.md) 하나입니다.

| 경로 | 내용 |
|---|---|
| [`appservice/`](appservice/README.md) | Bicep 템플릿, 배포 스크립트, 고객용 키트 |
| [`appservice/CUSTOMER_DEPLOY_KO.md`](appservice/CUSTOMER_DEPLOY_KO.md) | 키트에 들어가는 고객 배포 안내 |
| [`NETWORK_REQUIREMENTS.md`](NETWORK_REQUIREMENTS.md) | 앱이 연결하는 주소, 포트, DNS 영역 |

메일 발송용 공용 Logic App은 [`logicapp/`](../logicapp/README.md)에 있습니다. 실제 구독 ID와 네트워크 정보가 들어가는
`deploy.config.json`은 커밋하지 않습니다.
