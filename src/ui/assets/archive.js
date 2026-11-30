'use strict';
  const L = __LABELS__;
  const byId = id => document.getElementById(id);
  const filterIds = ['q','service','category','importance','impact_level','relevance','source','from','to'];
  const state = { cursor:'', loading:false, listRequest:0, detailRequest:0, listAbort:null,
    detailAbort:null, listKey:null, returnId:'', scroll:0 };
  function el(tag, className, value) { const node=document.createElement(tag); if(className) node.className=className; if(value!==undefined&&value!==null) node.textContent=String(value); return node; }
  function label(key) { return L[key] || key; }
  function localTime(value) { if(!value) return '-'; const date=new Date(value); return Number.isNaN(date.valueOf()) ? value : date.toLocaleString(document.documentElement.lang||undefined,{dateStyle:'medium',timeStyle:'short'}); }
  function badge(value) { return el('span','badge '+(value||''),value ? label('level_'+value) : '-'); }
  function levelText(value) { return value ? label('level_'+value) : '-'; }
  function relevanceText(value) { return value ? label('relevance_'+value) : '-'; }
  function sourceText(value) { const keys={scheduled_digest:'archive_source_scheduled',admin_run:'archive_source_admin',api_orchestrate:'archive_source_orchestrate',api_analyze:'archive_source_analyze',api_batch:'archive_source_batch',mcp:'archive_source_mcp'};return label(keys[value]||value); }
  function safeLink(raw, text) { try { const url=new URL(raw,location.origin); const host=url.hostname.toLowerCase(); const allowed=url.origin===location.origin || (url.protocol==='https:' && ['microsoft.com','azure.com','github.com','azureweekly.info'].some(domain=>host===domain||host.endsWith('.'+domain))); if(!allowed) return el('span','',text); const link=el('a','',text); link.href=url.href; if(url.origin!==location.origin){link.target='_blank';link.rel='noopener noreferrer';} return link; } catch (_) { return el('span','',text); } }
  function setStatus(key) { byId('status').textContent=key ? label(key) : ''; }
  function applyLabels() { document.querySelectorAll('[data-i18n]').forEach(node=>{node.textContent=label(node.dataset.i18n);}); byId('q').placeholder=label('archive_search_placeholder'); byId('service').placeholder=label('archive_service_placeholder'); ['from','to'].forEach(id=>{byId(id).placeholder=label('archive_date_placeholder');byId(id).title=label('archive_date_placeholder');}); }
  function appendMeta(parent,key,value){const span=el('span','');span.append(el('strong','',label(key)+': '),document.createTextNode(value||'-'));parent.append(span);}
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
    const link = el('a','row-title',item.title); link.href = detailUrl(item.archive_id);
    link.dataset.archiveId = item.archive_id;
    link.addEventListener('click', event => {
      if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
      event.preventDefault(); openDetail(item.archive_id, true);
    });
    main.append(link, el('div','summary',item.one_line_summary),
      el('span','row-category',label('archive_category_' + item.update_category)));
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
    if (reset) { state.cursor = ''; state.listKey = null; byId('results').replaceChildren();
      byId('more').hidden = true; showListState('archive_loading', true); }
    try {
      const page = await api('/api/archive/analyses?' + buildParams(reset), controller.signal);
      if (request !== state.listRequest) return;
      page.items.forEach(item => byId('results').append(renderRow(item)));
      state.cursor = page.next_cursor || ''; state.listKey = browserUrl();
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
    history.pushState({},'',browserUrl()); state.returnId = ''; state.scroll = 0;
    renderFilterChips(); load(true);
  }
  function appendInlineMarkdown(parent,raw){const value=String(raw||'');const pattern=/(\*\*([^*]+)\*\*|`([^`\n]+)`|\[([^\]]+)\]\(([^)\s]+)\))/g;let cursor=0;let match;while((match=pattern.exec(value))!==null){if(match.index>cursor)parent.append(document.createTextNode(value.slice(cursor,match.index)));if(match[2]!==undefined)parent.append(el('strong','',match[2]));else if(match[3]!==undefined)parent.append(el('code','inline-code',match[3]));else parent.append(safeLink(match[5],match[4]));cursor=pattern.lastIndex;}if(cursor<value.length)parent.append(document.createTextNode(value.slice(cursor)));}
  function renderMarkdown(raw){const root=el('div','prose markdown');const lines=String(raw||'').replace(/\r\n?/g,'\n').split('\n');let paragraph=[];let list=null;let listTag='';let quote=[];let fenced=false;let codeLines=[];function flushParagraph(){if(!paragraph.length)return;const node=el('p','');appendInlineMarkdown(node,paragraph.join(' '));root.append(node);paragraph=[];}function flushList(){if(list)root.append(list);list=null;listTag='';}function flushQuote(){if(!quote.length)return;const node=el('blockquote','');appendInlineMarkdown(node,quote.join('\n'));root.append(node);quote=[];}function flushAll(){flushParagraph();flushList();flushQuote();}lines.forEach(line=>{if(fenced){if(/^\s*```/.test(line)){const pre=el('pre','');pre.append(el('code','',codeLines.join('\n')));root.append(pre);fenced=false;codeLines=[];}else codeLines.push(line);return;}if(/^\s*```/.test(line)){flushAll();fenced=true;return;}if(!line.trim()){flushAll();return;}const heading=line.match(/^(#{1,4})\s+(.+)$/);if(heading){flushAll();const node=el('h'+String(Math.min(6,heading[1].length+2)),'');appendInlineMarkdown(node,heading[2]);root.append(node);return;}if(/^\s*(---+|___+|\*\*\*+)\s*$/.test(line)){flushAll();root.append(el('hr',''));return;}const quoted=line.match(/^\s*>\s?(.*)$/);if(quoted){flushParagraph();flushList();quote.push(quoted[1]);return;}const unordered=line.match(/^\s*[-+*]\s+(.+)$/);const ordered=line.match(/^\s*(\d+)[.)]\s+(.+)$/);if(unordered||ordered){flushParagraph();flushQuote();const tag=ordered?'ol':'ul';if(list&&listTag!==tag)flushList();if(!list){list=el(tag,'');listTag=tag;if(ordered)list.start=Number(ordered[1]);}const item=el('li','');appendInlineMarkdown(item,ordered?ordered[2]:unordered[1]);list.append(item);return;}flushList();flushQuote();paragraph.push(line.trim());});if(fenced){const pre=el('pre','');pre.append(el('code','',codeLines.join('\n')));root.append(pre);}flushAll();return root;}
  function appendSection(title,content,className = '') {
    if (!content.textContent.trim()) return null;
    const block = el('section','detail-section' + (className ? ' ' + className : ''));
    block.append(el('h2','',title),content);
    byId('detail-body').append(block);
    return block;
  }
  function section(title,value,className = '') {
    const content = Array.isArray(value) ? el('ul','stack') : renderMarkdown(value);
    if (Array.isArray(value)) value.forEach(item => {
      if (typeof item !== 'string') return;
      const entry = el('li','');
      appendInlineMarkdown(entry,item);
      if (entry.textContent.trim()) content.append(entry);
    });
    return appendSection(title,content,className);
  }
  function renderFacts(result){const block=el('section','detail-section detail-facts');block.append(el('h2','',label('quick_decision')));const facts=el('dl','facts');[['col_importance',levelText(result.importance)],['col_impact',levelText(result.impact_level)],['relevance',relevanceText(result.relevance)]].forEach(([key,value])=>{const fact=el('div','fact');fact.append(el('dt','',label(key)),el('dd','',value));facts.append(fact);});block.append(facts);byId('detail-body').append(block);}
  function renderImpact(result) {
    const details = result.impact_details || {};
    const facts = el('dl','facts');
    [['cost_impact','cost'],['security_impact','security'],['performance_impact','performance'],['operational_impact','operational']].forEach(([field,key]) => {
      const value = details[field];
      if (!value || !value.trim()) return;
      const fact = el('div','fact');
      fact.append(el('dt','',label(key)),el('dd','',value));
      facts.append(fact);
    });
    const content = el('div','detail-impact');
    if (facts.childElementCount) content.append(facts);
    else if (result.impact_summary) content.append(renderMarkdown(result.impact_summary));
    return content;
  }
  function renderEnvironment(result) {
    const content = renderMarkdown(result.relevance_evidence);
    const resources = result.affected_resources || [];
    if (resources.length) {
      content.append(el('p','resource-caption',label('affected_resources') + ' (' + resources.length + ')'));
      const list = el('ul','stack resource-list');
      resources.forEach(resource => {
        const entry = el('li','resource-entry');
        entry.append(el('strong','',resource.name || label('unknown_scope')));
        const scope = [resource.type,resource.resourceGroup,resource.subscription || resource.subscriptionId]
          .filter(Boolean).join(' · ');
        if (scope) entry.append(el('div','meta',scope));
        if (resource.reason) entry.append(renderMarkdown(resource.reason));
        list.append(entry);
      });
      content.append(list);
    }
    return appendSection(label('relevance_evidence'),content,'detail-environment');
  }
  function renderActions(actions) {
    if (!actions || !actions.length) return;
    const names = {urgency:'urgency',why:'why',target_resources:'target',procedure:'procedure',
      estimated_time:'estimated',deadline:'deadline',risk_if_not_done:'risk_if_not_done',
      precaution:'precaution',rollback:'rollback',verification_status:'verification'};
    const list = el('ol','stack action-list');
    actions.forEach(action => {
      const entry = el('li','action-entry'); entry.append(el('strong','',action.task || ''));
      Object.keys(names).forEach(key => {
        let value = action[key];
        if (!value || (Array.isArray(value) && !value.length)) return;
        if (key === 'verification_status') value = label('verify_' + value);
        if (key === 'urgency') value = levelText(value);
        if (['why','procedure','risk_if_not_done','precaution','rollback'].includes(key)) {
          entry.append(el('div','meta',label(names[key])),renderMarkdown(value));
        } else entry.append(el('div','meta',label(names[key]) + ': ' +
          (Array.isArray(value) ? value.join(', ') : value)));
      });
      if (action.cli_command) entry.append(el('code','',action.cli_command));
      for (const finding of action.verification_notes || []) {
        if (finding.trim()) entry.append(el('p','prose',finding));
      }
      if (action.reference_url) entry.append(safeLink(action.reference_url,label('action_reference')));
      if (entry.textContent.trim()) list.append(entry);
    });
    appendSection(label('action_items'),list,'detail-actions');
  }
  function placeReportNotes(result,overview) {
    const root = byId('detail-body');
    const candidates = Array.from(root.querySelectorAll('.detail-section p,.detail-section li,.detail-impact dd'))
      .filter(node => !node.closest('blockquote,.reference-note,pre,code') &&
        !node.classList.contains('resource-caption') && !node.classList.contains('resource-entry') &&
        node.textContent.trim());
    const tails = new Map();
    function insert(anchor,note) {
      if (tails.has(anchor)) tails.get(anchor).after(note);
      else if (['LI','DD'].includes(anchor.tagName)) anchor.append(note);
      else anchor.after(note);
      tails.set(anchor,note);
    }
    const termMatch = (text,term) => {
      const source = text.toLowerCase(), needle = term.toLowerCase();
      let index = source.indexOf(needle);
      while (index >= 0) {
        if (!/[a-z0-9]/.test(source[index-1] || '') &&
            !/[a-z0-9]/.test(source[index+needle.length] || '')) return true;
        index = source.indexOf(needle,index+1);
      }
      return false;
    };
    const paragraphs = candidates.map(node => ({node,text:node.textContent.trim(),
      urls:Array.from(node.querySelectorAll('a[href]'),link => link.href.split('#')[0])}));
    for (const concept of root.querySelectorAll('blockquote')) {
      const term = concept.querySelector('strong')?.textContent.trim();
      if (!term || !concept.textContent.trim().startsWith(term)) continue;
      const aliases = [term,term.split(/[（(]/)[0].trim()].filter(value => value.length >= 2);
      const target = paragraphs.find(paragraph => aliases.some(alias => termMatch(paragraph.text,alias)));
      if (target) insert(target.node,concept);
    }
    const ignored = new Set(result.annotation_common_words || []);
    const words = text => new Set((text.toLowerCase().match(/[\p{L}\p{N}]+(?:[.-][\p{L}\p{N}]+)*/gu) || [])
      .filter(word => word.length > 1 && !ignored.has(word)));
    for (const doc of result.reference_docs || []) {
      const note = el('aside','reference-note'); note.setAttribute('role','note');
      const title = el('p',''); title.append(safeLink(doc.url || '',doc.title || label('reference_docs')));
      note.append(title);
      if (doc.description) note.append(el('p','',doc.description));
      if (doc.related_content && doc.related_content !== doc.description) {
        note.append(el('p','',label('doc_context') + ': ' + doc.related_content));
      }
      let best = null, bestScore = 0;
      for (const paragraph of paragraphs) {
        let score = doc.url && paragraph.urls.includes(doc.url.split('#')[0]) ? 100 : 0;
        const tokens = words(paragraph.text);
        for (const [key,weight] of [['related_content',2],['title',1]]) {
          const phrase = (doc[key] || '').trim(), terms = words(phrase);
          const shared = Array.from(terms).filter(term => tokens.has(term)).length;
          if (shared >= 2 && shared / terms.size >= 0.4) score = Math.max(score,weight*(shared+shared/terms.size));
          if (phrase.length >= 8 && paragraph.text.toLowerCase().includes(phrase.toLowerCase())) score = Math.max(score,weight*20);
          if (/^[A-Z][A-Z0-9.-]{1,9}$/.test(phrase) && termMatch(paragraph.text,phrase)) score = Math.max(score,10);
        }
        if (score > bestScore) { bestScore = score; best = paragraph.node; }
      }
      if (best) insert(best,note);
      else if (overview) overview.querySelector('.markdown').append(note);
      else {
        const content = el('div','prose markdown'); content.append(note);
        overview = appendSection(label('analysis_summary'),content,'detail-overview');
        root.querySelector('.detail-facts').after(overview);
      }
    }
  }
  function renderDetail(documentData) {
    if (!documentData.presentation) throw new Error('Report presentation is unavailable.');
    const update = documentData.update, result = {...documentData.result,...documentData.presentation};
    byId('detail-title').textContent = update.title;
    byId('detail-meta').replaceChildren();
    appendMeta(byId('detail-meta'),'archive_analyzed_at',localTime(documentData.analyzed_at));
    appendMeta(byId('detail-meta'),'published_date',localTime(update.published_date));
    appendMeta(byId('detail-meta'),'archive_source',sourceText(documentData.source));
    byId('detail-meta').append(safeLink(update.link,label('archive_original_update')));
    byId('detail-body').replaceChildren();
    const summary = String(result.one_line_summary || '').trim().replace(/\s+/g,' ');
    if (summary) byId('detail-body').append(el('p','detail-lead',summary));
    renderFacts(result);
    const analysis = renderMarkdown(result.relevance_reason);
    analysis.querySelectorAll('h3,h4,h5,h6').forEach(heading => heading.remove());
    const impact = renderImpact(result);
    if (result.impact_in_overview && impact.textContent.trim()) analysis.append(impact);
    const overview = appendSection(label('analysis_summary'),analysis,'detail-overview');
    renderEnvironment(result);
    if (!result.impact_in_overview) appendSection(label('impact_analysis'),impact,'detail-impact-section');
    renderActions(result.action_items);
    section(label('additional_checks'),result.additional_checks);
    placeReportNotes(result,overview);
    for (const block of byId('detail-body').querySelectorAll('.detail-section')) {
      const content = Array.from(block.children).filter(node => node.tagName !== 'H2');
      if (!content.some(node => node.textContent.trim())) block.remove();
    }
  }
  function buildOutline() {
    byId('detail-outline').replaceChildren();
    byId('detail-body').querySelectorAll('.detail-section').forEach((section, index) => {
      section.id = 'report-section-' + index;
      const link = el('a','',section.querySelector('h2').textContent); link.href = '#' + section.id;
      link.addEventListener('click', event => {
        if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault(); history.replaceState(history.state, '', link.href);
        section.scrollIntoView({block:'start'});
      });
      byId('detail-outline').append(link);
    });
  }
  async function openDetail(id, push) {
    state.detailAbort?.abort(); const controller = new AbortController(); state.detailAbort = controller;
    const request = ++state.detailRequest;
    if (push) { state.scroll = window.scrollY; state.returnId = id;
      history.pushState({fromList:true},'',detailUrl(id)); }
    byId('main-content').classList.add('detail-view');
    byId('archive-notice').hidden = true; byId('browser').hidden = true; byId('detail').hidden = false;
    byId('detail').setAttribute('aria-busy','true'); byId('copy-link').disabled = true;
    byId('copy-status').textContent = ''; byId('detail-title').textContent = label('archive_loading');
    byId('detail-meta').replaceChildren(); byId('detail-body').replaceChildren(); byId('detail-outline').replaceChildren();
    try {
      const data = await api('/api/archive/analyses/' + encodeURIComponent(id) + '?view=report', controller.signal);
      if (request !== state.detailRequest) return;
      renderDetail(data); buildOutline();
      byId('copy-link').disabled = false;
      byId('detail-title').tabIndex = -1; byId('detail-title').focus({preventScroll:true});
      const section = /^#report-section-\d+$/.test(location.hash) ? byId(location.hash.slice(1)) : null;
      if (section) section.scrollIntoView({block:'start'}); else window.scrollTo(0,0);
    } catch (error) {
      if (error.name === 'AbortError' || request !== state.detailRequest) return;
      byId('detail-title').textContent = label('archive_not_found'); notice(error, () => openDetail(id,false));
    } finally { if (request === state.detailRequest) byId('detail').setAttribute('aria-busy','false'); }
  }
  async function showBrowser(push) {
    if (push && history.state?.fromList) { history.back(); return; }
    if (push) history.replaceState({},'',browserUrl());
    state.detailAbort?.abort(); state.detailRequest += 1;
    byId('main-content').classList.remove('detail-view');
    byId('detail').hidden = true; byId('browser').hidden = false; byId('archive-notice').hidden = true;
    restoreFilters();
    if (state.listKey !== browserUrl()) await load(true);
    requestAnimationFrame(() => {
      window.scrollTo(0,state.scroll);
      const link = Array.from(document.querySelectorAll('[data-archive-id]')).find(node => node.dataset.archiveId === state.returnId);
      if (link) link.focus({preventScroll:true});
    });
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
  byId('back').addEventListener('click',()=>showBrowser(true));
  byId('copy-link').addEventListener('click',async()=>{
    try { await navigator.clipboard.writeText(location.origin + location.pathname);
      byId('copy-status').textContent = label('archive_copied'); }
    catch (_) { byId('copy-status').textContent = label('archive_copy_error'); }
  });
  window.addEventListener('popstate',()=>{
    restoreFilters(); const id=location.pathname.split('/').filter(Boolean)[1];
    if(id)openDetail(id,false);else showBrowser(false);
  });
  applyLabels(); decorateIcons(); restoreFilters();
  const initialId=location.pathname.split('/').filter(Boolean)[1];
  if(initialId)openDetail(initialId,false);else load(true);
