import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

type VoiceOption = { id: string; label: string; group: string };

type BackendInfo = {
  id: string;
  name: string;
  available: boolean;
  loaded: boolean;
  loadLabel: string;
  unloadLabel: string;
  voices: VoiceOption[];
  voiceCount: number;
};

type HistoryItem = {
  id: string;
  title: string;
  preview: string;
  count: number;
  ts: number;
};

type State = {
  ok: boolean;
  daemonOnline: boolean;
  idleSecondsLeft: number | null;
  config: {
    auto_read: boolean;
    backend: string;
    voices: Record<string, string>;
    speed: number;
    skip_code_blocks: boolean;
    pause_sec: number;
    port: number;
    idle_timeout_min: number;
    idle_action: 'unload' | 'shutdown';
    show_mini_art: boolean;
  };
  backends: BackendInfo[];
  blocks: string[];
  activeTitle: string;
  history: HistoryItem[];
  currentIndex: number;
  pausedIndex: number;
  isPlaying: boolean;
  isPaused: boolean;
  lastError: string | null;
};

const $ = (id: string): HTMLElement => {
  const el = document.getElementById(id);
  if (!el) throw new Error(`Missing #${id}`);
  return el;
};

const app = new App({ name: 'Voice Reader', version: '2.2.0' }, {});
let state: State | null = null;
let selected = new Set<number>();
let lastBlocksKey = '';
let lastVoiceKey = '';
let lastHistoryKey = '';
let lastBackendsKey = '';
let isDraggingSpeed = false;
let isDraggingPause = false;
let isCompact = false;
let artTimer: number | null = null;
let artTick = 0;
let es: EventSource | null = null;
let sseConnected = false;
let fallbackTimer: number | null = null;
let toastTimer: number | null = null;

function setError(msg: string | null) {
  $('error-text').textContent = msg || '';
  $('error-banner').hidden = !msg;
}

function toast(msg: string, isErr = false) {
  const el = $('toast');
  el.textContent = msg;
  el.className = isErr ? 'toast show error' : 'toast show';
  if (toastTimer !== null) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => { el.className = 'toast'; }, 2200);
}

const GRAFFITI_PLAYING = [
  '█░█ █▀█ █ █▀▀ █▀▀',
  '▀▄▀ █▄█ █ █▄▄ ██▄',
  '   ON  AIR  //',
].join('\n');

const GRAFFITI_IDLE = [
  '╔═╗ ╔═╗ ╦ ╔═╗ ╔═╗',
  '║ ║ ║ ║ ║ ║   ║╣ ',
  ' ▀  ╚═╝ ╩ ╚═╝ ╚═╝',
].join('\n');

const GRAFFITI_PAUSED = [
  '┌───────────────┐',
  '│ [◉] ═════ [◉] │',
  '│   P A U S E   │',
  '└───────────────┘',
].join('\n');

const GRAFFITI_SLEEP = [
  '                 ',
  '  ( - _ - ) zZz  ',
  '   SERVER  OFF   ',
  '                 ',
].join('\n');

const BARS = ['▁', '▂', '▃', '▄', '▅', '▆', '▇', '█'];

function drawMiniFrame() {
  const stage = $('mini-stage');
  const art = $('mini-art');
  const wave = $('mini-wave');
  const cap = $('mini-caption');
  const online = state?.daemonOnline !== false;
  const playing = Boolean(state?.isPlaying);
  const paused = Boolean(state?.isPaused);

  stage.classList.toggle('playing', playing);
  stage.classList.toggle('paused', paused);

  if (!online) {
    art.textContent = GRAFFITI_SLEEP;
    wave.textContent = '·  ·  ·  ·  ·  ·';
    cap.textContent = 'Press Play or Start Server to wake';
    return;
  }
  if (paused) {
    art.textContent = GRAFFITI_PAUSED;
    wave.textContent = '▂▃▂▁▃▄▂▁▂▄▃▁▂▃▂';
    const idx = state?.pausedIndex ?? -1;
    cap.textContent = idx >= 0 && state?.blocks[idx] ? state.blocks[idx] : 'Paused';
    return;
  }
  if (playing) {
    art.textContent = GRAFFITI_PLAYING;
    let eq = '';
    for (let i = 0; i < 18; i++) {
      const v = Math.abs(Math.sin(artTick * 0.42 + i * 0.65)) * 0.72 + Math.abs(Math.cos(artTick * 0.27 - i * 0.4)) * 0.28;
      eq += BARS[Math.min(BARS.length - 1, Math.floor(v * BARS.length))];
    }
    const pulse = artTick % 4 === 0 ? '‹‹ ' : artTick % 4 === 1 ? '‹  ' : artTick % 4 === 2 ? '   ' : '  ‹';
    const pulseR = artTick % 4 === 0 ? ' ››' : artTick % 4 === 1 ? '  ›' : artTick % 4 === 2 ? '   ' : '›  ';
    wave.textContent = `${pulse}${eq}${pulseR}`;
    const idx = state?.currentIndex ?? -1;
    cap.textContent = idx >= 0 && state?.blocks[idx] ? state.blocks[idx] : 'Speaking…';
    artTick++;
    return;
  }
  art.textContent = GRAFFITI_IDLE;
  const phase = artTick % 12;
  const calm = Array.from({ length: 18 }, (_, i) => ((i + phase) % 6 === 0 ? '∼' : (i + phase) % 3 === 0 ? '·' : ' ')).join('');
  wave.textContent = calm;
  const bk = state ? activeBackend(state) : undefined;
  cap.textContent = bk ? `${bk.name} · Ready` : 'Ready';
  artTick++;
}

function syncMiniArt() {
  const show = isCompact && (state?.config?.show_mini_art !== false);
  $('mini-stage').hidden = !show;
  const shouldAnimate = show && !document.hidden;
  if (shouldAnimate) {
    drawMiniFrame();
    if (artTimer === null) {
      artTimer = window.setInterval(drawMiniFrame, state?.isPlaying ? 90 : 380);
    }
  } else if (artTimer !== null) {
    window.clearInterval(artTimer);
    artTimer = null;
  }
}

function disconnectSSE() {
  if (es) { es.close(); es = null; }
  sseConnected = false;
  if (fallbackTimer !== null) { window.clearInterval(fallbackTimer); fallbackTimer = null; }
}

function activeBackend(st: State): BackendInfo | undefined {
  return st.backends.find((b) => b.id === st.config.backend) || st.backends[0];
}

function updateSelectedMeta() {
  const total = state?.blocks.length ?? 0;
  $('selected-count').textContent = `${selected.size} / ${total} selected`;
  ($('btn-play-selected') as HTMLButtonElement).disabled = selected.size === 0 || total === 0;
}

function renderBackends(backends: BackendInfo[], activeId: string) {
  const key = backends.map((b) => `${b.id}:${b.name}`).join('|');
  const sw = $('backend-switch');
  const pwr = $('power-list');

  if (key !== lastBackendsKey) {
    lastBackendsKey = key;
    sw.innerHTML = '';
    pwr.innerHTML = '';
    for (const b of backends) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.dataset.backend = b.id;
      btn.textContent = b.name;
      btn.addEventListener('click', () => {
        void runTool('update_config', { backend: b.id }, `Engine: ${b.name}`);
      });
      sw.appendChild(btn);

      const row = document.createElement('div');
      row.className = 'pwr-row';
      row.dataset.backend = b.id;
      const meta = document.createElement('div');
      meta.className = 'pwr-meta';
      const title = document.createElement('span');
      title.textContent = b.name;
      const status = document.createElement('span');
      status.className = 'hint';
      status.dataset.role = 'status';
      meta.append(title, status);
      const actBtn = document.createElement('button');
      actBtn.type = 'button';
      actBtn.className = 'btn-sm';
      actBtn.dataset.role = 'action';
      actBtn.addEventListener('click', () => {
        const cur = state?.backends.find((x) => x.id === b.id);
        const action = cur?.loaded ? 'unload' : 'load';
        actBtn.disabled = true;
        void runTool('backend_action', { backend: b.id, action }, `${b.name}: ${action}`).finally(() => {
          actBtn.disabled = false;
        });
      });
      row.append(meta, actBtn);
      pwr.appendChild(row);
    }
  }

  sw.querySelectorAll<HTMLButtonElement>('button').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.backend === activeId);
  });

  for (const b of backends) {
    const row = pwr.querySelector<HTMLElement>(`.pwr-row[data-backend="${b.id}"]`);
    if (!row) continue;
    const status = row.querySelector<HTMLElement>('[data-role="status"]')!;
    const btn = row.querySelector<HTMLButtonElement>('[data-role="action"]')!;
    if (b.loaded) {
      status.textContent = b.voiceCount ? `Active (${b.voiceCount} voices)` : 'Loaded';
      status.className = 'hint ok';
      btn.textContent = b.unloadLabel;
      btn.hidden = false;
    } else {
      status.textContent = b.available ? 'Stopped / unloaded' : 'Not installed';
      status.className = 'hint';
      btn.textContent = b.loadLabel;
      btn.hidden = !b.available;
    }
  }
}

function renderVoiceSelect(backend: BackendInfo | undefined, activeVoice: string) {
  const sel = $('select-voice') as HTMLSelectElement;
  const lbl = $('voice-select-label');
  if (!backend) return;
  lbl.textContent = `${backend.name} Voice (${backend.voiceCount})`;
  const key = `${backend.id}|${backend.voices.map((v) => v.id).join(',')}`;
  if (key !== lastVoiceKey) {
    lastVoiceKey = key;
    sel.innerHTML = '';
    if (!backend.voices.length) {
      const o = document.createElement('option');
      o.value = activeVoice;
      o.textContent = backend.loaded ? 'No voices reported' : `${backend.loadLabel} ${backend.name} to list voices`;
      sel.appendChild(o);
    } else {
      const groups = new Map<string, VoiceOption[]>();
      for (const v of backend.voices) {
        const list = groups.get(v.group) || [];
        list.push(v);
        groups.set(v.group, list);
      }
      for (const [gName, items] of groups.entries()) {
        const og = document.createElement('optgroup');
        og.label = `${gName} (${items.length})`;
        for (const v of items) {
          const o = document.createElement('option');
          o.value = v.id;
          o.textContent = v.label;
          og.appendChild(o);
        }
        sel.appendChild(og);
      }
    }
  }
  if (document.activeElement !== sel && activeVoice && sel.value !== activeVoice) {
    sel.value = activeVoice;
  }
}

function renderHistory(history: HistoryItem[]) {
  const key = history.map((h) => `${h.id}:${h.count}`).join('|');
  if (key === lastHistoryKey) return;
  lastHistoryKey = key;
  const sel = $('select-history') as HTMLSelectElement;
  sel.innerHTML = '';
  const ph = document.createElement('option');
  ph.value = '';
  ph.textContent = history.length ? `Recent replies (${history.length})` : 'No replies yet';
  sel.appendChild(ph);
  for (const h of history) {
    const o = document.createElement('option');
    o.value = h.id;
    o.textContent = `${h.title} (${h.count} blk) — ${h.preview.slice(0, 36)}`;
    sel.appendChild(o);
  }
}

function patchBlocks(blocks: string[], currentIndex: number, pausedIndex: number, isPlaying: boolean, isPaused: boolean) {
  const list = $('blocks-list');
  const key = JSON.stringify(blocks);
  if (key !== lastBlocksKey) {
    lastBlocksKey = key;
    selected = new Set(blocks.map((_, i) => i));
    list.innerHTML = '';
    if (!blocks.length) {
      const empty = document.createElement('div');
      empty.className = 'empty-state';
      empty.textContent = 'No blocks loaded yet. Paste text above or finish a chat reply.';
      list.appendChild(empty);
      updateSelectedMeta();
      return;
    }
    blocks.forEach((txt, idx) => {
      const row = document.createElement('div');
      row.className = 'block-row';
      row.dataset.idx = String(idx);

      const chk = document.createElement('input');
      chk.type = 'checkbox';
      chk.className = 'block-chk';
      chk.checked = selected.has(idx);
      chk.setAttribute('aria-label', `Select block ${idx + 1}`);
      chk.addEventListener('change', () => {
        if (chk.checked) selected.add(idx); else selected.delete(idx);
        updateSelectedMeta();
      });

      const num = document.createElement('span');
      num.className = 'block-num';
      num.textContent = String(idx + 1);

      const body = document.createElement('span');
      body.className = 'block-text';
      body.textContent = txt;
      body.title = 'Click to play from this block';
      body.addEventListener('click', () => { void runTool('play_blocks', { start_index: idx }, `Playing from #${idx + 1}`); });

      const btnOne = document.createElement('button');
      btnOne.type = 'button'; btnOne.className = 'icon-btn'; btnOne.textContent = '▶';
      btnOne.title = 'Play only this block';
      btnOne.addEventListener('click', () => { void runTool('play_blocks', { indices: [idx] }, `Playing #${idx + 1}`); });

      const btnFrom = document.createElement('button');
      btnFrom.type = 'button'; btnFrom.className = 'icon-btn'; btnFrom.textContent = '▶▶';
      btnFrom.title = 'Play from here to end';
      btnFrom.addEventListener('click', () => { void runTool('play_blocks', { start_index: idx }, `From #${idx + 1}`); });

      row.append(chk, num, body, btnOne, btnFrom);
      list.appendChild(row);
    });
  }

  const activeIdx = isPlaying ? currentIndex : isPaused ? pausedIndex : -1;
  list.querySelectorAll<HTMLElement>('.block-row').forEach((row) => {
    const idx = Number(row.dataset.idx);
    row.classList.toggle('active', idx === activeIdx && isPlaying);
    row.classList.toggle('paused', idx === activeIdx && isPaused);
    const chk = row.querySelector<HTMLInputElement>('.block-chk');
    if (chk && chk.checked !== selected.has(idx)) chk.checked = selected.has(idx);
  });
  updateSelectedMeta();
}

function render(next: State | null | undefined) {
  if (!next || !next.config) return;
  state = next;
  const cfg = next.config;
  const online = next.daemonOnline !== false;
  const bk = activeBackend(next);
  const voiceId = bk ? (cfg.voices?.[bk.id] || '') : '';

  const dot = $('status-dot');
  const statusLbl = $('status-label');
  if (!online) { dot.className = 'dot offline'; statusLbl.textContent = 'Server Off'; }
  else if (next.isPlaying) { dot.className = 'dot playing'; statusLbl.textContent = `${next.currentIndex + 1}/${next.blocks.length}`; }
  else if (next.isPaused) { dot.className = 'dot paused'; statusLbl.textContent = `Paused #${next.pausedIndex + 1}`; }
  else { dot.className = 'dot ready'; statusLbl.textContent = cfg.auto_read ? 'Auto-Read' : 'Manual'; }

  const vMatch = bk?.voices.find((v) => v.id === voiceId);
  $('voice-pill').textContent = !online ? 'Server off' : `${bk?.name || cfg.backend} · ${vMatch?.label || voiceId || '—'}`;

  const autoBtn = $('btn-auto') as HTMLButtonElement;
  autoBtn.className = cfg.auto_read ? 'pill-btn active' : 'pill-btn';
  autoBtn.textContent = cfg.auto_read ? 'Auto On' : 'Auto Off';

  renderBackends(next.backends || [], bk?.id || cfg.backend);
  renderVoiceSelect(bk, voiceId);
  renderHistory(next.history || []);

  const dStatus = $('pwr-daemon-status');
  const dBtn = $('btn-pwr-daemon') as HTMLButtonElement;
  dStatus.textContent = online ? 'Running' : 'Stopped';
  dStatus.className = online ? 'hint ok' : 'hint';
  dBtn.textContent = online ? 'Shut Down All' : 'Start Server';
  dBtn.className = online ? 'btn-sm btn-danger' : 'btn-sm btn-accent';

  const idleMin = $('select-idle-min') as HTMLSelectElement;
  if (document.activeElement !== idleMin) idleMin.value = String(cfg.idle_timeout_min ?? 15);
  const idleAct = $('select-idle-action') as HTMLSelectElement;
  if (document.activeElement !== idleAct) idleAct.value = cfg.idle_action || 'unload';

  const speedEl = $('slider-speed') as HTMLInputElement;
  if (!isDraggingSpeed) { speedEl.value = String(cfg.speed ?? 1.0); $('val-speed').textContent = `${Number(speedEl.value).toFixed(2)}x`; }
  const pauseEl = $('slider-pause') as HTMLInputElement;
  if (!isDraggingPause) { pauseEl.value = String(cfg.pause_sec ?? 0.18); $('val-pause').textContent = `${Number(pauseEl.value).toFixed(2)}s`; }
  const skipEl = $('chk-skip-code') as HTMLInputElement;
  if (document.activeElement !== skipEl) skipEl.checked = Boolean(cfg.skip_code_blocks);
  const miniArtEl = $('chk-mini-art') as HTMLInputElement;
  if (document.activeElement !== miniArtEl) miniArtEl.checked = cfg.show_mini_art !== false;

  const playBtn = $('btn-play-pause') as HTMLButtonElement;
  if (next.isPlaying) { playBtn.textContent = 'Pause'; playBtn.dataset.mode = 'pause'; }
  else if (next.isPaused) { playBtn.textContent = 'Resume'; playBtn.dataset.mode = 'resume'; }
  else { playBtn.textContent = 'Play'; playBtn.dataset.mode = 'play'; }

  $('btn-prev').toggleAttribute('disabled', !next.blocks.length);
  $('btn-next').toggleAttribute('disabled', !next.blocks.length);
  $('btn-stop').toggleAttribute('disabled', !next.isPlaying && !next.isPaused);
  $('btn-replay').toggleAttribute('disabled', !next.blocks.length);
  $('active-title').textContent = next.activeTitle || 'No reply loaded';

  setError(next.lastError || null);
  patchBlocks(next.blocks || [], next.currentIndex, next.pausedIndex, next.isPlaying, next.isPaused);
  // Adjust animation cadence when switching between playing and idle
  if (artTimer !== null) { window.clearInterval(artTimer); artTimer = null; }
  syncMiniArt();
  if (online) connectSSE(cfg.port || 8765); else disconnectSSE();
}

async function runTool(name: string, args: Record<string, unknown> = {}, okToast?: string): Promise<boolean> {
  try {
    const res = await app.callServerTool({ name, arguments: args });
    const sc = res?.structuredContent as unknown as State | undefined;
    if (res?.isError || (sc && sc.ok === false)) {
      const msg = sc?.lastError || (res?.content?.[0] && 'text' in res.content[0] ? String(res.content[0].text) : '') || `${name} failed`;
      setError(msg);
      toast(msg, true);
      return false;
    }
    if (sc && sc.config) render(sc);
    if (okToast) toast(okToast, false);
    return true;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    setError(msg);
    toast(msg, true);
    return false;
  }
}

function connectSSE(port: number) {
  if (es) return;
  try {
    es = new EventSource(`http://127.0.0.1:${port}/events`);
    es.onopen = () => {
      sseConnected = true;
      if (fallbackTimer !== null) { window.clearInterval(fallbackTimer); fallbackTimer = null; }
    };
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data) as State;
        if (data && data.config) render(data);
      } catch { /* ignore */ }
    };
    es.onerror = () => {
      sseConnected = false;
      if (state && !state.daemonOnline) { disconnectSSE(); return; }
      if (fallbackTimer === null) {
        fallbackTimer = window.setInterval(() => { if (!sseConnected && !document.hidden) void runTool('get_state'); }, 3000);
      }
    };
  } catch { /* fallback omitted if EventSource unavailable */ }
}

function wireUI() {
  $('btn-auto').addEventListener('click', () => {
    const next = !(state?.config.auto_read ?? false);
    void runTool('update_config', { auto_read: next }, next ? 'Auto-Read On' : 'Auto-Read Off');
  });
  $('btn-compact').addEventListener('click', () => {
    isCompact = !isCompact;
    document.body.classList.toggle('compact', isCompact);
    $('btn-compact').textContent = isCompact ? 'Expand' : 'Mini';
    syncMiniArt();
  });
  document.addEventListener('visibilitychange', () => syncMiniArt());
  $('btn-toggle-settings').addEventListener('click', () => {
    const d = $('settings-drawer');
    d.hidden = !d.hidden;
    $('btn-toggle-settings').textContent = d.hidden ? 'Settings' : 'Hide Settings';
  });
  $('btn-retry-err').addEventListener('click', () => { void runTool('get_state', {}, 'Refreshed'); });

  $('select-voice').addEventListener('change', (e) => {
    const voice = (e.target as HTMLSelectElement).value;
    void runTool('update_config', { backend: state?.config.backend, voice }, `Voice: ${voice}`);
  });
  $('btn-pwr-daemon').addEventListener('click', () => {
    const btn = $('btn-pwr-daemon') as HTMLButtonElement;
    btn.disabled = true;
    const online = state?.daemonOnline !== false;
    if (online) disconnectSSE();
    void runTool(online ? 'shutdown_daemon' : 'start_daemon', {}, online ? 'Shut down cleanly' : 'Server started').finally(() => { btn.disabled = false; });
  });
  $('select-idle-min').addEventListener('change', (e) => {
    const m = Number((e.target as HTMLSelectElement).value);
    void runTool('update_config', { idle_timeout_min: m }, m > 0 ? `Idle timer: ${m} min` : 'Auto-close disabled');
  });
  $('select-idle-action').addEventListener('change', (e) => {
    const act = (e.target as HTMLSelectElement).value;
    void runTool('update_config', { idle_action: act }, act === 'shutdown' ? 'Shut down on idle' : 'Unload on idle');
  });

  const speedEl = $('slider-speed') as HTMLInputElement;
  speedEl.addEventListener('pointerdown', () => (isDraggingSpeed = true));
  speedEl.addEventListener('pointerup', () => (isDraggingSpeed = false));
  speedEl.addEventListener('input', () => { $('val-speed').textContent = `${Number(speedEl.value).toFixed(2)}x`; });
  speedEl.addEventListener('change', () => { isDraggingSpeed = false; void runTool('update_config', { speed: Number(speedEl.value) }, `Speed ${Number(speedEl.value).toFixed(2)}x`); });

  const pauseEl = $('slider-pause') as HTMLInputElement;
  pauseEl.addEventListener('pointerdown', () => (isDraggingPause = true));
  pauseEl.addEventListener('pointerup', () => (isDraggingPause = false));
  pauseEl.addEventListener('input', () => { $('val-pause').textContent = `${Number(pauseEl.value).toFixed(2)}s`; });
  pauseEl.addEventListener('change', () => { isDraggingPause = false; void runTool('update_config', { pause_sec: Number(pauseEl.value) }, `Pause ${Number(pauseEl.value).toFixed(2)}s`); });

  $('chk-skip-code').addEventListener('change', (e) => {
    const v = (e.target as HTMLInputElement).checked;
    void runTool('update_config', { skip_code_blocks: v }, v ? 'Skipping code' : 'Reading code');
  });
  $('chk-mini-art').addEventListener('change', (e) => {
    const v = (e.target as HTMLInputElement).checked;
    if (state) state.config.show_mini_art = v;
    syncMiniArt();
    void runTool('update_config', { show_mini_art: v }, v ? 'Mini art shown' : 'Mini art hidden');
  });
  $('select-history').addEventListener('change', (e) => {
    const sel = e.target as HTMLSelectElement;
    if (!sel.value) return;
    void runTool('select_history', { entry_id: sel.value }, 'Loaded reply');
    sel.value = '';
  });

  const ta = $('input-text') as HTMLTextAreaElement;
  ta.addEventListener('input', () => { $('char-count').textContent = `${ta.value.length} chars`; });
  ta.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      if (ta.value.trim()) void runTool('ingest_text', { text: ta.value.trim(), title: 'Custom text', autoplay: true }, 'Speaking');
    }
  });
  $('btn-load').addEventListener('click', () => {
    if (!ta.value.trim()) return toast('Enter some text first', true);
    void runTool('ingest_text', { text: ta.value.trim(), title: 'Custom text', autoplay: false }, 'Blocks loaded');
  });
  $('btn-speak-custom').addEventListener('click', () => {
    if (!ta.value.trim()) return toast('Enter some text first', true);
    void runTool('ingest_text', { text: ta.value.trim(), title: 'Custom text', autoplay: true }, 'Speaking');
  });

  $('btn-sel-all').addEventListener('click', () => {
    if (!state) return;
    selected = new Set(state.blocks.map((_, i) => i));
    patchBlocks(state.blocks, state.currentIndex, state.pausedIndex, state.isPlaying, state.isPaused);
  });
  $('btn-sel-clear').addEventListener('click', () => {
    if (!state) return;
    selected = new Set();
    patchBlocks(state.blocks, state.currentIndex, state.pausedIndex, state.isPlaying, state.isPaused);
  });
  $('btn-play-selected').addEventListener('click', () => {
    const idxs = Array.from(selected).sort((a, b) => a - b);
    if (idxs.length) void runTool('play_blocks', { indices: idxs }, `Playing ${idxs.length} block${idxs.length > 1 ? 's' : ''}`);
  });

  $('btn-play-pause').addEventListener('click', () => {
    const mode = $('btn-play-pause').dataset.mode || 'play';
    if (mode === 'pause') void runTool('pause_playback', {}, 'Paused');
    else if (mode === 'resume') void runTool('resume_playback', {}, 'Resumed');
    else {
      const idxs = Array.from(selected).sort((a, b) => a - b);
      if (idxs.length > 0 && idxs.length < (state?.blocks.length ?? 0)) void runTool('play_blocks', { indices: idxs }, 'Playing selected');
      else void runTool('play_blocks', { start_index: 0 }, 'Playing');
    }
  });
  $('btn-stop').addEventListener('click', () => { void runTool('stop_playback', {}, 'Stopped'); });
  $('btn-replay').addEventListener('click', () => { void runTool('play_blocks', { start_index: 0 }, 'Replaying all'); });
  $('btn-prev').addEventListener('click', () => {
    if (!state?.blocks.length) return;
    const base = state.isPlaying ? state.currentIndex : state.isPaused ? state.pausedIndex : 0;
    void runTool('play_blocks', { start_index: Math.max(0, base - 1) });
  });
  $('btn-next').addEventListener('click', () => {
    if (!state?.blocks.length) return;
    const base = state.isPlaying ? state.currentIndex : state.isPaused ? state.pausedIndex : -1;
    void runTool('play_blocks', { start_index: Math.min(state.blocks.length - 1, base + 1) });
  });
}

app.ontoolresult = (result) => {
  const sc = result?.structuredContent as unknown as State | undefined;
  if (sc && sc.config) render(sc);
};
app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) applyDocumentTheme(ctx.theme);
  if (ctx.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function init() {
  wireUI();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  await runTool('get_state');
}

void init();
