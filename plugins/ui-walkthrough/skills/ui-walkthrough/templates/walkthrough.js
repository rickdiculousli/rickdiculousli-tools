(() => {
  const SPEC = JSON.parse(document.getElementById('walkthrough-spec').textContent);
  const CONFIG = JSON.parse(document.getElementById('walkthrough-config').textContent);
  const SVG_NS = 'http://www.w3.org/2000/svg';
  const hasOwn = Object.prototype.hasOwnProperty;

  const app = document.getElementById('app');
  const rail = document.getElementById('rail');
  const stage = document.getElementById('stage');
  const modeBadge = document.getElementById('mode-badge');
  const lblLeft = document.getElementById('lbl-left');
  const lblRight = document.getElementById('lbl-right');
  const colSep = document.getElementById('col-sep');
  const capText = document.getElementById('cap-text');
  const capIdx = document.getElementById('cap-idx');
  const microHost = document.getElementById('micro-strip');
  const painterlyFilter = document.getElementById('painterly');
  const painterlyShadow = document.getElementById('painterly-shadow');

  const stageCfg = SPEC.stage || {};
  const W = stageCfg.width || 688;
  const H = stageCfg.height || 424;
  app.style.setProperty('--stage-w', W + 'px');
  stage.style.width = W + 'px';
  stage.style.height = H + 'px';
  if (painterlyFilter) {
    painterlyFilter.setAttribute('x', '-32');
    painterlyFilter.setAttribute('y', '-32');
    painterlyFilter.setAttribute('width', String(W + 64));
    painterlyFilter.setAttribute('height', String(H + 64));
  }

  if (stageCfg.divider_x) {
    colSep.style.left = stageCfg.divider_x + 'px';
    lblRight.style.left = (stageCfg.divider_x + 16) + 'px';
  } else {
    colSep.style.display = 'none';
    lblRight.style.display = 'none';
  }
  lblLeft.style.left = '16px';
  lblLeft.textContent = stageCfg.left_label || 'VIEW';
  const defaultRightLabel = stageCfg.right_label || 'OTHER PAGES';
  lblRight.textContent = defaultRightLabel;

  const toneVar = (tone) => {
    if (tone === 'green') return 'var(--green)';
    if (tone === 'amber') return 'var(--amber)';
    if (tone === 'red') return 'var(--red)';
    return 'var(--label-2)';
  };
  const paintVar = (tone) => {
    if (tone === 'green') return 'var(--paint-green)';
    if (tone === 'amber') return 'var(--paint-amber)';
    return 'var(--paint-red)';
  };

  function appendRichText(parent, text) {
    const tokenRe = /(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`)/g;
    let last = 0;
    let match;
    while ((match = tokenRe.exec(text)) !== null) {
      if (match.index > last) parent.appendChild(document.createTextNode(text.slice(last, match.index)));
      const tok = match[0];
      let node;
      if (tok.startsWith('**')) {
        node = document.createElement('strong');
        node.textContent = tok.slice(2, -2);
      } else if (tok.startsWith('`')) {
        node = document.createElement('code');
        node.textContent = tok.slice(1, -1);
      } else {
        node = document.createElement('em');
        node.textContent = tok.slice(1, -1);
      }
      parent.appendChild(node);
      last = match.index + tok.length;
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
  }

  function svgEl(tag, attrs = {}) {
    const n = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
    return n;
  }

  function buildMarkers(defs, prefix) {
    for (const tone of ['green', 'amber', 'red', 'neutral']) {
      const m = svgEl('marker', {
        id: `${prefix}-${tone}`,
        viewBox: '0 0 10 10',
        refX: '7',
        refY: '5',
        markerWidth: '6',
        markerHeight: '6',
        orient: 'auto-start-reverse',
      });
      m.appendChild(svgEl('path', { d: 'M 1 2 L 8 5 L 1 8 z', fill: toneVar(tone) }));
      defs.appendChild(m);
    }
  }

  function renderBar(container, bar) {
    const track = document.createElement('div');
    track.className = 'ev-bar';
    const counts = document.createElement('div');
    counts.className = 'ev-counts';
    let hasLabels = false;
    for (const seg of bar.segments || []) {
      const s = document.createElement('div');
      s.className = 'ev-seg ' + (seg.tone || 'neutral');
      s.style.width = seg.pct + '%';
      track.appendChild(s);
      if (seg.label) {
        hasLabels = true;
        const sp = document.createElement('span');
        sp.className = seg.tone || 'neutral';
        sp.textContent = seg.label;
        counts.appendChild(sp);
      }
    }
    container.appendChild(track);
    if (hasLabels) container.appendChild(counts);
    if (bar.caption) {
      const cap = document.createElement('div');
      cap.className = 'ev-caption';
      cap.textContent = bar.caption;
      container.appendChild(cap);
    }
  }

  function renderRows(container, rows) {
    for (const row of rows || []) {
      const r = document.createElement('div');
      r.className = 'bx-row' + (row.muted ? ' muted' : '');
      const left = document.createElement('span');
      left.textContent = row.text;
      r.appendChild(left);
      if (row.meta) {
        const right = document.createElement('span');
        right.className = 'bx-row-meta';
        right.textContent = row.meta;
        r.appendChild(right);
      }
      container.appendChild(r);
    }
  }

  function renderActions(container, actions, spotActionId) {
    const bar = document.createElement('div');
    bar.className = 'act-bar';
    for (const act of actions || []) {
      const b = document.createElement('span');
      b.className = 'act-btn' + (act.primary ? ' primary' : '');
      if (act.id && act.id === spotActionId) b.classList.add('spot-cta');
      if (act.id) b.dataset.actionId = act.id;
      b.textContent = act.label;
      bar.appendChild(b);
    }
    container.appendChild(bar);
  }

  const boxNodes = new Map();
  for (const box of SPEC.boxes) {
    const node = document.createElement('div');
    node.className = `box layer-${box.layer || 'card'}`;
    if (box.surface === 'surface-2') node.classList.add('surface-2');
    if (box.surface === 'dashed-green') node.classList.add('surface-dashed-green');
    if (box.surface === 'dashed-amber') node.classList.add('surface-dashed-amber');
    node.id = 'box-' + box.id;
    stage.appendChild(node);
    boxNodes.set(box.id, node);
  }

  const loopNodes = new Map();
  SPEC.states.forEach((st, si) => {
    if (!st.loop_arrows || !st.loop_arrows.length) return;
    const wrap = document.createElement('div');
    wrap.className = 'loop-layer';
    const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H });
    const defs = svgEl('defs');
    buildMarkers(defs, `loop-${si}`);
    svg.appendChild(defs);
    for (const arr of st.loop_arrows) {
      const tone = arr.tone || 'green';
      svg.appendChild(svgEl('path', {
        d: arr.path,
        fill: 'none',
        stroke: toneVar(tone),
        'stroke-width': '1.8',
        class: 'flow-dash',
        'marker-end': `url(#loop-${si}-${tone})`,
      }));
    }
    wrap.appendChild(svg);
    stage.appendChild(wrap);
    loopNodes.set(si, wrap);
  });

  const intentNodes = [];
  SPEC.intents.forEach((intent, ii) => {
    const layer = document.createElement('div');
    layer.className = 'intent-layer';
    layer.id = `intent-${ii}`;

    const bp = document.createElement('div');
    bp.className = 'blueprint-wrap';
    for (const gh of intent.ghosts || []) {
      const g = document.createElement('div');
      g.className = 'ghost-slot' + (gh.tone === 'amber' ? ' amber' : '');
      g.style.left = gh.x + 'px';
      g.style.top = gh.y + 'px';
      g.style.width = gh.w + 'px';
      g.style.height = gh.h + 'px';
      g.textContent = gh.label;
      bp.appendChild(g);
    }
    if ((intent.move_arrows || []).length) {
      const msvg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, width: W, height: H, style: 'position:absolute;inset:0;' });
      const defs = svgEl('defs');
      buildMarkers(defs, `m-${ii}`);
      msvg.appendChild(defs);
      for (const ma of intent.move_arrows) {
        const tone = ma.tone || 'green';
        const style = ma.style || 'dashed';
        const attrs = {
          d: ma.path,
          fill: 'none',
          stroke: toneVar(tone),
          'stroke-width': style === 'bracket' ? '1.8' : '1.6',
        };
        if (style === 'bracket') {
          attrs['stroke-linecap'] = 'round';
          attrs['stroke-linejoin'] = 'round';
        } else {
          if (style === 'dashed') attrs.class = 'flow-dash';
          attrs['marker-end'] = `url(#m-${ii}-${tone})`;
        }
        msvg.appendChild(svgEl('path', attrs));
      }
      bp.appendChild(msvg);
    }
    layer.appendChild(bp);

    const psvg = svgEl('svg', { class: 'paint-svg', viewBox: `0 0 ${W} ${H}`, width: W, height: H });
    const gFilter = svgEl('g', { filter: 'url(#painterly)' });
    for (const pa of intent.paint_arrows || []) {
      const stroke = paintVar(pa.tone || 'amber');
      gFilter.appendChild(svgEl('path', { class: 'paint-stroke', stroke, d: pa.path }));
      gFilter.appendChild(svgEl('path', { class: 'paint-stroke', stroke, d: pa.head }));
      gFilter.appendChild(svgEl('path', { class: 'paint-hi', stroke: '#ffffff', d: pa.path }));
    }
    psvg.appendChild(gFilter);
    layer.appendChild(psvg);

    (intent.notes || []).forEach((note, ni) => {
      const wrap = document.createElement('div');
      wrap.className = 'note-wrap';
      wrap.style.left = note.x + 'px';
      wrap.style.top = note.y + 'px';
      wrap.style.width = note.w + 'px';
      const defaultTilt = ni % 2 === 0 ? -1.3 : 1.3;
      const tilt = note.tilt !== undefined ? note.tilt : defaultTilt;
      wrap.style.setProperty('--rot', `${tilt}deg`);
      wrap.style.setProperty('--d', `${ni * 75}ms`);
      wrap.style.setProperty('--ed', `${ni * 40}ms`);

      const scrap = document.createElement('div');
      scrap.className = 'note-scrap ' + (note.tone || 'amber');
      const kicker = document.createElement('div');
      kicker.className = 'note-kicker';
      const num = document.createElement('span');
      num.className = 'note-num';
      num.textContent = String(note.num !== undefined ? note.num : ni + 1);
      kicker.appendChild(num);
      kicker.appendChild(document.createTextNode(note.kicker));
      scrap.appendChild(kicker);

      const body = document.createElement('div');
      body.className = 'note-body';
      appendRichText(body, note.body);
      scrap.appendChild(body);
      wrap.appendChild(scrap);
      layer.appendChild(wrap);
    });

    stage.appendChild(layer);
    intentNodes.push(layer);
  });

  const BEATS = [];
  const railCols = [];
  SPEC.states.forEach((st, si) => {
    const stateBeatIdx = BEATS.length;
    BEATS.push({
      kind: 'state',
      stateIdx: si,
      badge: st.badge || `STATE 0${si + 1} · ${st.label.toUpperCase()}`,
      dwell: st.dwell_ms || 3300,
      caption: st.caption,
    });
    railCols.push('1fr');

    const pill = document.createElement('button');
    pill.type = 'button';
    pill.className = 'pill-state';
    pill.setAttribute('role', 'tab');
    pill.setAttribute('aria-selected', 'false');
    pill.dataset.beat = String(stateBeatIdx);
    const pnum = document.createElement('span');
    pnum.className = 'pill-num';
    pnum.textContent = `0${si + 1} · STATE`;
    const ptitle = document.createElement('span');
    ptitle.className = 'pill-title';
    ptitle.textContent = st.label;
    const prog = document.createElement('span');
    prog.className = 'prog';
    pill.append(pnum, ptitle, prog);
    rail.appendChild(pill);

    if (si < SPEC.intents.length) {
      const intent = SPEC.intents[si];
      const intentBeatIdx = BEATS.length;
      BEATS.push({
        kind: 'intent',
        stateIdx: si,
        intentIdx: si,
        noteCount: (intent.notes || []).length,
        badge: intent.badge || `INTENT 0${si + 1} → 0${si + 2} · PLAN`,
        dwell: intent.dwell_ms || 4100,
        caption: intent.caption,
      });
      railCols.push('44px');

      const ipill = document.createElement('button');
      ipill.type = 'button';
      ipill.className = 'pill-intent';
      ipill.setAttribute('role', 'tab');
      ipill.setAttribute('aria-selected', 'false');
      ipill.dataset.beat = String(intentBeatIdx);
      ipill.title = `Intent: 0${si + 1} to 0${si + 2}`;
      const arr = document.createElement('span');
      arr.className = 'arr';
      arr.textContent = '→';
      const lbl = document.createElement('span');
      lbl.className = 'lbl';
      lbl.textContent = 'WHY';
      const iprog = document.createElement('span');
      iprog.className = 'prog';
      ipill.append(arr, lbl, iprog);
      rail.appendChild(ipill);
    }
  });
  rail.style.gridTemplateColumns = railCols.join(' ');

  if (Array.isArray(SPEC.micro_components) && SPEC.micro_components.length) {
    microHost.hidden = false;
    for (const mc of SPEC.micro_components) {
      const card = document.createElement('div');
      card.className = 'micro-card';
      const hdr = document.createElement('div');
      hdr.className = 'row-hdr';
      const t = document.createElement('span');
      t.className = 'bx-title';
      t.textContent = mc.title;
      hdr.appendChild(t);
      if (mc.badge) {
        const b = document.createElement('span');
        b.className = 'tag' + (mc.badge_tone && mc.badge_tone !== 'neutral' ? ' ' + mc.badge_tone : '');
        b.textContent = mc.badge;
        hdr.appendChild(b);
      }
      card.appendChild(hdr);
      if (mc.caption) {
        const c = document.createElement('div');
        c.className = 'bx-sub';
        c.textContent = mc.caption;
        card.appendChild(c);
      }
      if (mc.bar) renderBar(card, mc.bar);
      if (mc.rows) renderRows(card, mc.rows);
      if (mc.actions) renderActions(card, mc.actions, null);
      microHost.appendChild(card);
    }
  }

  function populateBox(node, cfg, spotActionId) {
    node.textContent = '';
    const upper = document.createElement('div');
    upper.className = 'box-upper';
    if (cfg.title || cfg.badge) {
      const hdr = document.createElement('div');
      hdr.className = 'row-hdr';
      const title = document.createElement('span');
      title.className = 'bx-title';
      title.textContent = cfg.title || '';
      hdr.appendChild(title);
      if (cfg.badge) {
        const tag = document.createElement('span');
        tag.className = 'tag' + (cfg.badge_tone && cfg.badge_tone !== 'neutral' ? ' ' + cfg.badge_tone : '');
        tag.textContent = cfg.badge;
        hdr.appendChild(tag);
      }
      upper.appendChild(hdr);
    }
    if (cfg.body) {
      const sub = document.createElement('div');
      sub.className = 'bx-sub' + (cfg.mono_body ? ' mono' : '');
      sub.textContent = cfg.body;
      upper.appendChild(sub);
    }
    if (cfg.cut_text) {
      const wall = document.createElement('div');
      wall.className = 'cut-wall';
      const sp = document.createElement('span');
      sp.className = 'strike';
      sp.textContent = cfg.cut_text;
      const pill = document.createElement('span');
      pill.className = 'cut-pill';
      pill.textContent = cfg.cut_badge || 'CUT & FOLD';
      wall.append(sp, pill);
      upper.appendChild(wall);
    }
    if (cfg.placeholder) {
      const ph = document.createElement('div');
      ph.className = 'placeholder-well';
      ph.textContent = cfg.placeholder;
      upper.appendChild(ph);
    }
    if (cfg.bar) renderBar(upper, cfg.bar);
    if (cfg.rows) renderRows(upper, cfg.rows);
    node.appendChild(upper);

    if (cfg.actions) renderActions(node, cfg.actions, spotActionId);

    if (cfg.crossed_label) {
      const xov = document.createElement('div');
      xov.className = 'crossed-overlay';
      const xw = cfg.w || 392;
      const xh = cfg.h || 64;
      const xsvg = svgEl('svg', { viewBox: `0 0 ${xw} ${xh}`, preserveAspectRatio: 'none' });
      const pad = 8;
      xsvg.appendChild(svgEl('line', {
        x1: pad, y1: pad, x2: Math.max(pad, xw - pad), y2: Math.max(pad, xh - pad),
        stroke: 'var(--red)', 'stroke-width': '1.25', 'stroke-opacity': '0.45', 'vector-effect': 'non-scaling-stroke',
      }));
      xsvg.appendChild(svgEl('line', {
        x1: Math.max(pad, xw - pad), y1: pad, x2: pad, y2: Math.max(pad, xh - pad),
        stroke: 'var(--red)', 'stroke-width': '1.25', 'stroke-opacity': '0.45', 'vector-effect': 'non-scaling-stroke',
      }));
      const xp = document.createElement('span');
      xp.className = 'crossed-pill';
      xp.textContent = cfg.crossed_label;
      xov.append(xsvg, xp);
      node.appendChild(xov);
    }
  }

  function applyRect(node, cfg) {
    if (cfg.x !== undefined) node.style.left = cfg.x + 'px';
    if (cfg.y !== undefined) node.style.top = cfg.y + 'px';
    if (cfg.w !== undefined) node.style.width = cfg.w + 'px';
    if (cfg.h !== undefined) node.style.height = cfg.h + 'px';
  }

  function applyState(stateIdx, spotActionId, isIntentOverlay) {
    const st = SPEC.states[stateIdx];
    lblRight.textContent = st.right_label || defaultRightLabel;
    lblRight.style.opacity = '1';

    for (const [bid, node] of boxNodes.entries()) {
      node.classList.remove('dim', 'spot-green', 'spot-amber', 'spot-red', 'hidden', 'marked-cut', 'hide-placeholder', 'hide-body', 'upper-dim');
      const cfg = hasOwn.call(st.boxes, bid) ? st.boxes[bid] : null;
      if (!cfg || cfg.hidden) {
        if (cfg) applyRect(node, cfg);
        node.style.transform = cfg && cfg.scale ? `scale(${cfg.scale})` : 'none';
        node.classList.add('hidden');
        continue;
      }
      applyRect(node, cfg);
      node.style.transform = cfg.scale ? `scale(${cfg.scale})` : 'none';
      if (!isIntentOverlay && cfg.spot && cfg.spot !== 'neutral') {
        node.classList.add('spot-' + cfg.spot);
      }
      populateBox(node, cfg, spotActionId);
    }

    for (const [si, wrap] of loopNodes.entries()) {
      wrap.classList.toggle('show', !isIntentOverlay && si === stateIdx);
    }
  }

  const reducedMotion = () => window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let current = -1;
  let targetBeat = 0;
  let playing = Boolean(CONFIG.autoplay);
  let timer = null;
  let exitTimer = null;
  let raf = null;
  let enterRaf = null;
  let beatStart = 0;
  let navSeq = 0;

  function updateRail(idx) {
    rail.querySelectorAll('[data-beat]').forEach((btn) => {
      const b = Number(btn.dataset.beat);
      const active = b === idx;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
      const bar = btn.querySelector('.prog');
      if (bar) bar.style.width = '0%';
    });
  }

  function clearTimers() {
    if (timer) { clearTimeout(timer); timer = null; }
    if (exitTimer) { clearTimeout(exitTimer); exitTimer = null; }
    if (raf) { cancelAnimationFrame(raf); raf = null; }
    if (enterRaf) { cancelAnimationFrame(enterRaf); enterRaf = null; }
  }

  function applyBeat(idx, animateIntentIn, seq) {
    current = (idx + BEATS.length) % BEATS.length;
    targetBeat = current;
    const meta = BEATS[current];
    intentNodes.forEach((n) => n.classList.remove('enter', 'exit-left'));

    if (meta.kind === 'state') {
      applyState(meta.stateIdx, null, false);
    } else {
      const intent = SPEC.intents[meta.intentIdx];
      applyState(meta.stateIdx, intent.spot_action || null, true);
      for (const bid of intent.dim || []) {
        const n = boxNodes.get(bid);
        if (n) n.classList.add('dim');
      }
      for (const bid of intent.dim_upper || []) {
        const n = boxNodes.get(bid);
        if (n) n.classList.add('upper-dim');
      }
      for (const bid of intent.mark_cut || []) {
        const n = boxNodes.get(bid);
        if (n) n.classList.add('marked-cut');
      }
      for (const bid of intent.hide_placeholder || []) {
        const n = boxNodes.get(bid);
        if (n) n.classList.add('hide-placeholder');
      }
      for (const bid of intent.hide_body || []) {
        const n = boxNodes.get(bid);
        if (n) n.classList.add('hide-body');
      }
      for (const [bid, tone] of Object.entries(intent.spotlights || {})) {
        const n = boxNodes.get(bid);
        if (n && tone && tone !== 'neutral') n.classList.add('spot-' + tone);
      }
      if (intent.dim_right_label) lblRight.style.opacity = '0.22';

      const layer = intentNodes[meta.intentIdx];
      if (animateIntentIn && !reducedMotion()) {
        void layer.offsetWidth;
        enterRaf = requestAnimationFrame(() => {
          enterRaf = null;
          if (seq === navSeq) layer.classList.add('enter');
        });
      } else {
        layer.classList.add('enter');
      }
    }

    modeBadge.textContent = meta.badge;
    modeBadge.classList.toggle('intent', meta.kind === 'intent');
    capText.textContent = '';
    appendRichText(capText, meta.caption);
    capIdx.textContent = `${current + 1} / ${BEATS.length}`;
    updateRail(current);
  }

  function tickProgress() {
    if (!playing || current < 0 || exitTimer) return;
    const dwell = BEATS[current].dwell;
    const pct = Math.min(100, ((performance.now() - beatStart) / dwell) * 100);
    const bar = rail.querySelector(`[data-beat="${current}"] .prog`);
    if (bar) bar.style.width = pct + '%';
    if (pct < 100) raf = requestAnimationFrame(tickProgress);
  }

  function schedule() {
    if (timer) { clearTimeout(timer); timer = null; }
    if (raf) { cancelAnimationFrame(raf); raf = null; }
    if (!playing || exitTimer) return;
    beatStart = performance.now();
    tickProgress();
    timer = setTimeout(() => goToBeat(current + 1, true), BEATS[current].dwell);
  }

  function exitDelayMs(meta) {
    const notes = meta.noteCount || 1;
    return 290 + Math.max(0, notes - 1) * 40 + 20;
  }

  function goToBeat(rawIdx, continueAuto) {
    const nextIdx = (rawIdx + BEATS.length) % BEATS.length;
    const seq = ++navSeq;
    const wasExiting = Boolean(exitTimer);
    clearTimers();
    targetBeat = nextIdx;

    const prevMeta = current >= 0 ? BEATS[current] : null;
    if (!wasExiting && prevMeta && prevMeta.kind === 'intent' && nextIdx !== current && !reducedMotion()) {
      const leaving = intentNodes[prevMeta.intentIdx];
      leaving.classList.remove('enter');
      leaving.classList.add('exit-left');
      exitTimer = setTimeout(() => {
        exitTimer = null;
        if (seq !== navSeq) return;
        applyBeat(nextIdx, true, seq);
        if (continueAuto && playing) schedule();
      }, exitDelayMs(prevMeta));
    } else {
      applyBeat(nextIdx, true, seq);
      if (continueAuto && playing) schedule();
    }
  }

  const btnPlay = document.getElementById('btn-play');
  const btnTheme = document.getElementById('btn-theme');

  function setPlaying(next) {
    playing = next;
    btnPlay.textContent = playing ? '\u275A\u275A Pause' : '\u25B6 Play';
    btnPlay.classList.toggle('active', playing);
    if (playing) {
      if (!exitTimer) schedule();
    } else {
      if (timer) { clearTimeout(timer); timer = null; }
      if (raf) { cancelAnimationFrame(raf); raf = null; }
      const bar = rail.querySelector(`[data-beat="${current}"] .prog`);
      if (bar) bar.style.width = '0%';
      // If paused mid-exit, settle onto the destination beat immediately rather than firing 350ms later
      if (exitTimer) {
        const dest = targetBeat;
        const seq = ++navSeq;
        clearTimers();
        applyBeat(dest, false, seq);
      }
    }
  }

  function setTheme(mode) {
    app.dataset.theme = mode === 'light' ? 'light' : 'dark';
    btnTheme.textContent = app.dataset.theme === 'light' ? 'Light' : 'Dark';
    if (painterlyShadow) {
      painterlyShadow.setAttribute('flood-opacity', app.dataset.theme === 'light' ? '0.26' : '0.62');
    }
  }

  rail.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-beat]');
    if (!btn) return;
    setPlaying(false);
    goToBeat(Number(btn.dataset.beat), false);
  });

  document.getElementById('btn-prev').addEventListener('click', () => { setPlaying(false); goToBeat(targetBeat - 1, false); });
  document.getElementById('btn-next').addEventListener('click', () => { setPlaying(false); goToBeat(targetBeat + 1, false); });
  btnPlay.addEventListener('click', () => setPlaying(!playing));
  btnTheme.addEventListener('click', () => setTheme(app.dataset.theme === 'light' ? 'dark' : 'light'));

  window.addEventListener('keydown', (e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.code === 'ArrowRight') { e.preventDefault(); setPlaying(false); goToBeat(targetBeat + 1, false); }
    if (e.code === 'ArrowLeft')  { e.preventDefault(); setPlaying(false); goToBeat(targetBeat - 1, false); }
    if (e.code === 'Space')      { e.preventDefault(); setPlaying(!playing); }
    const digit = Number(e.key);
    if (e.key >= '1' && e.key <= '9' && digit <= BEATS.length) { setPlaying(false); goToBeat(digit - 1, false); }
  });

  setTheme(CONFIG.theme || (SPEC.theme && SPEC.theme.default) || 'dark');
  applyBeat(CONFIG.initialBeat || 0, false, navSeq);
  setPlaying(Boolean(CONFIG.autoplay));
})();
