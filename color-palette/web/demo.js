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

  function variables(cand) {
    const out = Object.assign({}, cand.tokens[mode], cand.status[mode]);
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
    const roles = Object.keys(cand.tokens[mode]);
    const status = cand.status[mode];
    tokensBox.innerHTML = roles.map(function (role) {
      return '<span><i style="background:' + cand.tokens[mode][role] + '"></i>' +
        role + ' ' + cand.tokens[mode][role] + '</span>';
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
      grid.querySelectorAll('.rail-sw[data-i="' + i + '"]').forEach(function (el) {
        const hex = cand.tokens[mode][el.dataset.role];
        el.style.background = hex;
        el.title = el.dataset.role + ' ' + hex;
      });
    });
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
      document.execCommand('copy');
      area.remove();
    }
    toast('已复制到剪贴板');
  }

  function download(name, text) {
    const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    const link = document.createElement('a');
    link.href = URL.createObjectURL(blob);
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(link.href);
  }

  themeBtn.addEventListener('click', function () {
    mode = mode === 'light' ? 'dark' : 'light';
    applyMode();
  });
  document.getElementById('copy-css').addEventListener('click', function () {
    copyText(DATA.candidates[selected].tokensCss);
  });
  document.getElementById('download-json').addEventListener('click', function () {
    const cand = DATA.candidates[selected];
    download('selection-' + cand.id + '.json', cand.selectionJson);
  });

  renderGrid();
  applyMode();
})();
