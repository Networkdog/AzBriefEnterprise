# `.vscode`

[프로젝트 README](../README.ko.md) > `.vscode`

| 파일 | 내용 |
|---|---|
| [`launch.json`](launch.json) | F5 구성: 웹 앱, 샘플 화면(Azure 불필요), 최근 업데이트 해설, 예약 실행 |
| [`extensions.json`](extensions.json) | 권장 확장 |
| [`settings.json`](settings.json) | 작업 영역 설정 |
| [`mcp.json`](mcp.json) | GitHub MCP 서버. 토큰은 저장하지 않고 실행할 때 입력받습니다 |

분석이 앱 프로세스 안에서 돌기 때문에 수집부터 발행까지 중단점을 걸 수 있습니다. **예약 실행**은 `.env`의 저장소와 메일
설정을 그대로 쓰므로, 시험할 때는 `DRY_RUN=true`를 지정하거나 **최근 업데이트 해설**을 사용하십시오.
