# `.github/prompts`

[프로젝트 README](../../README.ko.md) > [`.github`](../README.md) > `prompts`

VS Code Chat에서 실행하는 작업 프롬프트입니다. 앱의 에이전트가 쓰는 지침은
[`src/agent/instructions.py`](../../src/agent/instructions.py)에 있습니다.

| 파일 | 용도 |
|---|---|
| [`self-improve-reports.prompt.md`](self-improve-reports.prompt.md) | 실제 해설서를 만들고 읽어 반복되는 결함을 찾은 뒤, 지침이나 코드를 고치고 다시 비교합니다 |

```text
budget=6 ids=568586,582748,583641
```

모델을 호출하므로 비용이 듭니다. 메일을 보내거나 배포하지 않습니다.
