---
name: email-template
description: 'Rendering of articles and digests, and mail delivery in AzBrief. Use when: email template, HTML email, digest, Outlook, Gmail, mobile layout, dark mode, report_html, Theme, figure rendering, resource table, Archive page look, Microsoft Graph sendMail, Logic App relay, mail not delivered.'
---

# Article rendering and mail

[`src/email/README.md`](../../../src/email/README.md) describes the digest and the rules for mail clients,
[`src/archive/README.md`](../../../src/archive/README.md) the page, [`logicapp/README.md`](../../../logicapp/README.md)
the relay.

## One renderer

[`report_html.py`](../../../src/report_html.py) turns an `UpdateReport` into HTML for both channels. `Theme` maps a name
to inline styles for mail and to classes for the page. A change therefore appears in both: look at both.

- Everything from a report passes `escape()`; every link passes `safe_link()`, which accepts known hosts only.
- The Markdown subset is headings, paragraphs, lists, bold, code, links, and `[[F1]]`. The writer knows no other. Extend
  `render_markdown()`, `render_text()`, and the instructions together.
- Figures are tables and text, not images, except official images, which are shown with alternative text and source.
- Up to 12 resources of a group are listed; larger groups show the largest subscriptions. Names wrap, they are not cut.

## Look at it

```powershell
python -m scripts.preview_email                      # out/email-preview, HTML and text, sends nothing
python -m scripts.preview_web                        # http://127.0.0.1:8765/archive and /admin
node tests/browser/check_layout.mjs                  # overflow, clipping, and size at five widths
python -m pytest tests/test_report_html.py tests/test_digest.py tests/test_previews.py -o "addopts=" -q
```

Read the pages at 390 and 1280 pixels yourself. The layout check finds overflow, not ugliness. Rendering in Outlook and
Gmail can only be confirmed by sending a real message.

## Delivery

- `MAIL_LOGIC_APP_URL` set: the shared relay. Empty: Microsoft Graph `sendMail` with the managed identity, which needs
  the application permission `Mail.Send`. `MAIL_ENABLED=false`: the digest goes to the log.
- A mail is retried once when the service clearly refused it (429, 503). Any other error, such as a timeout after the
  submission, is not repeated, because the message could arrive twice.
- One digest per publication week and recipient. A failed recipient does not stop the others; the run becomes `partial`
  with `recipient #N` in its issues.
- The callback URL of the Logic App contains a signature. It never appears in logs, errors, or the Admin console.
