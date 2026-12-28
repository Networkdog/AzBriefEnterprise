'use strict';
  const L = __LABELS__;
  const byId = id => document.getElementById(id);
  const filterIds = ['q','service','category','importance','impact_level','relevance','source','from','to'];
  const state = { cursor:'', loading:false, listRequest:0, listAbort:null };
  function el(tag, className, value) { const node=document.createElement(tag); if(className) node.className=className; if(value!==undefined&&value!==null) node.textContent=String(value); return node; }
  function label(key) { return L[key] || key; }
  function localTime(value) { if(!value) return '-'; const date=new Date(value); return Number.isNaN(date.valueOf()) ? value : date.toLocaleString(document.documentElement.lang||undefined,{dateStyle:'medium',timeStyle:'short'}); }
  function badge(value) { return el('span','badge '+(value||''),value ? label('level_'+value) : '-'); }
  function levelText(value) { return value ? label('level_'+value) : '-'; }
  function setStatus(key) { byId('status').textContent=key ? label(key) : ''; }
  function applyLabels() { document.querySelectorAll('[data-i18n]').forEach(node=>{node.textContent=label(node.dataset.i18n);}); byId('q').placeholder=label('archive_search_placeholder'); byId('service').placeholder=label('archive_service_placeholder'); ['from','to'].forEach(id=>{byId(id).placeholder=label('archive_date_placeholder');byId(id).title=label('archive_date_placeholder');}); }
  function buildParams(reset){const params=new URLSearchParams();['q','service','category','importance','impact_level','relevance','source'].forEach(id=>{const value=byId(id).value.trim();if(value)params.set(id,value);});if(byId('from').value)params.set('analyzed_after',byId('from').value+'T00:00:00Z');if(byId('to').value)params.set('analyzed_before',byId('to').value+'T23:59:59.999999Z');params.set('limit','25');if(!reset&&state.cursor)params.set('cursor',state.cursor);return params;}
  function viewParams() {
    const params = new URLSearchParams();
    filterIds.forEach(id => { if (byId(id).value.trim()) params.set(id, byId(id).value.trim()); });
    const language = new URLSearchParams(location.search).get('lang');
    if (language) params.set('lang', language);
    return params;
  }
  function browserUrl() { const query = viewParams().toString(); return '/archive' + (query ? '?' + query : ''); }
  function detailUrl(id) { const query = viewParams().toString(); return '/archive/' + encodeURIComponent(id) + (query ? '?' + query : ''); }
  function restoreFilters() {
    const params = new URLSearchParams(location.search);
    filterIds.forEach(id => { byId(id).value = params.get(id) || ''; });
    const expanded = filterIds.slice(2).some(id => byId(id).value);
    byId('advanced-filters').hidden = !expanded;
    byId('filter-toggle').setAttribute('aria-expanded', String(expanded));
    renderFilterChips();
  }
  function renderFilterChips() {
    const container = byId('active-filters'); container.replaceChildren();
    filterIds.forEach(id => {
      const field = byId(id); if (!field.value.trim()) return;
      const name = document.querySelector('label[for="' + id + '"] > span').textContent;
      const value = field.tagName === 'SELECT' ? field.selectedOptions[0].textContent : field.value.trim();
      const button = el('button', 'filter-chip', name + ': ' + value); button.type = 'button';
      button.append(uiIcon('x')); button.title = label('archive_remove_filter') + ': ' + name;
      button.setAttribute('aria-label', button.title);
      button.addEventListener('click', () => { field.value = ''; submitFilters(); }); container.append(button);
    });
  }
  function notice(error, retry) {
    const key = error.status === 401 || error.status === 403 ? 'archive_access_error'
      : error.status === 404 ? 'archive_not_found' : 'archive_error';
    byId('notice-text').textContent = label(key); byId('archive-notice').hidden = false;
    byId('notice-retry').onclick = retry;
  }
  async function api(path, signal) {
    const response = await fetch(path, {signal, credentials:'same-origin', headers:{'Accept':'application/json'}});
    if (!response.ok) { const error = new Error(String(response.status)); error.status = response.status; throw error; }
    return response.json();
  }
  function renderRow(item) {
    const row = el('li','row'); const main = el('div','row-main');
    const link = el('a','row-title',item.headline || item.title); link.href = detailUrl(item.archive_id);
    const facts = [label('archive_category_' + item.update_category), label('relevance_' + item.relevance)];
    if (item.affected_resource_count) facts.push(label('archive_affected') + ' ' + item.affected_resource_count.toLocaleString());
    if (item.action_item_count) facts.push(label('section_actions') + ' ' + item.action_item_count);
    main.append(link, el('div','summary',item.one_line_summary), el('span','row-category',facts.join(' · ')));
    const date = el('time','row-date',localTime(item.analyzed_at)); date.dateTime = item.analyzed_at;
    row.append(main, date, el('div','source',(item.azure_services || []).join(', ') || '-'));
    [['col_importance',item.importance],['col_impact',item.impact_level]].forEach(([key,value]) => {
      const metric = el('div','metric'); metric.append(el('span','metric-label',label(key)),badge(value));
      metric.setAttribute('aria-label',label(key) + ': ' + levelText(value)); row.append(metric);
    });
    return row;
  }
  function showListState(key, loading = false) {
    const container = byId('list-state'); container.replaceChildren(); container.hidden = !key;
    if (!key) return;
    if (loading) {
      const lines = el('div','loading-lines'); lines.setAttribute('aria-hidden','true');
      for (let index = 0; index < 3; index += 1) lines.append(el('span',''));
      container.append(lines);
    } else {
      container.append(uiIcon('search'),el('p','',label(key)));
      if (filterIds.some(id => byId(id).value)) {
        const reset = el('button','command secondary',label('archive_reset')); reset.type = 'button';
        reset.addEventListener('click', () => byId('filters').reset()); container.append(reset);
      }
    }
  }
  async function load(reset) {
    if (state.loading && !reset) return;
    state.listAbort?.abort(); const controller = new AbortController(); state.listAbort = controller;
    const request = ++state.listRequest; state.loading = true;
    byId('archive-notice').hidden = true; setStatus('archive_loading');
    byId('results').setAttribute('aria-busy','true'); byId('more').disabled = true;
    if (reset) { state.cursor = ''; byId('results').replaceChildren();
      byId('more').hidden = true; showListState('archive_loading', true); }
    try {
      const page = await api('/api/archive/analyses?' + buildParams(reset), controller.signal);
      if (request !== state.listRequest) return;
      page.items.forEach(item => byId('results').append(renderRow(item)));
      state.cursor = page.next_cursor || '';
      byId('more').hidden = !page.has_more;
      const count = byId('results').children.length;
      byId('status').textContent = label('archive_loaded_count').replace('{count}',String(count));
      showListState(count ? '' : page.has_more ? 'archive_scan_more' : 'archive_empty');
    } catch (error) {
      if (error.name === 'AbortError' || request !== state.listRequest) return;
      showListState(''); setStatus(''); notice(error, () => load(reset));
    } finally {
      if (request === state.listRequest) { state.loading = false; byId('more').disabled = false;
        byId('results').setAttribute('aria-busy','false'); }
    }
  }
  function submitFilters() {
    byId('to').setCustomValidity('');
    if (byId('from').value && byId('to').value && byId('from').value > byId('to').value) {
      byId('to').setCustomValidity(label('archive_date_error')); byId('to').reportValidity(); return;
    }
    history.pushState({},'',browserUrl()); renderFilterChips(); load(true);
  }
  byId('filters').addEventListener('submit',event=>{event.preventDefault();submitFilters();});
  ['from','to'].forEach(id => byId(id).addEventListener('input', () => byId('to').setCustomValidity('')));
  byId('filters').addEventListener('reset',()=>setTimeout(()=>{
    byId('to').setCustomValidity(''); byId('advanced-filters').hidden = true;
    byId('filter-toggle').setAttribute('aria-expanded','false'); submitFilters();
  },0));
  byId('filter-toggle').addEventListener('click',()=>{
    const expanded = byId('advanced-filters').hidden; byId('advanced-filters').hidden = !expanded;
    byId('filter-toggle').setAttribute('aria-expanded',String(expanded));
  });
  byId('more').addEventListener('click',()=>load(false));
  window.addEventListener('popstate',()=>{ restoreFilters(); load(true); });
  applyLabels(); decorateIcons(); restoreFilters(); load(true);
