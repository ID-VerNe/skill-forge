/* Palette picker UI state + rendering. Zero dependencies. */
(function () {
  'use strict';
  const S = window.__PICKER_STATE__;
  const byId = new Map(S.palettes.map(p => [p.id, p]));
  const ROLES = ['bg', 'surface', 'surface-2', 'fg', 'fg-muted', 'border',
    'primary', 'on-primary', 'accent', 'on-accent', 'ring'];
  const $ = id => document.getElementById(id);

  const state = {
    hue: null, tone: null, search: '',
    candidates: [], active: null,
    locks: {}, slots: {},            // paletteId -> {role: true} / {role: sourceId}
    mode: S.args.mode || 'auto',
    name: S.args.name || 'untitled'
  };

  const lockSet = pid => (state.locks[pid] = state.locks[pid] || {});
  const slotMap = pid => (state.slots[pid] = state.slots[pid] || {});
  const esc = s => String(s).replace(/[&<>"]/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function ensureActive() {
    if (!state.active || !byId.has(state.active))
      state.active = state.candidates.find(id => byId.has(id)) || null;
  }

  function modeKey() {
    if (state.mode === 'pair') return 'light';
    if (state.mode === 'auto') return byId.get(state.active)?.preferredMode || 'light';
    return state.mode;
  }

  function effectiveRoles(p) {
    if (!p) return {};
    const roles = Object.assign({}, p.tokens[modeKey()].roles);
    const slots = slotMap(p.id);
    for (const role of Object.keys(slots)) {
      const src = byId.get(slots[role]);
      if (src) roles[role] = src.tokens[modeKey()].roles[role];
    }
    return roles;
  }

  function status(text, kind) {
    const el = $('status');
    el.textContent = text;
    el.className = 'statusbar' + (kind ? ' ' + kind : '');
  }

  function matches(p) {
    if (state.hue && p.tags.hueFamily !== state.hue) return false;
    if (state.tone && p.tags.tone !== state.tone) return false;
    if (!state.search) return true;
    const hay = [p.name, p.id, p.notes, p.tags.hueFamily, p.tags.tone,
      ...p.tags.mood, ...p.tags.moodZh, ...p.tags.scenes].join(' ').toLowerCase();
    return hay.includes(state.search.toLowerCase());
  }

  function renderChips() {
    const hueSet = [...new Set(S.palettes.map(p => p.tags.hueFamily))];
    const toneSet = [...new Set(S.palettes.map(p => p.tags.tone))];
    const chip = (value, kind, current) =>
      `<button class="chip ${current === value ? 'on' : ''}" data-kind="${kind}" data-value="${value === null ? '' : esc(value)}">${esc(value === null ? '全部' : value)}</button>`;
    $('hue-chips').innerHTML = chip(null, 'hue', state.hue) +
      hueSet.map(v => chip(v, 'hue', state.hue)).join('');
    $('tone-chips').innerHTML = chip(null, 'tone', state.tone) +
      toneSet.map(v => chip(v, 'tone', state.tone)).join('');
  }

  function renderCards() {
    const visible = S.palettes.filter(matches);
    $('visible-count').textContent = `${visible.length}/${S.palettes.length}`;
    $('card-list').innerHTML = visible.map(p => {
      const selected = state.candidates.includes(p.id);
      return `<div class="pal-card ${selected ? 'selected' : ''} ${state.active === p.id ? 'active' : ''}"
        data-id="${p.id}">
        <div class="pal-head"><strong>${esc(p.name)}</strong><em>${p.id} · ${esc(p.tags.hueFamily)}</em></div>
        <div class="mini">${p.stops.map(s => `<i style="background:${s.hex}"></i>`).join('')}</div>
        <div class="pal-tags">${esc(p.tags.moodZh.join(' / '))} · ${esc(p.tags.scenes[0])}</div>
      </div>`;
    }).join('') || '<p class="hint">没有匹配的配色，清掉筛选条件试试。</p>';
  }

  function renderCandidates() {
    $('candidate-count').textContent = `${state.candidates.length}/3`;
    if (!state.candidates.length) {
      $('candidate-strip').innerHTML = '<p class="hint">从左侧点选 1–3 组配色。</p>';
      $('role-panel').innerHTML = '';
      return;
    }
    $('candidate-strip').innerHTML = '<div class="candidate-grid">' +
      state.candidates.map(id => {
        const p = byId.get(id);
        return `<div class="candidate ${state.active === id ? 'active' : ''}">
          <header data-activate="${id}"><strong>${esc(p.name)}</strong>
            <button data-remove="${id}" title="移出候选">×</button></header>
          <div class="band">${p.stops.map(s => `<i style="background:${s.hex}" title="${s.hex}"></i>`).join('')}</div>
        </div>`;
      }).join('') + '</div>';

    const p = byId.get(state.active);
    const roles = effectiveRoles(p);
    const slots = slotMap(p.id);
    const locks = lockSet(p.id);
    const rows = ROLES.map(role => {
      const sourceId = slots[role];
      const from = sourceId && sourceId !== p.id
        ? `<span class="overridden">← ${esc(byId.get(sourceId).name)}</span>` : '';
      return `<tr><td>${role}</td>
        <td><span class="swatch" style="background:${roles[role]}"></span><code>${roles[role]}</code> ${from}</td>
        <td><button class="lock ${locks[role] ? 'on' : ''}" data-lock="${role}">${locks[role] ? '已锁' : '锁定'}</button></td></tr>`;
    }).join('');
    const sources = state.candidates.filter(id => id !== state.active)
      .map(id => `<option value="${id}">${esc(byId.get(id).name)}</option>`).join('');

    $('role-panel').innerHTML = `
      <div class="section-title">${esc(p.name)} · ${modeKey()} 角色</div>
      <table class="role-table"><tbody>${rows}</tbody></table>
      <div class="section-title">锁槽换槽</div>
      <div class="swap">
        <select id="swap-role">${ROLES.map(r => `<option value="${r}">${r}</option>`).join('')}</select>
        <select id="swap-source" ${sources ? '' : 'disabled'}>
          <option value="">${sources ? '选择来源配色' : '先加第二个候选'}</option>${sources}
        </select>
        <button id="swap-go" ${sources ? '' : 'disabled'}>换入并锁定</button>
        <button id="swap-clear">清除换槽</button>
      </div>`;
  }

  function renderPreview() {
    const root = $('preview-root');
    $('mode-label').textContent = state.mode;
    if (!state.active) { root.innerHTML = '<p class="hint">选一组配色后显示预览。</p>'; return; }
    const roles = effectiveRoles(byId.get(state.active));
    Object.entries(roles).forEach(([k, v]) => root.style.setProperty('--' + k, v));
    root.innerHTML = `
      <strong>${esc(byId.get(state.active).name)}</strong>
      <div class="prev-row">
        <button class="prev-primary">Primary</button>
        <button class="prev-accent">Accent</button>
        <span class="prev-chip">chip</span>
      </div>
      <div class="prev-card">Surface card · <span class="prev-muted">muted secondary text</span></div>
      <p class="prev-muted" style="font-size:11px">${modeKey()} · ${esc(byId.get(state.active).name)}</p>`;
  }

  function renderAll() {
    if (!['auto', 'pair', 'light', 'dark'].includes(state.mode)) state.mode = 'auto';
    ensureActive();
    renderChips(); renderCards(); renderCandidates(); renderPreview();
  }

  function addCandidate(id) {
    if (state.candidates.includes(id)) {
      state.candidates = state.candidates.filter(x => x !== id);
      if (state.active === id) state.active = state.candidates[0] || null;
    } else {
      if (state.candidates.length >= 3) { status('最多 3 个候选，先移出一个。', 'error'); return; }
      state.candidates.push(id);
      state.active = id;
    }
    renderAll();
  }

  $('search').addEventListener('input', e => { state.search = e.target.value; renderCards(); });
  $('hue-chips').addEventListener('click', e => {
    const b = e.target.closest('[data-kind]'); if (!b) return;
    const v = b.dataset.value || null;
    state.hue = state.hue === v ? null : v; renderAll();
  });
  $('tone-chips').addEventListener('click', e => {
    const b = e.target.closest('[data-kind]'); if (!b) return;
    const v = b.dataset.value || null;
    state.tone = state.tone === v ? null : v; renderAll();
  });
  $('card-list').addEventListener('click', e => {
    const card = e.target.closest('[data-id]'); if (card) addCandidate(card.dataset.id);
  });
  $('candidate-strip').addEventListener('click', e => {
    const rm = e.target.closest('[data-remove]');
    if (rm) { e.stopPropagation(); addCandidate(rm.dataset.remove); return; }
    const act = e.target.closest('[data-activate]');
    if (act) { state.active = act.dataset.activate; renderAll(); }
  });
  $('role-panel').addEventListener('click', e => {
    const lock = e.target.closest('[data-lock]');
    if (lock) {
      const set = lockSet(state.active), role = lock.dataset.lock;
      if (set[role]) delete set[role]; else set[role] = true;
      renderCandidates(); return;
    }
    if (e.target.closest('#swap-go')) {
      const role = $('swap-role').value, src = $('swap-source').value;
      if (!src) { status('先选来源配色。', 'error'); return; }
      slotMap(state.active)[role] = src;
      lockSet(state.active)[role] = true;
      renderAll(); status(`已用 ${byId.get(src).name} 的 ${role} 替换并锁定。`, 'ok'); return;
    }
    if (e.target.closest('#swap-clear')) {
      const cleared = Object.keys(slotMap(state.active));
      const locks = lockSet(state.active);
      cleared.forEach(role => { delete locks[role]; });
      state.slots[state.active] = {};
      renderAll(); status('已清除换槽与相应锁定。'); return;
    }
  });
  $('name').addEventListener('input', e => { state.name = e.target.value; });
  $('mode').addEventListener('change', e => { state.mode = e.target.value; renderAll(); });

  $('confirm').addEventListener('click', async () => {
    if (!state.active) { status('至少选一组配色。', 'error'); return; }
    const locks = Object.keys(lockSet(state.active));
    const payload = {
      paletteId: state.active,
      mode: state.mode,
      name: state.name,
      locks,
      slotSources: slotMap(state.active),
      tweaks: {},
      brandHex: null,
      override: false
    };
    const btn = $('confirm');
    btn.disabled = true;
    try {
      const resp = await fetch('/api/select', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await resp.json();
      if (!resp.ok) { status(`失败：${data.error}`, 'error'); return; }
      status(`已写入 ${data.selection} · scheme #${data.schemeId} · 服务即将退出`, 'ok');
    } catch (err) {
      status(`请求失败：${err.message}`, 'error');
    } finally { btn.disabled = false; }
  });

  async function loadHistory() {
    try {
      const data = await (await fetch('/api/history')).json();
      $('history').innerHTML = '<option value="">— 最近方案 —</option>' +
        data.schemes.map(s => `<option value="${s.id}">${esc(s.name)} · ${esc(s.palette_id)} · ${esc(s.mode)}</option>`).join('');
    } catch (e) { /* history is optional */ }
  }
  $('history').addEventListener('change', async e => {
    if (!e.target.value) return;
    const data = await (await fetch('/api/history')).json();
    const row = data.schemes.find(s => String(s.id) === e.target.value);
    if (!row || !byId.has(row.palette_id)) { status('历史方案引用的配色不存在。', 'error'); return; }
    const mode = ['auto', 'pair', 'light', 'dark'].includes(row.mode) ? row.mode : 'auto';
    state.candidates = [row.palette_id];
    state.active = row.palette_id;
    state.mode = mode;
    $('mode').value = mode;
    state.name = row.name;
    $('name').value = row.name;
    state.locks = {}; state.slots = {};
    renderAll(); status(`已载入历史方案 ${row.name}`);
  });

  $('use-label').textContent = S.args.use;
  $('name').value = state.name;
  $('mode').value = state.mode;
  loadHistory();
  renderAll();
})();
