/* Terminal skin (fork: pale-tithe). Spec: docs/pale-tithe/terminal-skin.md.
 *
 * Three panels: file tree | open file | log + prompt, and a tmux-style status
 * bar. Loaded after the page's main script; does nothing unless
 * <html data-skin="terminal"> on the desktop (TV) view.
 *
 * It reuses the page instead of re-implementing it:
 *  - the log is the stock #text-scroll / #text-content, moved into the right
 *    panel, so typing, TTS bars and Auto Narrate keep working unchanged;
 *  - globals from the main script: _playerData, _currentTurnOrder, _phoneLive,
 *    _authHeaders, _toggleReady, _wikiLabel, the TTS voice helpers;
 *  - window._termHook(payload) is called by the SSE handler after the stock
 *    handling of every payload.
 */
(function () {
  'use strict';
  const rootEl = document.documentElement;
  if (rootEl.getAttribute('data-skin') !== 'terminal') return;
  if (document.body.classList.contains('input-only')) return;

  // ── helpers ────────────────────────────────────────────────────────────
  const $ = id => document.getElementById(id);
  const esc = s => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const store = {
    get(k, d) { try { const v = localStorage.getItem(k); return v == null ? d : v; } catch (_) { return d; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
    json(k, d) { try { const v = JSON.parse(localStorage.getItem(k)); return v == null ? d : v; } catch (_) { return d; } },
  };
  const auth = () => (typeof _authHeaders === 'function' ? _authHeaders() : { 'Content-Type': 'application/json' });
  const players = () => (typeof _playerData === 'object' && _playerData) ? _playerData : {};
  const natCmp = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' });
  const slug = s => String(s || '').toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '')
    .replace(/[’']/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
  const hasTts = () => typeof _TTS_AVAILABLE !== 'undefined' && !!_TTS_AVAILABLE;
  const firstName = n => String(n || '').split(/\s+/)[0];
  // The player at this table: the first character with real numbers (stub cards have no HP).
  const leadPlayer = () => {
    const ps = players();
    return Object.keys(ps).find(k => ps[k] && ps[k].hp && ps[k].hp.max) || Object.keys(ps)[0] || null;
  };

  // ── state ──────────────────────────────────────────────────────────────
  const T = {
    campaign: 'campaign',
    wt: null, quests: null, factions: null,
    maps: null,                     // /journal/maps list
    mapByPath: {},                  // tree path → map entry
    tree: null, rows: [],
    open: ({ top: 'party', 'quests.md': 'party' })[store.get('term-open', 'party')] || store.get('term-open', 'party'),
    cache: {},                      // path → markdown text
    scroll: {},                     // path → scrollTop
    openDirs: new Set(store.json('term-open-dirs', null) || ['characters', 'maps']),
    dirsStored: !!store.json('term-open-dirs', null),
    cursor: 0,
    rowSel: 0,
    history: store.json('term-history', []),
    hIdx: -1, draft: '',
    lastPane: 'tree',
    questsDoneOpen: store.get('term-quests-done', '0') === '1',
    playerKeys: '',
  };
  if (typeof _phoneLive === 'object' && _phoneLive) {
    T.wt = _phoneLive.wt || null;
    T.quests = _phoneLive.quests || null;
    T.factions = _phoneLive.factions || null;
  }

  // ── DOM ────────────────────────────────────────────────────────────────
  const root = document.createElement('div');
  root.id = 'term-root';
  root.innerHTML = `
    <aside id="term-tree" class="term-pane" tabindex="0" aria-label="Files">
      <div class="term-title" id="term-tree-title">~/campaign</div>
      <div class="term-body" id="term-tree-body"></div>
    </aside>
    <main id="term-view" class="term-pane" tabindex="0" aria-label="Open file">
      <div class="term-title" id="term-view-title">party</div>
      <div class="term-body" id="term-view-body"></div>
    </main>
    <section id="term-right" class="term-pane" aria-label="Log and prompt">
      <div class="term-title">log</div>
      <div id="term-log-host"></div>
      <div id="term-wait" hidden></div>
      <div id="term-msg" hidden></div>
      <div id="term-input-row">
        <label id="term-prompt" for="term-input"></label>
        <textarea id="term-input" rows="1" spellcheck="false" autocomplete="off"
                  aria-label="Say or do something, or a /command"></textarea>
      </div>
    </section>`;
  const statusEl = document.createElement('div');
  statusEl.id = 'term-status';
  document.body.appendChild(root);
  document.body.appendChild(statusEl);

  const treeBody = $('term-tree-body');
  const viewBody = $('term-view-body');
  const viewTitle = $('term-view-title');
  const input = $('term-input');
  const waitEl = $('term-wait');
  const msgEl = $('term-msg');
  const logHost = $('term-log-host');
  const logScroll = $('text-scroll');
  const logContent = $('text-content');
  const pill = $('new-content-pill');
  if (logScroll) { logHost.appendChild(logScroll); logScroll.tabIndex = 0; }
  if (pill) logHost.appendChild(pill);
  const panes = { tree: $('term-tree'), view: $('term-view'), log: logScroll };

  // ── tree ───────────────────────────────────────────────────────────────
  const KIND = { 'notes.md': 'md', 'factions.md': 'md', 'events.log': 'log', 'prices.md': 'md', 'settings': 'settings' };
  const SRC = { 'notes.md': '/journal', 'events.log': '/journal/events', 'prices.md': '/journal/shops' };

  function charFiles() {
    return Object.keys(players()).map(n => ({ type: 'file', name: slug(n) + '.md', path: 'characters/' + slug(n) + '.md', kind: 'char', player: n }));
  }
  function sortDir(d) {
    d.children.sort((a, b) => (a.type === b.type ? natCmp(a.name, b.name) : (a.type === 'dir' ? -1 : 1)));
    d.children.forEach(c => { if (c.type === 'dir') sortDir(c); });
  }
  function buildTree() {
    const top = { type: 'dir', name: '', path: '', children: [] };
    top.children.push({ type: 'file', name: 'party', path: 'party', kind: 'party' });
    top.children.push({ type: 'dir', name: 'characters', path: 'characters', children: charFiles() });
    Object.keys(KIND).forEach(n => top.children.push({ type: 'file', name: n, path: n, kind: KIND[n] }));
    const maps = { type: 'dir', name: 'maps', path: 'maps', children: [] };
    T.mapByPath = {};
    (T.maps || []).forEach(m => {
      const parts = m.path.split('/');
      const rel = parts[0] === 'maps' ? parts.slice(1) : [parts[parts.length - 1]];
      let dir = maps;
      for (let i = 0; i < rel.length - 1; i++) {
        let d = dir.children.find(c => c.type === 'dir' && c.name === rel[i]);
        if (!d) { d = { type: 'dir', name: rel[i], path: dir.path + '/' + rel[i], children: [] }; dir.children.push(d); }
        dir = d;
      }
      const path = 'maps/' + rel.join('/');
      T.mapByPath[path] = m;
      dir.children.push({ type: 'file', name: rel[rel.length - 1], path, kind: 'map', map: m });
    });
    sortDir(maps);
    top.children.push(maps);
    T.tree = top;
    return top;
  }
  function findNode(path, dir) {
    dir = dir || T.tree;
    for (const c of dir.children) {
      if (c.path === path) return c;
      if (c.type === 'dir' && path.startsWith(c.path + '/')) { const f = findNode(path, c); if (f) return f; }
    }
    return null;
  }
  function allNodes(dir, out) {
    out = out || [];
    (dir || T.tree).children.forEach(c => { out.push(c); if (c.type === 'dir') allNodes(c, out); });
    return out;
  }
  function saveDirs() { store.set('term-open-dirs', JSON.stringify([...T.openDirs])); T.dirsStored = true; }
  function revealPath(path) {
    const parts = path.split('/');
    for (let i = 1; i < parts.length; i++) T.openDirs.add(parts.slice(0, i).join('/'));
  }

  function renderTree() {
    if (!T.tree) buildTree();
    const rows = [];
    const walk = (dir, pre) => {
      dir.children.forEach((n, i) => {
        const last = i === dir.children.length - 1;
        const open = n.type === 'dir' && T.openDirs.has(n.path);
        rows.push({ node: n, pre: pre + (last ? '└─ ' : '├─ '), open });
        if (open) walk(n, pre + (last ? '   ' : '│  '));
      });
    };
    walk(T.tree, '');
    T.rows = rows;
    if (T.cursor >= rows.length) T.cursor = rows.length - 1;
    if (T.cursor < 0) T.cursor = 0;
    treeBody.innerHTML = rows.map((r, i) => {
      const n = r.node;
      const kind = n.type === 'dir' ? 'dir' : n.kind;
      const cls = ['tn', i === T.cursor ? 'cur' : '', n.path === T.open ? 'open' : ''].filter(Boolean).join(' ');
      const name = n.type === 'dir' ? n.name + '/' : n.name;
      const fold = n.type === 'dir' && !r.open ? ` <span class="tn-fold">[+${countFiles(n)}]</span>` : '';
      return `<div class="${cls}" data-i="${i}" title="${esc(n.path)}"><span class="tn-pre">${esc(r.pre)}</span><span class="tn-name k-${kind}">${esc(name)}</span>${fold}</div>`;
    }).join('');
  }
  function countFiles(dir) { return allNodes(dir).filter(n => n.type === 'file').length; }
  function cursorIntoView() {
    const el = treeBody.querySelector('.tn.cur');
    if (el) el.scrollIntoView({ block: 'nearest' });
  }
  function setCursor(i) {
    T.cursor = Math.max(0, Math.min(T.rows.length - 1, i));
    treeBody.querySelectorAll('.tn.cur').forEach(e => e.classList.remove('cur'));
    const el = treeBody.querySelector(`.tn[data-i="${T.cursor}"]`);
    if (el) { el.classList.add('cur'); el.scrollIntoView({ block: 'nearest' }); }
  }
  function toggleDir(n, force) {
    const open = force === undefined ? !T.openDirs.has(n.path) : force;
    if (open) T.openDirs.add(n.path); else T.openDirs.delete(n.path);
    saveDirs();
    renderTree();
    cursorIntoView();
  }
  treeBody.addEventListener('click', e => {
    const el = e.target.closest('.tn');
    if (!el) return;
    const r = T.rows[+el.dataset.i];
    if (!r) return;
    T.cursor = +el.dataset.i;
    if (r.node.type === 'dir') toggleDir(r.node);
    else openPath(r.node.path);
  });

  // ── opening files ──────────────────────────────────────────────────────
  function isMapPath(p) { return /^maps\//.test(p || '') && !!T.mapByPath[p]; }
  function kindOf(path) {
    if (path === 'party') return 'party';
    if (path === 'settings') return 'settings';
    if (/^characters\//.test(path)) return 'char';
    if (/^maps\//.test(path)) return 'map';
    if (KIND[path]) return KIND[path] === 'log' ? 'log' : 'md';
    return null;
  }
  function playerForPath(path) {
    const s = path.replace(/^characters\//, '').replace(/\.md$/, '');
    return Object.keys(players()).find(n => slug(n) === s) || null;
  }

  async function openPath(path, opts) {
    opts = opts || {};
    if (!kindOf(path)) path = 'party';
    if (T.open !== path) T.scroll[T.open] = viewBody.scrollTop;
    const changed = T.open !== path;
    T.open = path;
    store.set('term-open', path);
    if (changed) T.rowSel = 0;
    revealPath(path);
    renderTree();
    const idx = T.rows.findIndex(r => r.node.path === path);
    if (idx >= 0) setCursor(idx);
    viewTitle.textContent = path;
    renderStatus();
    await renderView({ mode: changed ? 'restore' : 'keep', anchor: opts.anchor, force: opts.force });
  }

  async function fetchText(url) {
    const res = await fetch(url, { headers: auth(), cache: 'no-store' });
    if (res.status === 404) return '';
    if (!res.ok) throw new Error('HTTP ' + res.status);
    return res.text();
  }
  async function source(path, force) {
    if (!force && T.cache[path] != null) return T.cache[path];
    let url = SRC[path];
    if (/^characters\//.test(path)) {
      const p = playerForPath(path);
      if (!p) throw new Error('no such character');
      url = '/character/' + encodeURIComponent(p);
    }
    const text = await fetchText(url);
    T.cache[path] = text;
    return text;
  }

  // Put HTML in the view; mode: 'restore' (scroll saved for this file),
  // 'keep' (stay where you are), 'bottom'.
  function setView(cls, html, mode, anchor) {
    const prevTop = viewBody.scrollTop;
    const atBottom = viewBody.scrollTop + viewBody.clientHeight >= viewBody.scrollHeight - 30;
    viewBody.className = 'term-body ' + cls;
    viewBody.innerHTML = html;
    if (anchor && gotoAnchor(anchor)) return;
    if (mode === 'bottom' || (mode === 'stick' && atBottom)) viewBody.scrollTop = viewBody.scrollHeight;
    else if (mode === 'restore') viewBody.scrollTop = T.scroll[T.open] || 0;
    else if (mode === 'stick-restore') viewBody.scrollTop = viewBody.scrollHeight;
    else viewBody.scrollTop = prevTop;
  }

  let renderSeq = 0;
  async function renderView(o) {
    o = o || {};
    const seq = ++renderSeq;
    const path = T.open;
    const kind = kindOf(path);
    try {
      if (kind === 'party') return setView('tv-party', partyHtml(), o.mode === 'restore' ? 'restore' : 'keep');
      if (kind === 'settings') return setView('tv-md tv-settings', settingsHtml(), 'keep');
      if (kind === 'map') {
        if (!T.maps) await loadMaps();
        const n = findNode(path);
        if (!n) return openPath('party');
        return renderMap(n, o);
      }
      if (path === 'factions.md') return setView('tv-md', termMd(factionsMd()), o.mode, o.anchor);
      if (kind === 'char') {
        const p = playerForPath(path);
        if (!p) return openPath('party');
        if (T.cache[path] == null) setView('tv-md', statHtml(p) + '<div class="tm-empty">loading…</div>', o.mode);
        const md = await source(path, o.force);
        if (seq !== renderSeq) return;
        return setView('tv-md', statHtml(p) + termMd(md), o.mode, o.anchor);
      }
      // notes.md, events.log, prices.md
      if (T.cache[path] == null) setView('tv-md', '<div class="tm-empty">loading…</div>', 'keep');
      let md = await source(path, o.force);
      if (seq !== renderSeq) return;
      if (!md.trim()) {
        const empty = path === 'prices.md' ? 'No shops visited yet.' : path === 'events.log' ? 'No events logged yet.' : 'Nothing here yet.';
        return setView('tv-md', `<div class="tm-empty">${empty}</div>`, 'keep');
      }
      if (path === 'events.log') {
        md = md.replace(/\r\n/g, '\n').split('\n').map(l =>
          (l.trim() === '' || /^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s|\||>|---|\^)/.test(l)) ? l : '- ' + l.trim()).join('\n');
        const first = o.mode === 'restore' && T.scroll[path] == null;
        return setView('tv-md', termMd(md), first ? 'bottom' : (o.mode === 'restore' ? 'restore' : 'stick'), o.anchor);
      }
      return setView('tv-md', termMd(md), o.mode, o.anchor);
    } catch (e) {
      if (seq === renderSeq) setView('tv-md', `<div class="tm-err">${esc(path)}: ${esc(e.message || e)}</div>`, 'keep');
    }
  }

  // ── markdown, glow-style ───────────────────────────────────────────────
  function resolveWiki(inner) {
    const bar = inner.indexOf('|');
    const ref = (bar >= 0 ? inner.slice(0, bar) : inner).trim();
    const hash = ref.indexOf('#');
    const file = (hash >= 0 ? ref.slice(0, hash) : ref).trim().split('/').pop().replace(/\.md$/i, '').toLowerCase();
    const anchor = hash >= 0 ? ref.slice(hash + 1).trim() : '';
    let path = null;
    if (!file) path = kindOf(T.open) && kindOf(T.open) !== 'map' ? T.open : null;
    else if (/(^|[\s'’])notes$/.test(file) && !/archive/.test(file)) path = 'notes.md';
    else if (file === 'events') path = 'events.log';
    else if (file === 'shops') path = 'prices.md';
    else {
      const p = Object.keys(players()).find(n => slug(n) === slug(file));
      if (p) path = 'characters/' + slug(p) + '.md';
    }
    return path ? { path, anchor } : null;
  }
  function wikiHtml(inner) {
    inner = inner.replace(/\\\|/g, '|');
    const label = typeof _wikiLabel === 'function' ? _wikiLabel(inner) : inner.split('|').pop();
    const t = resolveWiki(inner);
    // Unresolved targets (hidden files) show only their label, never the target.
    if (!t) return `<span class="tm-wl dead">${esc(label)}</span>`;
    return `<a class="tm-wl" href="#" data-path="${esc(t.path)}"${t.anchor ? ` data-anchor="${esc(t.anchor)}"` : ''}>${esc(label)}</a>`;
  }
  function inline(s) {
    const keep = [];
    const stash = h => { keep.push(h); return '\u0000' + (keep.length - 1) + '\u0000'; };
    s = String(s).replace(/\u0000/g, '');
    s = s.replace(/`([^`\n]+)`/g, (_, c) => stash(`<span class="tm-code">${esc(c)}</span>`));
    s = s.replace(/!?\[\[([^\[\]\n]+?)\]\]/g, (_, inner) => stash(wikiHtml(inner)));
    s = s.replace(/\[([^\]\n]+)\]\((https?:\/\/[^)\s]+)\)/g, (_, t, u) =>
      stash(`<a class="tm-link" href="${esc(u)}" target="_blank" rel="noopener">${esc(t)}</a>`));
    s = esc(s)
      .replace(/\*\*([^*\n]+)\*\*/g, '<span class="tm-b">$1</span>')
      .replace(/__([^_\n]+)__/g, '<span class="tm-b">$1</span>')
      .replace(/(^|[\s(“‘\[])\*([^*\n]+)\*/g, '$1<span class="tm-i">$2</span>')
      .replace(/(^|[\s(“‘\[])_([^_\n]+)_/g, '$1<span class="tm-i">$2</span>')
      .replace(/~~([^~\n]+)~~/g, '<s class="tm-s">$1</s>')
      .replace(/==([^=\n]+)==/g, '<mark class="tm-mk">$1</mark>');
    return s.replace(/\u0000(\d+)\u0000/g, (_, n) => keep[+n]);
  }
  function plain(s) {
    return String(s).replace(/!?\[\[([^\[\]\n]+?)\]\]/g, (_, i) => (typeof _wikiLabel === 'function' ? _wikiLabel(i) : i))
      .replace(/[*_`~=]/g, '').trim();
  }
  function termMd(md) {
    let lines = String(md || '').replace(/^﻿/, '').replace(/\r\n?/g, '\n').split('\n');
    if (lines.length && lines[0].trim() === '---') {
      const end = lines.findIndex((l, k) => k > 0 && l.trim() === '---');
      if (end > 0) lines = lines.slice(end + 1);
    }
    const out = [];
    const attr = (bid, extra) => (bid ? ` data-block="${esc(bid)}"` : '') + (extra || '');
    const blk = (cls, html, attrs) => out.push(`<div class="tm-blk ${cls}"${attrs || ''}>${html}</div>`);
    const takeId = l => { const m = /\s\^([A-Za-z0-9-]+)\s*$/.exec(l); return m ? [l.slice(0, m.index), m[1]] : [l, null]; };
    const special = l => /^\s*(#{1,6}\s|[-*+]\s|\d+[.)]\s|>|```)/.test(l) || /^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(l) || /^\s*\|/.test(l);
    const cells = s => s.replace(/^\s*\|/, '').replace(/\|\s*$/, '').split(/\|(?![^\[]*\]\])/).map(c => c.trim());
    let i = 0;
    while (i < lines.length) {
      const raw = lines[i];
      if (/^\s*\^[A-Za-z0-9-]+\s*$/.test(raw)) {           // standalone block id → previous block
        const id = raw.trim().slice(1);
        if (out.length && !/^<div class="tm-blk[^>]*data-block=/.test(out[out.length - 1])) {
          out[out.length - 1] = out[out.length - 1].replace('<div class="tm-blk', `<div data-block="${esc(id)}" class="tm-blk`);
        }
        i++; continue;
      }
      if (/^\s*```/.test(raw)) {
        const buf = []; i++;
        while (i < lines.length && !/^\s*```/.test(lines[i])) buf.push(lines[i++]);
        i++;
        blk('tm-codeblk', `<pre class="tm-pre">${esc(buf.join('\n'))}</pre>`);
        continue;
      }
      const [line, bid] = takeId(raw);
      let m;
      if ((m = /^(#{1,6})\s+(.*)$/.exec(line))) {
        const t = m[2].trim();
        blk(`tm-h tm-h${m[1].length}`, `<span class="tm-hash">${m[1]} </span>${inline(t)}`, attr(bid, ` data-heading="${esc(slug(plain(t)))}"`));
        i++; continue;
      }
      if (/^\s*(-{3,}|\*{3,}|_{3,})\s*$/.test(line)) { blk('tm-hr', ''); i++; continue; }
      if (line.includes('|') && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1]) && lines[i + 1].includes('|')) {
        const head = cells(line);
        const rows = [];
        i += 2;
        while (i < lines.length && lines[i].includes('|') && lines[i].trim()) { rows.push(cells(takeId(lines[i])[0])); i++; }
        const n = Math.max(head.length, ...rows.map(r => r.length));
        const padRow = r => { const a = r.slice(0, n); while (a.length < n) a.push(''); return a; };
        const html = '<table><thead><tr>' + padRow(head).map(h => `<th>${inline(h)}</th>`).join('') + '</tr></thead><tbody>'
          + rows.map(r => '<tr>' + padRow(r).map(c => `<td>${inline(c)}</td>`).join('') + '</tr>').join('') + '</tbody></table>';
        blk('tm-table', html, attr(bid));
        continue;
      }
      if ((m = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(line))) {
        const lvl = Math.min(6, Math.floor(m[1].replace(/\t/g, '    ').length / 2));
        let marker = /\d/.test(m[2]) ? m[2] : '•';
        let text = m[3];
        const task = /^\[( |x|X)\]\s+/.exec(text);
        if (task) { marker = task[1] === ' ' ? '☐' : '☑'; text = text.slice(task[0].length); }
        blk('tm-li', `<span class="tm-mark">${esc(marker)}</span> ${inline(text)}`, attr(bid, ` style="--lvl:${lvl}"`));
        i++; continue;
      }
      if (/^\s*>/.test(line)) {
        const q = [];
        let qid = bid;
        while (i < lines.length && /^\s*>/.test(lines[i])) {
          const [l2, b2] = takeId(lines[i]);
          if (b2) qid = b2;
          q.push(l2.replace(/^\s*>\s?/, ''));
          i++;
        }
        const html = q.map(l => {
          const c = /^\[!(\w+)\][+-]?\s*(.*)$/.exec(l);
          return c ? `<span class="tm-callout">${esc(c[1].toUpperCase())}</span> ${inline(c[2])}` : inline(l);
        }).join('<br>');
        blk('tm-quote', html, attr(qid));
        continue;
      }
      if (!line.trim()) { i++; continue; }
      const para = [[line, bid]];
      i++;
      while (i < lines.length && lines[i].trim() && !special(lines[i]) && !/^\s*\^[A-Za-z0-9-]+\s*$/.test(lines[i])) {
        para.push(takeId(lines[i])); i++;
      }
      const pid = para.map(p => p[1]).filter(Boolean).pop();
      blk('tm-p', para.map(p => inline(p[0])).join('<br>'), attr(pid));
    }
    return out.join('\n') || '<div class="tm-empty">(empty)</div>';
  }
  function gotoAnchor(anchor) {
    if (!anchor) return false;
    let el = null;
    if (anchor.startsWith('^')) {
      el = viewBody.querySelector(`[data-block="${CSS.escape(anchor.slice(1))}"]`);
    } else {
      const want = slug(anchor);
      el = [...viewBody.querySelectorAll('[data-heading]')].find(h => h.dataset.heading === want);
    }
    if (!el) return false;
    viewBody.scrollTop = Math.max(0, el.offsetTop - 12);
    el.classList.remove('tm-flash'); void el.offsetWidth; el.classList.add('tm-flash');
    return true;
  }
  viewBody.addEventListener('click', e => {
    const a = e.target.closest('a.tm-wl');
    if (a) {
      e.preventDefault();
      const anchor = a.dataset.anchor ? (a.dataset.anchor.startsWith('^') ? a.dataset.anchor : a.dataset.anchor) : '';
      if (a.dataset.path === T.open) { gotoAnchor(anchor); return; }
      openPath(a.dataset.path, { anchor });
      return;
    }
    const row = e.target.closest('.tt-row[data-player]');
    if (row) { openPath('characters/' + slug(row.dataset.player) + '.md'); return; }
    const srow = e.target.closest('.ts-row[data-k]');
    if (srow) {
      T.rowSel = +srow.dataset.i;
      settingStep(srow.dataset.k, e.shiftKey ? -1 : 1);
    }
  });

  // ── generated files ────────────────────────────────────────────────────
  function factionsMd() {
    const f = T.factions || [];
    if (!f.length) return '# Factions\n\nNo factions yet.';
    const cell = s => String(s == null ? '' : s).replace(/\|/g, '/');
    return '# Factions\n\n| Faction | Standing |\n|---|---|\n' + f.map(x => `| ${cell(x.name)} | ${cell(x.standing || x.status)} |`).join('\n');
  }

  // ── party ──────────────────────────────────────────────────────────────
  function hpBar(hp, n) {
    hp = hp || {};
    const cur = +hp.current || 0, max = +hp.max || 0, temp = +hp.temp || 0;
    if (!max) return '<span class="c-dim">—</span>';
    const pct = Math.max(0, Math.min(1, cur / max));
    const f = Math.round(pct * n);
    const cls = pct > .5 ? 'hp-ok' : pct >= .25 ? 'hp-mid' : 'hp-low';
    return `<span class="hpb">[<span class="hp-f ${cls}">${'#'.repeat(f)}</span><span class="hp-e">${'·'.repeat(n - f)}</span>]</span> `
      + `<span class="${cls}">${cur}/${max}</span>${temp ? `<span class="hp-t">+${temp}</span>` : ''}`;
  }
  function slotsStr(p) {
    const s = p.spell_slots;
    if (!s || typeof s !== 'object' || !Object.keys(s).length) return { txt: '—', title: '' };
    const lv = Object.keys(s).sort((a, b) => +a - +b);
    const txt = lv.map(l => { const x = s[l] || {}; const max = +x.max || 0, used = Math.min(max, +x.used || 0); return '●'.repeat(used) + '○'.repeat(max - used); }).join(' ');
    const title = lv.map(l => { const x = s[l] || {}; return `L${l} ${(+x.max || 0) - (+x.used || 0)}/${+x.max || 0} left`; }).join(', ');
    return { txt, title };
  }
  function condStr(p) {
    const c = [].concat(p.conditions || []);
    if (p.concentration) c.push('conc: ' + p.concentration);
    (p.effects || []).forEach(e => { const n = typeof e === 'string' ? e : (e && e.name); if (n) c.push(n); });
    return c.join(', ');
  }
  function playerKey(name) {
    const ps = players();
    if (name in ps) return name;
    return Object.keys(ps).find(k => firstName(k).toLowerCase() === String(name).toLowerCase()) || null;
  }
  function topRows() {
    const ps = players();
    const to = (typeof _currentTurnOrder !== 'undefined' && _currentTurnOrder) || null;
    const combat = !!(to && Array.isArray(to.order) && to.order.length);
    if (!combat) return { combat, to, list: Object.keys(ps).map(k => ({ key: k, name: k })) };
    const seen = new Set();
    const list = to.order.map(n => { const k = playerKey(n); if (k) seen.add(k); return { key: k, name: n }; });
    Object.keys(ps).forEach(k => { if (!seen.has(k)) list.push({ key: k, name: k }); });
    return { combat, to, list };
  }
  function partyHtml() {
    const ps = players();
    const keys = Object.keys(ps);
    const wt = T.wt || {};
    const lead = ps[leadPlayer()];
    const { combat, to, list } = topRows();
    T.topList = list;
    if (T.rowSel >= list.length) T.rowSel = Math.max(0, list.length - 1);
    const xp = lead && lead.xp && lead.xp.current != null ? `  <span class="tt-k">XP</span> ${esc(lead.xp.current)}${lead.xp.next ? '/' + esc(lead.xp.next) : ''}` : '';
    const round = combat ? `  <span class="tt-k">round</span> ${esc(to.round != null ? to.round : 1)}` : '';
    const curName = combat && to.current ? to.current : '';
    const l1 = `<b>party</b> - ${esc(wt.time || '--:--')}  ${esc(wt.date || '')}${xp}${round}`;
    const l2 = `<span class="tt-k">Party:</span> ${keys.length}  ·  ${combat ? `in combat${curName ? `, <b>${esc(firstName(curName))}</b>'s turn` : ''}` : 'no combat'}`;
    const l3 = wt.season ? `<span class="tt-season">Season: ${esc(wt.season)}</span>` : '';
    const hdr = '<div class="tt-row tt-hdr"><span class="c-mark"> </span><span class="c-name">NAME</span><span class="c-lv">LV</span>'
      + '<span class="c-hp">HP</span><span class="c-ac">AC</span><span class="c-init">INIT</span><span class="c-spd">SPD</span>'
      + '<span class="c-slots">SLOTS</span><span class="c-insp">★</span><span class="c-cond">COND</span></div>';
    const rows = list.map((r, i) => {
      const isCur = !!curName && (r.name === curName || (r.key && playerKey(curName) === r.key));
      const sel = i === T.rowSel ? ' sel' : '';
      if (!r.key) {
        return `<div class="tt-row enemy${isCur ? ' cur' : ''}${sel}" data-i="${i}"><span class="c-mark">${isCur ? '▶' : ' '}</span>`
          + `<span class="c-ename">${esc(r.name)}</span><span class="c-dots"></span></div>`;
      }
      const p = ps[r.key];
      const lv = p.level == null ? '' : String(p.level);
      const init = p.initiative == null ? '' : String(p.initiative);
      const spd = String(p.speed == null ? '' : p.speed).replace(/\s+/g, '');
      const sl = slotsStr(p);
      const cond = condStr(p);
      return `<div class="tt-row${isCur ? ' cur' : ''}${sel}" data-i="${i}" data-player="${esc(r.key)}" title="${esc(r.key)}">`
        + `<span class="c-mark">${isCur ? '▶' : ' '}</span><span class="c-name">${esc(firstName(r.key))}</span>`
        + `<span class="c-lv">${esc(lv)}</span><span class="c-hp">${hpBar(p.hp, 10)}</span>`
        + `<span class="c-ac">${esc(p.ac == null ? '' : p.ac)}</span><span class="c-init">${esc(init)}</span>`
        + `<span class="c-spd">${esc(spd)}</span><span class="c-slots" title="${esc(sl.title)}">${esc(sl.txt)}</span>`
        + `<span class="c-insp">${p.inspiration ? '★' : ' '}</span><span class="c-cond" title="${esc(cond)}">${esc(cond || '—')}</span></div>`;
    }).join('');
    const empty = keys.length ? '' : '<div class="tm-empty">No party yet: stats arrive with the first sync.</div>';
    return `<div class="tt-line tt-l1">${l1}</div><div class="tt-line">${l2}</div><div class="tt-line">${l3}</div>`
      + `<div class="tt-rows"><div class="tt-grid">${hdr}${rows}</div></div>${empty}`
      + '<div class="tt-help">[Enter] open sheet  [j/k] move  [Space] scroll  [Tab] next pane  [i] prompt</div>'
      + questCardsHtml();
  }

  // Quest cards under the party table (stats `quests`: name, status).
  // Threats and active quests first, then open ones in the given order;
  // resolved and failed fold under "resolved (n)", remembered per browser.
  const Q_DONE = ['resolved', 'failed', 'done', 'complete', 'completed'];
  const qStatus = q => String(q.status || 'open').trim().toLowerCase().split(/[\s(]/)[0] || 'open';
  function questCard(q) {
    const st = qStatus(q);
    const cls = ['threat', 'active', 'open', 'resolved', 'failed'].includes(st) ? st : (Q_DONE.includes(st) ? 'resolved' : 'open');
    const name = String(q.name || q.title || '—').trim();
    // "Title: the rest" → a title line and a body, when the title is short.
    const m = /^(.{3,70}?):\s+(.+)$/s.exec(name);
    const head = m ? m[1] : name, body = m ? m[2] : '';
    const note = q.note || q.notes || '';
    return `<div class="tq-card tq-${cls}"><div class="tq-top"><span class="tq-st">${esc(st)}</span>`
      + `<span class="tq-name">${esc(head)}</span></div>`
      + (body ? `<div class="tq-body">${esc(body)}</div>` : '')
      + (note ? `<div class="tq-body tq-note">${esc(note)}</div>` : '')
      + '</div>';
  }
  function questCardsHtml() {
    const q = T.quests || [];
    const rank = x => ({ threat: 0, active: 1 })[qStatus(x)] ?? 2;
    const live = q.map((x, i) => [x, i]).filter(x => !Q_DONE.includes(qStatus(x[0])))
      .sort((a, b) => (rank(a[0]) - rank(b[0])) || a[1] - b[1]).map(x => x[0]);
    const done = q.filter(x => Q_DONE.includes(qStatus(x)));
    const counts = {};
    live.forEach(x => { const s = qStatus(x); counts[s] = (counts[s] || 0) + 1; });
    const sum = Object.keys(counts).map(k => `${counts[k]} ${k}`).concat(done.length ? [`${done.length} resolved`] : []).join(' · ');
    let html = `<div class="tq-h"><span class="tm-hash">## </span>quests${sum ? ` <span class="c-dim">${esc(sum)}</span>` : ''}</div>`;
    if (!q.length) return html + '<div class="tm-empty">No quests yet.</div>';
    if (live.length) html += `<div class="tq-grid">${live.map(questCard).join('')}</div>`;
    if (done.length) {
      html += `<details class="tq-done"${T.questsDoneOpen ? ' open' : ''}><summary>resolved (${done.length})</summary>`
        + `<div class="tq-grid">${done.map(questCard).join('')}</div></details>`;
    }
    return html;
  }
  viewBody.addEventListener('toggle', e => {
    if (!e.target.matches || !e.target.matches('details.tq-done')) return;
    T.questsDoneOpen = e.target.open;
    store.set('term-quests-done', e.target.open ? '1' : '0');
  }, true);

  // character stat block (live numbers), shown above the character file
  function statHtml(name) {
    const p = players()[name];
    if (!p) return '';
    const L = [];
    const line = (html, cls) => L.push(`<div class="tm-blk tm-p ${cls || ''}" style="margin:0">${html}</div>`);
    const sub = [p.race, p.class, p.level != null && p.level !== '—' ? 'level ' + p.level : ''].filter(Boolean).join(' · ');
    L.push(`<div class="tm-blk tm-h tm-h1"><span class="tm-hash"># </span>${esc(p.name)}</div>`);
    if (sub) line(`<span class="c-dim">${esc(sub)}</span>`);
    const hd = p.hit_dice;
    line(`<span class="tsb-k">HP</span>${hpBar(p.hp, 20)}   <span class="tt-k">AC</span> ${esc(p.ac ?? '—')}   <span class="tt-k">INIT</span> ${esc(p.initiative ?? '—')}   <span class="tt-k">SPD</span> ${esc(p.speed ?? '—')}`);
    const xp = p.xp && p.xp.current != null ? `<span class="tt-k">XP</span> ${esc(p.xp.current)}${p.xp.next ? '/' + esc(p.xp.next) : ''}   ` : '';
    const hdS = hd ? `<span class="tt-k">HD</span> ${esc(hd.remaining ?? '?')}/${esc(hd.max ?? '?')} ${esc(hd.die || '')}   ` : '';
    line(`<span class="tsb-k">  </span>${hdS}${xp}${p.inspiration ? '<span class="c-insp">★</span> inspiration' : ''}`);
    if (p.ability_scores) {
      const ab = ['str', 'dex', 'con', 'int', 'wis', 'cha'].filter(k => p.ability_scores[k]).map(k => {
        const a = p.ability_scores[k];
        return `<span class="tt-k">${k.toUpperCase()}</span> ${esc(a.score)} <span class="c-dim">(${esc(a.mod)})</span>`;
      }).join('  ');
      if (ab) line(`<span class="tsb-k">  </span>${ab}`);
    }
    const sl = slotsStr(p);
    if (sl.txt !== '—') line(`<span class="tsb-k">SLOTS</span><span class="c-slots" style="width:auto" title="${esc(sl.title)}">${esc(sl.txt)}</span>`);
    const cond = condStr(p);
    line(`<span class="tsb-k">COND</span>${esc(cond || '—')}`);
    const atk = p.sheet && Array.isArray(p.sheet.attacks) ? p.sheet.attacks : [];
    if (atk.length) {
      const rows = atk.map(a => `<tr><td>${esc(a.name)}</td><td>${esc(a.bonus || '')}</td><td>${esc([a.damage, a.type].filter(Boolean).join(' '))}</td><td>${esc(a.notes || '')}</td></tr>`).join('');
      L.push(`<div class="tm-blk tm-table"><table><thead><tr><th>Attack</th><th>Hit</th><th>Damage</th><th>Notes</th></tr></thead><tbody>${rows}</tbody></table></div>`);
    }
    L.push('<div class="tm-blk tm-p tsb-sep">── character file ──────────────────────────</div>');
    return L.join('');
  }

  // ── settings ───────────────────────────────────────────────────────────
  const clickN = (el, n) => { for (let k = 0; k < n && el; k++) el.click(); };
  const txt = id => (($(id) || {}).textContent || '').trim();
  const SETTINGS = [
    { k: 'style', get: () => ($('skin-select') || {}).value || 'terminal',
      opts: () => (window._allSkins ? window._allSkins() : window._SKINS || []).map(s => s.id),
      set: v => { const s = $('skin-select'); if (s) { s.value = v; s.dispatchEvent(new Event('change', { bubbles: true })); } } },
    { k: 'theme', get: () => txt('theme-label').toLowerCase(), opts: () => ['dark', 'light', 'auto'],
      step: d => clickN($('theme-row'), d > 0 ? 1 : 2) },
    { k: 'auto_narrate', when: hasTts, get: () => (typeof _ttsAutoNarrate !== 'undefined' && _ttsAutoNarrate) ? 'on' : 'off',
      opts: () => ['off', 'on'], step: () => { if (typeof _ttsSetAutoNarrate === 'function') _ttsSetAutoNarrate(!_ttsAutoNarrate); } },
    { k: 'voice', when: hasTts, get: () => (typeof _ttsVoice !== 'undefined' ? _ttsVoice : ''),
      opts: () => (typeof _TTS_VOICES_FEMALE !== 'undefined' ? [..._TTS_VOICES_FEMALE, ..._TTS_VOICES_MALE] : []),
      set: v => { if (typeof _ttsSaveVoice === 'function') _ttsSaveVoice(v); } },
    { k: 'type_speed', get: () => txt('speed-label').toLowerCase(), note: 'typewriter speed (cycles)', step: () => clickN($('speed-row'), 1) },
    { k: 'text_size', get: () => txt('ts-val'), note: '← smaller · → bigger', step: d => clickN($(d > 0 ? 'ts-inc' : 'ts-dec'), 1) },
    { k: 'narration', get: () => (($('vb-slider') || {}).value || '') + 'w', note: 'DM word target · ←/→ by 250',
      step: d => {
        const s = $('vb-slider'); if (!s) return;
        s.value = String(Math.max(+s.min || 250, Math.min(+s.max || 2500, (+s.value || 500) + d * 250)));
        s.dispatchEvent(new Event('input')); s.dispatchEvent(new Event('change'));
      } },
    { k: 'sfx', get: () => (($('sfx-track') || {}).classList || { contains: () => false }).contains('on') ? 'on' : 'off',
      opts: () => ['off', 'on'], step: () => clickN($('sfx-row'), 1) },
    { k: 'onscreen_dice', get: () => (($('osd-track') || {}).classList || { contains: () => false }).contains('on') ? 'on' : 'off',
      opts: () => ['off', 'on'], note: 'open the dice roller here on a DM roll request', step: () => clickN($('onscreen-dice-row'), 1) },
  ];
  const activeSettings = () => SETTINGS.filter(s => !s.when || s.when());
  function settingsHtml() {
    const list = activeSettings();
    if (T.rowSel >= list.length) T.rowSel = list.length - 1;
    const head = '<div class="tm-blk tm-h tm-h1"><span class="tm-hash"># </span>settings</div>'
      + '<div class="tm-blk tm-p c-dim">Enter or → next value · ← previous · j/k move · click to change</div>';
    return head + list.map((s, i) => {
      const opts = s.opts ? s.opts() : null;
      const com = s.note || (opts ? opts.join(' | ') : '');
      return `<div class="tm-blk ts-row${i === T.rowSel ? ' sel' : ''}" data-k="${s.k}" data-i="${i}">`
        + `<span class="ts-key">${esc(s.k)}</span><span class="ts-eq">= </span><span class="ts-val">${esc(s.get())}</span>`
        + `<span class="ts-com"># ${esc(com)}</span></div>`;
    }).join('');
  }
  function settingStep(k, dir) {
    const s = SETTINGS.find(x => x.k === k);
    if (!s) return;
    if (s.set && s.opts) {
      const o = s.opts(); if (!o.length) return;
      const cur = o.indexOf(s.get());
      s.set(o[(cur + (dir > 0 ? 1 : o.length - 1) + o.length) % o.length]);
    } else if (s.step) {
      s.step(dir);
    }
    setTimeout(() => { if (T.open === 'settings') renderView({ mode: 'keep' }); }, 60);
  }

  // ── maps ───────────────────────────────────────────────────────────────
  const blobs = {};
  async function mapBlob(m) {
    const key = m.path + '@' + m.mtime;
    if (blobs[key]) return blobs[key];
    const res = await fetch('/journal/map/' + m.path.split('/').map(encodeURIComponent).join('/'), { headers: auth() });
    if (!res.ok) throw new Error('HTTP ' + res.status);
    return (blobs[key] = URL.createObjectURL(await res.blob()));
  }
  const MV = { z: 1, x: 0, y: 0, fitZ: 1, fitted: true, path: null, key: null };
  async function renderMap(n, o) {
    const m = n.map;
    const key = m.path + '@' + m.mtime;
    if (MV.path === n.path && MV.key === key && viewBody.classList.contains('tv-map') && o.mode === 'keep') return;
    viewBody.className = 'term-body tv-map';
    viewBody.innerHTML = `<div class="tmap-bar"><span class="tmap-name">${esc(n.name)}</span><span class="tmap-sp"></span>`
      + '<button type="button" data-z="-1" title="Zoom out (-)">[−]</button><button type="button" data-z="1" title="Zoom in (+)">[+]</button>'
      + '<button type="button" data-z="0" title="Fit (0)">[0]</button><a class="tmap-open" target="_blank" rel="noopener" title="Open in a new tab">[↗]</a></div>'
      + '<div class="tmap"><img alt="" draggable="false"></div>';
    const keepView = MV.path === n.path && !MV.fitted;
    MV.path = n.path; MV.key = key;
    const img = viewBody.querySelector('.tmap img');
    try {
      const url = await mapBlob(m);
      if (T.open !== n.path) return;
      viewBody.querySelector('.tmap-open').href = url;
      img.onload = () => { if (keepView) applyMap(); else fitMap(); };
      img.src = url;
    } catch (e) {
      viewBody.querySelector('.tmap').innerHTML = `<div class="tm-err">${esc(n.name)}: ${esc(e.message || e)}</div>`;
    }
  }
  function mapEls() { return { box: viewBody.querySelector('.tmap'), img: viewBody.querySelector('.tmap img') }; }
  function applyMap() { const { img } = mapEls(); if (img) img.style.transform = `translate(${MV.x}px, ${MV.y}px) scale(${MV.z})`; }
  function fitMap() {
    const { box, img } = mapEls();
    if (!box || !img) return;
    const iw = img.naturalWidth || 1400, ih = img.naturalHeight || 1000;
    img.style.width = iw + 'px'; img.style.height = ih + 'px';
    const W = box.clientWidth, H = box.clientHeight;
    MV.fitZ = Math.min(W / iw, H / ih) || 1;
    MV.z = MV.fitZ; MV.x = (W - iw * MV.z) / 2; MV.y = (H - ih * MV.z) / 2; MV.fitted = true;
    applyMap();
  }
  function zoomMap(f, cx, cy) {
    const { box } = mapEls(); if (!box) return;
    if (cx == null) { cx = box.clientWidth / 2; cy = box.clientHeight / 2; }
    const nz = Math.max(MV.fitZ * 0.5, Math.min(MV.fitZ * 12, MV.z * f));
    MV.x = cx - (cx - MV.x) * nz / MV.z; MV.y = cy - (cy - MV.y) * nz / MV.z; MV.z = nz; MV.fitted = false;
    applyMap();
  }
  function panMap(dx, dy) { MV.x += dx; MV.y += dy; MV.fitted = false; applyMap(); }
  viewBody.addEventListener('wheel', e => {
    const box = e.target.closest('.tmap'); if (!box) return;
    e.preventDefault();
    const r = box.getBoundingClientRect();
    zoomMap(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  viewBody.addEventListener('pointerdown', e => {
    const box = e.target.closest('.tmap'); if (!box || e.button !== 0) return;
    const sx = e.clientX, sy = e.clientY, ox = MV.x, oy = MV.y;
    box.classList.add('drag'); box.setPointerCapture(e.pointerId);
    const move = ev => { MV.x = ox + ev.clientX - sx; MV.y = oy + ev.clientY - sy; MV.fitted = false; applyMap(); };
    const up = () => { box.classList.remove('drag'); box.removeEventListener('pointermove', move); box.removeEventListener('pointerup', up); box.removeEventListener('pointercancel', up); };
    box.addEventListener('pointermove', move); box.addEventListener('pointerup', up); box.addEventListener('pointercancel', up);
  });
  viewBody.addEventListener('click', e => {
    const b = e.target.closest('.tmap-bar button[data-z]'); if (!b) return;
    const z = +b.dataset.z;
    if (z === 0) fitMap(); else zoomMap(z > 0 ? 1.25 : 0.8);
  });
  addEventListener('resize', () => { if (kindOf(T.open) === 'map' && MV.fitted) fitMap(); });

  async function loadMaps() {
    let maps;
    try {
      const res = await fetch('/journal/maps', { headers: auth(), cache: 'no-store' });
      if (!res.ok) return;
      maps = await res.json();
    } catch (_) { return; }
    if (!Array.isArray(maps)) return;
    const prev = T.maps;
    const same = prev && JSON.stringify(prev) === JSON.stringify(maps);
    T.maps = maps;
    if (same) return;
    buildTree();
    if (!T.dirsStored) {
      // First visit: open the newest module folder.
      const mods = (T.tree.children.find(c => c.path === 'maps') || { children: [] }).children.filter(c => c.type === 'dir');
      if (mods.length) T.openDirs.add(mods[mods.length - 1].path);
    }
    renderTree();
    if (prev) {
      const old = new Set(prev.map(m => m.path));
      const fresh = maps.filter(m => !old.has(m.path)).sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
      // A new map opens itself only over `party` or another map, never over a file being read.
      if (fresh.length && (T.open === 'party' || kindOf(T.open) === 'map')) {
        const node = allNodes().find(n => n.map && n.map.path === fresh[0].path);
        if (node) { MV.fitted = true; return openPath(node.path); }
      }
      if (kindOf(T.open) === 'map') {
        const n = findNode(T.open);
        if (n && n.map && MV.key !== n.map.path + '@' + n.map.mtime) renderView({ mode: 'keep' });
      }
    }
  }

  // ── refresh ────────────────────────────────────────────────────────────
  let refreshTimer = 0, statsTimer = 0;
  function scheduleRefresh(delay) {
    clearTimeout(refreshTimer);
    refreshTimer = setTimeout(refreshAll, delay == null ? 1500 : delay);
  }
  async function refreshAll() {
    await loadMaps();
    const k = kindOf(T.open);
    if (k === 'map') return;
    await renderView({ mode: 'keep', force: k === 'char' || k === 'md' || k === 'log' });
  }
  setInterval(() => { if (!document.hidden) refreshAll(); }, 30000);
  function onStats() {
    const keys = Object.keys(players()).join('\n');
    if (keys !== T.playerKeys) { T.playerKeys = keys; buildTree(); renderTree(); renderPrompt(); }
    renderStatus();
    clearTimeout(statsTimer);
    statsTimer = setTimeout(() => {
      const k = kindOf(T.open);
      if (k === 'party' || k === 'char' || T.open === 'factions.md') renderView({ mode: 'keep' });
    }, 250);
  }

  // ── status bar ─────────────────────────────────────────────────────────
  function renderStatus() {
    const wt = T.wt || {};
    const scene = txt('scene-indicator').replace(/^[—–-]\s*|\s*[—–-]$/g, '').trim();
    const auto = $('autorun-indicator');
    const autoOn = !!(auto && auto.style.display && auto.style.display !== 'none');
    statusEl.innerHTML = `<span class="ts-sess">[${esc(T.campaign)}]</span><span class="ts-win">${esc(T.open)}</span>`
      + `<span class="ts-right"><span class="ts-auto${autoOn ? ' on' : ''}">${autoOn ? '●' : '○'} autorun</span>`
      + (scene && !/^the inn$/i.test(scene) ? `<span class="ts-scene">${esc(scene)}</span>` : '')
      + (wt.date ? `<span class="ts-date">${esc(wt.date)}</span>` : '')
      + (wt.time ? `<span class="ts-time">${esc(wt.time)}</span>` : '')
      + (wt.season ? `<span class="ts-season" title="${esc(wt.season)}">${esc(wt.season)}</span>` : '')
      + '</span>';
  }
  const sceneEl = $('scene-indicator');
  if (sceneEl) new MutationObserver(renderStatus).observe(sceneEl, { childList: true, characterData: true, subtree: true });
  const autoEl = $('autorun-indicator');
  if (autoEl) new MutationObserver(renderStatus).observe(autoEl, { attributes: true, attributeFilter: ['style'] });

  // ── log: dice blocks as shell lines ────────────────────────────────────
  const DICE_RE = /^(.+?) rolls (\d+d\d+(?:[+-]\d+)?):\s*(.+?)\s*=\s*(-?\d+)(?:\s+[—–-]\s+(.+))?$/;
  function transformDice(block) {
    if (!block || block.dataset.term) return;
    const lines = [...block.querySelectorAll('.dice-result')].map(e => e.textContent.trim()).filter(Boolean);
    const m = DICE_RE.exec(lines.join(' '));
    if (!m) return;
    block.dataset.term = '1';
    const [, who, spec, breakdown, total, label] = m;
    const adv = /\((advantage|disadvantage)\)/.exec(breakdown);
    const arg = `${spec}${label ? ' ' + label : ''}${adv ? (adv[1] === 'advantage' ? ' adv' : ' dis') : ''}`;
    block.innerHTML = `<div class="t-cmd"><span class="t-ps">❯</span> /roll <span class="t-arg">${esc(arg)}</span> <span class="t-who">(${esc(firstName(who))})</span></div>`
      + `<div class="t-out">${esc(breakdown)} = <b>${esc(total)}</b></div>`;
  }
  if (logContent) {
    logContent.querySelectorAll('.dice-block').forEach(transformDice);
    new MutationObserver(muts => {
      muts.forEach(mu => mu.addedNodes.forEach(n => {
        if (n.nodeType === 1 && n.classList.contains('dice-block')) transformDice(n);
      }));
    }).observe(logContent, { childList: true });
    // A finished block gets its [▶] line after its last character scrolled
    // into view, and here that line takes room of its own: follow it, unless
    // the reader has scrolled back (scrollToBottom checks that).
    new MutationObserver(muts => {
      const bar = muts.some(mu => [...mu.addedNodes].some(n => n.nodeType === 1 && n.classList.contains('tts-bar')));
      if (bar && typeof scrollToBottom === 'function') scrollToBottom();
    }).observe(logContent, { childList: true, subtree: true });
  }

  // ── waiting spinner and messages ───────────────────────────────────────
  const SPIN = '⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏';
  let spinTimer = 0, spinI = 0, waitLabel = '';
  function tickWait() { waitEl.innerHTML = `<span class="tw-spin">${SPIN[spinI++ % SPIN.length]}</span> ${esc(waitLabel)}`; }
  function startWait(label) {
    waitLabel = label || 'waiting for the DM…';
    waitEl.hidden = false;
    if (!spinTimer) spinTimer = setInterval(tickWait, 90);
    tickWait();
  }
  function stopWait() { waitEl.hidden = true; clearInterval(spinTimer); spinTimer = 0; }
  let msgTimer = 0;
  function say(text, cls, ms) {
    msgEl.textContent = text;
    msgEl.className = cls || '';
    msgEl.hidden = false;
    clearTimeout(msgTimer);
    if (ms !== 0) msgTimer = setTimeout(hideMsg, ms || 7000);
  }
  function hideMsg() { msgEl.hidden = true; clearTimeout(msgTimer); }

  // ── prompt ─────────────────────────────────────────────────────────────
  function renderPrompt() {
    const lead = leadPlayer() || 'player';
    const user = slug(firstName(lead)) || 'player';
    const host = T.campaign.replace(/^the-/, '');
    $('term-prompt').innerHTML = `<span class="tp-user">${esc(user)}</span><span class="tp-at">@</span>`
      + `<span class="tp-host">${esc(host)}</span> <span class="tp-path">~</span> <span class="tp-arrow">❯</span>`;
  }
  function autoGrow() {
    input.style.height = 'auto';
    input.style.height = Math.min(input.scrollHeight, parseFloat(getComputedStyle(input).lineHeight) * 6 || 140) + 'px';
  }
  input.addEventListener('input', autoGrow);
  function setInput(v) { input.value = v; autoGrow(); input.setSelectionRange(v.length, v.length); }
  function pushHistory(v) {
    if (T.history[T.history.length - 1] !== v) T.history.push(v);
    if (T.history.length > 100) T.history = T.history.slice(-100);
    store.set('term-history', JSON.stringify(T.history));
    T.hIdx = -1; T.draft = '';
  }
  function histPrev() {
    if (!T.history.length) return false;
    if (T.hIdx === -1) { T.draft = input.value; T.hIdx = T.history.length - 1; }
    else if (T.hIdx > 0) T.hIdx--;
    setInput(T.history[T.hIdx]);
    return true;
  }
  function histNext() {
    if (T.hIdx === -1) return false;
    T.hIdx++;
    if (T.hIdx >= T.history.length) { T.hIdx = -1; setInput(T.draft); } else setInput(T.history[T.hIdx]);
    return true;
  }

  const HELP = [
    'commands',
    '  <text>                       say or do something (sent to the DM)',
    '  /dm <text>                   out of character, to the DM',
    '  /roll 1d20+5 [label] [adv|dis]   roll on the server; the DM gets the result',
    '  /open <path>                 open a file (Tab completes)',
    '  /help                        this list',
    'keys',
    '  Enter send · Shift+Enter new line · ↑/↓ history · Tab complete · Esc leave the prompt',
    '  Tab next pane · j/k move · g/G top/bottom · Enter open · h/l fold',
    '  i or any letter: back to the prompt',
  ].join('\n');
  const COMMANDS = ['/roll', '/dm', '/open', '/help'];

  async function sendAction(text) {
    setInput('');
    try {
      const res = await fetch('/player-input/stage', {
        method: 'POST', headers: auth(), body: JSON.stringify({ character: 'Everybody', text }),
      });
      if (res.status === 202) { say('This browser is waiting for device approval on the display.', 'err'); setInput(text); return false; }
      if (!res.ok) { say(`send failed (HTTP ${res.status})`, 'err'); setInput(text); return false; }
      // Same one-tap flow as the stock input: stage, then mark ready (solo tables fire on stage).
      if (typeof _toggleReady === 'function') _toggleReady('Everybody');
      startWait();
      return true;
    } catch (e) {
      say('send failed: ' + (e.message || e), 'err'); setInput(text); return false;
    }
  }
  async function roll(arg) {
    const m = /^(\d{0,2})d(\d{1,3})\s*([+-]\s*\d+)?\s*(.*)$/i.exec(arg.trim());
    if (!m) { say('usage: /roll 1d20+5 [label] [adv|dis]', 'err'); return false; }
    const spec = `${m[1] || 1}d${m[2]}`;
    const modifier = m[3] ? parseInt(m[3].replace(/\s+/g, ''), 10) : 0;
    let advantage = 'normal';
    const words = (m[4] || '').split(/\s+/).filter(Boolean).filter(w => {
      const l = w.toLowerCase();
      if (l === 'adv' || l === 'advantage') { advantage = 'advantage'; return false; }
      if (l === 'dis' || l === 'disadv' || l === 'disadvantage') { advantage = 'disadvantage'; return false; }
      return true;
    });
    const who = leadPlayer() || 'Player';
    try {
      const res = await fetch('/player-input/dice', {
        method: 'POST', headers: auth(),
        body: JSON.stringify({ character: who, spec, modifier, advantage, label: words.join(' ').slice(0, 60) }),
      });
      if (!res.ok) { say(`roll failed (HTTP ${res.status})`, 'err'); return false; }
      startWait();
      return true;
    } catch (e) { say('roll failed: ' + (e.message || e), 'err'); return false; }
  }
  function normPath(a) {
    return String(a || '').trim().replace(/^~\/?/, '').replace(/^\.\//, '').replace(/^the-pale-tithe\//, '').replace(/\/+$/, '');
  }
  function findByArg(arg) {
    const want = normPath(arg).toLowerCase();
    if (!want) return null;
    const nodes = allNodes();
    return nodes.find(n => n.path.toLowerCase() === want)
      || (() => { const hits = nodes.filter(n => n.name.toLowerCase() === want || n.name.toLowerCase().replace(/\.[a-z]+$/, '') === want); return hits.length === 1 ? hits[0] : null; })();
  }
  async function runCommand(text) {
    const cmd = text.split(/\s+/)[0].toLowerCase();
    const arg = text.slice(cmd.length).trim();
    switch (cmd) {
      case '/roll': case '/r': return roll(arg);
      case '/dm': case '/ooc':
        if (!arg) { say('usage: /dm <message to the DM>', 'err'); return false; }
        return sendAction('DM: ' + arg);
      case '/open': case '/o': {
        const n = findByArg(arg);
        if (!n) { say(`open: no such file: ${arg || '(none)'}`, 'err'); return false; }
        if (n.type === 'dir') { revealPath(n.path + '/x'); saveDirs(); renderTree(); const i = T.rows.findIndex(r => r.node === n || r.node.path === n.path); if (i >= 0) setCursor(i); return true; }
        openPath(n.path); return true;
      }
      case '/help': case '/?': case '/h': say(HELP, 'help', 0); return true;
      default: say(`unknown command: ${cmd} (try /help)`, 'err'); return false;
    }
  }
  async function submit() {
    const text = input.value.trim();
    if (!text) return;
    pushHistory(text);
    hideMsg();
    if (text.startsWith('/')) {
      const ok = await runCommand(text);
      if (ok !== false && input.value.trim() === text) setInput('');
      return;
    }
    await sendAction(text);
  }
  function commonPrefix(list) {
    if (!list.length) return '';
    let p = list[0];
    list.forEach(s => { while (!s.toLowerCase().startsWith(p.toLowerCase())) p = p.slice(0, -1); });
    return p;
  }
  function complete() {
    const v = input.value;
    if (/^\/\S*$/.test(v)) {
      const hits = COMMANDS.filter(c => c.startsWith(v.toLowerCase()));
      if (hits.length === 1) setInput(hits[0] + ' ');
      else if (hits.length) { setInput(commonPrefix(hits)); say(hits.join('  '), '', 4000); }
      return;
    }
    const m = /^(\/o(?:pen)?\s+)(.*)$/i.exec(v);
    if (!m) return;
    const part = normPath(m[2]).toLowerCase();
    const paths = allNodes().map(n => n.type === 'dir' ? n.path + '/' : n.path);
    const hits = paths.filter(p => p.toLowerCase().startsWith(part));
    if (hits.length === 1) setInput(m[1] + hits[0]);
    else if (hits.length) {
      const pre = commonPrefix(hits);
      if (pre.length > part.length) setInput(m[1] + pre);
      say(hits.slice(0, 30).join('\n') + (hits.length > 30 ? `\n… ${hits.length - 30} more` : ''), '', 6000);
    } else say(`no file matches ${m[2]}`, 'err', 3000);
  }
  input.addEventListener('keydown', e => {
    if (e.isComposing) return;
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submit(); return; }
    if (e.key === 'Escape') { e.preventDefault(); hideMsg(); focusPane(T.lastPane || 'tree'); return; }
    if (e.key === 'Tab') { e.preventDefault(); if (e.shiftKey) focusPane('log'); else complete(); return; }
    if (e.key === 'ArrowUp' && input.value.lastIndexOf('\n', input.selectionStart - 1) === -1) { if (histPrev()) e.preventDefault(); return; }
    if (e.key === 'ArrowDown' && input.value.indexOf('\n', input.selectionEnd) === -1) { if (histNext()) e.preventDefault(); }
  });
  $('term-prompt').addEventListener('mousedown', e => { e.preventDefault(); input.focus(); });

  // ── keyboard: panes ────────────────────────────────────────────────────
  const ORDER = ['tree', 'view', 'log'];
  function focusPane(name) {
    if (!panes[name]) name = 'tree';
    T.lastPane = name;
    panes[name].focus({ preventScroll: true });
  }
  function paneOf(el) {
    if (!el) return null;
    if (logScroll && (el === logScroll || logScroll.contains(el))) return 'log';
    if (panes.view.contains(el)) return 'view';
    if (panes.tree.contains(el)) return 'tree';
    return null;
  }
  ORDER.forEach(n => panes[n] && panes[n].addEventListener('focusin', () => { T.lastPane = n; }));
  function typeIntoInput(ch) {
    input.focus();
    const s = input.selectionStart, e = input.selectionEnd;
    input.setRangeText(ch, s, e, 'end');
    autoGrow();
  }
  function scrollBox(box, e) {
    const line = 24, page = box.clientHeight * 0.85;
    switch (e.key) {
      case 'j': case 'ArrowDown': box.scrollTop += line * 3; return true;
      case 'k': case 'ArrowUp': box.scrollTop -= line * 3; return true;
      case 'g': case 'Home': box.scrollTop = 0; return true;
      case 'G': case 'End': box.scrollTop = box.scrollHeight; return true;
      case ' ': case 'PageDown': box.scrollTop += page; return true;
      case 'b': case 'PageUp': box.scrollTop -= page; return true;
    }
    return false;
  }
  function treeKey(e) {
    const r = T.rows[T.cursor];
    switch (e.key) {
      case 'j': case 'ArrowDown': setCursor(T.cursor + 1); return true;
      case 'k': case 'ArrowUp': setCursor(T.cursor - 1); return true;
      case 'g': case 'Home': setCursor(0); return true;
      case 'G': case 'End': setCursor(T.rows.length - 1); return true;
      case 'Enter': case 'l': case 'ArrowRight':
        if (!r) return true;
        if (r.node.type === 'dir') {
          if (e.key === 'Enter' || !r.open) toggleDir(r.node);
          else setCursor(T.cursor + 1);
        } else openPath(r.node.path);
        return true;
      case 'h': case 'ArrowLeft': {
        if (!r) return true;
        if (r.node.type === 'dir' && r.open) { toggleDir(r.node, false); return true; }
        const parent = r.node.path.split('/').slice(0, -1).join('/');
        if (parent) { const i = T.rows.findIndex(x => x.node.path === parent); if (i >= 0) setCursor(i); }
        return true;
      }
    }
    return false;
  }
  function moveRow(d, n) {
    T.rowSel = Math.max(0, Math.min(n - 1, T.rowSel + d));
    renderView({ mode: 'keep' }).then(() => {
      const el = viewBody.querySelector('.sel'); if (el) el.scrollIntoView({ block: 'nearest' });
    });
  }
  function viewKey(e) {
    const k = kindOf(T.open);
    if (k === 'party') {
      const n = (T.topList || []).length;
      const down = e.key === 'j' || e.key === 'ArrowDown', up = e.key === 'k' || e.key === 'ArrowUp';
      // Past the last row, j scrolls on to the quest cards; k scrolls back before moving rows.
      if (down && T.rowSel < n - 1 && viewBody.scrollTop < 4) { moveRow(1, n); return true; }
      if (up && viewBody.scrollTop < 4) { moveRow(-1, n); return true; }
      if (down || up) return scrollBox(viewBody, e);
      if (e.key === 'g') { moveRow(-n, n); return true; }
      if (e.key === 'G') { moveRow(n, n); return true; }
      if (e.key === 'Enter' || e.key === 'l') {
        const r = (T.topList || [])[T.rowSel];
        if (r && r.key) openPath('characters/' + slug(r.key) + '.md');
        return true;
      }
      return scrollBox(viewBody, e);
    }
    if (k === 'settings') {
      const n = activeSettings().length;
      if (e.key === 'j' || e.key === 'ArrowDown') { moveRow(1, n); return true; }
      if (e.key === 'k' || e.key === 'ArrowUp') { moveRow(-1, n); return true; }
      const s = activeSettings()[T.rowSel];
      if (s && (e.key === 'Enter' || e.key === 'l' || e.key === 'ArrowRight')) { settingStep(s.k, 1); return true; }
      if (s && (e.key === 'h' || e.key === 'ArrowLeft')) { settingStep(s.k, -1); return true; }
      return false;
    }
    if (k === 'map') {
      switch (e.key) {
        case '+': case '=': zoomMap(1.25); return true;
        case '-': case '_': zoomMap(0.8); return true;
        case '0': fitMap(); return true;
        case 'h': case 'ArrowLeft': panMap(80, 0); return true;
        case 'l': case 'ArrowRight': panMap(-80, 0); return true;
        case 'k': case 'ArrowUp': panMap(0, 80); return true;
        case 'j': case 'ArrowDown': panMap(0, -80); return true;
      }
      return false;
    }
    return scrollBox(viewBody, e);
  }
  document.addEventListener('keydown', e => {
    if (e.defaultPrevented || e.isComposing) return;
    const a = document.activeElement;
    if (a === input) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    const inRoot = a && root.contains(a);
    if (a && a !== document.body && !inRoot) return;                       // modals, selects, other widgets
    if (inRoot && /^(INPUT|SELECT|TEXTAREA)$/.test(a.tagName)) return;
    if (inRoot && /^(BUTTON|A)$/.test(a.tagName) && (e.key === 'Enter' || e.key === ' ')) return;
    const pane = paneOf(a);
    if (e.key === 'Tab') {
      e.preventDefault();
      const i = ORDER.indexOf(pane || T.lastPane);
      focusPane(ORDER[(i + (e.shiftKey ? ORDER.length - 1 : 1) + ORDER.length) % ORDER.length]);
      return;
    }
    if (e.key === 'Escape') { hideMsg(); if (!pane) { e.preventDefault(); focusPane(T.lastPane || 'tree'); } return; }
    if (pane) {
      const used = pane === 'tree' ? treeKey(e) : pane === 'view' ? viewKey(e) : scrollBox(logScroll, e);
      if (used) { e.preventDefault(); return; }
    }
    if (e.key === 'i' || e.key === 'Enter') { e.preventDefault(); input.focus(); return; }
    if (e.key.length === 1) { e.preventDefault(); typeIntoInput(e.key); }
  });

  // ── SSE hook ───────────────────────────────────────────────────────────
  window._termHook = function (p) {
    if (p.stats) {
      if (p.stats.world_time) T.wt = Object.assign({}, T.wt || {}, p.stats.world_time);
      if ('quests' in p.stats) T.quests = p.stats.quests || [];
      if ('factions' in p.stats) T.factions = p.stats.factions || [];
      onStats();
    }
    if (p.scene || p.autorun_cycle || p.autorun_waiting !== undefined) renderStatus();
    if (p.dm_processing) startWait('the DM is writing…');
    if (p.text && !p.inspiration_award && !p.milestone_award && !p.milestone_spend && !p.xp_award) {
      if (p.player || p.npc || (!p.dice && !p.tutor && !p.action)) stopWait();
      if (!p.player) scheduleRefresh();
    }
    if (p.dice_request) {
      const r = p.dice_request, m = r.meta || r;
      const spec = m.spec || '1d20', mod = +m.modifier || 0;
      const adv = m.advantage && m.advantage !== 'normal' ? (String(m.advantage).startsWith('adv') ? ' adv' : ' dis') : '';
      const cmd = `/roll ${spec}${mod ? (mod > 0 ? '+' + mod : String(mod)) : ''}${m.label ? ' ' + m.label : ''}${adv}`;
      say(`The DM asks for a roll: ${m.label || spec}${m.dc ? ` (DC ${m.dc})` : ''}. Enter sends it.`, '', 15000);
      if (!input.value.trim()) setInput(cmd);
      input.focus();
    }
    if (p.clear) { T.cache = {}; scheduleRefresh(200); }
  };

  // ── start ──────────────────────────────────────────────────────────────
  T.playerKeys = Object.keys(players()).join('\n');
  buildTree();
  if (!kindOf(T.open) || (kindOf(T.open) === 'char' && !playerForPath(T.open) && T.playerKeys)) T.open = 'party';
  renderTree();
  renderPrompt();
  renderStatus();
  openPath(T.open).then(() => { if (kindOf(T.open) !== 'map') return; });
  loadMaps();
  fetch('/health', { cache: 'no-store' }).then(r => r.ok ? r.json() : null).then(h => {
    if (h && h.campaign) {
      T.campaign = h.campaign;
      $('term-tree-title').textContent = '~/' + h.campaign;
      renderPrompt(); renderStatus();
    }
  }).catch(() => {});
  // Fira Code arrives after the first layout; re-pin the log to its newest line then.
  const pinLog = () => { if (typeof scrollToBottom === 'function') { try { userScrolledUp = false; } catch (_) {} scrollToBottom(); } };
  pinLog();
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(() => setTimeout(pinLog, 50));
  input.focus();
})();
