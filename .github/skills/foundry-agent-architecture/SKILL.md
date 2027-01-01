---
name: foundry-agent-architecture
description: 'Change the agents and the analysis pipeline of AzBrief. Use when: Prompt Agent, researcher, writer, illustrator, reviewer, editor, agent definition, agent version, publish agents, Responses API, research tool, answer schema, model deployment, reasoning effort, tokens per minute, agent loop, multi-agent question, simplify or restructure the pipeline.'
---

# Agents and pipeline

Read [`src/agent/README.md`](../../../src/agent/README.md) for the steps and files. This skill covers decisions and
changes.

## Structure

| Role | Called | Answer |
|---|---|---|
| `researcher` | once per update, several tool rounds | `ResearchNotes` schema |
| `writer` | once or twice per update, once per further language | `Draft` schema |
| `illustrator` | one to four times per update, after the article is final | `Illustrations` schema |
| `reviewer` | to compare pictures with the sources, for commands in an action, for role ratings | JSON described in the request |
| `editor` | once per update when everything is written and drawn, once per further language | `Verdicts` schema |

The rest is code: collecting documents, counting resources, checking the draft, publishing.

An earlier version ran in a Hosted Agent with five specialists, a planner, and an evaluator. It was slower, harder to
deploy, and wrote worse articles, because each specialist passed on a summary of its evidence. Add an agent only when a
step needs judgement that neither code nor an existing role can provide, and show the gain with real articles.

The illustrator is separate from the writer for that reason: twelve scenes need instructions of their own, and unrelated
rules made the prose worse. It works on the finished article, so a failed picture never costs an article.

The editor is separate from the writer because the same model finds a weak sentence when it only has to read, and from
the reviewer because that one is told to refuse when unsure. On 20 reports it raised the language score from 80 to 85
and cut the serious findings from 2.2 to 1.2, at 15 to 45 seconds and some 5,000 tokens per report.

## Change an agent

1. Instructions are in `instructions.py`, model settings and schemas in `definitions.py`, tools in `research.py`.
2. Nothing has to be provisioned. The app publishes a new version on the first call when its definition differs from the
   latest one in the project. Edits in the portal are therefore replaced.
3. `differences()` compares only what the app owns. Extend it when you set a new property of the definition.
4. Run `tests/test_foundry.py` and at least three real updates with `scripts.test_local analyze --judge`.

## Add a research tool

1. Argument model derived from `_Arguments` (strict schema, one line of description per field), entry in
   `RESEARCH_TOOLS`, method in `ResearchSession`.
2. Return text the agent can act on. Put the answer first, the exact total next, the rows last. Errors are sentences.
3. Tools are read-only. ARM access goes through `ArmClient.get`, which accepts known path forms only.
4. Say in the description when to use the tool and what its answer does not prove.

## Change the pictures

1. What a scene can say is its model in `src/illustration/models.py`. Docstrings and field descriptions are sent to the
   agent, so they carry the guidance; `ILLUSTRATOR_INSTRUCTIONS` only says how to choose and how to read a picture back.
2. When a scene states something untrue, look for the missing field first. Prose in the instructions did not help.
3. Draw at least ten real updates and read every picture next to its sources: order, number, and connection of the parts
   are statements too. Include updates you did not tune with.

## Service behaviour to know

- An agent version holds model, instructions, tools, and format. A request that names an agent cannot override them.
- A strict schema takes `anyOf` and `const`. It takes no other key beside a `$ref`, so describe a nested object in the
  docstring of the model that contains it. Fields are written in the order of the schema: put the ones that decide first.
- `json_object` answers require the word "JSON" in the request, otherwise the service returns 400.
- The rate limiter estimates the size of a request from its characters. A request above the deployment's tokens per
  minute is rejected with 429 on every attempt. Requests reach about 60,000 tokens; 100,000 per minute is the minimum
  and the diagnostics warn below it. `x-ratelimit-limit-tokens` of any answer shows the limit.
- Publishing and calling need **Foundry User** (formerly Azure AI User) on the project. A new assignment takes up to ten
  minutes.
- The web app and the WebJob can publish at the same time. The service answers one of them with 409 or 412, and
  `publish()` compares again.
- `store=false` means that the app has to send back every output item of a tool round, including reasoning items.
- `FOUNDRY_WRITING_MODEL_DEPLOYMENT` moves only the writer and the editor to another deployment. It needs the same minimum
  of tokens per minute, because the writer sends the longest request. The diagnostics call an agent of each deployment.
- Changing the model: check the [model retirement dates](https://learn.microsoft.com/azure/foundry/openai/concepts/model-retirements)
  and that the model supports function calling, structured outputs, and the configured reasoning effort. The default name
  is in `Settings`, the Bicep template, both deployment scripts, and the example configuration.
