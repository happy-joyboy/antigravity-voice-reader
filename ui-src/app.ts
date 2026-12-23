import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from '@modelcontextprotocol/ext-apps';

type VoiceOption = { id: string; label: string; group: string };
type PickerItem = { value: string; label: string; group?: string };

type ModelVariantInfo = {
  id: string;
  label: string;
  sizeMb: number;
  installed: boolean;
};

type ExtraSetting = {
  key: string;
  label: string;
  type: 'slider' | 'select' | 'chips' | 'toggle' | 'text';
  value?: unknown;
  hint?: string;
  min?: number;
  max?: number;
  step?: number;
  options?: { value: string; label: string; group?: string }[];
  searchable?: boolean;
  placeholder?: string;
};

type BackendInfo = {
  id: string;
  name: string;
  available: boolean;
  canDownload?: boolean;
  loaded: boolean;
  loadLabel: string;
  unloadLabel: string;
  variant?: string;
  loadedVariant?: string | null;
  installedVariants?: string[];
  variants?: ModelVariantInfo[];
  settings?: ExtraSetting[];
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
    kokoro_variant?: 'fp32' | 'int8';
    voices: Record<string, string>;
    speed: number;
    skip_code_blocks: boolean;
    skip_parentheses?: boolean;
    skip_tables?: boolean;
    pause_sec: number;
    port: number;
    idle_timeout_min: number;
    idle_action: 'unload' | 'shutdown';
    show_mini_art: boolean;
    mini_art_style?: string;
    show_compose_box: boolean;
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

/* ---------- Soft rounded custom picker (replaces native <select>) ---------- */
const allPickers: CustomPicker[] = [];

class CustomPicker {
  root: HTMLElement;
  private trigger: HTMLButtonElement;
  private labelEl: HTMLElement;
  private panel: HTMLElement;
  private searchEl: HTMLInputElement | null = null;
  private listEl: HTMLElement;
  private items: PickerItem[] = [];
  private selected = '';
  private placeholder = 'Select…';
  private lastKey = '';
  private onPick: (value: string) => void;

  constructor(mountId: string, opts: { searchable?: boolean; placeholder?: string; onPick: (value: string) => void }) {
    this.onPick = opts.onPick;
    this.placeholder = opts.placeholder || 'Select…';
    this.root = $(mountId);
    this.root.className = 'picker';

    this.trigger = document.createElement('button');
    this.trigger.type = 'button';
    this.trigger.className = 'picker-trigger';
    this.labelEl = document.createElement('span');
    this.labelEl.className = 'picker-label';
    this.labelEl.textContent = this.placeholder;
    const chev = document.createElement('span');
    chev.className = 'picker-chev';
    chev.textContent = '▾';
    this.trigger.append(this.labelEl, chev);
    this.trigger.addEventListener('click', (e) => {
      e.stopPropagation();
      this.toggle();
    });

    this.panel = document.createElement('div');
    this.panel.className = 'picker-panel';
    this.panel.hidden = true;
    this.panel.addEventListener('click', (e) => e.stopPropagation());

    if (opts.searchable) {
      this.searchEl = document.createElement('input');
      this.searchEl.type = 'text';
      this.searchEl.className = 'picker-search';
      this.searchEl.placeholder = 'Search…';
      this.searchEl.addEventListener('input', () => this.renderList());
      this.panel.appendChild(this.searchEl);
    }

    this.listEl = document.createElement('div');
    this.listEl.className = 'picker-list';
    this.panel.appendChild(this.listEl);

    this.root.append(this.trigger, this.panel);
    allPickers.push(this);
  }

  toggle() {
    const opening = this.panel.hidden;
    for (const p of allPickers) if (p !== this) p.close();
    this.panel.hidden = !opening;
    this.root.classList.toggle('open', opening);
    if (opening && this.searchEl) {
      this.searchEl.value = '';
      this.renderList();
      window.setTimeout(() => this.searchEl?.focus(), 0);
    } else if (opening) {
      this.renderList();
    }
  }

  close() {
    this.panel.hidden = true;
    this.root.classList.remove('open');
  }

  setOptions(items: PickerItem[], selectedValue: string, placeholder?: string) {
    if (placeholder !== undefined) this.placeholder = placeholder;
    this.selected = selectedValue;
    const key = items.map((i) => `${i.value}:${i.label}:${i.group || ''}`).join('|');
    const changed = key !== this.lastKey;
    if (changed) {
      this.lastKey = key;
      this.items = items;
      if (!this.panel.hidden) this.renderList();
    }
    const match = this.items.find((i) => i.value === selectedValue);
    this.labelEl.textContent = match ? match.label : this.placeholder;
  }

  private renderList() {
    const q = (this.searchEl?.value || '').trim().toLowerCase();
    const filtered = q
      ? this.items.filter((i) => i.label.toLowerCase().includes(q) || i.value.toLowerCase().includes(q) || (i.group || '').toLowerCase().includes(q))
      : this.items;
    this.listEl.innerHTML = '';
    if (!filtered.length) {
      const empty = document.createElement('div');
      empty.className = 'picker-empty';
      empty.textContent = q ? 'No matches' : 'No options available';
      this.listEl.appendChild(empty);
      return;
    }

    const groups = new Map<string, PickerItem[]>();
    for (const item of filtered) {
      const g = item.group || '';
      const arr = groups.get(g) || [];
      arr.push(item);
      groups.set(g, arr);
    }
    for (const [gName, list] of groups.entries()) {
      if (gName) {
        const hdr = document.createElement('div');
        hdr.className = 'picker-group';
        hdr.textContent = `${gName} (${list.length})`;
        this.listEl.appendChild(hdr);
      }
      for (const item of list) {
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = item.value === this.selected ? 'picker-item selected' : 'picker-item';
        const lbl = document.createElement('span');
        lbl.textContent = item.label;
        const chk = document.createElement('span');
        chk.className = 'chk';
        chk.textContent = item.value === this.selected ? '✓' : '';
        btn.append(lbl, chk);
        btn.addEventListener('click', () => {
          this.selected = item.value;
          this.labelEl.textContent = item.label;
          this.close();
          this.onPick(item.value);
        });
        this.listEl.appendChild(btn);
      }
    }
  }
}

document.addEventListener('click', () => { for (const p of allPickers) p.close(); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') for (const p of allPickers) p.close(); });

/* ---------- App state ---------- */
const app = new App({ name: 'Voice Reader', version: '2.3.0' }, {});
let state: State | null = null;
let selected = new Set<number>();
let lastBlocksKey = '';
let lastBackendsKey = '';
let lastVariantsKey = '';
let lastExtraKey = '';
let isDraggingExtra = new Set<string>();
let extraPickers: Map<string, CustomPicker> = new Map();
let isDraggingSpeed = false;
let isDraggingPause = false;
let isCompact = false;
let pasteOpen = false;
let artTimer: number | null = null;
let artTick = 0;
let es: EventSource | null = null;
let sseConnected = false;
let fallbackTimer: number | null = null;
let toastTimer: number | null = null;

let voicePicker: CustomPicker;
let historyPicker: CustomPicker;
let idleMinPicker: CustomPicker;
let idleActPicker: CustomPicker;
let miniStylePicker: CustomPicker;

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

/* ---------- Mini ASCII / Graffiti Visualizers (5 selectable styles) ---------- */
const MINI_STYLES: { id: string; label: string }[] = [
  { id: 'graffiti', label: 'On Air' },
  { id: 'cassette', label: 'Cassette' },
  { id: 'vinyl', label: 'Vinyl' },
  { id: 'cat', label: 'Vibe Cat' },
  { id: 'wave', label: 'Wave' },
];
const GRAFFITI_PLAYING = ['█░█ █▀█ █ █▀▀ █▀▀', '▀▄▀ █▄█ █ █▄▄ ██▄', '   ON  AIR  //'].join('\n');
const GRAFFITI_IDLE = ['╔═╗ ╔═╗ ╦ ╔═╗ ╔═╗', '║ ║ ║ ║ ║ ║   ║╣ ', ' ▀  ╚═╝ ╩ ╚═╝ ╚═╝'].join('\n');
const GRAFFITI_PAUSED = ['┌───────────────┐', '│ [◉] ═════ [◉] │', '│   P A U S E   │', '└───────────────┘'].join('\n');
const GRAFFITI_SLEEP = ['                 ', '  ( - _ - ) zZz  ', '   SERVER  OFF   ', '                 '].join('\n');
const BARS = ['▁', '▂', '▃', '▄', '▅', '▆', '▇', '█'];
const REELS = ['◐', '◓', '◑', '◒'];
const WAVE_CHARS = [' ', '·', '~', '∿', '≈'];

function currentMiniStyle(): string {
  const id = state?.config?.mini_art_style || 'graffiti';
  return MINI_STYLES.some((s) => s.id === id) ? id : 'graffiti';
}

function buildEq(tick: number): string {
  let eq = '';
  for (let i = 0; i < 18; i++) {
    const v = Math.abs(Math.sin(tick * 0.42 + i * 0.65)) * 0.72 + Math.abs(Math.cos(tick * 0.27 - i * 0.4)) * 0.28;
    eq += BARS[Math.min(BARS.length - 1, Math.floor(v * BARS.length))];
  }
  return eq;
}

function drawMiniFrame() {
  const stage = $('mini-stage');
  const badge = $('mini-style-badge');
  const art = $('mini-art');
  const wave = $('mini-wave');
  const cap = $('mini-caption');
  const styleId = currentMiniStyle();
  const styleMeta = MINI_STYLES.find((s) => s.id === styleId) || MINI_STYLES[0];
  badge.textContent = `${styleMeta.label} ↻`;

  const online = state?.daemonOnline !== false;
  const playing = Boolean(state?.isPlaying);
  const paused = Boolean(state?.isPaused);

  stage.classList.toggle('playing', playing);
  stage.classList.toggle('paused', paused);

  if (playing) {
    const idx = state?.currentIndex ?? -1;
    cap.textContent = idx >= 0 && state?.blocks[idx] ? state.blocks[idx] : 'Speaking…';
  } else if (paused) {
    const idx = state?.pausedIndex ?? -1;
    cap.textContent = idx >= 0 && state?.blocks[idx] ? state.blocks[idx] : 'Paused';
  } else if (!online) {
    cap.textContent = 'Press Play or Start Server to wake';
  } else {
    const bk = state ? activeBackend(state) : undefined;
    cap.textContent = bk ? `${bk.name} · Ready` : 'Ready';
  }

  if (styleId === 'cassette') {
    const spin = playing ? REELS[artTick % 4] : paused ? '▪' : '○';
    const bar = playing
      ? Array.from({ length: 11 }, (_, i) => (i === (artTick % 11) ? '●' : '─')).join('')
      : paused ? '──── ║ ────' : '───────────';
    art.textContent = [
      '┌─────────────────┐',
      `│  (${spin}) ═══ (${spin})  │`,
      '│  ┌───────────┐  │',
      `│  │${bar}│  │`,
      '└──┴───────────┴──┘',
    ].join('\n');
    wave.textContent = !online ? '  TAPE  EJECTED  ' : playing ? `◄◄ ${buildEq(artTick).slice(0, 12)} ►►` : paused ? '    ║  PAUSED    ' : '    ●  STANDBY   ';
  } else if (styleId === 'vinyl') {
    const arm = playing ? '╱' : '│';
    const sp = playing ? ['─', '╲', '│', '╱'][artTick % 4] : '·';
    const ring = playing ? ['◌', '◎'][artTick % 2] : '◎';
    art.textContent = [
      `   .───────.   ${arm}`,
      `  ╱  ${ring} ${sp} ${ring}  ╲  ${playing ? '•' : ' '}`,
      ` │  (${playing ? REELS[artTick % 4] : '●'})   │ ╯`,
      `  ╲  ${ring} ${sp} ${ring}  ╱   `,
      '   `───────´    ',
    ].join('\n');
    wave.textContent = !online ? '·  TURNTABLE OFF ·' : playing ? `33 RPM  ${buildEq(artTick).slice(0, 10)}` : paused ? '33 RPM  [PAUSED]' : '33 RPM  · READY';
  } else if (styleId === 'cat') {
    if (!online) {
      art.textContent = ['  ╭─╮     ╭─╮  ', ' ( - . - ) zZz ', '  ╰─┴─────┴─╯  '].join('\n');
      wave.textContent = '   ·  napping  ·';
    } else if (playing) {
      const bob = artTick % 2 === 0;
      const n1 = bob ? '♪' : '♫';
      const n2 = bob ? '♫' : '♪';
      art.textContent = [
        `${n1} ╭─╮     ╭─╮ ${n2}`,
        bob ? '🎧( ^ ‿ ^ )🎧' : '🎧( • ‿ • )🎧',
        '   ╰─┬───┬─╯   ',
      ].join('\n');
      wave.textContent = buildEq(artTick);
    } else if (paused) {
      art.textContent = ['  ╭─╮     ╭─╮  ', '🎧( - ω - )🎧', '  ╰─┴─────┴─╯  '].join('\n');
      wave.textContent = '   ·  paused  ·';
    } else {
      const blink = artTick % 8 === 0;
      art.textContent = [
        '  ╭─╮     ╭─╮  ',
        blink ? ' ( - ‿ - )    ' : ' ( • ‿ • )    ',
        '  ╰─┴─────┴─╯  ',
      ].join('\n');
      wave.textContent = '  ~  vibing  ~';
    }
  } else if (styleId === 'wave') {
    const rows = [0, 1, 2].map((r) =>
      Array.from({ length: 19 }, (_, x) => {
        if (!online) return r === 1 ? '·' : ' ';
        const amp = playing ? 1.0 : paused ? 0.35 : 0.45;
        const speed = playing ? 0.55 : 0.22;
        const y = Math.sin(x * 0.55 - artTick * speed) * amp;
        const dist = Math.abs(y - (1 - r) * 0.85);
        if (dist < 0.28) return playing ? WAVE_CHARS[3] : WAVE_CHARS[2];
        if (dist < 0.55) return WAVE_CHARS[1];
        return ' ';
      }).join(''),
    );
    art.textContent = rows.join('\n');
    wave.textContent = !online ? '  NO SIGNAL  ' : playing ? buildEq(artTick) : paused ? '─── ‖ PAUSED ‖ ───' : '· · ·  IDLE  · · ·';
  } else {
    if (!online) {
      art.textContent = GRAFFITI_SLEEP;
      wave.textContent = '·  ·  ·  ·  ·  ·';
    } else if (paused) {
      art.textContent = GRAFFITI_PAUSED;
      wave.textContent = '▂▃▂▁▃▄▂▁▂▄▃▁▂▃▂';
    } else if (playing) {
      art.textContent = GRAFFITI_PLAYING;
      const pL = artTick % 4 === 0 ? '‹‹ ' : artTick % 4 === 1 ? '‹  ' : artTick % 4 === 2 ? '   ' : '  ‹';
      const pR = artTick % 4 === 0 ? ' ››' : artTick % 4 === 1 ? '  ›' : artTick % 4 === 2 ? '   ' : '›  ';
      wave.textContent = `${pL}${buildEq(artTick)}${pR}`;
    } else {
      art.textContent = GRAFFITI_IDLE;
      const phase = artTick % 12;
      wave.textContent = Array.from({ length: 18 }, (_, i) => ((i + phase) % 6 === 0 ? '∼' : (i + phase) % 3 === 0 ? '·' : ' ')).join('');
    }
  }
  artTick++;
}

function syncMiniArt() {
  const show = isCompact && (state?.config?.show_mini_art !== false);
  $('mini-stage').hidden = !show;
  if (show && !document.hidden) {
    drawMiniFrame();
    if (artTimer === null) artTimer = window.setInterval(drawMiniFrame, state?.isPlaying ? 90 : 380);
  } else if (artTimer !== null) {
    window.clearInterval(artTimer);
    artTimer = null;
  }
}

function syncComposeVisibility() {
  const show = Boolean(state?.config?.show_compose_box) || pasteOpen;
  $('compose-card').hidden = !show;
  $('btn-toggle-paste').textContent = show ? '− Paste' : '+ Paste';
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
  $('selected-count').textContent = `${selected.size} / ${total}`;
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
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'engine-chip';
      chip.dataset.backend = b.id;
      const dot = document.createElement('span');
      dot.className = 'chip-dot';
      const lbl = document.createElement('span');
      lbl.textContent = b.name;
      chip.append(dot, lbl);
      chip.addEventListener('click', () => { void runTool('update_config', { backend: b.id }, `Engine: ${b.name}`); });
      sw.appendChild(chip);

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
        void runTool('backend_action', { backend: b.id, action }, `${b.name}: ${action}`).finally(() => { actBtn.disabled = false; });
      });
      row.append(meta, actBtn);
      pwr.appendChild(row);
    }
  }

  for (const b of backends) {
    const chip = sw.querySelector<HTMLButtonElement>(`.engine-chip[data-backend="${b.id}"]`);
    if (chip) {
      chip.classList.toggle('active', b.id === activeId);
      chip.querySelector('.chip-dot')?.classList.toggle('on', b.loaded);
    }
    const row = pwr.querySelector<HTMLElement>(`.pwr-row[data-backend="${b.id}"]`);
    if (!row) continue;
    const status = row.querySelector<HTMLElement>('[data-role="status"]')!;
    const btn = row.querySelector<HTMLButtonElement>('[data-role="action"]')!;
    if (b.loaded) {
      const vTag = b.loadedVariant ? ` · ${b.loadedVariant.toUpperCase()}` : '';
      status.textContent = b.voiceCount ? `Active${vTag} (${b.voiceCount} voices)` : `Loaded${vTag}`;
      status.className = 'hint ok';
      btn.textContent = b.unloadLabel;
      btn.hidden = false;
    } else if (b.available) {
      const vTag = b.variant ? ` (${b.variant.toUpperCase()})` : '';
      status.textContent = `Stopped / unloaded${vTag}`;
      status.className = 'hint';
      btn.textContent = b.loadLabel;
      btn.hidden = false;
    } else if (b.canDownload) {
      const vTag = b.variant ? ` (${b.variant.toUpperCase()})` : '';
      status.textContent = `Not downloaded${vTag}`;
      status.className = 'hint';
      btn.textContent = 'Download & Load';
      btn.hidden = false;
    } else {
      status.textContent = 'Not installed';
      status.className = 'hint';
      btn.textContent = b.loadLabel;
      btn.hidden = true;
    }
  }
}

function renderKokoroVariants(bk: BackendInfo | undefined, activeVariant: string) {
  const field = $('kokoro-model-field');
  const wrap = $('kokoro-variant-switch');
  const hint = $('kokoro-variant-hint');
  const variants = bk?.id === 'kokoro' ? (bk.variants || []) : [];
  if (!variants.length) {
    field.hidden = true;
    return;
  }
  field.hidden = false;
  const key = variants.map((v) => `${v.id}:${v.label}:${v.installed}`).join('|');
  if (key !== lastVariantsKey) {
    lastVariantsKey = key;
    wrap.innerHTML = '';
    for (const v of variants) {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'engine-chip';
      chip.dataset.variant = v.id;
      const dot = document.createElement('span');
      dot.className = v.installed ? 'chip-dot on' : 'chip-dot';
      const lbl = document.createElement('span');
      lbl.textContent = v.label;
      chip.append(dot, lbl);
      chip.addEventListener('click', () => {
        void runTool('update_config', { kokoro_variant: v.id }, `Kokoro model: ${v.id.toUpperCase()}`);
      });
      wrap.appendChild(chip);
    }
  }
  const chosen = variants.find((v) => v.id === activeVariant) || variants[0];
  for (const v of variants) {
    const chip = wrap.querySelector<HTMLButtonElement>(`.engine-chip[data-variant="${v.id}"]`);
    if (chip) {
      chip.classList.toggle('active', v.id === chosen.id);
      chip.querySelector('.chip-dot')?.classList.toggle('on', v.installed);
    }
  }
  if (!chosen.installed) {
    hint.textContent = 'Not downloaded yet — click Download & Load below or press Play to install.';
  } else if (chosen.id === 'int8') {
    hint.textContent = 'Installed · smaller & faster on CPU (~3x less RAM).';
  } else {
    hint.textContent = 'Installed · full FP32 precision.';
  }
}

function renderExtraSettings(bk: BackendInfo | undefined) {
  const container = $('backend-extra-settings');
  const fields = bk?.settings || [];
  if (!bk || !fields.length) {
    container.hidden = true;
    lastExtraKey = '';
    return;
  }
  container.hidden = false;
  const schemaKey = `${bk.id}::` + fields.map((f) => `${f.key}:${f.type}:${f.label}:${(f.options || []).map((o) => o.value).join(',')}`).join('|');
  const sendOpt = (key: string, val: unknown, msg?: string) => {
    void runTool('update_config', { backend_options: { [bk.id]: { [key]: val } } }, msg);
  };

  if (schemaKey !== lastExtraKey) {
    lastExtraKey = schemaKey;
    // Remove stale pickers from global click-close list
    for (const p of extraPickers.values()) {
      const idx = allPickers.indexOf(p);
      if (idx >= 0) allPickers.splice(idx, 1);
    }
    extraPickers.clear();
    container.innerHTML = '';

    for (const f of fields) {
      if (f.type === 'slider') {
        const lbl = document.createElement('label');
        lbl.className = 'field';
        const head = document.createElement('span');
        head.className = 'field-head';
        const nameEl = document.createElement('span');
        nameEl.textContent = f.label;
        const valEl = document.createElement('span');
        valEl.dataset.extraVal = f.key;
        head.append(nameEl, valEl);
        const inp = document.createElement('input');
        inp.type = 'range';
        inp.min = String(f.min ?? 0);
        inp.max = String(f.max ?? 1);
        inp.step = String(f.step ?? 0.05);
        inp.dataset.extraKey = f.key;
        inp.addEventListener('pointerdown', () => isDraggingExtra.add(f.key));
        inp.addEventListener('pointerup', () => isDraggingExtra.delete(f.key));
        inp.addEventListener('input', () => { valEl.textContent = inp.value; });
        inp.addEventListener('change', () => {
          isDraggingExtra.delete(f.key);
          sendOpt(f.key, Number(inp.value), `${f.label}: ${inp.value}`);
        });
        lbl.append(head, inp);
        container.appendChild(lbl);
      } else if (f.type === 'toggle') {
        const lbl = document.createElement('label');
        lbl.className = 'toggle';
        const span = document.createElement('span');
        span.textContent = f.label;
        const inp = document.createElement('input');
        inp.type = 'checkbox';
        inp.dataset.extraKey = f.key;
        inp.addEventListener('change', () => sendOpt(f.key, inp.checked, `${f.label}: ${inp.checked ? 'On' : 'Off'}`));
        lbl.append(span, inp);
        container.appendChild(lbl);
      } else if (f.type === 'chips') {
        const wrap = document.createElement('div');
        wrap.className = 'field';
        const title = document.createElement('span');
        title.className = 'section-lbl';
        title.textContent = f.label;
        const chips = document.createElement('div');
        chips.className = 'engine-chips';
        chips.dataset.extraChips = f.key;
        for (const opt of f.options || []) {
          const btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'engine-chip';
          btn.dataset.val = opt.value;
          btn.textContent = opt.label;
          btn.addEventListener('click', () => sendOpt(f.key, opt.value, `${f.label}: ${opt.label}`));
          chips.appendChild(btn);
        }
        wrap.append(title, chips);
        container.appendChild(wrap);
      } else if (f.type === 'select') {
        const wrap = document.createElement('div');
        wrap.className = 'field';
        const title = document.createElement('span');
        title.className = 'section-lbl';
        title.textContent = f.label;
        const mount = document.createElement('div');
        const mountId = `extra-picker-${bk.id}-${f.key}`;
        mount.id = mountId;
        wrap.append(title, mount);
        container.appendChild(wrap);
        const picker = new CustomPicker(mountId, {
          searchable: f.searchable ?? (f.options || []).length > 6,
          placeholder: f.placeholder || 'Select…',
          onPick: (val) => sendOpt(f.key, val, `${f.label}: ${val}`),
        });
        extraPickers.set(f.key, picker);
      } else if (f.type === 'text') {
        const lbl = document.createElement('label');
        lbl.className = 'field';
        const title = document.createElement('span');
        title.className = 'section-lbl';
        title.textContent = f.label;
        const inp = document.createElement('input');
        inp.type = 'text';
        inp.className = 'text-input';
        inp.placeholder = f.placeholder || '';
        inp.dataset.extraKey = f.key;
        inp.addEventListener('change', () => sendOpt(f.key, inp.value.trim(), `${f.label} saved`));
        inp.addEventListener('keydown', (e) => {
          if (e.key === 'Enter') {
            e.preventDefault();
            inp.blur();
          }
        });
        lbl.append(title, inp);
        container.appendChild(lbl);
      }
      if (f.hint) {
        const h = document.createElement('div');
        h.className = 'hint';
        h.textContent = f.hint;
        container.appendChild(h);
      }
    }
  }

  for (const f of fields) {
    if (f.type === 'slider' && !isDraggingExtra.has(f.key)) {
      const inp = container.querySelector<HTMLInputElement>(`input[data-extra-key="${f.key}"]`);
      const valEl = container.querySelector<HTMLElement>(`[data-extra-val="${f.key}"]`);
      if (inp && f.value !== undefined) inp.value = String(f.value);
      if (valEl && f.value !== undefined) valEl.textContent = String(f.value);
    } else if (f.type === 'toggle') {
      const inp = container.querySelector<HTMLInputElement>(`input[data-extra-key="${f.key}"]`);
      if (inp) inp.checked = Boolean(f.value);
    } else if (f.type === 'chips') {
      const chips = container.querySelector<HTMLElement>(`[data-extra-chips="${f.key}"]`);
      chips?.querySelectorAll<HTMLButtonElement>('.engine-chip').forEach((btn) => {
        btn.classList.toggle('active', btn.dataset.val === String(f.value ?? ''));
      });
    } else if (f.type === 'select') {
      const picker = extraPickers.get(f.key);
      picker?.setOptions(f.options || [], String(f.value ?? ''), f.placeholder || 'Select…');
    } else if (f.type === 'text') {
      const inp = container.querySelector<HTMLInputElement>(`input[data-extra-key="${f.key}"]`);
      if (inp && document.activeElement !== inp) inp.value = String(f.value ?? '');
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
      empty.textContent = 'No blocks loaded yet. Finish a chat reply or click + Paste.';
      list.appendChild(empty);
      updateSelectedMeta();
      return;
    }
    blocks.forEach((txt, idx) => {
      const row = document.createElement('div');
      row.className = 'block-row';
      row.dataset.idx = String(idx);

      const chk = document.createElement('input');
      chk.type = 'checkbox'; chk.className = 'block-chk'; chk.checked = selected.has(idx);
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
      body.title = 'Click to play from this block to the end';
      body.addEventListener('click', () => { void runTool('play_blocks', { start_index: idx }, `Playing from #${idx + 1}`); });

      const btnOne = document.createElement('button');
      btnOne.type = 'button'; btnOne.className = 'icon-btn'; btnOne.textContent = '▶';
      btnOne.title = 'Play only this block';
      btnOne.addEventListener('click', () => { void runTool('play_blocks', { indices: [idx] }, `Playing #${idx + 1}`); });

      row.append(chk, num, body, btnOne);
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
  renderKokoroVariants(bk, bk?.variant || cfg.kokoro_variant || 'fp32');
  renderExtraSettings(bk);
  $('voice-select-label').textContent = bk ? `${bk.name} Voice (${bk.voiceCount})` : 'Voice';
  voicePicker.setOptions(
    (bk?.voices || []).map((v) => ({ value: v.id, label: v.label, group: v.group })),
    voiceId,
    bk && !bk.loaded && !bk.available && bk.canDownload
      ? `Click Download & Load (or Play) to install ${bk.name}`
      : bk?.loaded ? 'Select a voice…' : `${bk?.loadLabel || 'Load'} ${bk?.name || 'engine'} to list voices`,
  );

  historyPicker.setOptions(
    (next.history || []).map((h) => ({ value: h.id, label: `${h.title} (${h.count}) — ${h.preview.slice(0, 38)}` })),
    '',
    next.history?.length ? `Recent replies (${next.history.length})` : 'No replies yet',
  );

  idleMinPicker.setOptions(
    [
      { value: '0', label: 'Never' },
      { value: '5', label: '5 minutes' },
      { value: '15', label: '15 minutes' },
      { value: '30', label: '30 minutes' },
      { value: '60', label: '60 minutes' },
    ],
    String(cfg.idle_timeout_min ?? 15),
  );
  idleActPicker.setOptions(
    [
      { value: 'unload', label: 'Unload models (free RAM)' },
      { value: 'shutdown', label: 'Shut down server completely' },
    ],
    cfg.idle_action || 'unload',
  );

  const dStatus = $('pwr-daemon-status');
  const dBtn = $('btn-pwr-daemon') as HTMLButtonElement;
  dStatus.textContent = online ? 'Running' : 'Stopped';
  dStatus.className = online ? 'hint ok' : 'hint';
  dBtn.textContent = online ? 'Shut Down All' : 'Start Server';
  dBtn.className = online ? 'btn-sm btn-danger' : 'btn-sm btn-accent';

  const speedEl = $('slider-speed') as HTMLInputElement;
  if (!isDraggingSpeed) { speedEl.value = String(cfg.speed ?? 1.0); $('val-speed').textContent = `${Number(speedEl.value).toFixed(2)}x`; }
  const pauseEl = $('slider-pause') as HTMLInputElement;
  if (!isDraggingPause) { pauseEl.value = String(cfg.pause_sec ?? 0.18); $('val-pause').textContent = `${Number(pauseEl.value).toFixed(2)}s`; }
  ($('chk-skip-code') as HTMLInputElement).checked = Boolean(cfg.skip_code_blocks);
  ($('chk-skip-parens') as HTMLInputElement).checked = cfg.skip_parentheses !== false;
  ($('chk-skip-tables') as HTMLInputElement).checked = cfg.skip_tables !== false;
  ($('chk-compose-box') as HTMLInputElement).checked = Boolean(cfg.show_compose_box);
  ($('chk-mini-art') as HTMLInputElement).checked = cfg.show_mini_art !== false;
  $('mini-style-field').hidden = cfg.show_mini_art === false;
  miniStylePicker.setOptions(
    MINI_STYLES.map((s) => ({ value: s.id, label: s.label })),
    currentMiniStyle(),
  );

  const playBtn = $('btn-play-pause') as HTMLButtonElement;
  if (next.isPlaying) { playBtn.textContent = 'Pause'; playBtn.dataset.mode = 'pause'; }
  else if (next.isPaused) { playBtn.textContent = 'Resume'; playBtn.dataset.mode = 'resume'; }
  else { playBtn.textContent = 'Play'; playBtn.dataset.mode = 'play'; }

  $('btn-prev').toggleAttribute('disabled', !next.blocks.length);
  $('btn-next').toggleAttribute('disabled', !next.blocks.length);
  $('btn-stop').toggleAttribute('disabled', !next.isPlaying && !next.isPaused);
  $('btn-replay').toggleAttribute('disabled', !next.blocks.length);
  $('btn-clean-blocks').toggleAttribute('disabled', !next.blocks.length);
  $('active-title').textContent = next.activeTitle || 'No reply loaded';

  setError(next.lastError || null);
  patchBlocks(next.blocks || [], next.currentIndex, next.pausedIndex, next.isPlaying, next.isPaused);
  syncComposeVisibility();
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
      setError(msg); return false;
    }
    if (sc && sc.config) render(sc);
    if (okToast) toast(okToast, false);
    return true;
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    setError(msg); return false;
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
      try { const data = JSON.parse(ev.data) as State; if (data && data.config) render(data); } catch { /* ignore */ }
    };
    es.onerror = () => {
      sseConnected = false;
      if (state && !state.daemonOnline) { disconnectSSE(); return; }
      if (fallbackTimer === null) {
        fallbackTimer = window.setInterval(() => { if (!sseConnected && !document.hidden) void runTool('get_state'); }, 3000);
      }
    };
  } catch { /* ignore */ }
}

function wireUI() {
  voicePicker = new CustomPicker('picker-voice', {
    searchable: true,
    placeholder: 'Select a voice…',
    onPick: (voice) => { void runTool('update_config', { backend: state?.config.backend, voice }, `Voice: ${voice}`); },
  });
  historyPicker = new CustomPicker('picker-history', {
    placeholder: 'No replies yet',
    onPick: (entry_id) => { if (entry_id) void runTool('select_history', { entry_id }, 'Loaded reply'); },
  });
  idleMinPicker = new CustomPicker('picker-idle-min', {
    placeholder: '15 minutes',
    onPick: (v) => { const m = Number(v); void runTool('update_config', { idle_timeout_min: m }, m > 0 ? `Idle timer: ${m} min` : 'Auto-close disabled'); },
  });
  idleActPicker = new CustomPicker('picker-idle-action', {
    placeholder: 'Unload models',
    onPick: (idle_action) => { void runTool('update_config', { idle_action }, idle_action === 'shutdown' ? 'Shut down on idle' : 'Unload on idle'); },
  });
  miniStylePicker = new CustomPicker('picker-mini-style', {
    placeholder: 'On Air',
    onPick: (mini_art_style) => {
      if (state) state.config.mini_art_style = mini_art_style;
      drawMiniFrame();
      const meta = MINI_STYLES.find((s) => s.id === mini_art_style);
      void runTool('update_config', { mini_art_style }, `Art: ${meta?.label || mini_art_style}`);
    },
  });
  $('mini-stage').addEventListener('click', () => {
    const cur = currentMiniStyle();
    const idx = MINI_STYLES.findIndex((s) => s.id === cur);
    const next = MINI_STYLES[(idx + 1) % MINI_STYLES.length];
    if (state) state.config.mini_art_style = next.id;
    drawMiniFrame();
    void runTool('update_config', { mini_art_style: next.id }, `Art: ${next.label}`);
  });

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
  $('btn-toggle-paste').addEventListener('click', () => {
    pasteOpen = !pasteOpen;
    if (!pasteOpen && state?.config.show_compose_box) {
      state.config.show_compose_box = false;
      void runTool('update_config', { show_compose_box: false }, 'Text box hidden');
    }
    syncComposeVisibility();
    if (pasteOpen) ($('input-text') as HTMLTextAreaElement).focus();
  });
  $('btn-retry-err').addEventListener('click', () => { void runTool('get_state', {}, 'Refreshed'); });

  $('btn-pwr-daemon').addEventListener('click', () => {
    const btn = $('btn-pwr-daemon') as HTMLButtonElement;
    btn.disabled = true;
    const online = state?.daemonOnline !== false;
    if (online) disconnectSSE();
    void runTool(online ? 'shutdown_daemon' : 'start_daemon', {}, online ? 'Shut down cleanly' : 'Server started').finally(() => { btn.disabled = false; });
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
  $('chk-skip-parens').addEventListener('change', (e) => {
    const v = (e.target as HTMLInputElement).checked;
    void runTool('update_config', { skip_parentheses: v }, v ? 'Skipping parentheses' : 'Reading parentheses');
  });
  $('chk-skip-tables').addEventListener('change', (e) => {
    const v = (e.target as HTMLInputElement).checked;
    void runTool('update_config', { skip_tables: v }, v ? 'Skipping tables' : 'Reading tables');
  });
  $('chk-compose-box').addEventListener('change', (e) => {
    const v = (e.target as HTMLInputElement).checked;
    if (state) state.config.show_compose_box = v;
    pasteOpen = v;
    syncComposeVisibility();
    void runTool('update_config', { show_compose_box: v }, v ? 'Text box shown' : 'Text box hidden');
  });
  $('chk-mini-art').addEventListener('change', (e) => {
    const v = (e.target as HTMLInputElement).checked;
    if (state) state.config.show_mini_art = v;
    syncMiniArt();
    void runTool('update_config', { show_mini_art: v }, v ? 'Mini art shown' : 'Mini art hidden');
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
  $('btn-clean-blocks').addEventListener('click', () => {
    selected = new Set();
    void runTool('clear_blocks', {}, 'Flushed blocks');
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
