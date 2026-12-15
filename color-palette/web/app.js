/* Palette picker UI state + rendering. Zero dependencies. */
(function () {
  'use strict';
  const S = window.__PICKER_STATE__;
  const byId = new Map(S.palettes.map(p => [p.id, p]));
  const forgeById = new Map();
  const getPalette = id => byId.get(id) || forgeById.get(id);
  const ROLES = ['bg', 'surface', 'surface-2', 'fg', 'fg-muted', 'border',
    'primary', 'on-primary', 'accent', 'on-accent', 'ring'];
  const $ = id => document.getElementById(id);

  const state = {
    hue: null, tone: null, search: '',
    sourceMode: S.args.primary ? 'forge' : 'library',
    forge: {
      primary: S.args.primary || S.args.brand || '#0055FF',
      accent: S.args.accent || '#FF6B35',
      accentAuto: S.args.primary ? !S.args.accent : true,
      brandPolicy: S.args.brandPolicy || 'adaptive',
      candidates: []
    },
    candidates: [], active: null,
    lastSwapRole: 'bg',
    locks: {}, slots: {},            // paletteId -> {role: true} / {role: sourceId}
    tweaks: {}, brands: {}, previewRoles: {}, previewMeta: {},
    mode: S.args.mode || 'auto',
    // Explicit contrast contract. 'AAA' is the project default; switching to
    // 'AA' relaxes only body text on canvas (7:1 -> 4.5:1) and is recorded in
    // the export + DB, so a weaker contract never passes as the default one.
    standard: 'AAA',
    name: S.args.name || 'untitled'
  };

  const lockSet = pid => (state.locks[pid] = state.locks[pid] || {});
  const slotMap = pid => (state.slots[pid] = state.slots[pid] || {});
  const esc = s => String(s).replace(/[&<>"]/g, c =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));

  function ensureActive() {
    if (!state.active || !getPalette(state.active))
      state.active = state.candidates.find(id => getPalette(id)) || null;
  }

  function modeKey() {
    if (state.mode === 'pair') return 'light';
    if (state.mode === 'auto') return getPalette(state.active)?.preferredMode || 'light';
    return state.mode;
  }

  function effectiveRoles(p) {
    if (!p) return {};
    const mk = modeKey();
    const cached = state.previewRoles[p.id] && state.previewRoles[p.id][mk];
    const base = cached || (p.tokens[mk] && (p.tokens[mk].roles || p.tokens[mk])) || {};
    const roles = Object.assign({}, base);
    const slots = slotMap(p.id);
    for (const role of Object.keys(slots)) {
      const src = getPalette(slots[role]);
      if (src) {
        const srcRoles = src.tokens[mk] && (src.tokens[mk].roles || src.tokens[mk]);
        if (srcRoles && srcRoles[role]) roles[role] = srcRoles[role];
      }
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

  const HUE_LABELS = {
    aurora: '极光 aurora', blue: '蓝 blue', coral: '珊瑚 coral', earth: '大地 earth',
    green: '绿 green', lime: '青柠 lime', multi: '多彩 multi', neutral: '中性 neutral',
    orange: '橙 orange', pink: '粉 pink', red: '红 red', teal: '青 teal',
    violet: '紫 violet', yellow: '黄 yellow'
  };
  const TONE_LABELS = { dark: '深 dark', light: '浅 light', mid: '中 mid' };
  const MODE_LABELS = {
    auto: '自动 · 卡片默认', pair: '成对 light + dark', light: '仅亮色', dark: '仅暗色'
  };
  const USE_LABELS = {
    landing: '落地页 landing', dashboard: '仪表盘 dashboard',
    docs: '文档站 docs', mobile: '移动端 mobile'
  };
  const labelOf = (map, k) => (Object.hasOwn(map, k) ? map[k] : k);

  function renderChips() {
    const hueSet = [...new Set(S.palettes.map(p => p.tags.hueFamily))];
    const toneSet = [...new Set(S.palettes.map(p => p.tags.tone))];
    const chip = (value, kind, current, map) => {
      const text = value === null ? '全部' : labelOf(map, value);
      return `<button class="chip ${current === value ? 'on' : ''}" data-kind="${kind}" data-value="${value === null ? '' : esc(value)}">${esc(text)}</button>`;
    };
    $('hue-chips').innerHTML = chip(null, 'hue', state.hue, HUE_LABELS) +
      hueSet.map(v => chip(v, 'hue', state.hue, HUE_LABELS)).join('');
    $('tone-chips').innerHTML = chip(null, 'tone', state.tone, TONE_LABELS) +
      toneSet.map(v => chip(v, 'tone', state.tone, TONE_LABELS)).join('');
  }

  function renderCards() {
    const list = $('card-list');
    const focused = document.activeElement && list.contains(document.activeElement)
      ? document.activeElement.closest('.pal-card[data-id]') : null;
    const focusId = focused ? focused.dataset.id : null;
    const visible = S.palettes.filter(matches);
    $('visible-count').textContent = `${visible.length}/${S.palettes.length}`;
    list.innerHTML = visible.map(p => {
      const selected = state.candidates.includes(p.id);
      const hueText = labelOf(HUE_LABELS, p.tags.hueFamily);
      const label = `${p.name}（${p.id}，${hueText}，${p.tags.moodZh.join('/')}，${p.tags.scenes[0]}）`;
      return `<button type="button" class="pal-card ${selected ? 'selected' : ''} ${state.active === p.id ? 'active' : ''}"
        data-id="${esc(p.id)}" aria-pressed="${selected ? 'true' : 'false'}" aria-label="${esc(label)}">
        <span class="pal-head"><strong>${esc(p.name)}</strong><em>${p.id} · ${esc(hueText)}</em></span>
        <span class="mini">${p.stops.map(s => `<i style="background:${s.hex}"></i>`).join('')}</span>
        <span class="pal-tags">${esc(p.tags.moodZh.join(' / '))} · ${esc(p.tags.scenes[0])}</span>
      </button>`;
    }).join('') || '<p class="hint">没有匹配的配色，清掉筛选条件试试。</p>';
    if (focusId) {
      const next = list.querySelector(`.pal-card[data-id="${CSS.escape(focusId)}"]`);
      if (next) next.focus({ preventScroll: true });
    }
  }

  function renderForgeCards() {
    const list = $('forge-card-list');
    if (!list) return;
    if (!state.forge.candidates.length) {
      list.innerHTML = '<p class="hint">点击「生成候选」即可产出双色候选。</p>';
      return;
    }
    list.innerHTML = state.forge.candidates.map(c => {
      const selected = state.candidates.includes(c.id);
      const ratio = c.contrast && c.contrast.light ? c.contrast.light.fgOnBg.toFixed(1) : '—';
      return `<button type="button" class="pal-card ${selected ? 'selected' : ''} ${state.active === c.id ? 'active' : ''}"
        data-id="${esc(c.id)}" aria-pressed="${selected ? 'true' : 'false'}" aria-label="${esc(c.name)}">
        <span class="pal-head"><strong>${esc(c.name)}</strong><em>${esc(c.id)} · ${ratio}:1</em></span>
        <span class="mini">${(c.stops || []).map(s => `<i style="background:${s.hex}"></i>`).join('')}</span>
        <span class="pal-tags">${esc(c.blurb || '')}</span>
      </button>`;
    }).join('');
  }

  function renderSourceMode() {
    const libPanel = $('library-panel');
    const forgePanel = $('forge-panel');
    if (!libPanel || !forgePanel) return;
    const isForge = state.sourceMode === 'forge';
    libPanel.hidden = isForge;
    forgePanel.hidden = !isForge;
    document.querySelectorAll('.source-tab').forEach(btn => {
      const on = btn.dataset.source === state.sourceMode;
      btn.classList.toggle('on', on);
      btn.setAttribute('aria-selected', String(on));
    });
    if (isForge) {
      $('visible-count').textContent = `${state.forge.candidates.length} 组`;
      renderForgeCards();
    }
  }

  function roleRowsHtml(p) {
    const roles = effectiveRoles(p);
    const slots = slotMap(p.id);
    const locks = lockSet(p.id);
    return ROLES.map(role => {
      const sourceId = slots[role];
      const srcPal = sourceId && getPalette(sourceId);
      const from = sourceId && sourceId !== p.id && srcPal
        ? `<span class="overridden">← ${esc(srcPal.name)}</span>` : '';
      return `<tr><td>${role}</td>
        <td><span class="swatch" style="background:${roles[role]}"></span><code>${roles[role]}</code> ${from}</td>
        <td><button class="lock ${locks[role] ? 'on' : ''}" data-lock="${role}">${locks[role] ? '已锁' : '锁定'}</button></td></tr>`;
    }).join('');
  }

  // Refresh only the role table rows so slider/color inputs keep DOM identity.
  function refreshRoleTable() {
    const box = $('role-rows');
    const p = state.active && getPalette(state.active);
    if (box && p) box.innerHTML = roleRowsHtml(p);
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
        const p = getPalette(id);
        return `<div class="candidate ${state.active === id ? 'active' : ''}">
          <header data-activate="${id}"><strong>${esc(p.name)}</strong>
            <button data-remove="${id}" title="移出候选">×</button></header>
          <div class="band">${p.stops.map(s => `<i style="background:${s.hex}" title="${s.hex}"></i>`).join('')}</div>
        </div>`;
      }).join('') + '</div>';

    const p = getPalette(state.active);
    const sources = state.candidates.filter(id => id !== state.active)
      .map(id => `<option value="${id}">${esc(getPalette(id).name)}</option>`).join('');

    const modeZh = modeKey() === 'dark' ? '暗色' : '亮色';
    $('role-panel').innerHTML = `
      <div class="section-title">${esc(p.name)} · ${modeZh}角色</div>
      <table class="role-table"><tbody id="role-rows">${roleRowsHtml(p)}</tbody></table>
      <div class="section-title">借用其他配色角色（锁定并替换）</div>
      <div class="swap">
        <select id="swap-role">${ROLES.map(r => `<option value="${r}" ${state.lastSwapRole === r ? 'selected' : ''}>${r}</option>`).join('')}</select>
        <select id="swap-source" ${sources ? '' : 'disabled'}>
          <option value="">${sources ? '选择来源配色' : '先加第二个候选'}</option>${sources}
        </select>
        <button id="swap-go" ${sources ? '' : 'disabled'}>换入并锁定</button>
        <button id="swap-clear">清除换槽</button>
      </div>
      <div class="section-title">微调亮度与色相（保持饱和度）</div>
      <div class="tweaks">
        <label>亮度 L <input type="range" id="tweak-l" min="-15" max="15" step="1"
          value="${(state.tweaks[p.id] || {}).lightness || 0}">
          <b id="tweak-l-v">${(state.tweaks[p.id] || {}).lightness || 0}</b></label>
        <label>色相 H <input type="range" id="tweak-h" min="-60" max="60" step="1"
          value="${(state.tweaks[p.id] || {}).hue || 0}">
          <b id="tweak-h-v">${(state.tweaks[p.id] || {}).hue || 0}°</b></label>
        <label>品牌主色 <input type="color" id="brand-hex"
          value="${state.brands[p.id] || (p.id.startsWith('forge-') ? state.forge.primary : '#0055FF')}">
          <button id="brand-apply">应用</button>
          <button id="brand-clear">清除</button></label>
        <p class="hint">应用品牌主色后将按品牌色重算整套色阶。</p>
        <p id="tweak-note" class="hint">${tweakNote()}</p>
      </div>`;
  }

  function renderPreview() {
    const root = $('preview-root');
    $('mode-label').textContent = labelOf(MODE_LABELS, state.mode);
    if (!state.active) { root.innerHTML = '<p class="hint">选一组配色后显示预览。</p>'; return; }
    const roles = effectiveRoles(getPalette(state.active));
    window.Preview.render(root, roles, modeKey(), S.args.use);
  }

  function currentGate() {
    const meta = state.active && state.previewMeta[state.active];
    return meta && meta.mode === state.mode && meta.standard === state.standard
      ? meta.data.gate : null;
  }

  const GATE_METRIC_COPY = {
    fgOnBg: {
      title: '正文与背景对比度不足',
      pair: 'fg on bg',
      hint: '把 fg（正文色）调深/调亮，或在角色表替换 bg（背景色）。'
    },
    mutedOnBg: {
      title: '次要文字与背景对比度不足',
      pair: 'fg-muted on bg',
      hint: '把 fg-muted（次要文字色）向正文色方向调整，或替换 bg（背景色）。'
    },
    onPrimary: {
      title: '主按钮文字与主色对比度不足',
      pair: 'on-primary on primary',
      hint: '调整 on-primary（按钮文字色）或 primary（主色）的亮度。'
    },
    onAccent: {
      title: '强调文字与强调色对比度不足',
      pair: 'on-accent on accent',
      hint: '调整 on-accent（强调文字色）或 accent（强调色）的亮度。'
    },
    primaryOnBg: {
      title: '主色与背景对比度不足',
      pair: 'primary on bg',
      hint: '调整 primary（主色）或 bg（背景色）亮度，避免主色在背景上过淡。'
    }
  };

  function formatGateFailure(f) {
    const modeZh = f.mode === 'dark' ? '暗色模式' : f.mode === 'light' ? '亮色模式' : esc(f.mode);
    const copy = GATE_METRIC_COPY[f.metric] || {
      title: '对比度未达标',
      pair: esc(f.metric),
      hint: '请在角色表调整对应前景色与背景色的亮度差。'
    };
    const actual = f.actual == null ? '—' : esc(f.actual);
    const min = f.min == null ? '—' : esc(f.min);
    return `<div class="gate-item">
      <div><strong>${modeZh} · ${copy.title}</strong>（当前 ${actual}:1，标准 ${min}:1）。${copy.hint}</div>
      <div class="gate-tech">${copy.pair} · ${actual}:1 &lt; ${min}:1</div>
    </div>`;
  }

  // AA only relaxes body text on canvas (7:1 -> 4.5:1). Offering the switch is
  // therefore only honest when every current failure is that one metric and it
  // would actually clear at 4.5:1; anything else stays behind the override.
  const AA_BODY_MIN = 4.5;

  function aaWouldPass(gate) {
    return !!gate && !gate.ok && gate.failures.length > 0 &&
      gate.failures.every(f => f.metric === 'fgOnBg' && f.actual != null &&
        f.actual >= AA_BODY_MIN);
  }

  function renderStandardChip() {
    const btn = $('gate-standard');
    if (!btn) return;
    if (state.standard === 'AA') {
      btn.hidden = false;
      btn.classList.add('aa');
      btn.textContent = '当前按 AA 标准 4.5:1 验收 · 恢复 AAA 7:1';
      return;
    }
    btn.classList.remove('aa');
    const gate = currentGate();
    if (aaWouldPass(gate)) {
      btn.hidden = false;
      btn.textContent = '改为 AA 标准 4.5:1（正文放宽到 AA 仍达标）';
    } else {
      btn.hidden = true;
      btn.textContent = '';
    }
  }

  function renderGateBanner() {
    const banner = $('gate-banner');
    if (!banner) return;
    renderStandardChip();
    const gate = currentGate();
    if (!gate || gate.ok) { banner.hidden = true; return; }
    banner.hidden = false;
    const detail = $('gate-detail');
    if (detail) detail.innerHTML = gate.failures.map(formatGateFailure).join('');
  }

  function tweakNote() {
    const meta = state.active && state.previewMeta[state.active];
    if (!meta || meta.mode !== state.mode || meta.standard !== state.standard)
      return '未应用微调。';
    const d = meta.data;
    const de = (d.deltaE || []).length
      ? ` 色差 ΔEok ${d.deltaE.join(' / ')}（越小越接近品牌色，< 2 肉眼几乎无差）` : '';
    return (d.gamutClamped ? '⚠ 已做色域钳制。' : '色域内。') + de;
  }

  let previewTimer = null;
  function requestPreview() {
    if (!state.active) return;
    clearTimeout(previewTimer);
    previewTimer = setTimeout(async () => {
      // active may have been cleared (last candidate removed) during debounce.
      if (!state.active) return;
      const token = state.active + '|' + state.mode + '|' + state.standard;
      const body = {
        paletteId: state.active, mode: state.mode,
        standard: state.standard,
        tweaks: state.tweaks[state.active] || {},
        brandHex: state.brands[state.active] || null,
        slotSources: slotMap(state.active)
      };
      if (state.active.startsWith('forge-')) {
        body.forge = {
          primary: state.forge.primary,
          accent: state.forge.accentAuto ? null : state.forge.accent,
          brandPolicy: state.forge.brandPolicy
        };
      }
      try {
        const resp = await fetch('/api/preview', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body)
        });
        const data = await resp.json();
        if (!resp.ok) { status(`预览失败：${data.error}`, 'error'); return; }
        if (token !== state.active + '|' + state.mode + '|' + state.standard) return;  // stale response
        state.previewRoles[state.active] = data.roles;
        state.previewMeta[state.active] = {
          mode: state.mode, standard: state.standard, data
        };
        refreshRoleTable(); renderPreview(); renderGateBanner();
        const note = $('tweak-note');
        if (note) note.textContent = tweakNote();
      } catch (err) { status(`预览失败：${err.message}`, 'error'); }
    }, 120);
  }

  function updateConfirmButton() {
    const btn = $('confirm');
    if (!btn) return;
    const hasActive = !!state.active;
    btn.disabled = !hasActive;
    btn.textContent = hasActive ? '确认并生成' : '先选配色';
  }

  function renderAll() {
    if (!['auto', 'pair', 'light', 'dark'].includes(state.mode)) state.mode = 'auto';
    ensureActive();
    renderChips(); renderCards(); renderSourceMode(); renderCandidates(); renderPreview(); renderGateBanner(); updateConfirmButton();
  }

  async function requestForge() {
    try {
      const resp = await fetch('/api/forge', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          primary: state.forge.primary,
          accent: state.forge.accentAuto ? null : state.forge.accent,
          brandPolicy: state.forge.brandPolicy,
          standard: state.standard
        })
      });
      const data = await resp.json();
      if (!resp.ok) { status(`生成失败：${data.error}`, 'error'); return; }
      forgeById.clear();
      state.forge.candidates = (data.candidates || []).map(c => {
        const item = Object.assign({}, c, { id: c.slug });
        forgeById.set(item.id, item);
        return item;
      });
      if (state.forge.accentAuto && data.accent) {
        state.forge.accent = data.accent;
        const accPicker = $('forge-accent');
        const accHex = $('forge-accent-hex');
        if (accPicker) accPicker.value = data.accent;
        if (accHex) accHex.value = data.accent;
      }
      renderAll();
      if (state.active && state.active.startsWith('forge-')) requestPreview();
      status(`已生成 ${state.forge.candidates.length} 组双色候选（主色 ${data.primary}，强调色 ${data.accent}）。`, 'ok');
    } catch (err) {
      status(`生成失败：${err.message}`, 'error');
    }
  }

  function addCandidate(id) {
    let activeChanged = false;
    if (state.candidates.includes(id)) {
      state.candidates = state.candidates.filter(x => x !== id);
      if (state.active === id) {
        state.active = state.candidates[0] || null;
        activeChanged = true;
      }
    } else {
      if (state.candidates.length >= 3) { status('最多 3 个候选，先移出一个。', 'error'); return; }
      state.candidates.push(id);
      if (!state.active) {
        state.active = id;
        activeChanged = true;
      } else {
        const added = getPalette(id);
        status(`已将 ${added ? added.name : id} 加入候选对比（点击候选卡片可切换当前预览）。`);
      }
    }
    // Newly activated palette needs a preview round-trip, otherwise the gate
    // (and its banner) never gets evaluated until a slider is touched.
    renderAll();
    if (activeChanged) requestPreview();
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
  const forgeCardList = $('forge-card-list');
  if (forgeCardList) {
    forgeCardList.addEventListener('click', e => {
      const card = e.target.closest('[data-id]'); if (card) addCandidate(card.dataset.id);
    });
  }
  document.querySelectorAll('.source-tab').forEach(btn => {
    btn.addEventListener('click', () => {
      state.sourceMode = btn.dataset.source;
      renderAll();
      if (state.sourceMode === 'forge' && !state.forge.candidates.length) requestForge();
    });
  });
  const forgePrimary = $('forge-primary');
  const forgePrimaryHex = $('forge-primary-hex');
  const forgeAccent = $('forge-accent');
  const forgeAccentHex = $('forge-accent-hex');
  const forgeAccentAuto = $('forge-accent-auto');
  const forgePolicy = $('forge-policy');
  const forgeRun = $('forge-run');
  if (forgePrimary && forgePrimaryHex) {
    forgePrimary.addEventListener('input', e => {
      state.forge.primary = e.target.value.toUpperCase();
      forgePrimaryHex.value = state.forge.primary;
      Object.keys(state.brands).forEach(k => { if (k.startsWith('forge-')) delete state.brands[k]; });
      requestForge();
    });
    forgePrimaryHex.addEventListener('change', e => {
      if (/^#[0-9a-fA-F]{6}$/.test(e.target.value)) {
        state.forge.primary = e.target.value.toUpperCase();
        forgePrimary.value = state.forge.primary;
        Object.keys(state.brands).forEach(k => { if (k.startsWith('forge-')) delete state.brands[k]; });
        requestForge();
      }
    });
  }
  if (forgeAccent && forgeAccentHex && forgeAccentAuto) {
    forgeAccentAuto.addEventListener('change', e => {
      state.forge.accentAuto = e.target.checked;
      forgeAccent.disabled = e.target.checked;
      forgeAccentHex.disabled = e.target.checked;
      requestForge();
    });
    forgeAccent.addEventListener('input', e => {
      state.forge.accent = e.target.value.toUpperCase();
      forgeAccentHex.value = state.forge.accent;
      requestForge();
    });
    forgeAccentHex.addEventListener('change', e => {
      if (/^#[0-9a-fA-F]{6}$/.test(e.target.value)) {
        state.forge.accent = e.target.value.toUpperCase();
        forgeAccent.value = state.forge.accent;
        requestForge();
      }
    });
  }
  if (forgePolicy) {
    forgePolicy.addEventListener('change', e => {
      state.forge.brandPolicy = e.target.value;
      requestForge();
    });
  }
  if (forgeRun) {
    forgeRun.addEventListener('click', () => requestForge());
  }
  $('candidate-strip').addEventListener('click', e => {
    const rm = e.target.closest('[data-remove]');
    if (rm) { e.stopPropagation(); addCandidate(rm.dataset.remove); return; }
    const act = e.target.closest('[data-activate]');
    if (act) {
      state.active = act.dataset.activate;
      clearTimeout(previewTimer);
      renderAll(); requestPreview();
    }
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
      state.lastSwapRole = role;
      if (!src) { status('先选来源配色。', 'error'); return; }
      slotMap(state.active)[role] = src;
      lockSet(state.active)[role] = true;
      renderAll(); requestPreview();
      status(`已用 ${getPalette(src).name} 的 ${role} 替换并锁定。`, 'ok'); return;
    }
    if (e.target.closest('#swap-clear')) {
      const cleared = Object.keys(slotMap(state.active));
      const locks = lockSet(state.active);
      cleared.forEach(role => { delete locks[role]; });
      state.slots[state.active] = {};
      renderAll(); requestPreview(); status('已清除换槽与相应锁定。'); return;
    }
  });
  $('role-panel').addEventListener('change', e => {
    if (e.target.id === 'swap-role') state.lastSwapRole = e.target.value;
  });
  $('role-panel').addEventListener('input', e => {
    if (!state.active || !['tweak-l', 'tweak-h'].includes(e.target.id)) return;
    const t = state.tweaks[state.active] = state.tweaks[state.active] || {};
    if (e.target.id === 'tweak-l') {
      t.lightness = Number(e.target.value);
      $('tweak-l-v').textContent = String(t.lightness);
    } else {
      t.hue = Number(e.target.value);
      $('tweak-h-v').textContent = t.hue + '°';
    }
    requestPreview();
  });

  $('role-panel').addEventListener('click', e => {
    if (!state.active) return;
    if (e.target.closest('#brand-apply')) {
      const input = $('brand-hex');
      if (input && /^#[0-9a-fA-F]{6}$/.test(input.value)) {
        state.brands[state.active] = input.value;
        requestPreview(); status('已应用品牌色重算。', 'ok');
      }
    }
    if (e.target.closest('#brand-clear')) {
      delete state.brands[state.active];
      delete state.previewMeta[state.active];
      delete state.previewRoles[state.active];
      renderAll(); requestPreview(); status('已清除品牌色。');
    }
  });

  $('name').addEventListener('input', e => { state.name = e.target.value; });
  $('mode').addEventListener('change', e => {
    state.mode = e.target.value; clearTimeout(previewTimer); renderAll(); requestPreview();
  });

  const resetAllBtn = $('reset-all');
  if (resetAllBtn) {
    resetAllBtn.addEventListener('click', () => {
      clearTimeout(previewTimer);
      state.hue = null; state.tone = null; state.search = '';
      state.sourceMode = 'library';
      state.forge.primary = S.args.brand || '#0055FF';
      state.forge.accent = '#FF6B35';
      state.forge.accentAuto = true;
      state.forge.brandPolicy = 'adaptive';
      state.forge.candidates = [];
      forgeById.clear();
      if ($('forge-primary')) $('forge-primary').value = state.forge.primary;
      if ($('forge-primary-hex')) $('forge-primary-hex').value = state.forge.primary;
      if ($('forge-accent')) { $('forge-accent').value = state.forge.accent; $('forge-accent').disabled = true; }
      if ($('forge-accent-hex')) { $('forge-accent-hex').value = state.forge.accent; $('forge-accent-hex').disabled = true; }
      if ($('forge-accent-auto')) $('forge-accent-auto').checked = true;
      if ($('forge-policy')) $('forge-policy').value = 'adaptive';
      state.candidates = []; state.active = null;
      state.locks = {}; state.slots = {};
      state.tweaks = {}; state.brands = {};
      state.previewRoles = {}; state.previewMeta = {};
      state.lastSwapRole = 'bg';
      state.standard = 'AAA';
      state.mode = S.args.mode || 'auto';
      state.name = S.args.name || 'untitled';
      $('search').value = '';
      $('mode').value = state.mode;
      $('name').value = state.name;
      const historySel = $('history');
      if (historySel) historySel.value = '';
      const overrideBox = $('gate-override');
      if (overrideBox) overrideBox.checked = false;
      renderAll();
      status('已重置全部选择与微调。');
    });
  }

  const gateFocusBtn = $('gate-focus-roles');
  if (gateFocusBtn) {
    gateFocusBtn.addEventListener('click', () => {
      const panel = $('role-panel');
      if (!panel) return;
      panel.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      const target = panel.querySelector('select, button, input');
      if (target) target.focus({ preventScroll: true });
    });
  }

  const stdBtn = $('gate-standard');
  if (stdBtn) {
    stdBtn.addEventListener('click', () => {
      state.standard = state.standard === 'AAA' ? 'AA' : 'AAA';
      clearTimeout(previewTimer);
      renderGateBanner();   // drop the stale gate immediately, flip the chip
      renderPreview();
      requestPreview();
      status(state.standard === 'AA'
        ? '已切换为 AA 标准（正文 4.5:1）；生成时会记录该标准。'
        : '已恢复 AAA 标准（正文 7:1）。');
    });
  }

  $('confirm').addEventListener('click', async () => {
    if (!state.active) { status('至少选一组配色。', 'error'); return; }
    const gate = currentGate();
    const overrideBox = $('gate-override');
    // Only record an override when the gate actually failed; a stale checkbox
    // must not mark a compliant scheme as overridden in the DB.
    const override = !!(overrideBox && overrideBox.checked && gate && !gate.ok);
    if (gate && !gate.ok && !override) {
      renderGateBanner();
      status(`对比度不达标（当前标准 ${state.standard}）：请确认风险后勾选覆盖，`
        + '或先切到 AA 标准，再点确认。', 'error');
      return;
    }
    const locks = Object.keys(lockSet(state.active));
    const payload = {
      paletteId: state.active,
      mode: state.mode,
      standard: state.standard,
      name: state.name,
      locks,
      slotSources: slotMap(state.active),
      tweaks: state.tweaks[state.active] || {},
      brandHex: state.brands[state.active] || null,
      override: override
    };
    if (state.active.startsWith('forge-')) {
      payload.forge = {
        primary: state.forge.primary,
        accent: state.forge.accentAuto ? null : state.forge.accent,
        brandPolicy: state.forge.brandPolicy
      };
    }
    const btn = $('confirm');
    // Capture identity before awaiting: the user may switch palettes meanwhile.
    const pid = state.active;
    const md = state.mode;
    const std = state.standard;
    btn.disabled = true;
    try {
      const resp = await fetch('/api/select', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload)
      });
      const data = await resp.json();
      if (!resp.ok) {
        // A 409 carries the authoritative gate; surface it in the banner so the
        // user sees exactly which metrics blocked the write.
        if (data.gate && pid) {
          const prev = state.previewMeta[pid];
          state.previewMeta[pid] = {
            mode: md,
            standard: std,
            data: Object.assign({}, (prev && prev.mode === md && prev.standard === std
              ? prev.data : {}), { gate: data.gate })
          };
          if (pid === state.active) renderGateBanner();
        }
        status(`失败：${data.error}`, 'error');
        return;
      }
      status(`已写入 5 格式 · ${data.outputs.join(' / ')} · scheme #${data.schemeId}`
        + ` · 对比度标准 ${(data.gate && data.gate.standard) || state.standard}`
        + ' · 服务即将退出', 'ok');
    } catch (err) {
      status(`请求失败：${err.message}`, 'error');
    } finally { updateConfirmButton(); }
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
    if (!row) { status('历史方案不存在。', 'error'); return; }
    if (String(row.palette_id).startsWith('forge-')) {
      try {
        const detail = await (await fetch('/api/history/' + encodeURIComponent(row.id))).json();
        const scheme = detail.scheme;
        const p = scheme && scheme.payload;
        if (!p || !p.tokens) { status('历史双色方案数据不完整。', 'error'); return; }
        const gen = p.generator || {};
        if (gen.primary) {
          state.forge.primary = gen.primary;
          if ($('forge-primary')) $('forge-primary').value = gen.primary;
          if ($('forge-primary-hex')) $('forge-primary-hex').value = gen.primary;
        }
        state.forge.accentAuto = !!gen.accentDerived;
        if ($('forge-accent-auto')) $('forge-accent-auto').checked = state.forge.accentAuto;
        if ($('forge-accent')) $('forge-accent').disabled = state.forge.accentAuto;
        if ($('forge-accent-hex')) $('forge-accent-hex').disabled = state.forge.accentAuto;
        if (gen.accent) {
          state.forge.accent = gen.accent;
          if ($('forge-accent')) $('forge-accent').value = gen.accent;
          if ($('forge-accent-hex')) $('forge-accent-hex').value = gen.accent;
        }
        state.forge.brandPolicy = gen.brandPolicy || 'adaptive';
        if ($('forge-policy')) $('forge-policy').value = state.forge.brandPolicy;
        const light = p.tokens.light || p.tokens.dark || {};
        const cand = {
          id: row.palette_id,
          slug: row.palette_id,
          name: (p.palette && p.palette.name) || row.name,
          preferredMode: row.mode === 'dark' ? 'dark' : 'light',
          tokens: p.tokens,
          contrast: p.contrast || {},
          stops: [
            { step: 'bg', hex: light.bg || '#FFFFFF' },
            { step: 'surface-2', hex: light['surface-2'] || '#EEEEEE' },
            { step: 'primary', hex: light.primary || '#0055FF' },
            { step: 'accent', hex: light.accent || '#FF6B35' },
            { step: 'support', hex: light.support || '#0055FF' }
          ]
        };
        forgeById.set(cand.id, cand);
        state.sourceMode = 'forge';
        const mode = ['auto', 'pair', 'light', 'dark'].includes(row.mode) ? row.mode : 'auto';
        state.candidates = [row.palette_id];
        state.active = row.palette_id;
        state.mode = mode;
        $('mode').value = mode;
        state.name = row.name;
        $('name').value = row.name;
        state.locks = {}; state.slots = {};
        state.tweaks = { [row.palette_id]: scheme.tweaks || {} };
        renderAll(); requestPreview(); status(`已载入历史方案 ${row.name}`);
      } catch (err) {
        status(`载入历史方案失败：${err.message}`, 'error');
      }
      return;
    }
    if (!byId.has(row.palette_id)) { status('历史方案引用的配色不存在。', 'error'); return; }
    const mode = ['auto', 'pair', 'light', 'dark'].includes(row.mode) ? row.mode : 'auto';
    state.sourceMode = 'library';
    state.candidates = [row.palette_id];
    state.active = row.palette_id;
    state.mode = mode;
    $('mode').value = mode;
    state.name = row.name;
    $('name').value = row.name;
    state.locks = {}; state.slots = {};
    renderAll(); requestPreview(); status(`已载入历史方案 ${row.name}`);
  });

  window.Preview.bind($('preview-root'));
  window.Preview.onSwitch(() => { renderPreview(); });
  $('use-label').textContent = labelOf(USE_LABELS, S.args.use);
  $('name').value = state.name;
  $('mode').value = state.mode;
  if ($('forge-primary')) $('forge-primary').value = state.forge.primary;
  if ($('forge-primary-hex')) $('forge-primary-hex').value = state.forge.primary;
  if ($('forge-accent')) {
    $('forge-accent').value = state.forge.accent;
    $('forge-accent').disabled = state.forge.accentAuto;
  }
  if ($('forge-accent-hex')) {
    $('forge-accent-hex').value = state.forge.accent;
    $('forge-accent-hex').disabled = state.forge.accentAuto;
  }
  if ($('forge-accent-auto')) $('forge-accent-auto').checked = state.forge.accentAuto;
  if ($('forge-policy')) $('forge-policy').value = state.forge.brandPolicy;
  loadHistory();
  renderAll();
  if (S.args.primary) requestForge();
})();
