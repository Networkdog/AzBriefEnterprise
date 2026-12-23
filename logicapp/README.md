# KT 공용 메일 발송 릴레이 (`logic-az01-stg-cloudwiz-msp-sendbot-01`)

[프로젝트 README](../README.md) > `logicapp`

KT CloudWiz MSP 환경(`/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa`)에서 **AzBrief Enterprise**뿐 아니라 **`azfirewallagent`**, **`armbackup` (Configuration Vault)**, 운영 자동화 스크립트 등 여러 내부 도구가 공통으로 사용할 수 있는 **공용 사설 이메일 발송 릴레이(Logic App Standard + `send-mail` 워크플로 일괄 배포)** 입니다.

---

## 수동 구성: Office 365 Outlook 공용 릴레이

Azure 리소스를 직접 구성하고 Office 365에 로그인해서 발송하려면
[`send-mail-office365/workflow.json`](send-mail-office365/workflow.json)을 사용합니다.
기존 `send-mail` 및 Graph/ACS 배포 스크립트는 변경하지 않았으며, 아래 워크플로는
**별도로 수동 구성**합니다. AzBrief뿐 아니라 같은 VNet에서 접근 가능한 모든 앱이
동일한 JSON 계약으로 호출할 수 있습니다.

### 워크플로 및 연결 설정

1. **Logic App Standard** 리소스를 만들고 **Stateful** 워크플로
   `send-mail-office365`를 추가합니다. 이 코드는 Consumption용이 아닙니다.
2. 디자이너에서 **Request → When an HTTP request is received** 트리거와
   **Office 365 Outlook → Send an email (V2)** 작업을 임시로 추가하고
   운영용 Microsoft 365 계정으로 로그인합니다. 연결을 저장한 뒤 생성된
   `connections.json`의 `managedApiConnections`에서 연결 **참조 키**를 확인합니다.
   코드의 `Send_mail.inputs.host.connection.referenceName`은 `office365`입니다.
   실제 키가 `office365-1` 등이라면 코드의 이 값만 실제 키로 바꿉니다.
   리소스 이름이나 연결 표시 이름이 아니라 참조 키여야 합니다.
3. **Code view**의 전체 내용을
   [`workflow.json`](send-mail-office365/workflow.json)으로 교체하고 저장합니다.
   Portal이 생성한 `connections.json`과 API 연결은 유지합니다. 저장소의 빈
   `connections.json`으로 덮어쓰지 마세요. 로컬 프로젝트로 옮길 때만 기존
   [`host.json`](host.json)과 Portal에서 생성한 연결 파일을 함께 사용합니다.
4. Logic App의 **Environment variables**에서 다음 값을 설정합니다.

   | 앱 설정 | 값 |
   | --- | --- |
   | `MAIL_DEFAULT_SENDER` | 실제 발신 사서함 주소, **필수** |
   | `MAIL_ALLOWED_CALLERS` | 빈 값 또는 `*`이면 모든 호출 앱 허용. 선택적으로 `azbrief,azfirewallagent,armbackup`처럼 제한 |

   로그인한 계정의 사서함을 발신자로 사용하거나, 다른 사서함을 사용하려면 해당 계정에
   **Send As / Send on behalf** 권한을 구성합니다. 이 방식은 Logic App 관리 ID의
   Graph `Mail.Send` 앱 권한을 사용하지 않습니다. 다만 Standard 호스트 스토리지와
   관리형 API 연결의 런타임 접근 권한은 별도이며, Portal에서 만든 구성을 유지해야 합니다.
   연결 인증 만료·조건부 액세스 정책 변경 시 재인증이 필요할 수 있습니다.

### 같은 VNet의 모든 앱에서 접근하기

**VNet Integration만으로는 인바운드 접근을 제한할 수 없습니다.** 네트워크 경계는
워크플로 JSON이 아니라 Logic App 리소스에서 설정합니다.

1. Logic App에 `sites` 대상 **Private Endpoint**를 생성합니다. KT 환경에서는
   `vnet-az01-og084902-cloudwiz-msp-01`의 `sbn-az01-og084902-cloudwiz-msp-pe`를 사용합니다.
2. `privatelink.azurewebsites.net` Private DNS Zone을 호출 앱의 VNet에 연결합니다.
   각 호출 앱에서 `<logic-app-name>.azurewebsites.net`이 PE의 사설 IP로 해석되어야 합니다.
   같은 VNet의 다른 서브넷도 DNS·라우팅·NSG가 허용하면 호출할 수 있습니다.
3. 인터넷 무제한 허용 규칙을 만들지 않습니다. KT에서는 구성 변경 중
   `Public Network Access = Disabled`를 유지하고, 완료 후 정책에 따라
   **Selected Virtual Network and IP Addresses**(`Enabled` + 기본 `Deny`)로 복원합니다.
   운영용 허용 규칙만 유지하세요. PE를 통한 요청은 공용 엔드포인트 접근 제한과 별개입니다.
   KT 외의 사설 전용 환경에서는 공용 접근을 `Disabled`로 유지할 수 있습니다.
4. 호출하는 App Service도 VNet Integration과 사설 DNS를 사용해야 합니다.
   워크플로의 Request 트리거에서 받은 **원래 HTTPS Callback URL**을 사용하며,
   호스트를 IP 또는 `privatelink` 이름으로 바꾸지 않습니다. URL의 SAS 서명은 비밀입니다.
5. Office 365 Outlook은 **관리형 커넥터**이므로 외부 연결 없이 메일을 발송하는 구조가
   아닙니다. Logic App의 아웃바운드를 VNet으로 라우팅한다면 방화벽에서 해당 리전의
   관리형 커넥터 통신을 허용해야 합니다.

`callerApp`은 호출자가 제공하는 추적 값이며 **인증 수단이 아닙니다**. 이 코드에는
특정 앱, 호출 IP, VNet CIDR을 하드코딩하지 않았습니다. 사설 네트워크 접근과 SAS를
함께 보호해야 하며, VNet 안에 있다는 이유만으로 서명 없는 요청까지 허용하지는 않습니다.

### 호출 JSON 및 응답

아래 예시의 사서함은 실제 값으로 바꿉니다. `senderAddress`는 생략하거나
`MAIL_DEFAULT_SENDER`와 동일하게 지정해야 합니다. 다른 주소로 발송할 수 없습니다.

```json
{
  "callerApp": "azfirewallagent",
  "messageId": "7f3c9d1a2b4e4c109e5a001122334455",
  "recipients": {
    "to": [{"address": "operator@example.com"}],
    "cc": [{"address": "teamlead@example.com"}]
  },
  "content": {
    "subject": "[운영 알림] 방화벽 점검 결과",
    "html": "<p>점검 결과를 확인해 주세요.</p>"
  }
}
```

- `to`는 1명 이상, `to` + `cc` 합계는 최대 50명입니다. 각 `address`에는
  한 개의 주소만 넣습니다. 공백·개행이 있는 주소와 세미콜론·쉼표로 여러 주소를
  몰아 넣는 입력은 거부됩니다.
- `subject`와 `html` 또는 `plainText`가 필요합니다. HTML 우선이며 텍스트만 있으면
  HTML 특수문자를 이스케이프한 `<pre>` 본문으로 변환합니다.
- `202`: Outlook 작업 성공. `status`, `backend`, `callerApp`, `messageId`, `runId`를
  반환하지만 **최종 수신함 배달을 보장하지는 않습니다**.
- `400`: 스키마 오류(플랫폼 응답) 또는 수신자 합계·발신자·호출 앱·제목·본문 검증 실패.
- `502`: Outlook 작업 실패/시간 초과. 원본 커넥터 오류나 메일 본문은 응답에 포함하지 않습니다.
- `503`: `MAIL_DEFAULT_SENDER` 미설정. 발송하지 않고 명시적으로 실패합니다.
- 트리거, 수신자 변환 및 발송 작업의 입력/출력은 실행 이력에서 숨깁니다.
  운영 추적에는 `messageId`와 `runId`를 사용합니다.
- 발송 작업의 자동 재시도는 꺼 두었습니다. `messageId`는 추적용이며 **중복 제거 키가
  아닙니다**. 시간 초과 뒤 호출자가 재전송하면 중복 메일이 생길 수 있습니다.

AzBrief에서는 이 워크플로의 Callback URL을 `MAIL_LOGIC_APP_URL`에 연결하고
`MAIL_ENABLED=true`, `EMAIL_SENDER_ADDRESS=<MAIL_DEFAULT_SENDER와 동일한 주소>`를 설정합니다.
기존 `LogicAppMailTransport`가 같은 요청 계약을 사용하므로 앱 코드 변경은 필요 없습니다.
Callback URL은 각 앱의 전용 Key Vault에서 관리하는 것을 권장합니다.

### 수동 검증

- 같은 VNet의 서로 다른 두 서브넷에서 각각 다른 `callerApp`으로 호출해
  `202`, Outlook 작업 성공, 실제 수신함 도착을 확인합니다.
- `cc`를 생략한 요청, 텍스트 전용 요청, `to` 50명 + `cc` 1명(거부),
  다른 발신 주소(거부), 빈 제목/본문(거부)을 확인합니다.
- 승인되지 않은 공용 네트워크와 SAS 없는 요청이 거부되는지 확인합니다.
  연결을 끊거나 권한을 제거한 테스트에서는 `502`여야 하며 `202`가 나오면 안 됩니다.

공식 문서:
[Office 365 Outlook 커넥터](https://learn.microsoft.com/en-us/connectors/office365/#send-an-email-v2),
[Standard Private Endpoint / VNet](https://learn.microsoft.com/en-us/azure/logic-apps/secure-single-tenant-workflow-virtual-network-private-endpoint),
[Standard 연결 파일](https://learn.microsoft.com/en-us/azure/logic-apps/create-parameters-workflows#parameterize-connections-file).

---

## 1. 리소스 명세 및 KT 정책 준수 설계

| 구분 | 설정값 및 설계 해법 |
| --- | --- |
| **배치 리소스 그룹** | **`rg-az01-og084902-stg-cloudwiz-msp-common-01`** |
| **호스팅 플랜** | **`asp-az01-stg-cloudwiz-msp-logic-01`** (`rg-az01-og084902-stg-cloudwiz-msp-common-01` 내 공용 Logic App 전용 플랜; 플랜이 비어 있는 Linux 플랜이거나 미생성 상태인 경우 동일 이름 `WorkflowStandard WS1` 플랜으로 자동 전환·생성) |
| **리소스 이름** | **`logic-az01-stg-cloudwiz-msp-sendbot-01`** (`Microsoft.Web/sites`, `kind: functionapp,workflowapp`, 네이티브 `.ZIP` 배포 — Consumption Logic App 및 Docker 컨테이너 미사용) |
| **관리 ID (UAMI 전용)** | **`umi-az01-stg-cloudwiz-msp-sendbot-01`** (`System-Assigned` 비활성화, `assignDataPlaneRbac = false`로 배포 중 Role Assignment 미수행) |
| **호스트 런타임 스토리지** | **`staz01stgcloudwizmsprt01`** (`AzureWebJobsStorage__credential=managedIdentity` + `AzureWebJobsStorage__managedIdentityResourceId` + `AzureWebJobsSecretStorageType=Files` 조합으로 스토리지 키/SAS 없이 연결) |
| **인바운드 Private Endpoint** | **`pe-sites-logic-az01-stg-cloudwiz-msp-sendbot-01`** (`vnet-az01-og084902-cloudwiz-msp-01` 내 `sbn-az01-og084902-cloudwiz-msp-pe` 서브넷에 자동 생성, `privatelink.azurewebsites.net` VNet 연결 확인 및 재실행 시 기존 PE 무변경 보존) |
| **VNet 통합 & 네트워크 정책** | `vnet-az01-og084902-cloudwiz-msp-01` 내 `/27` `Microsoft.Web/serverFarms` 서브넷 자동 연결(미사용 서브넷 탐색 또는 `sbn-az01-og084902-cloudwiz-msp-logic-01` 자동 생성), KT App Service 정책 준수를 위한 **`Disabled` → ARM/설정 반영 → `Select Virtual Network and IP Addresses`(`211.47.20.25/32`, `211.47.20.26/32`)** 3단계 자동 시퀀스 적용 |
| **이메일 발송 로직 일괄 배포** | `host.json`, `connections.json`, `send-mail/workflow.json`(`shared-mail-logicapp.zip`)을 동일 스크립트 실행 중 Kudu ZIP 스트리밍으로 자동 배포하고 VFS 배포 완료 여부까지 즉시 검증 (배포 PC에 Python/Node.js/Bicep 설치 불필요) |

---

## 2. 다중 도구 공용 HTTP 호출 계약 (`send-mail`)

모든 내부 도구는 Key Vault Secret(`shared-mail-relay-callback-url`)에서 읽은 HTTPS Callback URL로 아래 JSON을 `POST`합니다.

```json
{
  "callerApp": "azbrief",
  "messageId": "7f3c9d1a2b4e4c109e5a001122334455",
  "senderAddress": "cloudwiz-noreply@kt.com",
  "recipients": {
    "to": [
      { "address": "ops@kt.com" }
    ],
    "cc": [
      { "address": "lead@kt.com" }
    ]
  },
  "content": {
    "subject": "[AzBrief] 일일 Azure 업데이트 브리핑",
    "html": "<p>HTML 본문</p>",
    "plainText": "텍스트 대체 본문"
  }
}
```

### 필드 규칙 및 안전장치 (오픈 릴레이 방지)

- **`callerApp`** *(선택)*: 호출 도구 식별자(예: `"azbrief"`, `"azfirewallagent"`, `"armbackup"`). 응답과 실행 이력에 기록되며, `MAIL_ALLOWED_CALLERS` 앱 설정을 지정한 경우 등록된 도구만 허용합니다.
- **`senderAddress`** *(선택)*: 생략 시 `MAIL_DEFAULT_SENDER`를 사용합니다. `MAIL_ALLOWED_SENDERS`가 `"*"` 또는 `""`이면 관리 ID(`Mail.Send` / Exchange Application RBAC)가 허용한 모든 발신 사서함을 사용할 수 있으며, 쉼표 구분 이메일 목록을 지정하면 등록되지 않은 발신 주소를 **즉시 `400 Bad Request`로 거부**합니다.
- **`recipients`**: `to` 필수(1명 이상), `cc` 선택, 전체 수신자 합계 최대 **50명**.
- **`content`**: `subject` 필수, `html` 또는 `plainText` 중 최소 하나 필수(`html` 우선 전송, `saveToSentItems: false`).

| HTTP 상태 | 응답 본문 | 설명 |
| --- | --- | --- |
| `202 Accepted` | `{"status": "accepted", "callerApp": "...", "messageId": "...", "runId": "..."}` | Microsoft Graph `sendMail` 접수 완료 |
| `400 Bad Request` | `{"status": "rejected", "reason": "...", "callerApp": "...", "messageId": "...", "runId": "..."}` | 허용되지 않은 발신자/호출 앱, 수신자 1~50명 범위 초과, 제목/본문 누락 |
| `502 Bad Gateway` | `{"status": "failed", "graphStatusCode": 403, ...}` | 지수 백오프 재시도(2회) 후에도 Graph 호출 실패 |

---

## 3. 공용 Logic App 배포 절차 (단독 `.ZIP` 키트 또는 저장소 실행)

`artifacts/appservice/shared-mail-logicapp-kit.zip` 압축을 해제한 폴더에서 인자 없이 바로 실행하면 `rg-az01-og084902-stg-cloudwiz-msp-common-01` 내 `asp-az01-stg-cloudwiz-msp-logic-01` 플랜 위에 `logic-az01-stg-cloudwiz-msp-sendbot-01`, `pe-sites-logic-az01-stg-cloudwiz-msp-sendbot-01`, 그리고 `send-mail` 워크플로가 한 번에 배포됩니다(`deploy.mail-logicapp.json`이 없으면 `deploy.mail-logicapp.example.json`을 자동으로 읽습니다):

```powershell
pwsh ./Deploy-MailLogicApp.ps1
```

*(저장소 루트에서 실행 시: `pwsh ./logicapp/infra/Deploy-MailLogicApp.ps1`)*

배포 완료 후 권한 관리자(Owner / Entra & Exchange 관리자)가 아래 3가지를 1회 구성합니다:

1. **Logic App 런타임 전용 Storage (`staz01stgcloudwizmsprt01`)**: `umi-az01-stg-cloudwiz-msp-sendbot-01`에 **`Storage Blob Data Owner`**(`b7e6dc6d-f1e8-4753-8033-0f276bb0955b`), `Storage Table Data Contributor`, `Storage Queue Data Contributor` 부여 (Logic App Standard ID 기반 호스트 스토리지 필수 역할)
2. **메일 발송 백엔드 권한 부여 (택 1)**:
   - **Microsoft Graph (`mailAcsEndpoint: ""` 기본값)**: `umi-az01-stg-cloudwiz-msp-sendbot-01`에 Graph 앱 역할 `Mail.Send` 부여 (선택적으로 Exchange Online **Application RBAC**로 특정 발신 사서함으로 범위 제한)
   - **Azure Communication Services Email (`mailAcsEndpoint` 지정 시)**: `umi-az01-stg-cloudwiz-msp-sendbot-01`에 `Communication and Email Service Owner` 역할 부여
3. **Logic App 재시작 및 HTTP Callback URL 조회 / 등록**:
   ```bash
   az webapp restart -g rg-az01-og084902-stg-cloudwiz-msp-common-01 -n logic-az01-stg-cloudwiz-msp-sendbot-01

   az rest --method post \
     --url "https://management.azure.com/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa/resourceGroups/rg-az01-og084902-stg-cloudwiz-msp-common-01/providers/Microsoft.Web/sites/logic-az01-stg-cloudwiz-msp-sendbot-01/hostruntime/runtime/webhooks/workflow/api/management/workflows/send-mail/triggers/manual/listCallbackUrl?api-version=2023-12-01" \
     --query value -o tsv
   ```
   호출할 앱의 전용 Key Vault ARM ID를 `-KeyVault`에 지정해 `Deploy-MailLogicApp.ps1`을 다시 실행하면 해당 전용 Key Vault에 `shared-mail-relay-callback-url` Secret이 자동 저장됩니다.

---

## 4. 다른 도구에서 재사용하는 방법

1. 각 도구의 **전용 Key Vault**에 `shared-mail-relay-callback-url` Secret을 등록하고, 해당 도구의 App Service **User-Assigned Managed Identity**에 `Key Vault Secrets User` 역할을 부여합니다.
2. 도구의 App Settings에 전용 Key Vault 참조를 추가합니다:
   ```text
   MAIL_LOGIC_APP_URL=@Microsoft.KeyVault(SecretUri=https://<dedicated-kv-name>.vault.azure.net/secrets/shared-mail-relay-callback-url)
   ```
3. AzBrief Enterprise는 `deploy.config.json`에서 `"enableMail": true`, `"emailSenderAddress": "<발신사서함>"`만 켜면 기본 설정된 `"mailLogicAppSecretName": "shared-mail-relay-callback-url"`을 통해 자동으로 이 공용 Logic App을 사용합니다.
