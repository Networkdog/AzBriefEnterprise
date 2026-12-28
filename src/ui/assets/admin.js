const $ = (id) => document.getElementById(id);
const text = (v) => (v === null || v === undefined || v === '') ? '—' : String(v);
let timeBasis = 'local';
let activeRunDetail = null;
let lastDiagnostics = null;
let mailTestAvailable = false;

async function api(path, options) {
  const res = await fetch(path, Object.assign({credentials: 'same-origin'}, options || {}));
  if (!res.ok) {
    const raw = await res.text();
    try { throw new Error(JSON.parse(raw).detail || raw); } catch (e) {
      if (e instanceof SyntaxError) throw new Error(raw || String(res.status));
      throw e;
    }
  }
  return res.status === 204 ? null : res.json();
}

function row(cells, cls) {
  const tr = document.createElement('tr');
  cells.forEach((c, i) => {
    const td = document.createElement('td');
    td.textContent = text(c);
    if (i === 1 && cls) td.className = cls;
    tr.appendChild(td);
  });
  return tr;
}

function fill(tbody, rows, colspan, emptyText) {
  tbody.replaceChildren();
  if (!rows.length) {
    const tr = document.createElement('tr');
    const td = document.createElement('td');
    td.colSpan = colspan; td.className = 'empty'; td.textContent = emptyText;
    tr.appendChild(td); tbody.appendChild(tr); return;
  }
  rows.forEach((tableRow) => { tableRow.dataset.tableRow = 'true'; tbody.appendChild(tableRow); });
  filterTable(tbody.id);
}

function activateSection(key, focusHeading = false) {
  const target = document.querySelector('[data-panel-key="' + key + '"]');
  if (!target) return;
  document.querySelectorAll('section.panel').forEach(panel => { panel.hidden = panel !== target; });
  document.querySelectorAll('[data-section]').forEach(link => {
    if (link.dataset.section === key) {
      link.setAttribute('aria-current', 'location');
      link.scrollIntoView({block: 'nearest', inline: 'nearest'});
    }
    else link.removeAttribute('aria-current');
  });
  if (target.classList.contains('collapsed')) target.querySelector('.panel-toggle').click();
  if (focusHeading) { const heading = target.querySelector('h2'); heading.tabIndex = -1; heading.focus(); }
}

function filterTable(id) {
  const search = $(id + '-search');
  if (!search) return;
  const query = search.value.trim().toLocaleLowerCase();
  const rows = Array.from($(id).querySelectorAll('[data-table-row]'));
  const status = id === 'runs' ? $('runs-filter').value : '';
  let visible = 0;
  rows.forEach(tableRow => {
    tableRow.hidden = !tableRow.textContent.toLocaleLowerCase().includes(query)
      || Boolean(status && tableRow.dataset.status !== status);
    if (!tableRow.hidden) visible += 1;
  });
  $(id + '-count').textContent = visible + ' / ' + rows.length;
  $(id).querySelector('[data-search-empty]')?.remove();
  if (rows.length && !visible) {
    const tableRow = document.createElement('tr'); tableRow.dataset.searchEmpty = 'true';
    const cell = document.createElement('td'); cell.colSpan = rows[0].cells.length;
    cell.className = 'empty'; cell.textContent = 'No matches.';
    tableRow.append(cell); $(id).append(tableRow);
  }
}

function initializeTableFilters() {
  [['runs', 'Search runs'], ['subs', 'Search subscribers'], ['admins', 'Search access list'],
    ['updates', 'Search updates']].forEach(([id, title]) => {
    const wrapper = $(id).closest('.table-wrap'); wrapper.tabIndex = 0;
    wrapper.setAttribute('role', 'region'); wrapper.setAttribute('aria-label', title.replace('Search ', ''));
    const toolbar = document.createElement('div'); toolbar.className = 'table-toolbar';
    const field = document.createElement('label'); field.className = 'table-search';
    const input = document.createElement('input'); input.type = 'search'; input.id = id + '-search';
    input.placeholder = title; input.setAttribute('aria-label', title);
    input.addEventListener('input', () => filterTable(id));
    field.append(uiIcon('search'), input); toolbar.append(field);
    if (id === 'runs') {
      const select = document.createElement('select'); select.id = 'runs-filter';
      select.setAttribute('aria-label', 'Run status');
      [['', 'All statuses'], ['queued', 'Queued'], ['running', 'Running'], ['completed', 'Completed'],
        ['partial', 'Partial'], ['failed', 'Failed']].forEach(([value, title]) => { select.add(new Option(title, value)); });
      select.addEventListener('change', () => filterTable(id)); toolbar.append(select);
    }
    const count = document.createElement('span'); count.id = id + '-count'; count.className = 'table-count';
    count.setAttribute('role', 'status'); toolbar.append(count); wrapper.before(toolbar);
  });
}

function setPanelCaption(panelKey, value) {
  const caption = document.querySelector('[data-panel-key="' + panelKey + '"] .panel-caption');
  if (caption) caption.textContent = value;
}

function initializeCollapsiblePanels() {
  document.querySelectorAll('section.panel').forEach((panel) => {
    const header = panel.querySelector(':scope > .panel-header');
    const body = panel.querySelector(':scope > .panel-body');
    const heading = header && header.querySelector('h2');
    if (!header || !body || !heading) return;
    const panelKey = heading.id.replace(/-title$/, '');
    panel.dataset.panelKey = panelKey;
    body.id = panelKey + '-body';

    const caption = document.createElement('span');
    caption.className = 'panel-caption'; caption.textContent = 'Loading…';
    caption.hidden = true; heading.insertAdjacentElement('afterend', caption);

    const button = document.createElement('button');
    button.type = 'button'; button.className = 'panel-toggle secondary';
    button.append(uiIcon('chevron-down')); button.setAttribute('aria-expanded', 'true');
    button.setAttribute('aria-controls', body.id);
    const updateButton = (collapsed) => {
      const action = collapsed ? 'expand' : 'collapse';
      button.setAttribute('aria-expanded', String(!collapsed));
      button.setAttribute('aria-label', heading.textContent + ' ' + action);
      button.title = heading.textContent + ' ' + action;
    };
    button.addEventListener('click', () => {
      const collapsed = !panel.classList.contains('collapsed');
      panel.classList.toggle('collapsed', collapsed);
      body.hidden = collapsed; caption.hidden = !collapsed;
      updateButton(collapsed);
    });
    updateButton(false); header.appendChild(button);
  });
}

function commaList(value) {
  return value.split(',').map((item) => item.trim()).filter(Boolean);
}

function selectorText(selection) {
  if (!selection || selection.mode === 'checkpoint') return 'After checkpoint';
  if (selection.mode === 'date_range') return selection.start_date.slice(0, 10) + ' ~ ' + selection.end_date.slice(0, 10);
  if (selection.mode === 'recent') return 'Most recent ' + selection.recent_count;
  if (selection.mode === 'update_id') return 'ID ' + selection.update_id;
  return 'One URL';
}

function runStatusText(status) {
  return ({queued: 'Queued', running: 'Running', completed: 'Completed', partial: 'Partial', failed: 'Failed'})[status] || status;
}

function dateTimeTextForBasis(value, basis) {
  if (!value) return '—';
  const parsed = new Date(value);
  if (Number.isNaN(parsed.valueOf())) return String(value);
  const utc = basis === 'utc';
  const parts = [
    utc ? parsed.getUTCFullYear() : parsed.getFullYear(),
    padTimePart((utc ? parsed.getUTCMonth() : parsed.getMonth()) + 1),
    padTimePart(utc ? parsed.getUTCDate() : parsed.getDate())
  ];
  const clock = [
    padTimePart(utc ? parsed.getUTCHours() : parsed.getHours()),
    padTimePart(utc ? parsed.getUTCMinutes() : parsed.getMinutes()),
    padTimePart(utc ? parsed.getUTCSeconds() : parsed.getSeconds())
  ];
  return parts.join('-') + ' ' + clock.join(':') + ' ' + (utc ? 'UTC' : localZoneName());
}

function displayedDateTime(value) {
  return dateTimeTextForBasis(value, timeBasis);
}

function timeBasisLabel() {
  return timeBasis === 'utc' ? 'UTC' : 'Local';
}

function dateTimeInputToUtc(value, utcBasis) {
  if (!value) return '';
  const parsed = new Date(utcBasis ? value + 'Z' : value);
  return Number.isNaN(parsed.valueOf()) ? '' : parsed.toISOString();
}

function dateTimeInputValue(value, utcBasis) {
  const parsed = new Date(value);
  if (Number.isNaN(parsed.valueOf())) return '';
  const parts = [
    utcBasis ? parsed.getUTCFullYear() : parsed.getFullYear(),
    padTimePart((utcBasis ? parsed.getUTCMonth() : parsed.getMonth()) + 1),
    padTimePart(utcBasis ? parsed.getUTCDate() : parsed.getDate())
  ];
  const clock = [
    padTimePart(utcBasis ? parsed.getUTCHours() : parsed.getHours()),
    padTimePart(utcBasis ? parsed.getUTCMinutes() : parsed.getMinutes())
  ];
  return parts.join('-') + 'T' + clock.join(':');
}

function selectedSinceUtc() {
  return dateTimeInputToUtc($('since').value, timeBasis === 'utc');
}

function updateSinceConversion() {
  const value = $('since').value;
  const conversion = $('since-conversion');
  if (timeBasis === 'utc') {
    conversion.textContent = value ? 'Request as ' + value.replace('T', ' ') + ' UTC' : 'Using UTC';
    return;
  }
  const zone = localZoneName();
  conversion.textContent = value
    ? value.replace('T', ' ') + ' ' + zone + ' → '
      + dateTimeTextForBasis(selectedSinceUtc(), 'utc')
    : zone + ' · Local is the default';
}

function padTimePart(value) {
  return String(value).padStart(2, '0');
}

function localZoneName() {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || 'Browser local time';
}

function localTimeToUtc(value) {
  const [hour, minute] = value.split(':').map(Number);
  const today = new Date();
  const local = new Date(today.getFullYear(), today.getMonth(), today.getDate(), hour, minute);
  return padTimePart(local.getUTCHours()) + ':' + padTimePart(local.getUTCMinutes());
}

function utcTimeToLocal(value) {
  if (!value) return '—';
  const [hour, minute] = value.split(':').map(Number);
  const today = new Date();
  const utc = new Date(Date.UTC(
    today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate(), hour, minute
  ));
  return padTimePart(utc.getHours()) + ':' + padTimePart(utc.getMinutes());
}

function selectedScheduleTimeUtc() {
  const value = $('schedule-time').value;
  if (!value || timeBasis === 'utc') return value;
  return localTimeToUtc(value);
}

function displayedScheduleTime(value, nextRunAt) {
  if (!value) return 'Cron';
  if (timeBasis === 'utc') return value;
  const nextRun = new Date(nextRunAt);
  return Number.isNaN(nextRun.valueOf())
    ? utcTimeToLocal(value)
    : padTimePart(nextRun.getHours()) + ':' + padTimePart(nextRun.getMinutes());
}

function updateScheduleConversion() {
  const value = $('schedule-time').value;
  const conversion = $('schedule-conversion');
  if (timeBasis === 'utc') {
    conversion.textContent = value ? 'Store as ' + value + ' UTC' : 'Using UTC';
    return;
  }
  const zone = localZoneName();
  conversion.textContent = value
    ? value + ' ' + zone + ' → ' + localTimeToUtc(value) + ' UTC'
    : zone + ' · Local is the default';
}

function updateTimeHeadings() {
  const label = timeBasisLabel();
  $('runs-start-time').textContent = 'Started (' + label + ')';
  $('schedule-run-time').textContent = 'Run time (' + label + ')';
  $('schedule-next-time').textContent = 'Next run (' + label + ')';
  $('updates-published-time').textContent = 'Published (' + label + ')';
}

function syncTimeBasisControls() {
  document.querySelectorAll('.time-basis input[type="radio"]').forEach((input) => {
    input.checked = input.value === timeBasis;
  });
}

function convertTimeInputs(nextBasis) {
  if (nextBasis === timeBasis) return;
  const since = $('since').value;
  if (since) {
    const instant = new Date(timeBasis === 'utc' ? since + 'Z' : since);
    $('since').value = dateTimeInputValue(instant, nextBasis === 'utc');
  }
  const scheduleTime = $('schedule-time').value;
  if (scheduleTime) {
    $('schedule-time').value = nextBasis === 'utc'
      ? localTimeToUtc(scheduleTime) : utcTimeToLocal(scheduleTime);
  }
}

function setTimeBasis(value, reload) {
  const nextBasis = value === 'utc' ? 'utc' : 'local';
  convertTimeInputs(nextBasis);
  timeBasis = nextBasis;
  syncTimeBasisControls(); updateTimeHeadings();
  updateSinceConversion(); updateScheduleConversion();
  if (reload === false) return;
  if (activeRunDetail && !$('run-detail').hidden) renderRunDetail(activeRunDetail);
  if (lastDiagnostics) renderDiagnostics(lastDiagnostics);
  Promise.allSettled([loadRuns(), loadSchedules(), loadUpdates()]);
}

$('schedule-time').addEventListener('input', updateScheduleConversion);
$('since').addEventListener('input', updateSinceConversion);
document.querySelectorAll('.time-basis input[type="radio"]').forEach((input) => {
  input.addEventListener('change', () => {
    if (input.checked) setTimeBasis(input.value);
  });
});

function sourceText(source) {
  return ({scheduled_digest: 'Automatic run', admin_run: 'Admin manual run',
    api_orchestrate: 'Orchestrator API', api_analyze: 'Single analysis API',
    api_batch: 'Batch API', mcp: 'MCP'})[source] || source;
}

function deliveryText(run) {
  if (run.dry_run) return 'Target check only';
  if (!run.send_email) return 'Email not requested';
  if (run.email_sent) return 'Digest sent';
  if (run.status === 'queued' || run.status === 'running') return 'Delivery pending';
  return 'Not delivered';
}

function checkpointText(run) {
  if (!run.commit_checkpoint) return 'Unchanged';
  if (run.dry_run) return 'Dry run';
  return run.checkpoint_committed ? 'Updated' : 'Not updated';
}

function updateRunFields() {
  const mode = $('run-mode').value;
  document.querySelectorAll('.run-field').forEach((field) => {
    const active = field.dataset.runMode === mode;
    field.hidden = !active;
    field.querySelectorAll('input, select').forEach((control) => {
      const required = active && mode !== 'checkpoint';
      control.disabled = !active;
      control.required = required;
      control.setAttribute('aria-required', String(required));
    });
  });
}

$('run-mode').addEventListener('change', updateRunFields);

function deleteButton(label, handler) {
  const button = document.createElement('button');
  button.type = 'button'; button.className = 'danger'; button.textContent = label;
  button.addEventListener('click', handler);
  return button;
}

function managedCell(managed, handler) {
  const td = document.createElement('td');
  if (managed) td.appendChild(deleteButton('Delete', handler));
  else { td.className = 'source'; td.textContent = 'Deployment'; }
  return td;
}

function resetSubscriberEditor(message) {
  $('sub-form').reset(); delete $('sub-form').dataset.editingEmail;
  $('sub-add').textContent = 'Add subscriber'; $('sub-cancel').hidden = true;
  $('sub-msg').textContent = message || '';
}

function editSubscriber(subscriber) {
  activateSection('subscriber');
  $('sub-form').dataset.editingEmail = subscriber.email;
  $('sub-email').value = subscriber.email; $('sub-name').value = subscriber.name;
  $('sub-role').value = subscriber.role || ''; $('sub-language').value = subscriber.language;
  $('sub-alert').value = subscriber.alert_level;
  $('sub-management-groups').value = (subscriber.management_groups || []).join(', ');
  $('sub-subscriptions').value = (subscriber.subscriptions || []).join(', ');
  $('sub-groups').value = (subscriber.resource_groups || []).join(', ');
  $('sub-services').value = (subscriber.focus_services || []).join(', ');
  $('sub-add').textContent = 'Save changes'; $('sub-cancel').hidden = false;
  $('sub-msg').textContent = 'Editing: ' + subscriber.email;
  document.querySelector('.panel-subscribers').scrollIntoView({behavior: 'smooth', block: 'start'});
  $('sub-name').focus();
}

$('sub-cancel').addEventListener('click', () => resetSubscriberEditor('Changes canceled.'));

function tableButton(label, handler) {
  const button = document.createElement('button');
  button.type = 'button'; button.className = 'secondary table-action'; button.textContent = label;
  button.addEventListener('click', handler);
  return button;
}

function addRunFact(parent, label, value) {
  const item = document.createElement('div'); item.className = 'run-fact';
  const term = document.createElement('dt'); term.textContent = label;
  const description = document.createElement('dd'); description.textContent = text(value);
  item.append(term, description); parent.appendChild(item);
}

function renderRunDetail(run) {
  const detail = $('run-detail'); const facts = $('run-detail-facts');
  activeRunDetail = run;
  $('run-detail-title').textContent = 'Run details · ' + run.run_id.slice(0, 8);
  facts.replaceChildren();
  [
    ['Status', runStatusText(run.status)], ['Source', sourceText(run.source)],
    ['Selection', selectorText(run.selection)], ['Delivery', deliveryText(run)],
    ['Started', displayedDateTime(run.started_at)], ['Finished', displayedDateTime(run.finished_at)],
    ['Targets / analyzed / failed', run.total + ' / ' + run.analyzed + ' / ' + run.failed],
    ['Archived / archive failures', run.archived + ' / ' + run.archive_failed],
    ['Relevant / deferred / pending', run.relevant + ' / ' + run.deferred + ' / ' + run.pending],
    ['Checkpoint', checkpointText(run)], ['Watermark', displayedDateTime(run.watermark)],
    ['Run ID', run.run_id]
  ].forEach(([label, value]) => addRunFact(facts, label, value));
  const error = $('run-detail-error'); error.hidden = !run.error;
  error.textContent = run.error ? 'Error: ' + run.error : '';
  renderRunIssues(run.issues, run.issues_dropped);
  detail.hidden = false;
}

const RUN_ISSUE_STAGES = {
  selection: 'Target selection', analysis: 'Analysis', deferred: 'Deferred',
  halted: 'Analysis halted', archive: 'Archive', digest: 'Digest',
  delivery: 'Email delivery', checkpoint: 'Checkpoint', run: 'Run'
};

function renderRunIssues(issues, dropped) {
  const section = $('run-detail-issues'); const list = $('run-detail-issue-list');
  const more = $('run-detail-issues-dropped');
  const items = Array.isArray(issues) ? issues : [];
  const extra = Number(dropped) || 0;
  list.replaceChildren();
  items.forEach((issue) => {
    const item = document.createElement('li'); item.className = 'run-issue';
    const head = document.createElement('div'); head.className = 'run-issue-head';
    const stage = document.createElement('span'); stage.className = 'run-issue-stage';
    stage.textContent = RUN_ISSUE_STAGES[issue.stage] || issue.stage || 'Run';
    head.appendChild(stage);
    const subject = [issue.update_id, issue.update_title].filter(Boolean).join(' · ');
    if (subject) {
      const target = document.createElement('span'); target.className = 'run-issue-subject';
      target.textContent = subject; head.appendChild(target);
    }
    const message = document.createElement('p'); message.className = 'run-issue-message';
    message.textContent = issue.message || 'Unknown error';
    const meta = document.createElement('dl'); meta.className = 'run-issue-meta';
    [
      ['Error type', issue.error_type], ['HTTP status', issue.status_code],
      ['Week', issue.week_range], ['Trace ID', issue.trace_id],
      ['Request ID', issue.request_id], ['Recorded', issue.at ? displayedDateTime(issue.at) : '']
    ].forEach(([label, value]) => {
      if (value === undefined || value === null || value === '') return;
      const term = document.createElement('dt'); term.textContent = label;
      const description = document.createElement('dd'); description.textContent = String(value);
      meta.append(term, description);
    });
    item.append(head, message);
    if (meta.childElementCount) item.appendChild(meta);
    list.appendChild(item);
  });
  $('run-detail-issues-title').textContent = 'Issues (' + (items.length + extra) + ')';
  more.hidden = !extra;
  more.textContent = extra ? '+' + extra + ' more issue(s) were not kept. See the run log for all of them.' : '';
  section.hidden = !items.length && !extra;
}

async function showRunDetail(runId, button) {
  button.disabled = true;
  try {
    renderRunDetail(await api('/api/admin/runs/' + encodeURIComponent(runId)));
    $('run-detail-title').tabIndex = -1; $('run-detail-title').focus();
    $('run-detail-close').onclick = () => { $('run-detail').hidden = true; button.focus(); };
  }
  catch (e) {
    activeRunDetail = null; renderRunIssues([], 0);
    $('run-detail').hidden = false; $('run-detail-error').hidden = false;
    $('run-detail-error').textContent = 'Could not load run details: ' + e.message;
  } finally { button.disabled = false; }
}

$('run-detail-close').addEventListener('click', () => { $('run-detail').hidden = true; });

async function loadStatus() {
  const button = $('status-refresh'); button.disabled = true;
  try {
    const data = await api('/api/admin/status');
    const summary = $('status-summary'); summary.replaceChildren();
    summary.className = 'readiness-summary ' + (data.ok ? 'ok' : 'bad');
    const count = document.createElement('div'); count.className = 'summary-count';
    count.textContent = data.ready + ' / ' + data.total;
    const copy = document.createElement('div'); copy.className = 'summary-copy';
    copy.textContent = data.ok
      ? 'Configuration checks passed. Run diagnostics below to verify connectivity.'
      : 'Review the settings marked Attention, then run diagnostics below.';
    summary.append(count, copy);
    setPanelCaption(
      'status', data.ready + ' / ' + data.total + ' configuration checks passed'
    );
    const testMail = $('diagnostics-send-email');
    mailTestAvailable = data.mail_test_available === true;
    testMail.disabled = !mailTestAvailable || $('status-diagnose').disabled;
    if (!mailTestAvailable) testMail.checked = false;
    $('diagnostics-email-note').textContent = mailTestAvailable
      ? 'Only the configured default recipient will receive a test. Check the inbox to confirm delivery.'
      : 'Requires an enabled Logic App relay and one default recipient (EMAIL_RECIPIENT_ADDRESS).';

    const sections = $('status-sections'); sections.replaceChildren();
    data.sections.forEach((sectionData) => {
      const section = document.createElement('div'); section.className = 'readiness-section';
      const heading = document.createElement('h3'); heading.textContent = sectionData.title;
      const grid = document.createElement('div'); grid.className = 'check-grid';
      sectionData.checks.forEach((checkData) => {
        const check = document.createElement('div');
        check.className = 'check ' + (checkData.ok ? 'ok' : 'bad');
        const head = document.createElement('div'); head.className = 'check-head';
        const name = document.createElement('div'); name.className = 'check-name';
        name.textContent = checkData.name;
        const state = document.createElement('div'); state.className = 'check-state';
        state.textContent = checkData.ok ? 'Passed' : 'Attention';
        const detail = document.createElement('div'); detail.className = 'check-detail';
        detail.textContent = checkData.detail;
        head.append(name, state); check.append(head, detail);
        const value = document.createElement('div'); value.className = 'check-value';
        const label = document.createElement('span'); label.className = 'check-value-label';
        label.textContent = 'Value';
        const content = document.createElement('code'); content.textContent = checkData.value || 'Not set';
        value.append(label, content); check.appendChild(value);
        if (!checkData.ok && checkData.action) {
          const action = document.createElement('div'); action.className = 'check-action';
          action.textContent = 'Action: ' + checkData.action; check.appendChild(action);
        }
        grid.appendChild(check);
      });
      section.append(heading, grid); sections.appendChild(section);
    });
  } finally { button.disabled = false; }
}

$('status-refresh').addEventListener('click', async () => {
  try { await loadStatus(); } catch (e) {
    $('status-summary').className = 'readiness-summary bad';
    $('status-summary').textContent = 'Could not load status: ' + e.message;
  }
});

const DIAGNOSTIC_STATES = {ok: 'OK', warning: 'Warning', failed: 'Failed', skipped: 'Skipped', partial: 'Partial'};

function diagnosticBadge(status) {
  const badge = document.createElement('span');
  badge.className = 'diag-badge diag-' + (DIAGNOSTIC_STATES[status] ? status : 'skipped');
  badge.textContent = DIAGNOSTIC_STATES[status] || String(status || 'Unknown');
  return badge;
}

function renderDiagnosticResult(result) {
  const item = document.createElement('li');
  item.className = 'diag-result diag-result-' + result.status;
  const head = document.createElement('div'); head.className = 'diag-result-head';
  const name = document.createElement('span'); name.className = 'diag-result-name';
  name.textContent = result.name;
  head.append(diagnosticBadge(result.status), name);
  item.appendChild(head);
  if (result.message) {
    const message = document.createElement('p'); message.className = 'diag-result-message';
    message.textContent = result.message; item.appendChild(message);
  }
  if (result.hint) {
    const hint = document.createElement('p'); hint.className = 'diag-result-hint';
    hint.textContent = (result.status === 'failed' ? 'Fix: ' : 'Next: ') + result.hint;
    item.appendChild(hint);
  }
  const meta = document.createElement('dl'); meta.className = 'run-issue-meta diag-result-meta';
  [
    ['Target', result.target], ['HTTP status', result.status_code], ['Error code', result.error_code],
    ['Request ID', result.request_id],
    ['Latency', result.latency_ms === null || result.latency_ms === undefined ? '' : result.latency_ms + ' ms']
  ].forEach(([label, value]) => {
    if (value === undefined || value === null || value === '') return;
    const term = document.createElement('dt'); term.textContent = label;
    const description = document.createElement('dd'); description.textContent = String(value);
    meta.append(term, description);
  });
  if (meta.childElementCount) item.appendChild(meta);
  return item;
}

function renderDiagnostics(report) {
  lastDiagnostics = report;
  const counts = report.counts || {};
  const summary = $('diagnostics-summary'); summary.replaceChildren();
  summary.className = 'readiness-summary ' + (report.ok ? (counts.warning || counts.skipped ? 'warn' : 'ok') : 'bad');
  const count = document.createElement('div'); count.className = 'summary-count';
  count.textContent = (counts.failed || 0) + ' failed';
  const copy = document.createElement('div'); copy.className = 'summary-copy';
  copy.textContent = [
    (counts.ok || 0) + ' OK', (counts.warning || 0) + ' warning', (counts.skipped || 0) + ' skipped'
  ].join(' · ') + ' · For analysis errors, open Manual runs → View → Issues.';
  summary.append(count, copy);
  $('diagnostics-meta').textContent = 'Checked ' + displayedDateTime(report.checked_at)
    + ' · ' + (Math.round((report.duration_ms || 0) / 100) / 10) + ' s';
  const groups = $('diagnostics-groups'); groups.replaceChildren();
  (report.groups || []).forEach((group) => {
    const section = document.createElement('section');
    section.className = 'diag-group diag-group-' + group.status;
    const heading = document.createElement('h4'); heading.className = 'diag-group-head';
    const title = document.createElement('span'); title.textContent = group.title;
    const partial = group.status === 'ok' && group.results.some(result => result.status === 'skipped');
    heading.append(title, diagnosticBadge(partial ? 'partial' : group.status));
    const list = document.createElement('ul'); list.className = 'diag-result-list';
    (group.results || []).forEach((result) => list.appendChild(renderDiagnosticResult(result)));
    section.append(heading, list); groups.appendChild(section);
  });
  $('diagnostics-results').hidden = false;
}

$('status-diagnose').addEventListener('click', async () => {
  const button = $('status-diagnose'); const message = $('diagnostics-msg');
  const testMail = $('diagnostics-send-email');
  const sendTestEmail = !testMail.disabled && testMail.checked;
  testMail.checked = false;
  button.disabled = true; testMail.disabled = true;
  lastDiagnostics = null; $('diagnostics-results').hidden = true;
  message.textContent = 'Running live diagnostics… this may take a minute.';
  try {
    const report = await api('/api/admin/diagnostics', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({send_test_email: sendTestEmail})
    });
    renderDiagnostics(report);
    message.textContent = 'Diagnostics finished. Review the results below.';
  } catch (e) {
    message.textContent = 'Diagnostics could not finish: ' + e.message
      + (sendTestEmail ? ' Check Logic App run history before sending again.' : '');
  } finally {
    button.disabled = false;
    testMail.disabled = !mailTestAvailable;
  }
});

async function loadRuns() {
  const data = await api('/api/admin/runs');
  const active = data.runs.filter((run) => run.status === 'queued' || run.status === 'running').length;
  const failed = data.runs.filter((run) => run.status === 'failed').length;
  $('run-summary').textContent = active + ' active · ' + failed + ' recent failures';
  setPanelCaption('run', data.runs.length + ' recent · ' + active + ' active · ' + failed + ' failed');
  fill($('runs'), data.runs.map((r) => {
    const tr = row(
      [r.run_id.slice(0, 8), runStatusText(r.status), selectorText(r.selection), r.total,
      r.analyzed, r.failed, r.deferred, r.elapsed_seconds, displayedDateTime(r.started_at)],
      's-' + r.status
    );
    const action = document.createElement('td');
    const button = tableButton('View', () => showRunDetail(r.run_id, button));
    tr.dataset.status = r.status;
    action.appendChild(button); tr.prepend(action); return tr;
  }), 10, 'No runs found.');
}

async function loadOrganization() {
  const data = await api('/api/admin/organization');
  const field = $('organization-text');
  if (document.activeElement !== field) field.value = data.text;
  field.maxLength = data.max_chars; field.readOnly = !data.configuration_writable;
  $('organization-save').disabled = !data.configuration_writable;
  $('organization-msg').textContent = data.configuration_writable ? ''
    : 'Read-only. Set ORGANIZATION_PROFILE in the application settings.';
  setPanelCaption('organization', data.text.length.toLocaleString() + ' characters');
}

async function loadSubs() {
  const data = await api('/api/admin/subscribers');
  const managedCount = data.subscribers.filter((subscriber) => subscriber.managed).length;
  setPanelCaption('subscriber', data.subscribers.length + ' total · ' + managedCount + ' managed');
  $('sub-add').disabled = !data.configuration_writable;
  if (!data.configuration_writable) $('sub-msg').textContent = 'Durable state storage is required.';
  fill($('subs'), data.subscribers.map((s) => {
    const tr = row([s.email, s.name, s.role, s.language, s.alert_level]);
    const management = document.createElement('td');
    if (!s.managed) { management.className = 'source'; management.textContent = 'Deployment'; }
    else {
      const buttons = document.createElement('div'); buttons.className = 'button-group';
      buttons.append(tableButton('Edit', () => editSubscriber(s)));
      buttons.append(deleteButton('Delete', async () => {
        if (!confirm('Delete subscriber ' + s.email + '?')) return;
        try {
          await api('/api/admin/subscribers/' + encodeURIComponent(s.email), {method: 'DELETE'});
          if ($('sub-form').dataset.editingEmail === s.email) resetSubscriberEditor();
          $('sub-msg').textContent = 'Subscriber deleted.';
          await Promise.all([loadSubs(), loadStatus()]);
        } catch (e) { $('sub-msg').textContent = 'Delete failed: ' + e.message; }
      }));
      management.appendChild(buttons);
    }
    tr.prepend(management);
    return tr;
  }), 6, 'No subscribers found.');
}

async function loadAdmins() {
  const data = await api('/api/admin/administrators');
  const managedCount = data.administrators.filter((admin) => admin.managed).length;
  setPanelCaption('administrator', data.administrators.length + ' total · ' + managedCount + ' managed');
  $('admin-add').disabled = !data.configuration_writable;
  if (!data.configuration_writable) $('admin-msg').textContent = 'Durable state storage is required.';
  fill($('admins'), data.administrators.map((a) => {
    const tr = row([a.principal, a.managed ? 'Admin console' : 'Deployment']);
    tr.prepend(managedCell(a.managed, async () => {
      if (!confirm('Delete administrator ' + a.principal + '?')) return;
      try { await api('/api/admin/administrators/' + encodeURIComponent(a.principal), {method: 'DELETE'}); await loadAdmins(); }
      catch (e) { $('admin-msg').textContent = 'Delete failed: ' + e.message; }
    }));
    return tr;
  }), 3, 'No administrators found.');
}

async function loadSchedules() {
  const data = await api('/api/admin/schedules');
  const nextRuns = data.schedules.map((schedule) => schedule.next_run_at).filter(Boolean).sort();
  setPanelCaption(
    'schedule',
    data.schedules.length + ' schedules · next ' + (nextRuns.length ? displayedDateTime(nextRuns[0]) : '—')
  );
  $('schedule-add').disabled = !data.configuration_writable;
  if (!data.configuration_writable) $('schedule-msg').textContent = 'Durable state storage is required.';
  fill($('schedules'), data.schedules.map((schedule) => {
    const tr = row([
      displayedScheduleTime(schedule.time_utc, schedule.next_run_at), schedule.cron_expression,
      displayedDateTime(schedule.next_run_at),
      schedule.managed ? 'Admin console' : 'Deployment'
    ]);
    tr.prepend(managedCell(schedule.managed, async () => {
      if (!confirm(displayedScheduleTime(schedule.time_utc, schedule.next_run_at) + ' ' + timeBasisLabel()
          + ' schedule?')) return;
      try {
        await api('/api/admin/schedules/' + encodeURIComponent(schedule.time_utc), {method: 'DELETE'});
        $('schedule-msg').textContent = 'Schedule deleted.'; await loadSchedules();
      } catch (e) { $('schedule-msg').textContent = 'Delete failed: ' + e.message; }
    }));
    return tr;
  }), 5, 'No automatic schedules found.');
}

async function loadUpdates() {
  const data = await api('/api/admin/updates');
  const newest = data.updates.length ? displayedDateTime(data.updates[0].published_date) : '—';
  setPanelCaption('updates', data.updates.length + ' recent · newest ' + newest);
  fill($('updates'), data.updates.map((u) => {
    const tr = row([displayedDateTime(u.published_date), u.title, u.update_type]);
    const action = document.createElement('td');
    action.appendChild(tableButton('Select', () => {
      activateSection('run'); history.replaceState(null, '', '#run');
      const runPanel = document.querySelector('.panel-run');
      if (runPanel.classList.contains('collapsed')) runPanel.querySelector('.panel-toggle').click();
      $('run-mode').value = 'update_url'; updateRunFields(); $('update-url').value = u.link;
      $('msg').textContent = 'Selected update: ' + u.id;
      document.querySelector('.panel-run').scrollIntoView({behavior: 'smooth', block: 'start'});
      $('update-url').focus();
    }));
    tr.prepend(action); return tr;
  }), 4, 'No updates found.');
}

$('dry').addEventListener('change', () => {
  $('send-email').disabled = $('dry').checked;
  if ($('dry').checked) $('send-email').checked = false;
});

$('run-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (!$('run-form').reportValidity()) return;
  if ($('run-mode').value === 'date_range' && $('start-date').value > $('end-date').value) {
    $('msg').textContent = 'Start date must be on or before the end date.'; $('end-date').focus(); return;
  }
  const btn = $('run'); btn.disabled = true; $('msg').textContent = 'Starting run…';
  try {
    const mode = $('run-mode').value;
    const body = {
      mode: mode, dry_run: $('dry').checked, send_email: $('send-email').checked
    };
    if (mode === 'checkpoint') {
      const since = selectedSinceUtc(); if (since) body.since = since;
    } else if (mode === 'date_range') {
      body.start_date = $('start-date').value; body.end_date = $('end-date').value;
    } else if (mode === 'recent') {
      body.recent_count = Number($('recent-count').value);
    } else if (mode === 'update_id') {
      body.update_id = $('update-id').value.trim();
    } else {
      body.update_url = $('update-url').value.trim();
    }
    const res = await api('/api/admin/runs', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body)
    });
    $('msg').textContent = 'Run started: ' + res.run_id.slice(0, 8);
    await loadRuns();
  } catch (e) {
    $('msg').textContent = 'Run failed: ' + e.message;
  } finally {
    btn.disabled = false;
  }
});

$('sub-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const button = $('sub-add'); button.disabled = true;
  $('sub-msg').textContent = 'Saving…';
  try {
    const editingEmail = event.target.dataset.editingEmail;
    const payload = {
      email: $('sub-email').value, name: $('sub-name').value,
      role: $('sub-role').value, language: $('sub-language').value,
      alert_level: $('sub-alert').value,
      management_groups: commaList($('sub-management-groups').value),
      subscriptions: commaList($('sub-subscriptions').value),
      resource_groups: commaList($('sub-groups').value),
      focus_services: commaList($('sub-services').value)
    };
    await api(
      editingEmail ? '/api/admin/subscribers/' + encodeURIComponent(editingEmail) : '/api/admin/subscribers',
      {
        method: editingEmail ? 'PUT' : 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(payload)
      }
    );
    resetSubscriberEditor(
      editingEmail ? 'Subscriber updated.' : 'Subscriber added.'
    );
    await Promise.all([loadSubs(), loadStatus()]);
  } catch (e) { $('sub-msg').textContent = 'Save failed: ' + e.message; }
  finally { button.disabled = false; }
});

$('organization-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const button = $('organization-save'); button.disabled = true;
  $('organization-msg').textContent = 'Saving…';
  try {
    const data = await api('/api/admin/organization', {
      method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({text: $('organization-text').value})
    });
    $('organization-text').value = data.text;
    $('organization-msg').textContent = 'Saved. New articles use it.';
    await loadStatus();
  } catch (e) { $('organization-msg').textContent = 'Save failed: ' + e.message; }
  finally { button.disabled = false; }
});

$('schedule-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const button = $('schedule-add'); button.disabled = true;
  $('schedule-msg').textContent = 'Saving…';
  try {
    await api('/api/admin/schedules', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({time_utc: selectedScheduleTimeUtc()})
    });
    event.target.reset(); syncTimeBasisControls(); updateScheduleConversion();
    $('schedule-msg').textContent = 'Schedule added.';
    await loadSchedules();
  } catch (e) { $('schedule-msg').textContent = 'Add failed: ' + e.message; }
  finally { button.disabled = false; }
});

$('admin-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const button = $('admin-add'); button.disabled = true;
  $('admin-msg').textContent = 'Saving…';
  try {
    await api('/api/admin/administrators', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({principal: $('admin-principal').value})
    });
    event.target.reset(); $('admin-msg').textContent = 'Administrator added.';
    await loadAdmins();
  } catch (e) { $('admin-msg').textContent = 'Add failed: ' + e.message; }
  finally { button.disabled = false; }
});

async function refresh() {
  if (document.hidden || document.querySelector('.panel-run').hidden) return;
  try { await loadRuns(); }
  catch (error) { $('run-summary').textContent = 'Refresh failed. Last results retained.'; }
}

async function refreshAll() {
  $('refresh-all').disabled = true; $('refresh-status').textContent = 'Refreshing...';
  const jobs = [[loadStatus, 'status', null, 0], [loadRuns, 'run', 'runs', 10],
    [loadSchedules, 'schedule', 'schedules', 5], [loadOrganization, 'organization', null, 0],
    [loadSubs, 'subscriber', 'subs', 6],
    [loadAdmins, 'administrator', 'admins', 3], [loadUpdates, 'updates', 'updates', 4]];
  const results = await Promise.all(jobs.map(async ([load, key, table, columns]) => {
    try { return (await load()) !== false; }
    catch (error) {
      const message = 'Could not load data. Refresh to retry.';
      const caption = document.querySelector('[data-panel-key="' + key + '"] .panel-caption');
      if (caption) caption.textContent = 'Unavailable';
      if (table && !$(table).querySelector('[data-table-row]')) fill($(table), [], columns, message);
      if (key === 'organization') $('organization-msg').textContent = message;
      if (key === 'status') { $('status-summary').className = 'readiness-summary bad'; $('status-summary').textContent = message; }
      return false;
    }
  }));
  const failures = results.filter(result => !result).length;
  $('refresh-status').textContent = failures ? failures + ' sections unavailable'
    : 'Updated ' + new Date().toLocaleTimeString([], {hour: '2-digit', minute: '2-digit'});
  $('refresh-all').disabled = false;
}

(async function init() {
  initializeCollapsiblePanels(); updateRunFields(); setTimeBasis('local', false);
  initializeTableFilters(); decorateIcons();
  document.querySelectorAll('[data-section]').forEach(link => link.addEventListener('click', () => {
    activateSection(link.dataset.section, true);
  }));
  window.addEventListener('hashchange', () => activateSection(location.hash.slice(1), true));
  const initial = location.hash.slice(1);
  activateSection(document.querySelector('[data-section="' + CSS.escape(initial) + '"]') ? initial : 'status');
  $('refresh-all').addEventListener('click', refreshAll);
  await refreshAll();
  setInterval(refresh, 10000);
})();
