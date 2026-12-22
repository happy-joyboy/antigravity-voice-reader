import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

type Speaker = {
  id: number;
  character: string;
  style: string;
  label: string;
};

type HistoryItem = {
  id: string;
  title: string;
  preview: string;
  count: number;
  blocks: string[];
  ts: number;
};

type State = {
  ok: boolean;
  daemonOnline: boolean;
  kokoroLoaded: boolean;
  idleSecondsLeft: number | null;
  config: {
    auto_read: boolean;
    engine: 'voicevox' | 'kokoro';
    kokoro_voice: string;
    kokoro_lang: string;
    voicevox_speaker: number;
    speed: number;
    skip_code_blocks: boolean;
    pause_sec: number;
    port: number;
    idle_timeout_min: number;
    idle_action: 'unload' | 'shutdown';
  };
  kokoroVoices: string[];
  kokoroPresets: Record<string, string>;
  voicevoxOnline: boolean;
  voicevoxSpeakers: Speaker[];
  voicevoxInstalled: boolean;
  blocks: string[];
  activeTitle: string;
  history: HistoryItem[];
  currentIndex: number;
  pausedIndex: number;
  isPlaying: boolean;
  isPaused: boolean;
  lastError: string | null;
};

const GROUP_ORDER: Array<{ label: string; prefixes: string[] }> = [
  { label: 'Japanese', prefixes: ['jf_', 'jm_'] },
  { label: 'English (US)', prefixes: ['af_', 'am_'] },
  { label: 'English (UK)', prefixes: ['bf_', 'bm_'] },
  { label: 'Chinese', prefixes: ['zf_', 'zm_'] },
  { label: 'Spanish', prefixes: ['ef_', 'em_'] },
  { label: 'French', prefixes: ['ff_', 'fm_'] },
  { label: 'Italian', prefixes: ['if_', 'im_'] },
  { label: 'Portuguese', prefixes: ['pf_', 'pm_'] },
  { label: 'Hindi', prefixes: ['hf_', 'hm_'] },
];

function formatKokoroLabel(id: string): string {
  const parts = id.split('_');
  const gender = parts[0]?.endsWith('f') ? 'F' : parts[0]?.endsWith('m') ? 'M' : '';
  const name = parts.slice(1).join(' ');
  const nice = name ? name.charAt(0).toUpperCase() + name.slice(1) : id;
  return gender ? `${nice} (${gender})` : id;
}

function $(id: string): HTMLElement {
  const el = document.getElementById(id);
  if (!el) throw new Error(`Missing #${id}`);
  return el;
}

const app = new App({ name: 'Voice Reader', version: '2.1.0' }, {});
let state: State | null = null;
let selected = new Set<number>();
let lastBlocksKey = '';
let lastKokoroKey = '';
let lastSpeakersKey = '';
let lastHistoryKey = '';
let isDraggingSpeed = false;
let isDraggingPause = false;
let isCompact = false;
let es: EventSource | null = null;
let sseConnected = false;
let fallbackTimer: number | null = null;
let toastTimer: number | null = null;

function setErrorBanner(msg: string | null) {
  const banner = $('error-banner');
  const text = $('error-text');
  if (msg) {
    text.textContent = msg;
    banner.hidden = false;
  } else {
    banner.hidden = true;
    text.textContent = '';
  }
}

function toast(msg: string, isErr = false) {
  const el = $('toast');
  el.textContent = msg;
  el.className = isErr ? 'toast show error' : 'toast show';
  if (toastTimer !== null) window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => {
    el.className = 'toast';
  }, 2200);
}

function disconnectSSE() {
  if (es) {
    es.close();
    es = null;
  }
  sseConnected = false;
  if (fallbackTimer !== null) {
    window.clearInterval(fallbackTimer);
    fallbackTimer = null;
  }
}

function activeVoiceLabel(st: State): string {
  if (!st.daemonOnline) return 'Server off';
  if (st.config.engine === 'voicevox') {
    const sp = st.voicevoxSpeakers.find((s) => s.id === st.config.voicevox_speaker);
    return sp ? sp.label : st.voicevoxOnline ? `Speaker #${st.config.voicevox_speaker}` : 'VOICEVOX off';
  }
  return st.config.kokoro_voice;
}

function updateSelectedMeta() {
  const total = state?.blocks.length ?? 0;
  const count = selected.size;
  $('selected-count').textContent = `${count} / ${total} selected`;
  const btn = $('btn-play-selected') as HTMLButtonElement;
  btn.disabled = count === 0 || total === 0;
}

function populateKokoro(voices: string[], presets: Record<string, string>, current: string) {
  const key = voices.join(',') + '|' + Object.keys(presets).join(',');
  const sel = $('select-kokoro') as HTMLSelectElement;
  if (key !== lastKokoroKey) {
    lastKokoroKey = key;
    sel.innerHTML = '';
    const presetNames = Object.keys(presets);
    if (presetNames.length) {
      const og = document.createElement('optgroup');
      og.label = 'Blend Presets';
      for (const p of presetNames) {
        const o = document.createElement('option');
        o.value = p;
        o.textContent = p;
        og.appendChild(o);
      }
      sel.appendChild(og);
    }
    const used = new Set<string>();
    for (const grp of GROUP_ORDER) {
      const members = voices.filter((v) => grp.prefixes.some((p) => v.startsWith(p)));
      if (!members.length) continue;
      const og = document.createElement('optgroup');
      og.label = `${grp.label} (${members.length})`;
      for (const v of members) {
        used.add(v);
        const o = document.createElement('option');
        o.value = v;
        o.textContent = `${formatKokoroLabel(v)} — ${v}`;
        og.appendChild(o);
      }
      sel.appendChild(og);
    }
    const rest = voices.filter((v) => !used.has(v));
    if (rest.length) {
      const og = document.createElement('optgroup');
      og.label = `Other (${rest.length})`;
      for (const v of rest) {
        const o = document.createElement('option');
        o.value = v;
        o.textContent = v;
        og.appendChild(o);
      }
      sel.appendChild(og);
    }
  }
  if (document.activeElement !== sel && sel.value !== current) {
    sel.value = current;
  }
}

function populateSpeakers(speakers: Speaker[], currentId: number) {
  const key = speakers.map((s) => `${s.id}:${s.label}`).join('|');
  const sel = $('select-speaker') as HTMLSelectElement;
  if (key !== lastSpeakersKey) {
    lastSpeakersKey = key;
    sel.innerHTML = '';
    if (!speakers.length) {
      const o = document.createElement('option');
      o.value = String(currentId);
      o.textContent = 'Start VOICEVOX to load characters';
      sel.appendChild(o);
    } else {
      const byChar = new Map<string, Speaker[]>();
      for (const sp of speakers) {
        const list = byChar.get(sp.character) || [];
        list.push(sp);
        byChar.set(sp.character, list);
      }
      for (const [charName, styles] of byChar.entries()) {
        const og = document.createElement('optgroup');
        og.label = charName;
        for (const s of styles) {
          const o = document.createElement('option');
          o.value = String(s.id);
          o.textContent = `${charName} — ${s.style}`;
          og.appendChild(o);
        }
        sel.appendChild(og);
      }
    }
  }
  if (document.activeElement !== sel) {
    sel.value = String(currentId);
  }
}

function populateHistory(history: HistoryItem[]) {
  const key = history.map((h) => `${h.id}:${h.count}`).join('|');
  const sel = $('select-history') as HTMLSelectElement;
  if (key !== lastHistoryKey) {
    lastHistoryKey = key;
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
        if (chk.checked) selected.add(idx);
        else selected.delete(idx);
        updateSelectedMeta();
      });

      const num = document.createElement('span');
      num.className = 'block-num';
      num.textContent = String(idx + 1);

      const body = document.createElement('span');
      body.className = 'block-text';
      body.textContent = txt;
      body.title = 'Click to play from this block';
      body.addEventListener('click', () => {
        void runTool('play_blocks', { start_index: idx }, `Playing from #${idx + 1}`);
      });

      const btnOne = document.createElement('button');
      btnOne.type = 'button';
      btnOne.className = 'icon-btn';
      btnOne.textContent = '▶';
      btnOne.title = 'Play only this block';
      btnOne.addEventListener('click', () => {
        void runTool('play_blocks', { indices: [idx] }, `Playing #${idx + 1}`);
      });

      const btnFrom = document.createElement('button');
      btnFrom.type = 'button';
      btnFrom.className = 'icon-btn';
      btnFrom.textContent = '▶▶';
      btnFrom.title = 'Play from here to end';
      btnFrom.addEventListener('click', () => {
        void runTool('play_blocks', { start_index: idx }, `From #${idx + 1}`);
      });

      row.append(chk, num, body, btnOne, btnFrom);
      list.appendChild(row);
    });
  }

  const activeIdx = isPlaying ? currentIndex : isPaused ? pausedIndex : -1;
  const rows = list.querySelectorAll<HTMLElement>('.block-row');
  rows.forEach((row) => {
    const idx = Number(row.dataset.idx);
    row.classList.toggle('active', idx === activeIdx && isPlaying);
    row.classList.toggle('paused', idx === activeIdx && isPaused);
    const chk = row.querySelector<HTMLInputElement>('.block-chk');
    if (chk && chk.checked !== selected.has(idx)) {
      chk.checked = selected.has(idx);
    }
  });
  updateSelectedMeta();
}

function render(next: State | null | undefined) {
  if (!next || !next.config) return;
  state = next;
  const cfg = next.config;
  const online = next.daemonOnline !== false;

  // Header status
  const dot = $('status-dot');
  const statusLbl = $('status-label');
  if (!online) {
    dot.className = 'dot offline';
    statusLbl.textContent = 'Server Off';
  } else if (next.isPlaying) {
    dot.className = 'dot playing';
    statusLbl.textContent = `${next.currentIndex + 1}/${next.blocks.length}`;
  } else if (next.isPaused) {
    dot.className = 'dot paused';
    statusLbl.textContent = `Paused #${next.pausedIndex + 1}`;
  } else {
    dot.className = 'dot ready';
    statusLbl.textContent = cfg.auto_read ? 'Auto-Read' : 'Manual';
  }
  $('voice-pill').textContent = `${cfg.engine === 'voicevox' ? 'VV' : 'KK'} · ${activeVoiceLabel(next)}`;

  const autoBtn = $('btn-auto') as HTMLButtonElement;
  autoBtn.className = cfg.auto_read ? 'pill-btn active' : 'pill-btn';
  autoBtn.textContent = cfg.auto_read ? 'Auto On' : 'Auto Off';

  // Engine switcher
  $('eng-voicevox').classList.toggle('active', cfg.engine === 'voicevox');
  $('eng-kokoro').classList.toggle('active', cfg.engine === 'kokoro');
  $('panel-voicevox').hidden = cfg.engine !== 'voicevox';
  $('panel-kokoro').hidden = cfg.engine !== 'kokoro';

  // Power & Models controls
  const pwrKokoroStatus = $('pwr-kokoro-status');
  const pwrKokoroBtn = $('btn-pwr-kokoro') as HTMLButtonElement;
  if (next.kokoroLoaded) {
    pwrKokoroStatus.textContent = 'Loaded in RAM';
    pwrKokoroStatus.className = 'hint ok';
    pwrKokoroBtn.textContent = 'Unload';
  } else {
    pwrKokoroStatus.textContent = 'Unloaded (0 MB)';
    pwrKokoroStatus.className = 'hint';
    pwrKokoroBtn.textContent = 'Load';
  }

  const pwrVvStatus = $('pwr-vv-status');
  const pwrVvBtn = $('btn-pwr-vv') as HTMLButtonElement;
  if (next.voicevoxOnline) {
    pwrVvStatus.textContent = `Running (${next.voicevoxSpeakers.length} styles)`;
    pwrVvStatus.className = 'hint ok';
    pwrVvBtn.textContent = 'Stop';
    pwrVvBtn.hidden = false;
  } else {
    pwrVvStatus.textContent = next.voicevoxInstalled ? 'Stopped' : 'Not installed';
    pwrVvStatus.className = 'hint';
    pwrVvBtn.textContent = 'Start';
    pwrVvBtn.hidden = !next.voicevoxInstalled;
  }

  const pwrDaemonStatus = $('pwr-daemon-status');
  const pwrDaemonBtn = $('btn-pwr-daemon') as HTMLButtonElement;
  if (online) {
    pwrDaemonStatus.textContent = 'Running';
    pwrDaemonStatus.className = 'hint ok';
    pwrDaemonBtn.textContent = 'Shut Down All';
    pwrDaemonBtn.className = 'btn-sm btn-danger';
  } else {
    pwrDaemonStatus.textContent = 'Stopped';
    pwrDaemonStatus.className = 'hint';
    pwrDaemonBtn.textContent = 'Start Server';
    pwrDaemonBtn.className = 'btn-sm btn-accent';
  }

  // Idle controls
  const idleSel = $('select-idle-min') as HTMLSelectElement;
  if (document.activeElement !== idleSel) {
    idleSel.value = String(cfg.idle_timeout_min ?? 15);
  }
  const idleAct = $('select-idle-action') as HTMLSelectElement;
  if (document.activeElement !== idleAct) {
    idleAct.value = cfg.idle_action || 'unload';
  }

  // Voice dropdowns
  populateSpeakers(next.voicevoxSpeakers || [], cfg.voicevox_speaker ?? 3);
  populateKokoro(next.kokoroVoices || ['af_heart'], next.kokoroPresets || {}, cfg.kokoro_voice || 'af_bella');
  populateHistory(next.history || []);

  // Sliders (never fight user drag)
  const speedEl = $('slider-speed') as HTMLInputElement;
  if (!isDraggingSpeed) {
    speedEl.value = String(cfg.speed ?? 1.0);
    $('val-speed').textContent = `${Number(speedEl.value).toFixed(2)}x`;
  }
  const pauseEl = $('slider-pause') as HTMLInputElement;
  if (!isDraggingPause) {
    pauseEl.value = String(cfg.pause_sec ?? 0.18);
    $('val-pause').textContent = `${Number(pauseEl.value).toFixed(2)}s`;
  }
  const skipEl = $('chk-skip-code') as HTMLInputElement;
  if (document.activeElement !== skipEl) {
    skipEl.checked = Boolean(cfg.skip_code_blocks);
  }

  // Transport buttons
  const playBtn = $('btn-play-pause') as HTMLButtonElement;
  if (next.isPlaying) {
    playBtn.textContent = 'Pause';
    playBtn.dataset.mode = 'pause';
  } else if (next.isPaused) {
    playBtn.textContent = 'Resume';
    playBtn.dataset.mode = 'resume';
  } else {
    playBtn.textContent = 'Play';
    playBtn.dataset.mode = 'play';
  }
  $('btn-prev').toggleAttribute('disabled', !next.blocks.length);
  $('btn-next').toggleAttribute('disabled', !next.blocks.length);
  $('btn-stop').toggleAttribute('disabled', !next.isPlaying && !next.isPaused);
  $('btn-replay').toggleAttribute('disabled', !next.blocks.length);

  $('active-title').textContent = next.activeTitle || 'No reply loaded';
  setErrorBanner(next.lastError || null);
  patchBlocks(next.blocks || [], next.currentIndex, next.pausedIndex, next.isPlaying, next.isPaused);

  if (online) {
    connectSSE(cfg.port || 8765);
  } else {
    disconnectSSE();
  }
}

async function runTool(
  name: string,
  args: Record<string, unknown> = {},
  okToast?: string,
): Promise<boolean> {
  try {
    const res = await app.callServerTool({ name, arguments: args });
    const sc = res?.structuredContent as unknown as State | undefined;
    if (res?.isError || (sc && sc.ok === false)) {
      const msg =
        sc?.lastError ||
        (res?.content?.[0] && 'text' in res.content[0] ? String(res.content[0].text) : '') ||
        `${name} failed`;
      setErrorBanner(msg);
      toast(msg, true);
      return false;
    }
    if (sc && sc.config) {
      render(sc);
    }
    if (okToast) toast(okToast, false);
    return true;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    setErrorBanner(msg);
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
      if (fallbackTimer !== null) {
        window.clearInterval(fallbackTimer);
        fallbackTimer = null;
      }
    };
    es.onmessage = (ev) => {
      try {
        const data = JSON.parse(ev.data) as State;
        if (data && data.config) render(data);
      } catch {
        // Ignore keepalive/parse glitches
      }
    };
    es.onerror = () => {
      sseConnected = false;
      if (state && !state.daemonOnline) {
        disconnectSSE();
        return;
      }
      if (fallbackTimer === null) {
        fallbackTimer = window.setInterval(() => {
          if (!sseConnected && !document.hidden) {
            void runTool('get_state');
          }
        }, 3000);
      }
    };
  } catch {
    if (fallbackTimer === null) {
      fallbackTimer = window.setInterval(() => {
        if (!document.hidden) void runTool('get_state');
      }, 3000);
    }
  }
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
  });

  $('btn-toggle-settings').addEventListener('click', () => {
    const drawer = $('settings-drawer');
    drawer.hidden = !drawer.hidden;
    $('btn-toggle-settings').textContent = drawer.hidden ? 'Settings' : 'Hide Settings';
  });

  $('btn-retry-err').addEventListener('click', () => {
    void runTool('get_state', {}, 'Refreshed');
  });

  // Engine switcher
  $('eng-voicevox').addEventListener('click', () => {
    void runTool('update_config', { engine: 'voicevox' }, 'Engine: VOICEVOX');
  });
  $('eng-kokoro').addEventListener('click', () => {
    void runTool('update_config', { engine: 'kokoro' }, 'Engine: Kokoro-82M');
  });

  // Voice & speaker selects
  $('select-speaker').addEventListener('change', (e) => {
    const id = Number((e.target as HTMLSelectElement).value);
    void runTool('update_config', { voicevox_speaker: id }, `Speaker #${id}`);
  });
  $('select-kokoro').addEventListener('change', (e) => {
    const v = (e.target as HTMLSelectElement).value;
    void runTool('update_config', { kokoro_voice: v }, `Voice: ${v}`);
  });

  // Power & Models buttons
  $('btn-pwr-kokoro').addEventListener('click', () => {
    const btn = $('btn-pwr-kokoro') as HTMLButtonElement;
    btn.disabled = true;
    const loaded = Boolean(state?.kokoroLoaded);
    void runTool(loaded ? 'unload_kokoro' : 'load_kokoro', {}, loaded ? 'Kokoro unloaded' : 'Kokoro loaded').finally(() => {
      btn.disabled = false;
    });
  });

  $('btn-pwr-vv').addEventListener('click', () => {
    const btn = $('btn-pwr-vv') as HTMLButtonElement;
    btn.disabled = true;
    const online = Boolean(state?.voicevoxOnline);
    btn.textContent = online ? 'Stopping…' : 'Starting…';
    void runTool(online ? 'stop_voicevox' : 'start_voicevox', {}, online ? 'VOICEVOX stopped' : 'VOICEVOX started').finally(() => {
      btn.disabled = false;
    });
  });

  $('btn-pwr-daemon').addEventListener('click', () => {
    const btn = $('btn-pwr-daemon') as HTMLButtonElement;
    btn.disabled = true;
    const online = state?.daemonOnline !== false;
    if (online) {
      disconnectSSE();
      void runTool('shutdown_daemon', { stop_voicevox: true }, 'Shut down cleanly').finally(() => {
        btn.disabled = false;
      });
    } else {
      void runTool('start_daemon', {}, 'Server started').finally(() => {
        btn.disabled = false;
      });
    }
  });

  // Idle timer selects
  $('select-idle-min').addEventListener('change', (e) => {
    const m = Number((e.target as HTMLSelectElement).value);
    void runTool('update_config', { idle_timeout_min: m }, m > 0 ? `Idle timer: ${m} min` : 'Auto-close disabled');
  });
  $('select-idle-action').addEventListener('change', (e) => {
    const act = (e.target as HTMLSelectElement).value;
    void runTool('update_config', { idle_action: act }, act === 'shutdown' ? 'Will shut down on idle' : 'Will unload models on idle');
  });

  // Speed & pause sliders
  const speedEl = $('slider-speed') as HTMLInputElement;
  speedEl.addEventListener('pointerdown', () => (isDraggingSpeed = true));
  speedEl.addEventListener('pointerup', () => (isDraggingSpeed = false));
  speedEl.addEventListener('input', () => {
    $('val-speed').textContent = `${Number(speedEl.value).toFixed(2)}x`;
  });
  speedEl.addEventListener('change', () => {
    isDraggingSpeed = false;
    void runTool('update_config', { speed: Number(speedEl.value) }, `Speed ${Number(speedEl.value).toFixed(2)}x`);
  });

  const pauseEl = $('slider-pause') as HTMLInputElement;
  pauseEl.addEventListener('pointerdown', () => (isDraggingPause = true));
  pauseEl.addEventListener('pointerup', () => (isDraggingPause = false));
  pauseEl.addEventListener('input', () => {
    $('val-pause').textContent = `${Number(pauseEl.value).toFixed(2)}s`;
  });
  pauseEl.addEventListener('change', () => {
    isDraggingPause = false;
    void runTool('update_config', { pause_sec: Number(pauseEl.value) }, `Pause ${Number(pauseEl.value).toFixed(2)}s`);
  });

  $('chk-skip-code').addEventListener('change', (e) => {
    const v = (e.target as HTMLInputElement).checked;
    void runTool('update_config', { skip_code_blocks: v }, v ? 'Skipping code' : 'Reading code');
  });

  // History picker
  $('select-history').addEventListener('change', (e) => {
    const id = (e.target as HTMLSelectElement).value;
    if (!id) return;
    void runTool('select_history', { entry_id: id }, 'Loaded reply');
    (e.target as HTMLSelectElement).value = '';
  });

  // Editable multiline textarea
  const ta = $('input-text') as HTMLTextAreaElement;
  ta.addEventListener('input', () => {
    $('char-count').textContent = `${ta.value.length} chars`;
  });
  ta.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      const txt = ta.value.trim();
      if (txt) void runTool('ingest_text', { text: txt, title: 'Custom text', autoplay: true }, 'Speaking');
    }
  });
  $('btn-load').addEventListener('click', () => {
    const txt = ta.value.trim();
    if (!txt) return toast('Enter some text first', true);
    void runTool('ingest_text', { text: txt, title: 'Custom text', autoplay: false }, 'Blocks loaded');
  });
  $('btn-speak-custom').addEventListener('click', () => {
    const txt = ta.value.trim();
    if (!txt) return toast('Enter some text first', true);
    void runTool('ingest_text', { text: txt, title: 'Custom text', autoplay: true }, 'Speaking');
  });

  // Block selection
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
    if (!idxs.length) return;
    void runTool('play_blocks', { indices: idxs }, `Playing ${idxs.length} block${idxs.length > 1 ? 's' : ''}`);
  });

  // Docked transport bar
  $('btn-play-pause').addEventListener('click', () => {
    const mode = $('btn-play-pause').dataset.mode || 'play';
    if (mode === 'pause') {
      void runTool('pause_playback', {}, 'Paused');
    } else if (mode === 'resume') {
      void runTool('resume_playback', {}, 'Resumed');
    } else {
      const idxs = Array.from(selected).sort((a, b) => a - b);
      if (idxs.length > 0 && idxs.length < (state?.blocks.length ?? 0)) {
        void runTool('play_blocks', { indices: idxs }, 'Playing selected');
      } else {
        void runTool('play_blocks', { start_index: 0 }, 'Playing');
      }
    }
  });
  $('btn-stop').addEventListener('click', () => {
    void runTool('stop_playback', {}, 'Stopped');
  });
  $('btn-replay').addEventListener('click', () => {
    void runTool('play_blocks', { start_index: 0 }, 'Replaying all');
  });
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

// Register handlers BEFORE connect()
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
