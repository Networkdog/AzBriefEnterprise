---
description: "Improve AzBrief's explainers: write real articles, read them, fix the cause of recurring defects, and compare."
argument-hint: "budget=<rounds, default 5> ids=<update IDs> | period=<YYYY-MM>"
---

# Improve the explainers

Work on your own until the budget is used up or nothing worth fixing is left. Commit, deploy, and send nothing.

Read these first: [`copilot-instructions.md`](../copilot-instructions.md) for the goal,
[`report-quality`](../skills/report-quality/SKILL.md) for the method, and
[`language-naturalness`](../skills/language-naturalness/SKILL.md) for wording.

## Prepare

1. Choose five to eight updates that differ in kind: a retirement, a new feature, a preview, a region, a price change, a
   client library. Use `ids` or `period` when given, otherwise the latest ones.
2. Keep two of them aside. You look at them only at the end.
3. Write all of them in the `retail` environment and at least two in `enterprise`, with `--judge` and
   `--output out/improve/round-0`.

## Each round

1. **Read** every article completely, as the reader described in the goal. Note each defect with the sentence.
2. **Choose one** defect that occurs in at least two articles or would mislead a reader. Find its cause: a document that
   was not read, a query that was not run, an instruction that is missing, contradictory, or ignored, a check that does
   not exist.
3. **Fix the cause** in one place. Prefer code to instructions for everything code can decide, and rewording to adding.
4. **Test**: the smallest relevant test file, plus a new test when code changed.
5. **Write again** the affected updates into the next directory and compare the texts with the round before.
6. **Keep or undo.** Keep the change only if the defect is gone and no article got worse.

## Finish

1. Write the two updates you kept aside. If a defect you fixed is still there, the fix was too specific.
2. Run the import check, all tests, and the style checks.
3. Report briefly in Korean: which defects, what changed and why, before and after in one sentence each, what is left,
   and what could not be verified.

## Not allowed

- Rules or code for a single update or service
- Weaker checks, higher length limits, or a changed judge to reach better scores
- Personal data, resource names of a real tenant, or credentials in files that are committed
