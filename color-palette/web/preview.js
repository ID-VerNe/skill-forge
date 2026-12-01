/* Four live UI templates + a fixed stress-test strip. Zero dependencies. */
(function () {
  'use strict';
  const TEMPLATES = ['landing', 'dashboard', 'docs', 'mobile'];
  const LABELS = { landing: 'Landing', dashboard: 'Dashboard', docs: 'Docs', mobile: 'Mobile' };
  let current = null;
  let onSwitch = null;

  function rgb(hex) {
    const h = String(hex).replace('#', '');
    return [0, 2, 4].map(i => parseInt(h.slice(i, i + 2), 16) / 255);
  }
  function lum(hex) {
    const [r, g, b] = rgb(hex).map(c =>
      c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4));
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  }
  function contrast(a, b) {
    const x = lum(a), y = lum(b);
    return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
  }
  function badColour(roles) {
    const candidates = ['#B42318', '#FF9B95', '#FFB4AB', '#A40727', '#7A271A'];
    return candidates
      .map(c => ({ c, score: Math.min(contrast(c, roles.bg), contrast(c, roles.surface)) }))
      .sort((a, b) => b.score - a.score)[0].c;
  }

  function metric(label, value, min) {
    const ok = value >= min;
    return `<span class="pv-metric ${ok ? '' : 'bad'}">${label}
      <b>${value.toFixed(2)}:1</b><small>≥${min}</small></span>`;
  }

  function tabs() {
    return `<div class="pv-tabs"><span class="pv-tab-indicator" aria-hidden="true"></span>` +
      TEMPLATES.map(t =>
        `<button class="pv-tab ${current === t ? 'on' : ''}" data-template="${t}">${LABELS[t]}</button>`
      ).join('') + `</div>`;
  }

  function template(name) {
    if (name === 'dashboard') return `
      <div class="pv-dash">
        <aside class="pv-side"><b class="pv-brand">Acme Cloud</b>
          <span class="pv-nav on">Overview</span><span class="pv-nav">Analytics</span>
          <span class="pv-nav">Customers</span><span class="pv-nav">Settings</span></aside>
        <div class="pv-main">
          <div class="pv-kpis">
            <div class="pv-kpi"><small>Revenue</small><strong>¥ 128,430</strong><em class="up">+12.4%</em></div>
            <div class="pv-kpi"><small>Active users</small><strong>8,942</strong><em class="up">+3.1%</em></div>
            <div class="pv-kpi"><small>Churn</small><strong>1.8%</strong><em>-0.4%</em></div>
          </div>
          <div class="pv-panel"><b>Traffic</b>
            <div class="pv-bars"><i style="height:42%"></i><i style="height:68%"></i>
              <i style="height:55%"></i><i style="height:88%"></i><i style="height:71%"></i>
              <i style="height:96%"></i><i style="height:62%"></i></div></div>
          <div class="pv-panel"><table class="pv-table"><thead><tr><th>Account</th><th>Plan</th><th>Status</th></tr></thead>
            <tbody><tr><td>Orbit Ltd</td><td>Pro</td><td><span class="pv-badge">Active</span></td></tr>
            <tr><td>Nimbus</td><td>Team</td><td><span class="pv-badge">Active</span></td></tr>
            <tr><td>Vertex</td><td>Free</td><td><span class="pv-badge muted">Pending</span></td></tr></tbody></table></div>
        </div>
      </div>`;
    if (name === 'docs') return `
      <article class="pv-docs">
        <div class="pv-crumb">Docs / Guides / Theming</div>
        <h3>Design tokens</h3>
        <p>Use semantic tokens instead of raw values. They keep themes consistent across surfaces.</p>
        <div class="pv-callout"><b>Tip</b> — swap the palette with <code>data-palette</code>.</div>
        <pre class="pv-code"><span>:root {</span>
  <span>--bg:</span> var(--surface);
  <span>--fg:</span> var(--ink);
<span>}</span></pre>
        <p class="pv-muted">Last updated 2 days ago · <a href="#">Edit this page</a></p>
      </article>`;
    if (name === 'mobile') return `
      <div class="pv-phone">
        <div class="pv-phone-head"><b>Today</b><span class="pv-avatar">V</span></div>
        <div class="pv-phone-hero"><small>Good morning</small><strong>Plan your week</strong></div>
        <div class="pv-list">
          <div class="pv-item"><i></i><span><b>Design review</b><small>09:30 · 30 min</small></span><span class="pv-badge">Now</span></div>
          <div class="pv-item"><i></i><span><b>Sync with team</b><small>11:00 · 45 min</small></span></div>
          <div class="pv-item"><i></i><span><b>Deep work</b><small>14:00 · 2 h</small></span></div>
        </div>
        <div class="pv-tabbar"><span class="on">Home</span><span>Search</span><span>Profile</span></div>
      </div>`;
    return `
      <div class="pv-landing">
        <div class="pv-hero"><span class="pv-eyebrow">NEW · 2.0</span>
          <h3>Build with confidence</h3>
          <p>Semantic colour tokens that just work — in light mode, dark mode, and everywhere between.</p>
          <div class="pv-row"><button class="pv-btn pv-primary">Get started</button>
            <button class="pv-btn pv-outline">Read the docs</button></div>
        </div>
        <div class="pv-features">
          <div class="pv-feature"><b>Accessible by default</b><p>Contrast checked before export.</p></div>
          <div class="pv-feature"><b>Swappable</b><p>One attribute changes the theme.</p></div>
          <div class="pv-feature"><b>Traceable</b><p>Every role knows its source.</p></div>
        </div>
      </div>`;
  }

  function stress(roles) {
    const fgBg = contrast(roles.fg, roles.bg);
    const mutedBg = contrast(roles['fg-muted'], roles.bg);
    const onP = contrast(roles['on-primary'], roles.primary);
    return `<div class="pv-stress">
      <div class="pv-stress-title">可读性检查 <span>正文 / 表格 / 状态 / 对比度</span></div>
      <p class="pv-stress-body">正文示例 The quick brown fox jumps over the lazy dog.
        <span class="pv-muted">次要文字 muted secondary line</span></p>
      <table class="pv-table"><thead><tr><th>Row</th><th>Value</th><th>State</th></tr></thead>
        <tbody><tr><td>A</td><td>1,024</td><td><span class="pv-badge">OK</span></td></tr>
        <tr><td>B</td><td>768</td><td><span class="pv-badge muted">Idle</span></td></tr></tbody></table>
      <div class="pv-states"><button class="pv-btn pv-primary">Primary</button>
        <button class="pv-btn pv-accent">Accent</button>
        <button class="pv-btn pv-disabled" disabled>Disabled</button>
        <span class="pv-focus">Focus ring</span></div>
      <div class="pv-metrics">${metric('fg/bg', fgBg, 7)}
        ${metric('muted/bg', mutedBg, 4.5)}${metric('on-primary', onP, 4.5)}</div>
    </div>`;
  }

  function positionTabIndicator(root, prevBox) {
    if (typeof root.querySelector !== 'function') return;
    const ind = root.querySelector('.pv-tab-indicator');
    const active = root.querySelector('.pv-tab.on');
    if (!ind || !active) return;
    const setBox = box => {
      ind.style.width = box.w + 'px';
      ind.style.height = box.h + 'px';
      ind.style.transform = `translate(${box.x}px, ${box.y}px)`;
    };
    const nextBox = {
      x: active.offsetLeft, y: active.offsetTop,
      w: active.offsetWidth, h: active.offsetHeight
    };
    const reduced = typeof window !== 'undefined' && window.matchMedia &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (prevBox && !reduced && (prevBox.x !== nextBox.x || prevBox.y !== nextBox.y || prevBox.w !== nextBox.w)) {
      const oldTransition = ind.style.transition;
      ind.style.transition = 'none';
      setBox(prevBox);
      void ind.offsetWidth;
      ind.style.transition = oldTransition;
    } else {
      ind.style.transition = 'none';
    }
    setBox(nextBox);
  }

  function render(root, roles, mode, defaultUse) {
    if (!current) current = TEMPLATES.includes(defaultUse) ? defaultUse : 'landing';
    let prevBox = null;
    if (typeof root.querySelector === 'function') {
      const prevActive = root.querySelector('.pv-tab.on');
      if (prevActive) {
        prevBox = {
          x: prevActive.offsetLeft, y: prevActive.offsetTop,
          w: prevActive.offsetWidth, h: prevActive.offsetHeight
        };
      }
    }
    for (const [key, value] of Object.entries(roles)) root.style.setProperty('--' + key, value);
    root.style.setProperty('--bad', badColour(roles));
    root.innerHTML = tabs() + `<div class="pv-canvas">${template(current)}</div>` + stress(roles);
    root.dataset.mode = mode || '';
    positionTabIndicator(root, prevBox);
  }

  window.Preview = {
    templates: TEMPLATES,
    select(name) { if (TEMPLATES.includes(name)) current = name; },
    render,
    contrast,
    onSwitch(cb) { onSwitch = cb; },
    bind(root) {
      root.addEventListener('click', e => {
        const tab = e.target.closest('[data-template]');
        if (!tab || !TEMPLATES.includes(tab.dataset.template)) return;
        current = tab.dataset.template;
        if (onSwitch) onSwitch(current);
      });
    }
  };
})();
