# KT 공용 메일 발송 릴레이 (Shared Logic App Standard)

[프로젝트 README](../README.md) > `logicapp`

KT CloudWiz MSP 환경(`/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa`)에서 **AzBrief Enterprise**뿐 아니라 **`azfirewallagent`**, **`armbackup` (Configuration Vault)**, 운영 자동화 스크립트 등 여러 내부 도구가 함께 사용할 수 있도록 **KT 6대 아키텍처 원칙(공용 리소스 최우선 활용 · 전용 RG 격리 · VM/컨테이너/DB 배제 · UAMI 전용 및 Role Assignment 미수행 · 무 Storage 쓰기 · `85917d52` 구독 한정 IP 허용)** 에 맞춰 설계된 **공용 사설 이메일 발송 릴레이(Logic App Standard)** 입니다.

---

## 1. 왜 이 아키텍처인가? (KT 6대 원칙 및 정책 준수 설계)

| KT 거버넌스 및 정책 제약 | 설계 해법 |
| --- | --- |
| **원칙 1 & 2: 공용 리소스 우선 활용 + 전용 RG 격리** | 공용 플랜(`asp-az01-stg-cloudwiz-msp-logic-01`), Logic App 런타임 전용 공용 스토리지(`staz01stgcloudwizmsprt01` — `pe-blob`/`pe-file`/`pe-queue`/`pe-table` 4종 사전 구축 완료, 일반 앱 데이터용 `staz01stgcloudwizmsp01`과 엄격 분리), 공용 Log Analytics(`law-az01-stg-cloudwiz-msp`), 공용 PE 서브넷(`sbn-az01-og084902-cloudwiz-msp-pe`)을 재사용하면서, 본 메일 릴레이 전용 리소스(`logic-az01-stg-cloudwiz-msp-mail-01`, `umi-az01-stg-cloudwiz-msp-mail-01`, `pe-sites-logic-az01-stg-cloudwiz-msp-mail-01`)는 전용 리소스 그룹 **`rg-az01-og084902-stg-cloudwiz-msp-mail-01`** 에 격리 생성합니다(`*-common-01`에 직접 배포 금지, 공용 Key Vault `kv-az01-stg-cloudwiz-msp` 미사용). |
| **`KT - [Deny] Logic App Consumption 사용 제한` & 원칙 3(컨테이너/DB 배제)** | `Microsoft.Logic/workflows`(Consumption)나 Docker 컨테이너를 사용하지 않고 네이티브 **Logic App Standard**(`Microsoft.Web/sites`, `kind: functionapp,workflowapp`)로 배포합니다. *(만약 대상 환경의 `asp-...-logic-01`이 Linux 전용 `reserved=true`로 생성된 경우 배포 스크립트가 이를 자동 감지해 동일 전용 RG 내 `WS1` 플랜으로 안전하게 폴백합니다.)* |
| **원칙 4 & 5: UAMI 전용 · Role Assignment 미수행 · 무(無) 스토리지 키** | `System-Assigned`를 끄고 전용 **User-Assigned Managed Identity**(`umi-az01-stg-cloudwiz-msp-mail-01`) 생성·할당까지만 수행하며(`assignDataPlaneRbac = false`), `allowSharedKeyAccess: false` 정책에 맞춰 `AzureWebJobsStorage__credential=managedIdentity` + `AzureWebJobsStorage__managedIdentityResourceId` + `AzureWebJobsSecretStorageType=Files` 조합으로 스토리지 연결 문자열/SAS 없이 `staz01stgcloudwizmsprt01`에 연결합니다. |
| **원칙 6: 사설망 격리 및 `sub-az01-og084902-stg-cloudwiz` 한정 IP 허용** | 최초 `PUT`부터 `publicNetworkAccess: 'Disabled'`, `ipSecurityRestrictionsDefaultAction: 'Deny'`를 적용하고 인바운드 Private Endpoint(`pe-sites-logic-az01-stg-cloudwiz-msp-mail-01`)를 생성합니다. 외부 망 배포 시 Kudu SCM `/32` 임시 허용은 개발/테스트 구독 `sub-az01-og084902-stg-cloudwiz` (`85917d52-02ad-493b-a2f7-d6180b0750aa`)에서만 허용되며 타 구독에서는 즉시 차단됩니다. |
| **개별 앱에 발송 권한·SDK를 중복 설치하는 부담 제거** | 메일 발송 권한(Microsoft Graph `Mail.Send` 기본값, 또는 선택적 Azure Communication Services Email REST API `MAIL_ACS_ENDPOINT`)을 **이 공용 Logic App의 단일 User-Assigned Managed Identity 1개에만** 부여합니다. 개별 Python/웹 도구들은 외부 메일 SDK 설치 없이 각 도구의 **전용 Key Vault** 내 `shared-mail-relay-callback-url` Secret에 대한 `Key Vault Secrets User` 권한만으로 메일을 발송합니다. |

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
- **`senderAddress`** *(선택)*: 생략 시 `MAIL_DEFAULT_SENDER`를 사용합니다. 최종 발신 주소가 `MAIL_ALLOWED_SENDERS`(쉼표 구분)에 없으면 **즉시 `400 Bad Request`로 거부(fail-closed)** 됩니다.
- **`recipients`**: `to` 필수(1명 이상), `cc` 선택, 전체 수신자 합계 최대 **50명**.
- **`content`**: `subject` 필수, `html` 또는 `plainText` 중 최소 하나 필수(`html` 우선 전송, `saveToSentItems: false`).

| HTTP 상태 | 응답 본문 | 설명 |
| --- | --- | --- |
| `202 Accepted` | `{"status": "accepted", "callerApp": "...", "messageId": "...", "runId": "..."}` | Microsoft Graph `sendMail` 접수 완료 |
| `400 Bad Request` | `{"status": "rejected", "reason": "...", "callerApp": "...", "messageId": "...", "runId": "..."}` | 허용되지 않은 발신자/호출 앱, 수신자 1~50명 범위 초과, 제목/본문 누락 |
| `502 Bad Gateway` | `{"status": "failed", "graphStatusCode": 403, ...}` | 지수 백오프 재시도(2회) 후에도 Graph 호출 실패 |

---

## 3. 공용 Logic App 배포 절차 (최초 1회)

```powershell
Copy-Item .\logicapp\infra\deploy.mail-logicapp.example.json .\logicapp\infra\deploy.mail-logicapp.json
# deploy.mail-logicapp.json의 mailAllowedSenders / mailDefaultSender를 실제 발신 사서함 주소로 수정 후 실행
.\logicapp\infra\Deploy-MailLogicApp.ps1
```

배포 완료 후 권한 관리자(Owner / Entra & Exchange 관리자)가 아래 3가지를 1회 구성합니다:

1. **Logic App 런타임 전용 Storage (`staz01stgcloudwizmsprt01`)**: `umi-az01-stg-cloudwiz-msp-mail-01`에 **`Storage Blob Data Owner`**(`b7e6dc6d-f1e8-4753-8033-0f276bb0955b`), `Storage Table Data Contributor`, `Storage Queue Data Contributor` 부여 (Logic App Standard ID 기반 호스트 스토리지 필수 역할)
2. **메일 발송 백엔드 권한 부여 (택 1)**:
   - **Microsoft Graph (`mailAcsEndpoint: ""` 기본값)**: `umi-az01-stg-cloudwiz-msp-mail-01`에 Graph 앱 역할 `Mail.Send` 부여 후 Exchange Online **Application RBAC**(`New-ManagementScope` + `New-ServicePrincipal` + `New-ManagementRoleAssignment -Role "Application Mail.Send"`)로 발신 사서함 1개로 범위 제한
   - **Azure Communication Services Email (`mailAcsEndpoint` 지정 시)**: Exchange Online 사서함이 없는 테넌트에서는 `mailAcsEndpoint`에 ACS 엔드포인트(예: `https://<acs-name>.korea.communication.azure.com`)를 설정하고, 해당 ACS 및 Email Services 리소스에 `Communication and Email Service Owner` 역할을 `umi-az01-stg-cloudwiz-msp-mail-01`에 부여 (연결 문자열/키 저장 없음)
3. **Logic App 재시작 및 호출 앱 전용 Key Vault에 Callback URL 등록**:
   ```bash
   az webapp restart -g rg-az01-og084902-stg-cloudwiz-msp-mail-01 -n logic-az01-stg-cloudwiz-msp-mail-01
   ```
   호출할 앱의 전용 Key Vault ARM ID를 `-KeyVault` (또는 `deploy.mail-logicapp.json`의 `keyVault`)에 지정해 `.\logicapp\infra\Deploy-MailLogicApp.ps1`을 실행하면 해당 전용 Key Vault에 `shared-mail-relay-callback-url` Secret이 자동 저장됩니다(공용 `kv-az01-stg-cloudwiz-msp`는 사용하지 않음).

---

## 4. 다른 도구에서 재사용하는 방법

1. 각 도구의 **전용 Key Vault**에 `shared-mail-relay-callback-url` Secret을 등록하고, 해당 도구의 App Service **User-Assigned Managed Identity**에 `Key Vault Secrets User` 역할을 부여합니다.
2. 도구의 App Settings에 전용 Key Vault 참조를 추가합니다:
   ```text
   MAIL_LOGIC_APP_URL=@Microsoft.KeyVault(SecretUri=https://<dedicated-kv-name>.vault.azure.net/secrets/shared-mail-relay-callback-url)
   ```
3. AzBrief Enterprise는 `deploy.config.json`에서 `"enableMail": true`, `"emailSenderAddress": "<발신사서함>"`만 켜면 기본 설정된 `"mailLogicAppSecretName": "shared-mail-relay-callback-url"`을 통해 자동으로 이 공용 Logic App을 사용합니다.
