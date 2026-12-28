---
name: language-naturalness
description: 'Make generated text read as if a native engineer wrote it (ko, en, ja). Use when: 자연스러운 문장, 번역체, 직역투, 주술 호응, 어색한 표현, 문장 길이, 종결어미, reads like machine translation, writing rules, language quality, add a language.'
---

# Natural language

| Place | Content |
|---|---|
| `_KOREAN_RULES`, `_ENGLISH_RULES`, `_JAPANESE_RULES` in [`instructions.py`](../../../src/agent/instructions.py) | Rules sent with every writing request |
| `_KOREAN_PHRASES` in [`checks.py`](../../../src/agent/checks.py) | Constructions that send a draft back once |
| `_tidy()` in `checks.py` | Corrections that never change the meaning |
| [`src/i18n/labels`](../../../src/i18n/labels) | Fixed texts of pages and mails |

## When a reader criticizes a sentence

1. **Name the construction, not the phrase.** "~한다는 점입니다", "~하는 방식입니다", and "~라는 의미입니다" are one defect: the
   verb is trapped inside a noun. A ban on one of them moves the model to the next.
2. **Count it** in several fresh articles. One occurrence is no reason for a rule. Older articles do not show what the
   current rules produce.
3. **Decide where it belongs.** Mechanical and always wrong: `_tidy()`. Recognizable but in need of a rewrite:
   `_KOREAN_PHRASES`, with the correction as text. Everything else: the writing rules.
4. **Give the direction, not only the ban**: bad wording, arrow, good wording. Merge it into an existing rule.
5. **Test both ways.** A pattern has to catch the bad sentences and leave the recommended rewrites alone
   (`tests/test_writing.py`).
6. **Write again and compare** at least three updates in that language.

## Korean defects that came back most often

| Defect | Rewrite |
|---|---|
| The announcement as subject: "이번 업데이트는 ~하는 기능입니다" | The thing that changed, or a time: "이제 ~할 수 있습니다" |
| "GA되었습니다", "일반 공급 상태로 제공됩니다" | "정식 출시되었습니다", "정식으로 지원합니다" |
| "~할 수 있게 합니다" | A person or a condition as subject: "~하면 ~합니다" |
| "~하는 것을 권장합니다" | "~하는 편이 좋습니다" |
| "검토가 필요합니다" | What to check, and where |
| Three sentences in a row with the same ending | Vary, or join two of them |
| `([문서 이름](url))` after a sentence | Link words of the sentence itself |

Definitions such as "SNAT는 ...하는 기능입니다" are correct Korean. Do not turn a rule against classification into a ban
on definitions.

Technical terms keep their original spelling (Private Endpoint, failover). Common words are Korean (배포, 구독, 리전).

## Add a language

Register it in [`src/i18n/__init__.py`](../../../src/i18n/__init__.py). It works at once with the general rules,
and labels come from its `fallback` language (set `fallback="en"`; the default is Korean). Add `src/i18n/labels/<code>.py` and an entry in `_LANGUAGE_RULES` when somebody can review them, and set
the length limits in `_LENGTHS` of `checks.py` if the script is not based on words.
