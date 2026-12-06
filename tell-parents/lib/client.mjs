// 交互式 3D：动态加载 three.js；失败时保留服务端 SVG，不黑屏。
// 客户端代码里不使用模板字符串，避免和外层模板冲突。

export function clientJS() {
  return `
(function(){
  var data = window.__SCENE__;
  var stage = document.getElementById('stage');
  var overlay = document.getElementById('anchors');
  var hint = document.getElementById('hint');
  var stepBtns = Array.prototype.slice.call(document.querySelectorAll('[data-step]'));
  var stepLabel = document.getElementById('step-label');
  var stepNote = document.getElementById('step-note');
  var currentStep = data.mode === 'assembly' ? 1 : 999;
  var targetStep = currentStep;
  var settled = false;

  function setHint(t){ if (hint) hint.textContent = t; }

  function setStatic(){
    stage.classList.remove('live');
    stepBtns.forEach(function(b){ b.disabled = true; b.setAttribute('aria-disabled','true'); });
    if (stepNote) stepNote.textContent = '3D 没起来时按编号顺序看零件';
  }

  function fail(){
    setStatic();
    setHint('3D 未加载，显示静态图，按编号顺序看零件');
  }

  function settleFail(){
    if (settled) return;
    settled = true;
    fail();
  }

  function boot(THREE){
    var W = stage.clientWidth || 900;
    var H = stage.clientHeight || 480;
    var renderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
    } catch (e) { settleFail(); return; }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(W, H, false);
    renderer.domElement.style.width = '100%';
    renderer.domElement.style.height = '100%';
    stage.appendChild(renderer.domElement);

    var scene = new THREE.Scene();
    var camData = data.camera;
    var target = new THREE.Vector3(camData.target[0], camData.target[1], camData.target[2]);
    var theta = (camData.theta || 38) * Math.PI / 180;
    var elev = (90 - (camData.phi || 62)) * Math.PI / 180;
    var dist = camData.distance || 4000;
    var camera = new THREE.PerspectiveCamera(40, W / H, 10, 30000);

    var hemi = new THREE.HemisphereLight(0xffffff, 0x9aa1ad, 1.25);
    scene.add(hemi);
    var key = new THREE.DirectionalLight(0xffffff, 1.9);
    key.position.set(1.2, 1.6, 0.9);
    scene.add(key);
    var fill = new THREE.DirectionalLight(0xbcd0ff, 0.6);
    fill.position.set(-0.9, 0.5, -0.6);
    scene.add(fill);

    var root = new THREE.Group();
    scene.add(root);

    var meshes = [];
    data.nodes.forEach(function(n){
      var geo;
      if (n.type === 'cyl') {
        geo = new THREE.CylinderGeometry(n.size[0], n.size[0], n.size[1], 28, 1);
      } else {
        geo = new THREE.BoxGeometry(n.size[0], n.size[1], n.size[2]);
      }
      var mat = new THREE.MeshStandardMaterial({
        color: n.color,
        roughness: n.type === 'cyl' ? 0.5 : 0.62,
        metalness: n.type === 'cyl' ? 0.35 : 0.12
      });
      var mesh = new THREE.Mesh(geo, mat);
      mesh.position.set(n.pos[0], n.pos[1], n.pos[2]);
      mesh.userData.node = n;
      mesh.userData.base = new THREE.Vector3(n.pos[0], n.pos[1], n.pos[2]);
      mesh.userData.explode = new THREE.Vector3(n.explode[0], n.explode[1], n.explode[2]);
      mesh.userData.k = 0;
      mesh.userData.targetK = 0;
      mesh.castShadow = false;
      mesh.receiveShadow = false;
      root.add(mesh);

      var edges = new THREE.LineSegments(
        new THREE.EdgesGeometry(geo),
        new THREE.LineBasicMaterial({ color: 0x232833, transparent: true, opacity: 0.28 })
      );
      mesh.add(edges);
      meshes.push(mesh);
    });

    // 锚点文字层：屏幕坐标，随相机投影
    var anchorEls = [];
    if (overlay) {
      overlay.innerHTML = '';
      data.anchors.forEach(function(a){
        var node = data.nodes.filter(function(n){ return n.id === a.node; })[0];
        var mesh = meshes.filter(function(m){ return m.userData.node.id === a.node; })[0];
        if (!node || !mesh) return;
        var el = document.createElement('b');
        el.textContent = a.num;
        el.title = a.text + ' ' + (a.sub || '');
        overlay.appendChild(el);
        anchorEls.push({
          el: el,
          mesh: mesh,
          off: new THREE.Vector3(a.offset[0], a.offset[1], a.offset[2])
        });
      });
    }

    function applyCamera(){
      var ce = Math.cos(elev), se = Math.sin(elev);
      camera.position.set(
        target.x + dist * ce * Math.sin(theta),
        target.y + dist * se,
        target.z + dist * ce * Math.cos(theta)
      );
      camera.lookAt(target);
      camera.near = dist / 100;
      camera.far = dist * 10;
      camera.updateProjectionMatrix();
    }
    applyCamera();

    // 拖拽旋转 + 滚轮缩放
    var dragging = false, lx = 0, ly = 0;
    var dom = renderer.domElement;
    dom.style.touchAction = 'none';
    dom.addEventListener('pointerdown', function(e){ dragging = true; lx = e.clientX; ly = e.clientY; dom.setPointerCapture(e.pointerId); });
    dom.addEventListener('pointermove', function(e){
      if (!dragging) return;
      theta -= (e.clientX - lx) * 0.008;
      elev = Math.max(0.08, Math.min(1.35, elev + (e.clientY - ly) * 0.006));
      lx = e.clientX; ly = e.clientY;
      applyCamera();
    });
    dom.addEventListener('pointerup', function(){ dragging = false; });
    dom.addEventListener('wheel', function(e){
      e.preventDefault();
      dist = Math.max(1200, Math.min(12000, dist * (1 + Math.sign(e.deltaY) * 0.08)));
      applyCamera();
    }, { passive: false });

    function setStep(n){
      targetStep = n;
      meshes.forEach(function(m){
        var node = m.userData.node;
        m.userData.targetK = node.step > n ? 1 : 0;
        m.material.transparent = node.step > n;
        m.material.opacity = node.step > n ? 0.45 : 1;
        m.material.depthWrite = node.step <= n;
      });
      if (stepLabel) {
        var doneText = data.doneText || '装配完成，可以进入下一步';
        stepLabel.textContent = n >= data.maxStep ? doneText : '第 ' + n + ' 步：' + (data.steps[n - 1] || '');
      }
      stepBtns.forEach(function(b){ b.classList.toggle('on', Number(b.getAttribute('data-step')) === n); });
    }
    if (data.mode === 'assembly') setStep(currentStep);

    stepBtns.forEach(function(b){
      b.addEventListener('click', function(){ setStep(Number(b.getAttribute('data-step'))); });
    });

    // 图例悬停/点击高亮
    document.querySelectorAll('[data-part]').forEach(function(li){
      var id = li.getAttribute('data-part');
      function hi(on){
        var m = meshes.filter(function(x){ return x.userData.node.id === id; })[0];
        if (!m) return;
        if (on) { m.material.emissive.setHex(0x1d4ed8); m.material.emissiveIntensity = 0.45; li.classList.add('on'); }
        else { m.material.emissive.setHex(0x000000); m.material.emissiveIntensity = 0; li.classList.remove('on'); }
      }
      li.addEventListener('mouseenter', function(){ hi(true); });
      li.addEventListener('mouseleave', function(){ hi(false); });
      li.addEventListener('click', function(){ hi(li.classList.contains('on') ? false : true); });
    });

    var tmp = new THREE.Vector3();
    function tick(){
      requestAnimationFrame(tick);
      meshes.forEach(function(m){
        m.userData.k += (m.userData.targetK - m.userData.k) * 0.12;
        m.position.copy(m.userData.base).addScaledVector(m.userData.explode, m.userData.k);
      });
      if (anchorEls.length) {
        var w = stage.clientWidth, h = stage.clientHeight;
        anchorEls.forEach(function(a){
          tmp.copy(a.mesh.position).add(a.off).project(camera);
          if (tmp.z > 1) { a.el.style.display = 'none'; return; }
          a.el.style.display = '';
          a.el.style.left = ((tmp.x * 0.5 + 0.5) * w).toFixed(1) + 'px';
          a.el.style.top = ((-tmp.y * 0.5 + 0.5) * h).toFixed(1) + 'px';
        });
      }
      renderer.render(scene, camera);
    }
    tick();

    function resize(){
      var w = stage.clientWidth || W, h = stage.clientHeight || H;
      renderer.setSize(w, h, false);
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
    }
    if (window.ResizeObserver) new ResizeObserver(resize).observe(stage);
    else window.addEventListener('resize', resize);

    stepBtns.forEach(function(b){ b.disabled = false; b.removeAttribute('aria-disabled'); });
    if (stepNote) stepNote.textContent = '点数字看每一步：零件会按顺序合拢。';
    stage.classList.add('live');
    setHint(data.mode === 'assembly' ? '拖动旋转 · 滚轮缩放 · 点步骤拆装' : '拖动旋转 · 滚轮缩放');
  }

  var bootTimer = setTimeout(function(){ settleFail(); }, 8000);
  import('https://fastly.jsdelivr.net/npm/three@0.160.0/build/three.module.js')
    .then(function(THREE){
      if (settled) return;
      try { boot(THREE); settled = true; clearTimeout(bootTimer); }
      catch (e) { console.error(e); settleFail(); }
    })
    .catch(function(e){ console.warn('three.js 加载失败', e); settleFail(); });
})();
`;
}
