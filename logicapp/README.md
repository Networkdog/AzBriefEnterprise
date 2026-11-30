# KT 공용 메일 발송 릴레이 (Shared Logic App Standard)

[프로젝트 README](../README.md) > `logicapp`

KT CloudWiz MSP 공용 환경(`/subscriptions/85917d52-02ad-493b-a2f7-d6180b0750aa`, `rg-az01-og084902-stg-cloudwiz-msp-common-01`)에서 **AzBrief Enterprise**뿐 아니라 **`azfirewallagent`**, **`armbackup` (Configuration Vault)**, 운영 자동화 스크립트 등 여러 내부 도구가 함께 사용할 수 있도록 설계된 **공용 사설 이메일 발송 릴레이(Logic App Standard)** 입니다.

---

## 1. 왜 이 아키텍처인가? (KT Azure Policy 준수 설계)

| KT 정책 제약 | 설계 해법 |
| --- | --- |
| **`KT - [Deny] Logic App Consumption 사용 제한`** | `Microsoft.Logic/workflows`(Consumption)를 사용하지 않고 **Logic App Standard**(`Microsoft.Web/sites`, `kind: functionapp,workflowapp`, **Workflow Standard `WS1` 플랜**)로 프로비저닝합니다. *(참고: Logic App Standard는 기존 Linux App Service Plan `asp-*-web-01`과 OS 런타임이 다르므로 `wsp-az01-stg-cloudwiz-msp-mail-01` 전용 `WS1` 플랜을 사용합니다.)* |
| **`KT - [Deny] App Service apps should disable public network access`** | 최초 생성부터 `publicNetworkAccess: 'Disabled'`, `ipSecurityRestrictionsDefaultAction: 'Deny'`를 적용하고 인바운드 Private Endpoint(`pe-sites-logic-az01-stg-cloudwiz-msp-mail-01`)를 `sbn-az01-og084902-cloudwiz-msp-pe`에 배치합니다. VNet 통합된 모든 내부 도구(AzBrief, azfirewallagent, armbackup 등)는 사설망 내부로만 호출합니다. |
| **`MDC-Storage accounts should prevent shared key access`** (`allowSharedKeyAccess: false`) | 스토리지 연결 문자열이나 키를 일체 사용하지 않고 전용 **User-Assigned Managed Identity**(`id-az01-stg-cloudwiz-msp-mail-01`) 기반 `AzureWebJobsStorage__credential=managedIdentity`로 공용 스토리지(`staz01stgcloudwizmsp01`)에 연결합니다. |
| **각 개별 앱에 `Mail.Send` 권한을 중복 부여하는 부담 제거** | Microsoft Graph `Mail.Send` 권한(Exchange Online Application RBAC로 허용 발신 사서함에만 제한)을 **이 공용 Logic App의 단일 User-Assigned Managed Identity 1개에만** 부여합니다. 개별 도구들은 공용 Key Vault(`kv-az01-stg-cloudwiz-msp`)의 `shared-mail-relay-callback-url` Secret에 대한 `Key Vault Secrets User` 권한만으로 메일을 발송합니다. |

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

1. **공용 Storage (`staz01stgcloudwizmsp01`)**: `id-az01-stg-cloudwiz-msp-mail-01`에 `Storage Blob Data Contributor`, `Storage Table Data Contributor`, `Storage Queue Data Contributor` 부여
2. **Microsoft Graph & Exchange Online**: `id-az01-stg-cloudwiz-msp-mail-01`에 Graph 앱 역할 `Mail.Send` 부여 후 Exchange Online **Application RBAC**(`New-ManagementScope` + `New-ServicePrincipal` + `New-ManagementRoleAssignment -Role "Application Mail.Send"`)로 발신 사서함 1개로 범위 제한
3. **Logic App 재시작 및 Callback URL 자동 등록**:
   ```bash
   az webapp restart -g rg-az01-og084902-stg-cloudwiz-msp-common-01 -n logic-az01-stg-cloudwiz-msp-mail-01
   ```
   스토리지 RBAC 반영 전에 최초 실행했다면 `.\logicapp\infra\Deploy-MailLogicApp.ps1`을 한 번 더 실행하면(멱등 재실행) `kv-az01-stg-cloudwiz-msp`에 `shared-mail-relay-callback-url` Secret이 자동 저장됩니다.

---

## 4. 다른 도구에서 재사용하는 방법

1. 새 도구(예: `azfirewallagent`, `armbackup`)의 App Service **User-Assigned Managed Identity**에 `kv-az01-stg-cloudwiz-msp/secrets/shared-mail-relay-callback-url` 단일 Secret에 대한 **`Key Vault Secrets User`** 역할을 부여합니다.
2. 도구의 App Settings에 Key Vault 참조를 추가합니다:
   ```text
   MAIL_LOGIC_APP_URL=@Microsoft.KeyVault(SecretUri=https://kv-az01-stg-cloudwiz-msp.vault.azure.net/secrets/shared-mail-relay-callback-url)
   ```
3. AzBrief Enterprise는 `deploy.config.json`에서 `"enableMail": true`, `"emailSenderAddress": "<발신사서함>"`만 켜면 기본 설정된 `"mailLogicAppSecretName": "shared-mail-relay-callback-url"`을 통해 자동으로 이 공용 Logic App을 사용합니다.
