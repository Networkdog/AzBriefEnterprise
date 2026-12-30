'use strict';
const L = __LABELS__;
decorateIcons();

document.getElementById('copy-link').addEventListener('click', async () => {
  const status = document.getElementById('copy-status');
  try {
    await navigator.clipboard.writeText(location.origin + location.pathname);
    status.textContent = L.archive_copied;
  } catch (_) {
    status.textContent = L.archive_copy_error;
  }
});

document.querySelectorAll('.finder').forEach(finder => {
  const input = finder.querySelector('input');
  const status = finder.querySelector('.finder-status');
  const results = finder.querySelector('.finder-results');
  const rows = finder.querySelector('tbody');
  const more = finder.querySelector('.finder-more');
  let offset = 0;
  let request = 0;
  let timer = 0;

  function cell(text, className) {
    const node = document.createElement('td');
    node.className = className;
    node.textContent = text || '-';
    return node;
  }

  function row(item) {
    const node = document.createElement('tr');
    const name = cell('', 'az-td');
    const link = document.createElement(item.portal_url ? 'a' : 'span');
    link.textContent = item.name;
    link.className = 'az-link';
    if (item.portal_url) { link.href = item.portal_url; link.target = '_blank'; link.rel = 'noopener noreferrer'; }
    const group = document.createElement('p');
    group.className = 'az-note';
    group.textContent = item.resource_group;
    name.replaceChildren(link, group);
    node.append(cell(item.subscription, 'az-td-key'), name, cell(item.details, 'az-td'));
    return node;
  }

  async function search(append) {
    const current = ++request;
    if (!append) offset = 0;
    try {
      const url = finder.dataset.source + '?q=' + encodeURIComponent(input.value.trim()) + '&offset=' + offset;
      const response = await fetch(url, {credentials: 'same-origin', headers: {Accept: 'application/json'}});
      if (!response.ok) throw new Error(String(response.status));
      const page = await response.json();
      if (current !== request) return;
      if (!append) rows.replaceChildren();
      rows.append(...page.items.map(row));
      offset += page.items.length;
      results.hidden = !offset;
      more.hidden = offset >= page.total;
      status.textContent = L.archive_find_count.replace('{count}', page.total.toLocaleString())
        + (page.complete ? '' : ' · ' + L.archive_find_partial.replace('{count}', page.stored.toLocaleString()));
    } catch (_) {
      if (current === request) status.textContent = L.archive_error;
    }
  }

  input.addEventListener('input', () => {
    clearTimeout(timer);
    if (input.value.trim()) { timer = setTimeout(() => search(false), 250); return; }
    request += 1; results.hidden = true; status.textContent = '';
  });
  more.addEventListener('click', () => search(true));
});
