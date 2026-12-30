---
name: email-template
description: 'Rendering of articles and digests, and mail delivery in AzBrief. Use when: email template, HTML email, digest, report header and footer, links within a mail, folded updates, expand and collapse, tooltip, hover, animation, columns, width, font size, Outlook, Gmail, mobile layout, dark mode, report_html, Theme, figure rendering, inline image, content id, resource table, Archive page look, Microsoft Graph sendMail, Logic App relay, mail not delivered.'
---

# Article rendering and mail

[`src/email/README.md`](../../../src/email/README.md) describes the digest and the rules for mail clients,
[`src/archive/README.md`](../../../src/archive/README.md) the page, [`infra/logicapp/README.md`](../../../infra/logicapp/README.md)
the relay.

## One renderer

[`report_html.py`](../../../src/report_html.py) turns an `UpdateReport` into HTML for both channels. `Theme` maps a name
to inline styles for mail (`EMAIL_STYLES`) and to classes for the page (`archive.css`). A change therefore appears in
both: change both, and look at both.

The look was chosen by the product owner; keep it:

- White paper, ink, and one accent (`COLORS`) for what is urgent and for links. No chips, cards, or tinted boxes.
- Only Noto Sans KR and Apple SD Gothic Neo, also for commands and settings. `font_stack()` is the only place for fonts.
- Every title is a phrase that ends with a noun, in labels as well as in generated text.
- A list of resources is a list of subscriptions (workloads): name, resources per kind of impact, total. Production comes
  first. The kinds of impact and their exact sizes stand above it. In the rows, `group_names()` shortens a kind of impact
  to what tells it apart (`Linux`, `Windows`).
- A double line opens the paper, a single line every section.
- Many reports follow each other in one mail, so where each begins and ends has to be plain: a band with its number and
  kind opens it (`_opening()`), a line that names it closes it (`_closing()`), both red when someone has to act.
- A headline leads to the report further down in the same mail, not to the Archive, and the end of the report back.
- The layout follows the width of the reader up to 828 pixels. Text is 14.5 pixels, on the page 15.5.

Rules of the renderer:

- Everything from a report passes `escape()`; every link passes `safe_link()`, which accepts known hosts only.
- The Markdown subset is headings, paragraphs, lists, bold, code, links, and `[[F1]]`. The writer knows no other. Extend
  `render_markdown()`, `render_text()`, and the instructions together.
- A scene is inline SVG on the page and an attached PNG in mail (`pictures.py`), always with its content as alternative
  text. Where no picture can be shown, `describing.py` tells it in words. Its look belongs to
  [`src/illustration`](../../../src/illustration/README.md), not to the style sheets.
- Images need a `width` in pixels, because Outlook on Windows reads nothing else.
- Up to 12 resources of a group are listed below their subscription; larger groups are added up per subscription. When a
  resource is in two groups, each group gets its own list, because a sum would count it twice. Names wrap, they are not cut.

## Columns

A mail app shows a message in a pane of its window, but a media query sees the window: on a laptop it orders three
columns into a pane that has room for one. `render_columns()` therefore uses CSS `columns` inline, which follow the pane
and survive without a style sheet. Three things about it are not obvious:

- `columns: 290px 2` means at most two, and only with 290 pixels for each. Choose the width by what has to fit, such as
  the name of a subscription.
- Every block needs an element of its own around the `inline-block`. Two of them in one parent stay together like two
  lines of a paragraph, and all blocks end up in the first column.
- Classic Outlook does not know columns. It stacks the blocks, or shows a table with `outlook=True`.

## What Outlook ignores

Classic Outlook lays out mails with Word. A browser hides these mistakes, `scripts/preview_outlook.ps1` shows them:

| Ignored or misread | Use |
|---|---|
| `display:block` on `span` or `strong`: the lines run together | one `<p>` per line |
| `padding` of a block without a border, `margin` of a table | `td` with padding, `Theme.gap()` |
| Border of a `div`: broken or missing | border of a table cell, `_ruled()` |
| `max-width` of a table: becomes a fixed width and cuts the text in a narrow pane | `max-width` of a `div`, and a table of 740 pixels for Outlook |
| `vertical-align` of a `div`: lowers the text and cuts its last line | `<tr valign="top">` |
| Font of a cell: `p` does not inherit it | the rule for `p` in `client_compat.css` |
| Line height as a factor: multiplied with the tall line of the font | pixels |
| `white-space:nowrap` inside of a line | `&nbsp;` |

## What Gmail removes

[Gmail documents](https://developers.google.com/workspace/gmail/design/css) what it keeps. The points that shape a mail:

- The mobile app drops `<style>` for mailboxes that are not Google accounts, and every client drops it when a mail is
  forwarded or printed. `digest-inline-only.html` shows that state: read it at 390 pixels.
- One rule with unknown syntax discards its whole `<style>`, so the rules for the width have an element of their own.
- Negative margins and indents, `transform`, `flex`, and `grid` are removed. `overflow-wrap` is not on the list,
  `word-wrap` is.
- A message above about 102 KB is cut off, which is after four reports or so. Links into the missing part do nothing until
  the reader opens the entire message. Order the reports by weight and keep the markup short.

## Reports in the mail

Every explained update is printed, in the order of the front page. `#article-N` leads down from a headline and
`#story-N` back up. Both targets are an empty `<a name>`, because some apps do not follow an `id`. The Gmail app for
iPhone and Samsung Mail are [reported](https://www.caniemail.com/features/html-anchor-links/) not to follow such links
at all; the reports stand in the same order there. `MAX_ARTICLES` is meant for the week of a large conference: behind
it only reports with an action are printed, and the others link to the Archive.

`role_fit.level == "low"` folds an update: the front page has only its title, with a hint when someone has to act, and
its report comes last, with the summary. Nothing is folded without a rating.

## Interactions

No mail app runs a script, but Outlook on the web and the new Outlook keep enough CSS for a reader to open further
subscriptions and the summary of a folded update, to scroll a list in its box, and to point at rows and ratings. The first
pictures move. The table in [`src/email/README.md`](../../../src/email/README.md) tells what was tried. Rules:

- It is an extra. Classic Outlook, a mail without its style sheet, a phone, and the keyboard lose nothing: what can be opened
  stands elsewhere too, and a tooltip only explains.
- Use `render_switch()`. It hides its parts inline and lets `interaction.css` show them, so a switch that would not react
  is never seen, and `[if !mso]` keeps the check box from classic Outlook, which prints it as text.
- The new Outlook accepts a state (`:checked`, `:hover`) only on a tag name, not on a class, ignores `<label for>`, and removes
  `<details>` with everything inside. A band that follows the text (`position: sticky`) does not stick.
- Motion ends within five seconds, starts with the still picture, and never moves what is stuck or closed.
- Everything here costs size, see the limit of Gmail above. `MORE_SUBSCRIPTIONS` and `MOTION_BYTES` are the two dials.

## Look at it

```powershell
python -m scripts.preview_email                      # out/email-preview, HTML, text, and digest.eml, sends nothing
.\scripts\preview_outlook.ps1                        # the same mail as Word, and so classic Outlook, lays it out (PDF)
python -m scripts.preview_web                        # http://127.0.0.1:8765/archive and /admin
node tests/browser/check_layout.mjs                  # overflow, clipping, and size at five widths
python -m pytest tests/test_report_html.py tests/test_digest.py tests/test_previews.py -o "addopts=" -q
```

Read the pages at 390, 700, and 1280 pixels yourself; 700 is the pane of a mail app on a laptop. The layout check finds
overflow and links that lead nowhere, not ugliness. Open `digest.eml` with the new Outlook to see what it keeps; nothing has
to be sent. Rendering in Gmail can only be confirmed with a real message.

## Delivery

- `MAIL_LOGIC_APP_URL` set: the shared relay. Empty: Microsoft Graph `sendMail` with the managed identity, which needs
  the application permission `Mail.Send`. `MAIL_ENABLED=false`: the digest goes to the log.
- Images are `attachments` with a `contentId` at the top level of the message, the format of Communication Services; Graph
  gets them as `fileAttachment`. An older relay ignores them, so `carries_images()` asks it with a message it must reject.
- A message refused because of its content or size goes out once more without pictures, but only when it is certain that
  nothing was sent.
- Graph takes four requests at a time for one mailbox and 150 MB within five minutes, about fifty large digests. Four
  mails are sent in parallel, and a throttled one waits for `Retry-After` (429, also as the backend status of a relay).
- Only a clear refusal (429, 503) is sent again. Any other error, such as a timeout after the submission, is not
  repeated, because the message could arrive twice.
- One digest per publication week and recipient. A failed recipient does not stop the others; the run becomes `partial`
  with `recipient #N` in its issues.
- The callback URL of the Logic App contains a signature. It never appears in logs, errors, or the Admin console.
- For Office 365 Outlook, a connected mailbox does not verify the relay's access to the token store. After a
  designer save, check the live `referenceName`, the connection's access policy and `authentication.identity`
  in `connections.json`. A successful trigger probe tests neither the connector nor mailbox delivery.
