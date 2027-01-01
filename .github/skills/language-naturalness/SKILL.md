---
name: language-naturalness
description: 'Make generated text read as if a native engineer wrote it (ko, en, ja). Use when: 자연스러운 문장, 번역체, 직역투, 주술 호응, 어색한 표현, 문장 길이, 종결어미, reads like machine translation, writing rules, language quality, add a language.'
---

# Natural language

| Place | Content |
|---|---|
| `_KOREAN_RULES`, `_ENGLISH_RULES`, `_JAPANESE_RULES` in [`instructions.py`](../../../src/agent/instructions.py) | Rules and examples sent with every writing request |
| `EDITOR_INSTRUCTIONS`, `_KOREAN_EDITING`, `_ENGLISH_EDITING`, `_JAPANESE_EDITING` in `instructions.py` | What the editor asks of every sentence of the finished report |
| [`editing.py`](../../../src/agent/editing.py) | The editing step: verdicts, score, and which rewrites are taken over |
| `_KOREAN_PHRASES` in [`checks.py`](../../../src/agent/checks.py) | Constructions that send a draft back once and that an edit must not bring in |
| `_weak_spots()` in `editing.py` | What code points out to the editor by sentence number: those constructions and spoken words such as 켜다 and 끄다 |
| `tidy_text()` in `checks.py` | Corrections that never change the meaning |
| [`src/i18n/labels`](../../../src/i18n/labels) | Fixed texts of pages and mails |

## The score

The editor gives every sentence a verdict, and code turns the verdicts into a score:

| Part | Values |
|---|---|
| Category | `grammar` (agreement, particles), `wording` (words that do not go together), `translation` (English shows through, things act like people, verbs packed into nouns), `flow` (who does what, what *this* refers to, how sentences connect), `tone`, `terms`, `title` |
| Severity | `major`: the reader stops or reads it again. `minor`: clear, but a good writer would not put it like this |
| Score | 100 − (5 × major + minor) per 1,000 characters, or per 450 words in languages that separate them |

What the scores mean depends on the judge. Measured with texts of about the same length:

| Korean text | `gpt-6-luna` | `gpt-6.1-terra` | `gpt-6.3-astra` |
|---|---|---|---|
| Machine-translated documentation | 69 | 75 | 57 |
| 20 reports before the current rules and the editor | 85 | 88 | 73, 3.7 major |
| Six blog posts by Korean engineers | 81 | 90 | 72, the best two 83 and 87 |
| The same 20 reports now | 94 | 96 | 85, 1.2 major |

So compare scores of one judge only, and aim for no major finding. A model overlooks about a third of the serious defects
in its own texts. Use a larger one to compare versions:

```powershell
python -m scripts.test_local analyze --id 568586 582195 583641 --environment retail --output out/before
# change the rules, write again into out/after
python -m scripts.test_local language out/before out/after --judge-model <deployment>
```

Ten reports per version are the minimum: the same rules differ by two to three points from run to run. Then read the
texts. The log of a real run has the score of every report before its correction in `language_reviewed`.

## When a reader criticizes a sentence

1. **Look at the material first.** A strange number or a vague subject is often a fact that the writer did not have.
2. **Name the construction, not the phrase.** "~한다는 점입니다", "~하는 방식입니다", and "~라는 의미입니다" are one defect: the
   verb is trapped inside a noun. A ban on one of them moves the model to the next.
3. **Count it** in several fresh articles. One occurrence is no reason for a rule. Older articles do not show what the
   current rules produce.
4. **Decide where it belongs.** Mechanical and always wrong: `tidy_text()`. Recognizable but in need of a rewrite:
   `_KOREAN_PHRASES`, with the correction as text. Something an editor sees and a writer forgets: an example in the
   criteria of the editor. How a text is built: the writing rules.
5. **Give the direction, not only the ban**: bad wording, arrow, good wording. Merge it into an existing rule. Two short
   passages of good prose in the rules say more than ten bans.
6. **Test both ways.** A pattern has to catch the bad sentences and leave the recommended rewrites alone
   (`tests/test_writing.py`). A new check on rewrites goes into `tests/test_editing.py`.
7. **Write again and compare** as above, also with updates that you did not tune with.

## Register

The product owner wants a technical blog: easy to follow, in written and not in spoken language, and without the
stiffness of an official report. Both sides need attention, because a correction of one produces the other.

| Too spoken | Written | Too stiff | In a blog |
|---|---|---|---|
| 공용 액세스가 꺼져 있습니다 | 비활성화되어 있습니다 | 보존 요건 충족 여부를 확인하십시오 | 얼마나 오래 보존해야 하는지 확인하는 편이 좋습니다 |
| 아직 쓰지 않는 기능이 꺼져 있습니다 | 활성화되어 있지 않습니다 | 분산 요구가 생기면 | 여러 곳으로 나누어 보내야 한다면 |
| VM을 끄면, 포트가 바닥나면 | VM을 중지하면, 포트가 모두 소진되면 | 적용 대상을 특정할 수 없습니다 | 어디에 적용되는지 알 수 없습니다 |

What has to be done or has a deadline is "~해야 합니다", advice is "~하는 편이 좋습니다". Measured with the same research
material before and after this rule: 켜다 or 끄다 in 13 of 39 and then in none of 80 reports, spoken expressions 1.0 and 0.3
per report, commands (~하십시오) 0.7 and 0.05, at the same language score. A first version of the rule had
"설정했는지 확인하십시오" as an example, and the commands rose to 1.2.

A rewrite must not turn "off" into "on". `_turned()` compares this by meaning: 꺼져 있다, 비활성화되어 있다, and 활성화되어
있지 않다 are the same.

## What did and did not help

Measured on the same research material with `gpt-6.3-astra` as judge, and by reading:

- The former rules were mostly bans: one fact and 60 characters per sentence, no 또한/따라서/다만, no ending three times.
  They produced chopped sentences without reasons (73). Larger models did not repair that (69 with `gpt-6.1-sol`, 77 with
  `gpt-6.1-terra`). Rules that say how sentences connect, with two passages of good prose, did (80), and so did the
  editor (85).
- An editor that gives a verdict on every sentence finds more than one that lists what it notices. A second pass, more
  reasoning effort, rewriting the whole article at once, and explaining the change aloud before writing added nothing.
- The editor needs its own role. With the instructions of the reviewer, who is told to refuse when unsure, it changed
  a quarter less.
- A larger model helps where the text is written. With writer and editor on `gpt-6.1-terra` the score stayed the same, but
  three judges preferred these reports in 48 of 60 blind comparisons, and two found no factual error in 20 reports, against
  0.4 per report with `gpt-6-luna`. As editor of a text by `gpt-6-luna` it was no better.
  `FOUNDRY_WRITING_MODEL_DEPLOYMENT` sets the model of these two roles.
- An edit can change the meaning while every number stays. "이 기능은 Hyperscale에만 해당" became "geo-replica는
  Hyperscale에서만 지원". The editor therefore gets the title of the announcement and is told to keep the scope of a
  condition. Compare factual errors before and after a change of the editor, not only the language.

## Titles

A title is a phrase that ends with a noun (개조식, 体言止め), never a sentence: headline, `### ` headings, the task of an
action, the title of a picture, the label of an impact group, and every heading in `src/i18n/labels`. The product owner
asked for it without exception, so it is secured three times: the writing rules ask for it, `title_issues()` sends the
draft back, and `as_title()` turns what is left into the noun form (`종료됩니다` → `종료됨`).

The form invites empty titles. "적용 범위와 조건" or "제약 확인" ends with a noun and says nothing; "TLS 1.3 클라이언트에만
적용" does. `heading_issues()` sends such headings back: in nine drafts it asked three times, and each rewrite named the
fact. English has no noun form at the end, so there `title_issues()` looks for a verb behind its subject.
Read the titles of a batch without the text: they have to tell the story alone.

## Korean defects that came back most often

| Defect | Rewrite |
|---|---|
| Actions packed into nouns: "정책 할당 변경 시 적용까지" | "정책을 바꾸면 적용되기까지" |
| Words that do not go together: "관계를 답하다", "목적지를 감사하다", "변경이 출시되다" | The verb that an engineer uses with this noun |
| Dictionary translation: "이 경험은", "주소를 게시", "식별되지 않았습니다" | "이 기능은", "주소를 추가", "찾지 못했습니다" |
| Things that act: "데이터 원본이 적용 범위를 결정합니다" | "데이터 원본에 따라 적용 범위가 다릅니다" |
| A situation that ends in a definition: "에이전트가 도구를 호출할 때 MCP는 통신 규약입니다" | "MCP는 에이전트가 도구를 호출할 때 쓰는 통신 규약입니다" |
| "대상은", "기능은", "값은" without saying of what | Name it, or make the reader the subject: "~할 때 쓸 수 있습니다" |
| What is possible told as a habit: "플랫폼팀은 로그를 확인합니다" | "플랫폼팀은 로그를 한곳에서 볼 수 있습니다" |
| A title of five nouns: "MCP 도구 게이트웨이 경유 지원" | "MCP 도구 호출, 사내 게이트웨이를 거치도록 설정 가능" |
| The announcement as subject: "이번 업데이트는 ~하는 기능입니다" | The thing that changed, or a time: "이제 ~할 수 있습니다" |
| "~하는 것을 권장합니다", "검토가 필요합니다" | "~하는 편이 좋습니다"; what to check, and where |
| A sentence for the sake of its link: "설정 조건을 확인할 수 있습니다", "정책에 명시돼 있습니다" | The link on the words that it proves. `_SEE_PAGE` sends the draft back, `tidy_text()` moves what is left |

Definitions such as "SNAT는 ...하는 기능입니다" are correct Korean. Do not turn a rule against classification into a ban
on definitions.

Technical terms keep their original spelling (Private Endpoint, failover). Common words are Korean (배포, 구독, 리전).

## Add a language

Register it in [`src/i18n/__init__.py`](../../../src/i18n/__init__.py). It works at once with the general rules,
and labels come from its `fallback` language (set `fallback="en"`; the default is Korean). Add `src/i18n/labels/<code>.py` and entries in `_LANGUAGE_RULES` and `_EDITING_CRITERIA` when somebody can review them.
If the script does not separate words, add the language to `_LENGTHS` of `checks.py` and `_PENALTY_LENGTH` of
`editing.py`.
