# `src/illustration`

[프로젝트 README](../../README.md) > [`src`](../README.md) > `illustration`

해설서의 그림을 그립니다. 무엇을 보여 줄지는 `illustrator` 에이전트가 고르고, 어떻게 보일지는 이 코드가 정합니다.
이미지 생성 모델은 쓰지 않으므로 글자가 깨지지 않고, 그림 속 이름·숫자·날짜를 본문처럼 검사할 수 있습니다.

장면과 부품은 `Networkdog/csa` 저장소의 `visual-explanation` 스킬에서 왔습니다. 이름표를 상자에 넣지 않고
**변화 문장의 동사**를 그린다는 원칙도 같습니다.

| 파일 | 책임 |
|---|---|
| [`models.py`](models.py) | 장면 12개의 내용. 에이전트 응답 스키마이자 Archive 저장 형식. docstring과 필드 설명이 곧 에이전트에게 주는 안내입니다 |
| [`scenes.py`](scenes.py) | 장면마다 그리기 함수 하나. 위치는 항목 수에서 계산합니다 |
| [`canvas.py`](canvas.py), [`isometric.py`](isometric.py) | 부품: 길, 구슬, 지붕, 그물, 돋보기, 블록, 층, 서버, 데이터베이스 |
| [`geometry.py`](geometry.py), [`typography.py`](typography.py) | 곡선 계산, 글자 폭과 줄바꿈 |
| [`describing.py`](describing.py) | 그림의 내용을 글로 바꿉니다. 대체 텍스트, 텍스트 메일, 그림을 못 싣는 메일에서 씁니다 |
| [`raster.py`](raster.py) | 메일용 PNG 변환([`resvg-py`](https://pypi.org/project/resvg-py/)) |
| [`motion.py`](motion.py) | 메일용 움직이는 PNG. 첫 장면은 정지 그림이고, 바뀌는 부분만 여덟 장으로 겹칩니다 |

## 장면

| `kind` | 동사 | 예 |
|---|---|---|
| `end` | 끝난다 | 지원 종료일까지만 지붕이 있고, 옮겨 갈 버전의 지붕은 더 길다 |
| `growth` | 늘어난다 | 한도, 크기, 속도의 전후 |
| `route` | 지나간다·막힌다 | 게이트웨이, Private Endpoint, 차단된 길 |
| `split` | 갈라진다 | 라우팅, 모델 라우터 |
| `copy` | 복제한다·대신한다 | 복제본, 백업, 가용성 영역 |
| `filter` | 걸러진다 | WAF, 가드레일 |
| `swap` | 갈아 끼운다 | Service Tag, 교체되는 키 |
| `insight` | 들여다본다 | 지표, 로그 |
| `layers` | 쌓인다 | 런타임, 호스트, 격리 |
| `fit` | 맞물린다 | 새 언어, 프로토콜, 데이터 형식 |
| `retention` | 남는다·사라진다 | 백업 보존, soft delete |
| `dates` | 기한이 이어진다 | 중단, 이전 마감, 종료 |

색은 한 가지 뜻만 가집니다. 회색은 그대로인 것, 파랑은 이번에 더해진 것, 보라는 막히거나 끝나는 것입니다.

## 바꿀 때

- **장면은 거짓말을 하지 않아야 합니다.** 개수, 순서, 이어진 방식도 독자에게는 주장입니다. 새 장면을 넣거나 배치를
  바꾸면 실제 공지 여러 건으로 그려 보고 원문과 하나씩 대조합니다.
- 움직이는 것은 구슬, 위협, 빗줄기뿐입니다. `phase` 0은 정지 그림이고 1이면 앞 구슬의 자리에 닿으므로 되풀이해도 끊기지
  않습니다. 막힌 길 앞에 쌓인 구슬처럼 멈춘 것은 움직이지 않습니다. 움직이면 "지나간다"는 거짓이 됩니다. 새 부품을 움직이려면
  지나는 자리를 `Canvas.moving`에 넣습니다.
- 글자가 자리에 맞는지는 `Canvas.check()`가 확인합니다. 너비는 실제 글꼴로 재고, 넘치면 들어갈 수 있는 글자 수를
  알려 주어 에이전트가 스스로 줄입니다. 번역이 넘치면 그림 대신 글로 보여 줍니다.
- 그림에는 `style` 속성을 쓰지 않습니다. 웹 화면의 CSP가 막습니다. `id`에는 그림마다 다른 접두어를 붙입니다.
- 장면 필드를 바꾸면 `scenes.py`와 `describing.py`를 함께 고칩니다. Archive에 저장된 예전 그림도 읽혀야 하므로
  필드를 없애지 말고 기본값을 둡니다.
- 직접 볼 때는 `python -m scripts.preview_email`이나 `python -m scripts.preview_web`을 씁니다.

## 자산

| 파일 | 출처와 다시 만드는 방법 |
|---|---|
| [`assets/objects.json`](assets/objects.json) | 스킬의 사물 48종과 표식 39종. `node scripts/export_scene_objects.mjs <visual-explanation 폴더>` |
| `assets/NotoSans*.ttf` | [Noto Sans KR·JP](https://github.com/google/fonts)에서 필요한 글자만 남긴 두 굵기. `python -m scripts.build_scene_fonts <원본 폴더>`. 라이선스는 [`OFL.txt`](assets/OFL.txt) |

일본어는 글꼴이 다릅니다. 한국어 글꼴에는 일본식 한자가 없고 같은 한자도 모양이 다릅니다. 띄어쓰기도 없으므로
조사 뒤나 문자 종류가 바뀌는 자리에서 줄을 바꿉니다.

```powershell
& .\.venv\Scripts\Activate.ps1
python -m pytest tests/test_illustration.py tests/test_illustrating.py -o "addopts=" -q
```
