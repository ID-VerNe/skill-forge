// Smoke-check preview rendering without a browser. Run via tests/test_preview.py.
const assert = require('assert');
const fs = require('fs');
const path = require('path');
global.window = {};
require('../web/preview.js');

const P = window.Preview;
assert.deepStrictEqual(P.templates, ['landing', 'dashboard', 'docs', 'mobile']);
assert.strictEqual(P.contrast('#000000', '#FFFFFF').toFixed(2), '21.00');

const roles = {
  bg: '#FFFFFF', surface: '#F4F4F0', 'surface-2': '#EAEAE4', fg: '#14140F',
  'fg-muted': '#6B6B63', border: '#DDDDDD', primary: '#14140F',
  'on-primary': '#FFFFFF', accent: '#3B82F6', 'on-accent': '#FFFFFF', ring: '#14140F'
};
const root = {
  style: { props: {}, setProperty(k, v) { this.props[k] = v; } },
  innerHTML: '', dataset: {},
  addEventListener() {}
};

const classes = { landing: 'pv-landing', dashboard: 'pv-dash', docs: 'pv-docs', mobile: 'pv-phone' };
let switched = null;
P.onSwitch(name => { switched = name; });
let clickHandler = null;
P.bind({ addEventListener(_event, fn) { clickHandler = fn; } });
clickHandler({ target: { closest: () => ({ dataset: { template: 'docs' } }) } });
assert.strictEqual(switched, 'docs', 'tab switch callback not fired');

for (const t of P.templates) {
  P.select(t);
  P.render(root, roles, 'light', t);
  assert.ok(root.innerHTML.includes(classes[t]), 'template ' + t + ' not rendered');
  assert.ok(root.innerHTML.includes('pv-tabs'), 'missing tabs');
  assert.ok(root.innerHTML.includes('pv-tab-indicator'), 'missing tab indicator');
  assert.ok(root.innerHTML.includes('pv-stress'), 'missing stress strip');
  assert.ok(root.innerHTML.includes('fg/bg'), 'missing contrast metric');
  assert.strictEqual(root.style.props['--bg'], '#FFFFFF');
}
P.select('dashboard');
P.render(root, roles, 'light', 'dashboard');
assert.ok(root.innerHTML.includes('pv-dash'), 'default use not honoured');
// danger colour must stay legible on both canvas and surface for every palette
const data = JSON.parse(fs.readFileSync(path.join(__dirname, '..', 'references', 'palettes.json'), 'utf8'));
for (const p of data.palettes) {
  for (const mode of ['light', 'dark']) {
    const r = p.tokens[mode].roles;
    P.render(root, r, mode, 'landing');
    const bad = root.style.props['--bad'];
    assert.ok(P.contrast(bad, r.bg) >= 4.5,
      p.id + ' ' + mode + ' bad/bg ' + P.contrast(bad, r.bg).toFixed(2));
    assert.ok(P.contrast(bad, r.surface) >= 4.5,
      p.id + ' ' + mode + ' bad/surface ' + P.contrast(bad, r.surface).toFixed(2));
  }
}
console.log('preview smoke OK');
