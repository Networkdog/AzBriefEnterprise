---
name: report-quality
description: 'Judge and improve the explainers AzBrief writes. Use when: report quality, article quality, improve reports, evaluate reports, --judge, accuracy, newcomer, insight, figure, call to action, too long, too generic, hallucination, wrong relevance, compare before and after, writer or researcher instructions.'
---

# Article quality

The goal is defined in [`copilot-instructions.md`](../../copilot-instructions.md#what-an-article-has-to-be). Language is
covered by [`language-naturalness`](../language-naturalness/SKILL.md).

## Look first

```powershell
python -m scripts.test_local analyze --id 568586 582748 583641 --environment retail --judge --output out/before
python -m scripts.test_local analyze --id 568586 582748 583641 --environment enterprise --judge --output out/before-large
```

`retail` is a small invented company with a business profile, `enterprise` has 720 subscriptions and 100,000 resources.
Without `--environment` your own tenant is used. Read every article like a colleague who does not know the service:

| Question | Typical defect |
|---|---|
| Can I tell somebody what the service does and what changed? | The new item is named, the ones that existed before are not |
| Is every statement in the sources? | "Until now you had to ..." without a source; a condition of one plan applied to all |
| Does the environment section interpret? | It counts resources, or gives one example out of thousands |
| Does the picture show the central idea without its words? | Names joined by arrows; a picture that repeats the title |
| Is what the picture says true? | A closed way that is open for some; an example drawn as a limit; everything marked as new |
| Does the action exist because something ends or breaks? | Advice about an optional feature phrased as a task |
| Is the relation right? | *Opportunity* although the feature is not available in our regions |

Open `digest.html` in the output directory and look at the pictures; the judge only reads their content.

`--judge` scores the same points from 1 to 5. The judge is a model of the same family: use its remarks as a list of
places to look at, not as a verdict. It has marked correct dates as errors. The language has a score of its own, from 0
to 100, which [`language-naturalness`](../language-naturalness/SKILL.md) explains.

To see whether a change cost accuracy, have a larger model compare each article with the material of the writer and count
the statements that are wrong or not supported. Scores from 1 to 5 are too coarse for that.

## Find the place to fix

| Symptom | Place |
|---|---|
| A document that explains the point was never read | `documents.py` (links, ranking, hosts), `RESEARCHER_INSTRUCTIONS` |
| The deciding setting was not queried | `RESEARCHER_INSTRUCTIONS`, `environment.py` |
| The fact was in the material but not in the article | `WRITER_INSTRUCTIONS` |
| A wrong number, date, name, or link got through | `checks.py`: add a check, not an instruction |
| A picture says something untrue | a field in `src/illustration/models.py` for the difference, then `scenes.py` |
| The wrong scene, or a picture nobody needs | `ILLUSTRATOR_INSTRUCTIONS`, the docstring of the scene |
| Always the same small form error | `_tidy()` in `checks.py` |
| It reads like a translation | writing rules of the language in `instructions.py`; what an editor sees and a writer forgets: the editing criteria there |

## Change and compare

1. Describe the defect as one general rule. If you need the name of a service in it, it is not general.
2. Change the existing sentence that covers the topic before you add another one. Contradicting instructions caused
   several defects in the past: search for the topic first.
3. Run the same updates again, plus two you did not look at. Compare the texts, not only the scores: the same
   instructions produce different articles every time.
4. Keep the change only when the defect is gone in all of them and nothing else got worse.
5. Update the samples when the change is large: they feed the previews and tests ([`scripts/samples`](../../../scripts/samples)).

Never fix an update by its ID, weaken a check to pass, or make articles longer to satisfy the judge.
