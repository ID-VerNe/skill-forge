/* Palette Forge demo —— 卡片只建一次，换主题只改 CSS 变量；
   过渡从当前值出发，输入永不锁死；卡片可 Tab 聚焦、Enter/Space 选中。 */
(function () {
  'use strict';
  const DATA = JSON.parse(document.getElementById('forge-data').textContent);
  const grid = document.getElementById('grid');
  const themeBtn = document.getElementById('theme');
  const detailTitle = document.getElementById('detail-title');
  const detailSub = document.getElementById('detail-sub');
  const tokensBox = document.getElementById('tokens');
  const toastEl = document.getElementById('toast');
  let mode = 'light';
  let selected = 0;
  let logoStyle = 'badge';
  let supportMode = 'formula';
  window.__forgeLogoState = { logoStyle: logoStyle, supportMode: supportMode };

  function effectiveTokens(cand, targetMode) {
    const m = targetMode || mode;
    const base = Object.assign({}, cand.tokens[m]);
    if (DATA.logo) {
      base.logo = DATA.logo;
      if (logoStyle === 'deep') {
        base['logo-bg'] = m === 'light' ? base['primary-deep'] : base.surface;
      } else if (logoStyle === 'raw') {
        base['logo-bg'] = 'transparent';
      } else {
        base['logo-bg'] = m === 'light' ? base['logo-bg'] : 'transparent';
      }
      if (supportMode === 'three') {
        base.support = DATA.logo;
        base['support-deep'] = base['logo-bg'] !== 'transparent' ? base['logo-bg'] : base.fg;
      }
    }
    return base;
  }

  function patchCssBlock(block, roles) {
    return ['logo-bg', 'support', 'support-deep'].reduce(function (text, key) {
      if (!roles[key]) return text;
      return text.replace(
        new RegExp('(--' + key + ':\\s*)[^;]+(;)'),
        '$1' + roles[key] + '$2'
      );
    }, block);
  }

  function buildTokensCss(cand) {
    if (!DATA.logo) return cand.tokensCss;
    const marker = '[data-mode="dark"] {';
    const idx = cand.tokensCss.indexOf(marker);
    if (idx === -1) return cand.tokensCss;
    const lightPart = patchCssBlock(cand.tokensCss.slice(0, idx), effectiveTokens(cand, 'light'));
    const darkPart = patchCssBlock(cand.tokensCss.slice(idx), effectiveTokens(cand, 'dark'));
    return lightPart + darkPart;
  }

  function buildSelectionJson(cand) {
    if (!DATA.logo) return cand.selectionJson;
    const doc = JSON.parse(cand.selectionJson);
    doc.tokens.light = effectiveTokens(cand, 'light');
    doc.tokens.dark = effectiveTokens(cand, 'dark');
    doc.logoOptions = { logoStyle: logoStyle, supportMode: supportMode };
    return JSON.stringify(doc, null, 2) + '\n';
  }

  function variables(cand) {
    const out = Object.assign({}, effectiveTokens(cand), cand.status[mode]);
    Object.keys(cand.statusOn[mode]).forEach(function (key) {
      out['on-' + key] = cand.statusOn[mode][key];
    });
    return out;
  }

  function applyVars(el, cand) {
    if (!el) return;
    const all = variables(cand);
    Object.keys(all).forEach(function (key) {
      el.style.setProperty('--' + key, all[key]);
    });
  }

  function barsHtml() {
    return [42, 68, 55, 88, 71, 96, 62].map(function (h) {
      return '<i style="height:' + h + '%"></i>';
    }).join('');
  }

  function appHtml(cand, i) {
    return '<div class="app" data-i="' + i + '">' +
      '<aside><b class="logo">Acme</b>' +
      '<span class="nav on">Overview</span>' +
      '<span class="nav">Analytics</span>' +
      '<span class="nav">Settings</span></aside>' +
      '<main>' +
        '<div class="kpis">' +
          '<div class="kpi"><small>Revenue</small><strong>¥128k</strong><em>+12.4%</em></div>' +
          '<div class="kpi"><small>Users</small><strong>8,942</strong><em>+3.1%</em></div>' +
          '<div class="kpi"><small>Churn</small><strong>1.8%</strong><em>-0.4%</em></div>' +
        '</div>' +
        '<div class="panel"><b>Traffic</b><div class="bars">' + barsHtml() + '</div></div>' +
        '<div class="panel"><b>Accounts</b>' +
          '<div class="row"><span class="badge s">Active</span>' +
          '<span class="badge w">Pending</span>' +
          '<span class="badge i">Info</span>' +
          '<span class="badge d">Failed</span></div>' +
          '<div class="row"><span class="pbtn p">Primary</span>' +
          '<span class="pbtn a">Accent</span>' +
          '<span class="pbtn o">Outline</span></div>' +
        '</div>' +
      '</main></div>';
  }

  function cardHtml(cand, i) {
    const on = i === selected;
    return '<article class="card' + (on ? ' on' : '') + '" data-i="' + i +
      '" role="button" tabindex="0" aria-pressed="' + on +
      '" aria-label="候选 ' + cand.id + ' ' + cand.name + '">' +
      '<div class="card-head"><b>' + cand.id + ' · ' + cand.name + '</b>' +
      '<small class="fg-value" data-i="' + i + '">fg/bg ' +
      cand.contrast.light.fgOnBg.toFixed(1) + ':1</small></div>' +
      '<p class="blurb">' + cand.blurb + '</p>' +
      appHtml(cand, i) +
      '<div class="rail">' +
        '<i class="rail-sw" data-i="' + i + '" data-role="primary"></i>' +
        '<i class="rail-sw" data-i="' + i + '" data-role="accent"></i>' +
        '<i class="rail-sw" data-i="' + i + '" data-role="support"></i>' +
        '<i class="rail-sw" data-i="' + i + '" data-role="primary-deep"></i>' +
        '<i class="rail-sw" data-i="' + i + '" data-role="support-deep"></i>' +
      '</div>' +
      '<div class="rail-labels">' +
        '<span>主色</span><span>强调</span><span>辅助</span>' +
        '<span>深色</span><span>阴影</span>' +
      '</div>' +
      '</article>';
  }

  function renderGrid() {
    grid.innerHTML = DATA.candidates.map(cardHtml).join('');
    grid.querySelectorAll('.card').forEach(function (el) {
      el.addEventListener('click', function () { select(Number(el.dataset.i)); });
      el.addEventListener('keydown', function (event) {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          select(Number(el.dataset.i));
        }
      });
    });
    DATA.candidates.forEach(function (cand, i) {
      applyVars(grid.querySelector('.app[data-i="' + i + '"]'), cand);
    });
  }

  function select(i) {
    selected = i;
    grid.querySelectorAll('.card').forEach(function (el) {
      const on = Number(el.dataset.i) === i;
      el.classList.toggle('on', on);
      el.setAttribute('aria-pressed', String(on));
    });
    renderDetail();
  }

  function renderDetail() {
    const cand = DATA.candidates[selected];
    if (!cand) return;
    detailTitle.textContent = cand.id + ' · ' + cand.name + ' · ' +
      (mode === 'light' ? '亮色' : '暗色');
    detailSub.textContent = cand.blurb;
    const eff = effectiveTokens(cand);
    const roles = Object.keys(eff);
    const status = cand.status[mode];
    tokensBox.innerHTML = roles.map(function (role) {
      return '<span><i style="background:' + eff[role] + '"></i>' +
        role + ' ' + eff[role] + '</span>';
    }).join('') + Object.keys(status).map(function (role) {
      return '<span><i style="background:' + status[role] + '"></i>' +
        role + ' ' + status[role] + '</span>';
    }).join('');
  }

  function applyMode() {
    DATA.candidates.forEach(function (cand, i) {
      applyVars(grid.querySelector('.app[data-i="' + i + '"]'), cand);
      const fg = grid.querySelector('.fg-value[data-i="' + i + '"]');
      if (fg) fg.textContent = 'fg/bg ' + cand.contrast[mode].fgOnBg.toFixed(1) + ':1';
      const eff = effectiveTokens(cand);
      grid.querySelectorAll('.rail-sw[data-i="' + i + '"]').forEach(function (el) {
        const hex = eff[el.dataset.role];
        el.style.background = hex;
        el.title = el.dataset.role + ' ' + hex;
      });
    });
    const warnEl = document.getElementById('logo-warn');
    if (warnEl) warnEl.hidden = !(logoStyle === 'raw' && mode === 'light');
    themeBtn.textContent = mode === 'light' ? '切换暗色' : '切换亮色';
    themeBtn.setAttribute('aria-pressed', String(mode === 'dark'));
    renderDetail();
  }

  function toast(text) {
    toastEl.textContent = text;
    toastEl.classList.add('on');
    clearTimeout(toast.timer);
    toast.timer = setTimeout(function () { toastEl.classList.remove('on'); }, 1600);
  }

  async function copyText(text) {
    let copied = true;
    try {
      await navigator.clipboard.writeText(text);
    } catch (err) {
      const area = document.createElement('textarea');
      area.value = text;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      copied = document.execCommand('copy');
      area.remove();
    }
    toast(copied ? '已复制到剪贴板' : '复制失败，请手动复制');
  }

  function download(name, text) {
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const link = document.createElement('a');
    const url = URL.createObjectURL(blob);
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  const logoStyleBox = document.getElementById('logo-style');
  if (logoStyleBox) {
    logoStyleBox.addEventListener('click', function (e) {
      const btn = e.target.closest('[data-logo]');
      if (!btn) return;
      logoStyle = btn.dataset.logo;
      window.__forgeLogoState.logoStyle = logoStyle;
      logoStyleBox.querySelectorAll('.seg-btn').forEach(function (el) {
        el.classList.toggle('on', el === btn);
      });
      applyMode();
    });
  }
  const supModeBox = document.getElementById('support-mode');
  if (supModeBox) {
    supModeBox.addEventListener('click', function (e) {
      const btn = e.target.closest('[data-sup]');
      if (!btn) return;
      supportMode = btn.dataset.sup;
      window.__forgeLogoState.supportMode = supportMode;
      supModeBox.querySelectorAll('.seg-btn').forEach(function (el) {
        el.classList.toggle('on', el === btn);
      });
      applyMode();
    });
  }

  const accentMoodBox = document.getElementById('accent-mood');
  if (accentMoodBox && DATA.accentPresets) {
    window.__forgeAccentMood = DATA.accentMood || 'clash';
    accentMoodBox.addEventListener('click', function (e) {
      const btn = e.target.closest('[data-mood]');
      if (!btn) return;
      const nextMood = btn.dataset.mood;
      const preset = DATA.accentPresets[nextMood];
      if (!preset) return;
      window.__forgeAccentMood = nextMood;
      accentMoodBox.querySelectorAll('.seg-btn').forEach(function (el) {
        el.classList.toggle('on', el === btn);
      });
      DATA.accent = preset.accent;
      DATA.candidates = preset.candidates;
      if (selected >= DATA.candidates.length) selected = 0;
      const sw = document.getElementById('header-accent-sw');
      if (sw) {
        const dot = sw.querySelector('i');
        const label = sw.querySelector('span');
        if (dot) dot.style.background = preset.accent;
        if (label) label.textContent = '强调 ' + preset.accent;
      }
      renderGrid();
      applyMode();
    });
  }

  themeBtn.addEventListener('click', function () {
    mode = mode === 'light' ? 'dark' : 'light';
    applyMode();
  });
  document.getElementById('copy-css').addEventListener('click', function () {
    copyText(buildTokensCss(DATA.candidates[selected]));
  });
  document.getElementById('download-json').addEventListener('click', function () {
    const cand = DATA.candidates[selected];
    download('selection-' + cand.id + '.json', buildSelectionJson(cand));
  });

  if (DATA.interactive && typeof window.__initForgeConfirm === 'function') {
    window.__initForgeConfirm(function () { return DATA.candidates[selected]; }, toast);
  }

  renderGrid();
  applyMode();
})();
