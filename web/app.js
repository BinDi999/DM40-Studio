/* DM40 Studio High-FPS Frontend — 30-60FPS Native Big-Screen Instrument + Full Real Hardware Control */

const TDIV_STEPS = [
  1e-7, 2e-7, 5e-7, 1e-6, 2e-6, 5e-6, 1e-5, 2e-5, 5e-5,
  1e-4, 2e-4, 5e-4, 1e-3, 2e-3, 5e-3, 1e-2, 2e-2, 5e-2,
  0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50,
];
const VDIV_STEPS = [0.002, 0.005, 0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10];

const FUNC_LABELS = {
  VOLT: "DC 直流电压", "VOLT:AC": "AC 交流电压", "VOLT:ACDC": "AC+DC 交直电压", "VOLT:AUTO": "AUTO 自动电压",
  CURR: "DC 直流电流", "CURR:AC": "AC 交流电流", "CURR:ACDC": "AC+DC 交直电流", "CURR:AUTO": "AUTO 自动电流",
  RES: "电阻 Ω", CONT: "通断蜂鸣", DIOD: "二极管", CAP: "电容", FREQ: "频率 Hz", TEMP: "温度 °C", POW: "功率计 W",
};

const RANGE_PRESETS = {
  VOLT: [["AUTO", "AUTO"], ["60mV", "0.06"], ["600mV", "0.6"], ["6V", "6"], ["60V", "60"], ["600V", "600"], ["1000V", "1000"]],
  CURR: [["AUTO", "AUTO"], ["600µA", "0.0006"], ["6mA", "0.006"], ["60mA", "0.06"], ["600mA", "0.6"], ["6A", "6"], ["10A", "10"]],
  RES: [["AUTO", "AUTO"], ["60Ω", "60"], ["600Ω", "600"], ["6kΩ", "6e3"], ["60kΩ", "6e4"], ["600kΩ", "6e5"], ["6MΩ", "6e6"], ["60MΩ", "6e7"]],
  CAP: [["AUTO", "AUTO"], ["60nF", "6e-8"], ["600nF", "6e-7"], ["6µF", "6e-6"], ["60µF", "6e-5"], ["600µF", "6e-4"], ["6mF", "6e-3"], ["60mF", "6e-2"]],
};

const FUNC_SYMBOLS = {
  VOLT: "⎓", "VOLT:AC": "~", "VOLT:ACDC": "⎓~", "VOLT:AUTO": "AUTO",
  CURR: "⎓", "CURR:AC": "~", "CURR:ACDC": "⎓~", "CURR:AUTO": "AUTO",
  RES: "RES", CONT: "•)))", DIOD: "▶|", CAP: "┤├", FREQ: "FREQ", TEMP: "TEMP", POW: "PWR",
};

const state = {
  activeTab: "dmm",       // dmm | scope | genpower | ai
  dmmView: "native",      // native | combo | lcd
  autoSyncPage: true,     // Automatically sync physical DM40A screen with PC tab/view!
  transport: null,        // "usb" | "bt" | null
  pcBeepEnabled: true,    // Play continuity / diode / alarm sound on PC speakers
  pcBeepThresholdOhm: 67, // Exact opendm40 hardware continuity threshold (~67 Ω)
  scopeStreaming: true,
  lastLogId: 0,
  lastAiCount: 0,
  dmmFunc: "",
  dmmUnit: "",
  dmmFullScale: 6.0,
  dmmRawVal: null,
  barDisplayVal: 0,       // Smoothed 60FPS bargraph value
  relActive: false,
  relZero: 0,
  dmmSeries: [],          // [{t, v}]
  hwState: {},
  scopeFrame: null,
  scopeHover: null,
  trendHoverIdx: -1,
  genWave: "SIN",
  scpiHistory: [],
  scpiHistIdx: -1,
  fpsTimes: [],
  scopeFpsTimes: [],
  loopEpoch: 0,
};

const $ = (id) => document.getElementById(id);

function showToast(msg, ms = 2000) {
  const t = $("toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(showToast._tid);
  showToast._tid = setTimeout(() => t.classList.add("hidden"), ms);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", "X-DM40-Caller": "UI", ...(opts.headers || {}) },
    ...opts,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}

function splitSI(val, unit = "", sig = 5) {
  if (val === null || val === undefined || Number.isNaN(val)) return { num: "—", unit: unit || "" };
  if (unit === "°C") return { num: val.toFixed(2), unit: "°C" };
  if (val === 0) return { num: "0.0000", unit: unit || "" };
  const av = Math.abs(val);
  const tbl = [
    [1e9, "G"], [1e6, "M"], [1e3, "k"], [1, ""],
    [1e-3, "m"], [1e-6, "µ"], [1e-9, "n"], [1e-12, "p"],
  ];
  for (const [s, p] of tbl) {
    if (av >= s) {
      const scaled = val / s;
      // Keep clean fixed-like 5 significant digits (avoid scientific notation inside big digits!)
      const absS = Math.abs(scaled);
      const dec = absS >= 1000 ? 1 : absS >= 100 ? 2 : absS >= 10 ? 3 : 4;
      return { num: scaled.toFixed(dec), unit: `${p}${unit}` };
    }
  }
  return { num: val.toExponential(3), unit: unit || "" };
}

function fmtSI(val, unit = "", sig = 5) {
  if (val === null || val === undefined || Number.isNaN(val)) return "—";
  if (unit === "°C") return `${val.toFixed(2)} °C`;
  if (val === 0) return `0.0000 ${unit}`.trim();
  const av = Math.abs(val);
  const tbl = [
    [1e9, "G"], [1e6, "M"], [1e3, "k"], [1, ""],
    [1e-3, "m"], [1e-6, "µ"], [1e-9, "n"], [1e-12, "p"],
  ];
  for (const [s, p] of tbl) {
    if (av >= s) return `${(val / s).toPrecision(sig)} ${p}${unit}`.trim();
  }
  return `${val.toExponential(3)} ${unit}`.trim();
}

function parseRangeFromConf(conf) {
  const m = String(conf || "").match(/([+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/);
  return m ? parseFloat(m[1]) : 6.0;
}

function nearestIdx(arr, val) {
  let best = 0, bestD = Infinity;
  for (let i = 0; i < arr.length; i++) {
    const d = Math.abs(Math.log10(arr[i]) - Math.log10(Math.max(val, 1e-12)));
    if (d < bestD) { bestD = d; best = i; }
  }
  return best;
}

function recordFps(bucket) {
  const now = performance.now();
  bucket.push(now);
  while (bucket.length && now - bucket[0] > 1800) bucket.shift();
  if (bucket.length < 2) return 0;
  return (bucket.length - 1) / Math.max(0.1, (now - bucket[0]) / 1000);
}

/* ==================== PC CONTINUITY / DIODE / ALARM BEEPER (WEB AUDIO) ==================== */
class BeeperEngine {
  constructor() {
    this.ctx = null;
    this.osc = null;
    this.gain = null;
    this.isContinuousOn = false;
    this.lastDiodeConducting = false;
    this.lastAlertTime = 0;
  }

  unlock() {
    if (!this.ctx) {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return;
      this.ctx = new AC();
    }
    if (this.ctx.state === "suspended") {
      this.ctx.resume().catch(() => {});
    }
  }

  setContinuous(on, freq = 2700) {
    if (!state.pcBeepEnabled) on = false;
    const btn = $("btn-pc-beep");
    const hero = document.querySelector(".hero-meter");
    const badge = $("hero-cont-beep");
    if (badge) badge.classList.toggle("hidden", !on);
    if (hero) hero.classList.toggle("beeping", !!on);
    if (btn) {
      btn.classList.toggle("ringing", !!on);
      if (state.pcBeepEnabled) btn.textContent = on ? "🔊 滴—— (导通)" : "🔊 电脑蜂鸣: 开";
    }

    if (on === this.isContinuousOn) return;
    this.isContinuousOn = on;

    if (on) {
      this.unlock();
      if (!this.ctx) return;
      try {
        const now = this.ctx.currentTime;
        const osc = this.ctx.createOscillator();
        const gain = this.ctx.createGain();
        // Mix of square/triangle-like piezo tone via triangle + gentle gain
        osc.type = "square";
        osc.frequency.setValueAtTime(freq, now);
        gain.gain.setValueAtTime(0.0001, now);
        gain.gain.linearRampToValueAtTime(0.11, now + 0.008);
        osc.connect(gain);
        gain.connect(this.ctx.destination);
        osc.start(now);
        this.osc = osc;
        this.gain = gain;
      } catch (e) {}
    } else {
      if (this.osc && this.gain && this.ctx) {
        try {
          const now = this.ctx.currentTime;
          this.gain.gain.cancelScheduledValues(now);
          this.gain.gain.setValueAtTime(Math.max(0.0001, this.gain.gain.value), now);
          this.gain.gain.linearRampToValueAtTime(0.0001, now + 0.012);
          const oldOsc = this.osc;
          setTimeout(() => { try { oldOsc.stop(); oldOsc.disconnect(); } catch (_) {} }, 25);
        } catch (e) {}
      }
      this.osc = null;
      this.gain = null;
    }
  }

  chirp(freq = 2900, durationMs = 110) {
    if (!state.pcBeepEnabled) return;
    this.unlock();
    if (!this.ctx) return;
    try {
      const now = this.ctx.currentTime;
      const osc = this.ctx.createOscillator();
      const gain = this.ctx.createGain();
      osc.type = "square";
      osc.frequency.setValueAtTime(freq, now);
      gain.gain.setValueAtTime(0.0001, now);
      gain.gain.linearRampToValueAtTime(0.12, now + 0.006);
      gain.gain.setValueAtTime(0.12, now + durationMs / 1000 - 0.012);
      gain.gain.linearRampToValueAtTime(0.0001, now + durationMs / 1000);
      osc.connect(gain);
      gain.connect(this.ctx.destination);
      osc.start(now);
      osc.stop(now + durationMs / 1000 + 0.01);
    } catch (e) {}
  }

  updateFromPoll(d) {
    if (!state.pcBeepEnabled) {
      this.setContinuous(false);
      return;
    }
    const fn = d.function || "";
    const ok = d.reading_status === "ok" && typeof d.reading === "number";

    // 1. Continuity mode: continuous piezo beep below threshold (default 67 Ω, matches opendm40)
    if (fn === "CONT") {
      this.lastDiodeConducting = false;
      const shorted = ok && d.reading < state.pcBeepThresholdOhm && d.reading >= -5;
      this.setContinuous(shorted, 2700);
      return;
    }

    // 2. Diode mode: <22mV continuous short beep; 22mV..0.85V single forward-drop confirmation chirp
    if (fn === "DIOD") {
      const shorted = ok && d.reading < 0.022 && d.reading >= -0.05;
      this.setContinuous(shorted, 2700);
      const conducting = ok && d.reading >= 0.022 && d.reading <= 0.85;
      if (conducting && !this.lastDiodeConducting) {
        this.chirp(3100, 95);
      }
      this.lastDiodeConducting = conducting;
      return;
    }

    // Other modes: turn off continuous continuity beep
    this.lastDiodeConducting = false;
    this.setContinuous(false);

    // 3. Red danger alerts (AJACK / APROT / OVERLOAD) -> double warning chirp every 2.5s
    if (d.alert && ["AJACK", "APROT", "OVERLOAD"].includes(d.alert)) {
      const now = performance.now();
      if (now - this.lastAlertTime > 2500) {
        this.lastAlertTime = now;
        this.chirp(2200, 120);
        setTimeout(() => this.chirp(1700, 140), 160);
      }
    }
  }
}

const beeper = new BeeperEngine();
// Unlock browser Web Audio automatically on the first user click/tap anywhere
window.addEventListener("pointerdown", () => beeper.unlock(), { once: true });
window.addEventListener("keydown", () => beeper.unlock(), { once: true });

$("btn-pc-beep").addEventListener("click", () => {
  beeper.unlock();
  state.pcBeepEnabled = !state.pcBeepEnabled;
  $("btn-pc-beep").classList.toggle("on", state.pcBeepEnabled);
  $("btn-pc-beep").textContent = state.pcBeepEnabled ? "🔊 电脑蜂鸣: 开" : "🔇 电脑蜂鸣: 关";
  if (!state.pcBeepEnabled) beeper.setContinuous(false);
  else beeper.chirp(2700, 80);
});
$("btn-beep-test").addEventListener("click", () => {
  beeper.unlock();
  const prev = state.pcBeepEnabled;
  state.pcBeepEnabled = true;
  beeper.chirp(2700, 150);
  state.pcBeepEnabled = prev;
  showToast("🔊 电脑蜂鸣测试音已播放", 1200);
});
$("pc-beep-ohm").addEventListener("change", (e) => {
  const v = Math.max(5, Math.min(500, Number(e.target.value) || 67));
  state.pcBeepThresholdOhm = v;
  e.target.value = v;
  showToast(`电脑通断蜂鸣门限设为 < ${v} Ω`, 1400);
});

/* ==================== DUAL TRANSPORT (USB + BLUETOOTH) SWITCHER ==================== */
async function refreshConnectionInfo() {
  try {
    const info = await api("/api/connection", { method: "GET" });
    state.transport = info.active_transport;
    const sel = $("sel-transport");
    if (sel && info.preference) sel.value = info.preference;
    // Show detected Bluetooth COM port label inside the BT option
    const btOpt = sel?.querySelector('option[value="bt"]');
    if (btOpt) {
      const dmPort = (info.bt_ports || []).find((p) => p.is_dm40) || (info.bt_ports || [])[0];
      btOpt.textContent = dmPort ? `📶 蓝牙无线 (${dmPort.port})` : "📶 蓝牙无线";
    }
  } catch (e) {}
}

$("sel-transport").addEventListener("change", async (e) => {
  const mode = e.target.value;
  showToast(mode === "bt" ? "正在连接蓝牙无线串口（约 2 秒）..." : `正在切换至 ${mode.toUpperCase()}...`, 2600);
  try {
    const info = await api("/api/connection", { method: "POST", body: JSON.stringify({ mode }) });
    state.transport = info.active_transport;
    if (info.active_transport === "bt" && state.dmmView === "lcd") {
      switchDmmView("native");
    }
    showToast(`已切换: ${info.active_transport === "bt" ? "📶 蓝牙无线 " + info.resource : "🔌 USB 有线"}`, 2000);
    refreshHwState();
  } catch (err) {
    showToast("切换失败: " + err.message, 3800);
    refreshConnectionInfo();
  }
});

/* ==================== SMART USB BANDWIDTH & TAB ROUTING ==================== */
async function syncLcdBandwidth() {
  const wantLcd = state.transport !== "bt" && ((state.activeTab === "dmm" && state.dmmView === "lcd") || !$("fs-modal").classList.contains("hidden"));
  const img = $("lcd-img");
  if (wantLcd) {
    await api("/api/lcd/control", { method: "POST", body: JSON.stringify({ enabled: true }) }).catch(() => {});
    if (state.activeTab === "dmm" && state.dmmView === "lcd" && !img.src.includes("/api/lcd/stream")) {
      img.src = `/api/lcd/stream?t=${Date.now()}`;
    }
  } else {
    if (img.src) img.removeAttribute("src");
    await api("/api/lcd/control", { method: "POST", body: JSON.stringify({ enabled: false }) }).catch(() => {});
  }
}

async function syncMeterPage(targetPage) {
  if (!state.autoSyncPage || !targetPage || state.transport === "bt") return;
  try {
    const r = await api("/api/page/switch", {
      method: "POST",
      body: JSON.stringify({ page: targetPage, skip_if_already: true }),
    });
    if (r.view) $("dmm-hw-view").textContent = `真机页: ${r.view.split(",")[0]}`;
  } catch (e) {}
}

$("btn-auto-sync").addEventListener("click", () => {
  state.autoSyncPage = !state.autoSyncPage;
  $("btn-auto-sync").classList.toggle("on", state.autoSyncPage);
  $("btn-auto-sync").textContent = state.autoSyncPage ? "🔗 联动: 开" : "🔗 联动: 关";
  showToast(state.autoSyncPage ? "已开启：上位机切页自动同步真实万用表画面 (USB)" : "已关闭自动画面联动（仍可手动翻页）", 1600);
});

function switchTab(tab) {
  state.activeTab = tab;
  document.querySelectorAll(".nav-tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab-panel").forEach((p) => p.classList.toggle("active", p.id === `tab-${tab}`));
  syncLcdBandwidth();
  if (tab === "scope") {
    syncMeterPage("scope");
  } else if (tab === "dmm") {
    refreshHwState();
    if (state.dmmView === "native") syncMeterPage("dmm");
    else if (state.dmmView === "combo") syncMeterPage("combined");
  } else if (tab === "genpower") {
    refreshGeneratorStatus();
    syncMeterPage("gen");
  }
}
window.switchTab = switchTab;
document.querySelectorAll(".nav-tab").forEach((b) => b.addEventListener("click", () => switchTab(b.dataset.tab)));

function switchDmmView(view) {
  if (view === "lcd" && state.transport === "bt") {
    showToast("蓝牙无线模式不支持真机 LCD 位图投屏（万用表/示波器原生大屏已满速可用）", 2800);
    return;
  }
  state.dmmView = view;
  document.querySelectorAll(".btn-view").forEach((b) => b.classList.toggle("active", b.dataset.dview === view));
  document.querySelectorAll(".display-view").forEach((p) => p.classList.toggle("active", p.id === `dview-${view}`));
  $("btn-fullscreen-lcd").classList.toggle("hidden", view !== "lcd");
  if (view === "combo") {
    api("/api/dmm/control", { method: "POST", body: JSON.stringify({ rail: "BOTH" }) }).catch(() => {});
    syncMeterPage("combined");
  } else if (view === "native") {
    syncMeterPage("dmm");
  }
  syncLcdBandwidth();
}
document.querySelectorAll(".btn-view").forEach((b) => b.addEventListener("click", () => switchDmmView(b.dataset.dview)));

/* ==================== 60FPS SMOOTH CANVAS RENDERER (BARGRAPH + TREND + SCOPE) ==================== */
function drawBargraph() {
  const cvs = $("bargraph-canvas");
  if (!cvs) return;
  const ctx = cvs.getContext("2d");
  const w = cvs.width, h = cvs.height;
  ctx.clearRect(0, 0, w, h);

  const fs = Math.max(state.dmmFullScale || 6.0, 1e-9);
  const raw = state.dmmRawVal;
  const target = (typeof raw === "number") ? Math.max(-1, Math.min(1, raw / fs)) : 0;
  // Smooth spring interpolation at 60FPS
  state.barDisplayVal += (target - state.barDisplayVal) * 0.28;

  const isBipolar = state.dmmFunc === "VOLT" || state.dmmFunc === "CURR" || state.dmmFunc === "TEMP" || state.relActive;
  const segs = 60;
  const padX = 14, barY = 6, barH = 18;
  const usableW = w - padX * 2;
  const segW = usableW / segs;

  for (let i = 0; i < segs; i++) {
    const x = padX + i * segW;
    let lit = false;
    let color = "#ff981a";
    if (isBipolar) {
      const center = segs / 2;
      const frac = state.barDisplayVal;
      if (frac >= 0) {
        lit = i >= center && i < center + frac * center;
      } else {
        lit = i < center && i >= center + frac * center;
        color = "#38bdf8";
      }
    } else {
      lit = i < Math.abs(state.barDisplayVal) * segs;
    }
    ctx.fillStyle = lit ? color : "#18243a";
    ctx.fillRect(x + 1, barY, Math.max(2, segW - 2.5), barH);
  }

  // Scale labels
  ctx.fillStyle = "#94a3b8";
  ctx.font = "11px Consolas, monospace";
  if (isBipolar) {
    ctx.textAlign = "left"; ctx.fillText(`-${fmtSI(fs, state.dmmUnit, 3)}`, padX, h - 4);
    ctx.textAlign = "center"; ctx.fillText("0", w / 2, h - 4);
    ctx.textAlign = "right"; ctx.fillText(`+${fmtSI(fs, state.dmmUnit, 3)}`, w - padX, h - 4);
  } else {
    ctx.textAlign = "left"; ctx.fillText("0", padX, h - 4);
    ctx.textAlign = "center"; ctx.fillText(fmtSI(fs / 2, state.dmmUnit, 3), w / 2, h - 4);
    ctx.textAlign = "right"; ctx.fillText(fmtSI(fs, state.dmmUnit, 3), w - padX, h - 4);
  }
}

function drawTrend() {
  const cvs = $("trend-canvas");
  if (!cvs) return;
  const ctx = cvs.getContext("2d");
  const w = cvs.width, h = cvs.height;
  ctx.fillStyle = "#080d19";
  ctx.fillRect(0, 0, w, h);

  // Horizontal grid
  ctx.strokeStyle = "#16233a";
  ctx.lineWidth = 1;
  for (let i = 1; i < 5; i++) {
    const y = (h / 5) * i;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
  }
  for (let j = 1; j < 10; j++) {
    const x = (w / 10) * j;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
  }

  const pts = state.dmmSeries;
  if (pts.length < 2) {
    ctx.fillStyle = "#475569";
    ctx.font = "13px Microsoft YaHei, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("采样中（开路/超量程时暂停记录曲线，接入被测信号自动绘制）", w / 2, h / 2);
    return;
  }

  const vals = pts.map((p) => p.v);
  let mn = Math.min(...vals), mx = Math.max(...vals);
  const span = mx - mn;
  const pad = span < 1e-7 ? Math.max(Math.abs(mx) * 0.01, 1e-4) : span * 0.14;
  mn -= pad; mx += pad;

  const leftPad = 68, rightPad = 14, topPad = 14, botPad = 20;
  const plotW = w - leftPad - rightPad;
  const plotH = h - topPad - botPad;
  const toX = (i) => leftPad + (i / Math.max(pts.length - 1, 1)) * plotW;
  const toY = (v) => topPad + plotH - ((v - mn) / (mx - mn)) * plotH;

  // Y axis ticks
  ctx.fillStyle = "#94a3b8";
  ctx.font = "11px Consolas, monospace";
  ctx.textAlign = "right";
  for (let k = 0; k <= 4; k++) {
    const v = mn + ((mx - mn) * k) / 4;
    ctx.fillText(fmtSI(v, state.dmmUnit, 4), leftPad - 6, toY(v) + 4);
  }

  // Soft gradient fill
  const grad = ctx.createLinearGradient(0, topPad, 0, topPad + plotH);
  grad.addColorStop(0, "rgba(255, 152, 26, 0.28)");
  grad.addColorStop(1, "rgba(255, 152, 26, 0.0)");
  ctx.beginPath();
  ctx.moveTo(toX(0), topPad + plotH);
  for (let i = 0; i < pts.length; i++) ctx.lineTo(toX(i), toY(pts[i].v));
  ctx.lineTo(toX(pts.length - 1), topPad + plotH);
  ctx.closePath();
  ctx.fillStyle = grad;
  ctx.fill();

  // Crisp glowing trace
  ctx.strokeStyle = "#ff981a";
  ctx.lineWidth = 2.2;
  ctx.beginPath();
  for (let i = 0; i < pts.length; i++) {
    const x = toX(i), y = toY(pts[i].v);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  }
  ctx.stroke();

  // Latest dot
  const lx = toX(pts.length - 1), ly = toY(pts[pts.length - 1].v);
  ctx.fillStyle = "#fde68a";
  ctx.beginPath(); ctx.arc(lx, ly, 4, 0, Math.PI * 2); ctx.fill();

  // Hover crosshair
  if (state.trendHoverIdx >= 0 && state.trendHoverIdx < pts.length) {
    const p = pts[state.trendHoverIdx];
    const hx = toX(state.trendHoverIdx), hy = toY(p.v);
    ctx.strokeStyle = "rgba(56, 189, 248, 0.65)";
    ctx.setLineDash([4, 4]);
    ctx.beginPath(); ctx.moveTo(hx, topPad); ctx.lineTo(hx, topPad + plotH); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#38bdf8";
    ctx.beginPath(); ctx.arc(hx, hy, 4.5, 0, Math.PI * 2); ctx.fill();
    $("trend-hover").textContent = `#${state.trendHoverIdx + 1}: ${fmtSI(p.v, state.dmmUnit, 5)} (${new Date(p.t * 1000).toLocaleTimeString()})`;
  }
}

$("trend-canvas").addEventListener("mousemove", (ev) => {
  if (state.dmmSeries.length < 2) return;
  const r = ev.target.getBoundingClientRect();
  const relX = (ev.clientX - r.left) / r.width;
  const idx = Math.max(0, Math.min(state.dmmSeries.length - 1, Math.round(((relX * 900 - 68) / (900 - 82)) * (state.dmmSeries.length - 1))));
  state.trendHoverIdx = idx;
});
$("trend-canvas").addEventListener("mouseleave", () => {
  state.trendHoverIdx = -1;
  $("trend-hover").textContent = `点数: ${state.dmmSeries.length}`;
});

function drawScopeToCanvas(cvs, frame, hoverPos = null) {
  if (!cvs || !frame) return;
  const ctx = cvs.getContext("2d");
  const w = cvs.width, h = cvs.height;
  ctx.fillStyle = "#070c17";
  ctx.fillRect(0, 0, w, h);

  // 10x8 graticule
  ctx.strokeStyle = "#162238";
  ctx.lineWidth = 1;
  for (let i = 1; i < 10; i++) {
    const x = (w / 10) * i;
    ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, h); ctx.stroke();
  }
  for (let j = 1; j < 8; j++) {
    const y = (h / 8) * j;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
  }
  ctx.strokeStyle = "#2b4063";
  ctx.beginPath(); ctx.moveTo(0, h / 2); ctx.lineTo(w, h / 2); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(w / 2, 0); ctx.lineTo(w / 2, h); ctx.stroke();

  const v = frame.v || [];
  if (v.length < 2) return;

  const vDiv = frame.v_div || 1.0;
  const offset = frame.offset_v || 0.0;
  const vSpan = vDiv * 8.0;
  const toY = (volts) => h / 2 - ((volts + offset) / vSpan) * h;

  // Trigger line
  if (typeof frame.trigger_level_v === "number") {
    const ty = toY(frame.trigger_level_v);
    if (ty >= 0 && ty <= h) {
      ctx.save();
      ctx.strokeStyle = "rgba(245, 158, 11, 0.55)";
      ctx.setLineDash([6, 5]);
      ctx.beginPath(); ctx.moveTo(0, ty); ctx.lineTo(w, ty); ctx.stroke();
      ctx.restore();
      // Left yellow arrow
      ctx.fillStyle = "#f59e0b";
      ctx.beginPath();
      ctx.moveTo(0, ty - 6); ctx.lineTo(10, ty); ctx.lineTo(0, ty + 6); ctx.closePath(); ctx.fill();
      ctx.font = "11px Consolas, monospace";
      ctx.textAlign = "left";
      ctx.fillText(`TRIG ${fmtSI(frame.trigger_level_v, "V", 3)}`, 14, Math.max(14, ty - 5));
    }
  }

  // Glowing waveform trace
  ctx.save();
  ctx.strokeStyle = "rgba(56, 189, 248, 0.25)";
  ctx.lineWidth = 5;
  ctx.beginPath();
  for (let i = 0; i < v.length; i++) {
    const x = (i / (v.length - 1)) * w;
    const y = toY(v[i]);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  }
  ctx.stroke();

  ctx.strokeStyle = "#38bdf8";
  ctx.lineWidth = 2;
  ctx.stroke();
  ctx.restore();

  // Hover cursor
  if (hoverPos && frame.t && frame.t.length === v.length) {
    const idx = Math.max(0, Math.min(v.length - 1, Math.round(hoverPos.rx * (v.length - 1))));
    const cx = (idx / (v.length - 1)) * w;
    const cy = toY(v[idx]);
    ctx.strokeStyle = "rgba(248, 250, 252, 0.35)";
    ctx.setLineDash([3, 3]);
    ctx.beginPath(); ctx.moveTo(cx, 0); ctx.lineTo(cx, h); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(0, cy); ctx.lineTo(w, cy); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = "#fde68a";
    ctx.beginPath(); ctx.arc(cx, cy, 4, 0, Math.PI * 2); ctx.fill();
    if ($("scope-cursor-readout")) {
      $("scope-cursor-readout").textContent = `游标: t=${fmtSI(frame.t[idx], "s", 4)} | V=${fmtSI(v[idx], "V", 4)}`;
    }
  }

  // Top-right badge
  ctx.fillStyle = "rgba(15, 23, 42, 0.82)";
  ctx.fillRect(w - 295, 8, 286, 24);
  ctx.fillStyle = "#e2e8f0";
  ctx.font = "12px Consolas, monospace";
  ctx.textAlign = "left";
  ctx.fillText(`${fmtSI(frame.timebase_s_div, "s", 3)}/div | ${fmtSI(vDiv, "V", 3)}/div (${frame.coupling})`, w - 285, 24);
}

function drawFftCanvas(fft) {
  const cvs = $("fft-canvas");
  if (!cvs || !fft) return;
  const ctx = cvs.getContext("2d");
  const w = cvs.width, h = cvs.height;
  ctx.fillStyle = "#070c17";
  ctx.fillRect(0, 0, w, h);

  ctx.strokeStyle = "#162238";
  ctx.lineWidth = 1;
  for (let i = 1; i < 4; i++) {
    const y = (h / 4) * i;
    ctx.beginPath(); ctx.moveTo(0, y); ctx.lineTo(w, y); ctx.stroke();
  }

  const freqs = fft.freqs || [];
  const db = fft.db || [];
  if (freqs.length < 2) return;

  const minDb = -100, maxDb = 10;
  ctx.strokeStyle = "#f59e0b";
  ctx.lineWidth = 1.6;
  ctx.beginPath();
  for (let i = 0; i < db.length; i++) {
    const x = (i / (db.length - 1)) * w;
    const norm = Math.max(0, Math.min(1, (db[i] - minDb) / (maxDb - minDb)));
    const y = h - 16 - norm * (h - 32);
    if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
  }
  ctx.stroke();

  ctx.fillStyle = "#fde68a";
  ctx.font = "11.5px Consolas, monospace";
  ctx.textAlign = "left";
  ctx.fillText(`FFT 频谱 (0 ~ ${fmtSI(freqs[freqs.length - 1], "Hz", 4)}) | 主频峰值: ${fft.peak_fmt || "—"}`, 10, 16);
}

function rafLoop() {
  if (state.activeTab === "dmm" && state.dmmView === "native") {
    drawBargraph();
    drawTrend();
  } else if (state.activeTab === "dmm" && state.dmmView === "combo" && state.scopeFrame) {
    drawScopeToCanvas($("combo-scope-canvas"), state.scopeFrame, null);
  } else if (state.activeTab === "scope" && state.scopeFrame) {
    drawScopeToCanvas($("scope-canvas"), state.scopeFrame, state.scopeHover);
    drawFftCanvas(state.scopeFrame.fft);
  }
  requestAnimationFrame(rafLoop);
}
requestAnimationFrame(rafLoop);

/* ==================== DYNAMIC RANGE BUTTONS & REAL DMM CONTROLS ==================== */
function renderRangeButtons(func) {
  const family = func.startsWith("VOLT") ? "VOLT"
    : func.startsWith("CURR") ? "CURR"
    : func === "RES" ? "RES"
    : func === "CAP" ? "CAP" : null;
  const bar = $("range-buttons");
  if (!family) {
    bar.innerHTML = `<span class="muted">当前档位 (${func || "—"}) 为自动量程</span>`;
    return;
  }
  if (bar.dataset.family === family) return;
  bar.dataset.family = family;
  bar.innerHTML = "";
  for (const [label, val] of RANGE_PRESETS[family]) {
    const b = document.createElement("button");
    b.className = "btn-range";
    b.textContent = label;
    b.dataset.rval = val;
    b.addEventListener("click", async () => {
      try {
        await api("/api/dmm/range", { method: "POST", body: JSON.stringify({ range: val }) });
        showToast(`已切换量程: ${label}`, 1200);
      } catch (e) {
        showToast("切量程失败: " + e.message);
      }
    });
    bar.appendChild(b);
  }
}

function updateDmmUI(d) {
  state.transport = d.transport || state.transport;
  const conn = $("pill-conn");
  if (d.transport === "bt") {
    const btName = (d.resource || "BT").replace("BT::", "");
    conn.className = "pill pill-bt";
    conn.innerHTML = `<span class="dot"></span>蓝牙 ${btName} · ${d.mcu_temp_c ?? "—"}°C`;
    $("dmm-hw-view").textContent = `📶 蓝牙无线 (${btName})`;
  } else {
    conn.className = "pill pill-ok";
    conn.innerHTML = `<span class="dot"></span>USB · ${d.mcu_temp_c ?? "—"}°C`;
  }

  // Trigger real-time PC continuity / diode / alarm beeper!
  beeper.updateFromPoll(d);

  const al = $("pill-alert");
  if (d.alert && d.alert !== "NONE") {
    al.className = "pill pill-danger";
    al.textContent = `⚠ 告警: ${d.alert}`;
  } else {
    al.className = "pill pill-ok";
    al.textContent = "安全正常";
  }

  if (d.lcd) $("lcd-fps").textContent = `FPS: ${d.lcd.fps.toFixed(1)}`;
  updateAiCounter(d.ai_calls || 0);

  if (d.function !== state.dmmFunc) {
    state.dmmFunc = d.function;
    state.dmmUnit = d.unit;
    state.dmmSeries = [];
    state.relActive = false;
    $("tog-rel").classList.remove("on");
    $("hero-rel").classList.add("hidden");
    renderRangeButtons(d.function);
  }

  state.dmmFullScale = parseRangeFromConf(d.config);
  const funcLabel = FUNC_LABELS[d.function] || d.function || "—";
  $("hero-func").textContent = funcLabel;
  $("combo-func").textContent = funcLabel;
  $("hero-range").textContent = `${d.range_mode || "AUTO"} · ${fmtSI(state.dmmFullScale, d.unit, 3)}`;
  $("hero-rate").textContent = `${d.rate || "MED"}`;
  $("hero-temp").textContent = `${d.mcu_temp_c ?? "—"} °C`;
  $("hero-hold").classList.toggle("hidden", !d.hold);
  $("tog-hold").classList.toggle("on", !!d.hold);

  // Highlight active mode & rate buttons
  document.querySelectorAll(".btn-mode").forEach((b) => b.classList.toggle("active", b.dataset.func === d.function));
  document.querySelectorAll(".chip-rate").forEach((b) => b.classList.toggle("active", b.dataset.rate === d.rate));

  let valNum = d.reading;
  let numStr = "—";
  let unitStr = d.unit || "";
  let comboDisp = "—";
  const symStr = FUNC_SYMBOLS[d.function] || "";

  if (d.reading_status === "overload") {
    numStr = "0L";
    unitStr = d.unit || "";
    comboDisp = `0L ${unitStr}`.trim();
    state.dmmRawVal = null;
    $("hero-subline").textContent = "开路 / 超量程 (Overload)";
  } else if (d.reading_status === "nan" || typeof valNum !== "number") {
    numStr = "—";
    unitStr = d.unit || "";
    comboDisp = "—";
    state.dmmRawVal = null;
    $("hero-subline").textContent = "等待稳定读数...";
  } else {
    const shownVal = state.relActive ? (valNum - state.relZero) : valNum;
    state.dmmRawVal = shownVal;
    const sp = splitSI(shownVal, d.unit, 5);
    numStr = sp.num;
    unitStr = sp.unit;
    comboDisp = `${sp.num} ${sp.unit}`.trim();
    $("hero-subline").textContent = state.relActive
      ? `实测 ${fmtSI(valNum, d.unit, 5)}  |  REL 基准 ${fmtSI(state.relZero, d.unit, 5)}`
      : `原始值: ${valNum.toExponential(5)} ${d.unit}  |  60,000 字高精度`;
    state.dmmSeries.push({ t: d.ts, v: shownVal });
    if (state.dmmSeries.length > 240) state.dmmSeries.shift();
    if (state.trendHoverIdx < 0) $("trend-hover").textContent = `点数: ${state.dmmSeries.length}`;
  }

  $("hero-num").textContent = numStr;
  $("hero-sym").textContent = symStr;
  $("hero-unit").textContent = unitStr;
  $("combo-val").textContent = comboDisp;

  // Real hardware stats
  if (d.hw_stats) {
    $("hw-min").textContent = d.hw_stats.min_fmt;
    $("hw-avg").textContent = d.hw_stats.avg_fmt;
    $("hw-max").textContent = d.hw_stats.max_fmt;
  }
  if (state.dmmSeries.length >= 2) {
    const vs = state.dmmSeries.map((p) => p.v);
    $("sw-pp").textContent = fmtSI(Math.max(...vs) - Math.min(...vs), d.unit, 4);
  } else {
    $("sw-pp").textContent = "—";
  }
}

async function refreshHwState() {
  try {
    const hw = await api("/api/dmm/control", { method: "GET" });
    state.hwState = hw;
    $("tog-ahold").classList.toggle("on", !!hw.autohold);
    $("tog-smooth").classList.toggle("on", !!hw.smooth);
    $("tog-stats").classList.toggle("on", !!hw.stats_state);
    $("tog-rail").classList.toggle("on", hw.rail === "BOTH");
    $("hero-ahold").classList.toggle("hidden", !hw.autohold);
    $("hero-smooth").classList.toggle("hidden", !hw.smooth);
    $("hero-limit").classList.toggle("hidden", !hw.limit_state);
    $("ctrl-volume").value = hw.beep_volume;
    $("ctrl-volume-val").textContent = `${hw.beep_volume}%`;
    if (hw.view) $("dmm-hw-view").textContent = `真机页: ${hw.view.split(",")[0]}`;
  } catch (e) {}
}

// Mode buttons: use instant non-blocking /api/dmm/mode (~25ms even on Bluetooth!)
document.querySelectorAll(".btn-mode").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const mode = btn.dataset.mode;
    try {
      await api("/api/dmm/mode", { method: "POST", body: JSON.stringify({ mode }) });
      showToast(`已切换真机至 ${btn.querySelector("span").textContent}`, 1100);
    } catch (e) {
      showToast("切档失败: " + e.message);
    }
  });
});

// Rate buttons
document.querySelectorAll(".chip-rate").forEach((btn) => {
  btn.addEventListener("click", async () => {
    try {
      const r = await api("/api/dmm/rate", { method: "POST", body: JSON.stringify({ rate: btn.dataset.rate }) });
      showToast(`采样速率 -> ${r.rate}`, 1000);
    } catch (e) { showToast("失败: " + e.message); }
  });
});

// Hardware toggles
async function sendControl(payload, msg) {
  try {
    const hw = await api("/api/dmm/control", { method: "POST", body: JSON.stringify(payload) });
    state.hwState = hw;
    $("tog-ahold").classList.toggle("on", !!hw.autohold);
    $("tog-smooth").classList.toggle("on", !!hw.smooth);
    $("tog-stats").classList.toggle("on", !!hw.stats_state);
    $("tog-rail").classList.toggle("on", hw.rail === "BOTH");
    $("hero-ahold").classList.toggle("hidden", !hw.autohold);
    $("hero-smooth").classList.toggle("hidden", !hw.smooth);
    $("hero-limit").classList.toggle("hidden", !hw.limit_state);
    if (msg) showToast(msg, 1200);
  } catch (e) { showToast("操控失败: " + e.message); }
}

$("tog-hold").addEventListener("click", () => sendControl({ hold_toggle: true }, "已切换真机 HOLD"));
$("tog-ahold").addEventListener("click", () => sendControl({ autohold: !state.hwState.autohold }, "已切换 AutoHold"));
$("tog-smooth").addEventListener("click", () => sendControl({ smooth: !state.hwState.smooth }, "已切换滤波平滑"));
$("tog-stats").addEventListener("click", () => sendControl({ stats_state: !state.hwState.stats_state }, "已切换硬件统计记录"));
$("tog-rail").addEventListener("click", () => sendControl({ rail: state.hwState.rail === "BOTH" ? "AUTO" : "BOTH" }, "已切换双轨供电"));
$("btn-clear-hw-stats").addEventListener("click", () => sendControl({ stats_clear: true }, "真机统计已清零"));
$("btn-clear-trend").addEventListener("click", () => { state.dmmSeries = []; showToast("曲线已清空", 900); });

$("tog-rel").addEventListener("click", () => {
  if (!state.relActive && typeof state.dmmRawVal === "number") {
    state.relActive = true;
    state.relZero = state.dmmRawVal;
    $("tog-rel").classList.add("on");
    $("hero-rel").classList.remove("hidden");
    showToast(`REL 相对归零: ${fmtSI(state.relZero, state.dmmUnit, 4)}`, 1400);
  } else {
    state.relActive = false;
    state.relZero = 0;
    $("tog-rel").classList.remove("on");
    $("hero-rel").classList.add("hidden");
    showToast("已取消 REL 归零", 1000);
  }
});

$("ctrl-volume").addEventListener("input", (e) => { $("ctrl-volume-val").textContent = `${e.target.value}%`; });
$("ctrl-volume").addEventListener("change", (e) => sendControl({ beep_volume: Number(e.target.value) }, `真机蜂鸣器音量: ${e.target.value}%`));

$("btn-lim-set").addEventListener("click", () => {
  const lo = $("lim-low").value, hi = $("lim-high").value;
  if (!lo && !hi) return showToast("请输入下限或上限值");
  sendControl({ limit_lower: lo || null, limit_upper: hi || null, limit_state: true }, "已写入真机上下限报警");
});
$("btn-lim-clr").addEventListener("click", () => {
  $("lim-low").value = ""; $("lim-high").value = "";
  sendControl({ limit_clear: true }, "已清除报警限值");
});

$("btn-fuse-test").addEventListener("click", async () => {
  await sendControl({ fuse_test: true }, "正在执行真机保险丝自检...");
  setTimeout(async () => {
    const hw = await api("/api/dmm/control", { method: "GET" }).catch(() => null);
    if (hw) showToast(`保险丝检测结果: ${hw.fuse}`, 3500);
  }, 1500);
});

// Physical Meter Page Switch buttons
document.querySelectorAll(".btn-page").forEach((b) => {
  b.addEventListener("click", async () => {
    try {
      const r = await api("/api/page/switch", { method: "POST", body: JSON.stringify({ page: b.dataset.page }) });
      if (r.view) $("dmm-hw-view").textContent = `真机页: ${r.view.split(",")[0]}`;
      showToast(`真机已切至 ${b.textContent}`, 1200);
    } catch (e) { showToast("翻页失败: " + e.message); }
  });
});

// Export DMM CSV
$("btn-export-dmm-csv").addEventListener("click", () => {
  if (!state.dmmSeries.length) return showToast("暂无采样数据可导出");
  const lines = ["timestamp,value_" + (state.dmmUnit || "SI")];
  for (const p of state.dmmSeries) lines.push(`${new Date(p.t * 1000).toISOString()},${p.v}`);
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `dm40_trend_${Date.now()}.csv`;
  a.click();
});

/* ==================== HIGH-FPS SCOPE CONTROLS (INSTANT RESPONSE!) ==================== */
function updateScopeUI(frame) {
  state.scopeFrame = frame;
  $("sm-vpp").textContent = frame.measure.vpp_fmt;
  $("sm-vrms").textContent = frame.measure.vrms_fmt;
  $("sm-vavg").textContent = frame.measure.vavg_fmt;
  $("sm-freq").textContent = frame.measure.freq_fmt;
  $("sm-fft").textContent = frame.fft.peak_fmt;
  $("sm-srate").textContent = fmtSI(frame.sample_rate_hz, "Sa/s", 4);
  $("sm-trig").textContent = frame.trigger_status;

  $("combo-vpp").textContent = frame.measure.vpp_fmt;
  $("combo-vrms").textContent = frame.measure.vrms_fmt;
  $("combo-freq").textContent = frame.measure.freq_fmt;

  // Sync knobs with real hardware state
  $("knob-tdiv-val").textContent = `${fmtSI(frame.timebase_s_div, "s", 3)}/div`;
  $("knob-vdiv-val").textContent = `${fmtSI(frame.v_div, "V", 3)}/div`;
  $("knob-tlev-val").textContent = fmtSI(frame.trigger_level_v, "V", 4);

  document.querySelectorAll("[data-sc-set]").forEach((b) => {
    const [k, v] = b.dataset.scSet.split(":");
    b.classList.toggle("active", String(frame[k]) === v);
  });
}

async function sendScopeConfig(payload) {
  try {
    await api("/api/scope/configure", { method: "POST", body: JSON.stringify(payload) });
  } catch (e) {
    showToast("示波器控制失败: " + e.message);
  }
}

function stepScope(kind, delta) {
  if (!state.scopeFrame) return;
  if (kind === "tdiv") {
    const idx = nearestIdx(TDIV_STEPS, state.scopeFrame.timebase_s_div);
    const next = TDIV_STEPS[Math.max(0, Math.min(TDIV_STEPS.length - 1, idx + delta))];
    sendScopeConfig({ timebase_s_div: next });
  } else if (kind === "vdiv") {
    const idx = nearestIdx(VDIV_STEPS, state.scopeFrame.v_div);
    const next = VDIV_STEPS[Math.max(0, Math.min(VDIV_STEPS.length - 1, idx + delta))];
    sendScopeConfig({ v_div: next });
  }
}

document.querySelectorAll("[data-sc-step]").forEach((b) => {
  b.addEventListener("click", () => {
    const [k, d] = b.dataset.scStep.split(":");
    stepScope(k, Number(d));
  });
});

document.querySelectorAll("[data-sc-set]").forEach((b) => {
  b.addEventListener("click", () => {
    const [k, v] = b.dataset.scSet.split(":");
    sendScopeConfig({ [k]: v });
  });
});

$("btn-scope-stream").addEventListener("click", () => {
  state.scopeStreaming = !state.scopeStreaming;
  $("btn-scope-stream").textContent = state.scopeStreaming ? "采集: 运行中" : "采集: 已暂停";
});
$("btn-scope-run").addEventListener("click", () => sendScopeConfig({ run_state: "RUN" }));
$("btn-scope-stop").addEventListener("click", () => sendScopeConfig({ run_state: "STOP" }));
$("btn-scope-single").addEventListener("click", () => sendScopeConfig({ run_state: "SINGLE" }));
const pressAutoKey = async () => {
  await api("/api/touch/key", { method: "POST", body: JSON.stringify({ key: "AUTO" }) }).catch(() => {});
  showToast("已触发真机 AUTO 自动调节", 1400);
};
$("btn-scope-auto").addEventListener("click", pressAutoKey);
$("btn-combo-auto").addEventListener("click", pressAutoKey);

$("sc-tlev-num").addEventListener("change", (e) => sendScopeConfig({ trigger_level_v: parseFloat(e.target.value) }));
$("btn-tlev-zero").addEventListener("click", () => { $("sc-tlev-num").value = 0; sendScopeConfig({ trigger_level_v: 0 }); });
$("btn-tlev-mid").addEventListener("click", () => {
  const m = state.scopeFrame?.measure;
  if (m && typeof m.vmin_V === "number" && typeof m.vmax_V === "number") {
    const mid = Number(((m.vmin_V + m.vmax_V) / 2).toFixed(4));
    $("sc-tlev-num").value = mid;
    sendScopeConfig({ trigger_level_v: mid });
  }
});
$("sc-offs-num").addEventListener("change", (e) => sendScopeConfig({ offset_v: parseFloat(e.target.value) }));
$("btn-offs-zero").addEventListener("click", () => { $("sc-offs-num").value = 0; sendScopeConfig({ offset_v: 0 }); });

// Mouse wheel zoom & left-margin click trigger on Scope Canvases
function bindScopeCanvasInteraction(cvs, trackHover) {
  let wheelTimer = null;
  cvs.addEventListener("wheel", (ev) => {
    ev.preventDefault();
    if (wheelTimer) return;
    wheelTimer = setTimeout(() => { wheelTimer = null; }, 110);
    const delta = ev.deltaY > 0 ? 1 : -1;
    stepScope(ev.shiftKey ? "vdiv" : "tdiv", delta);
  }, { passive: false });

  if (trackHover) {
    cvs.addEventListener("mousemove", (ev) => {
      const r = cvs.getBoundingClientRect();
      state.scopeHover = { rx: (ev.clientX - r.left) / r.width, ry: (ev.clientY - r.top) / r.height };
    });
    cvs.addEventListener("mouseleave", () => { state.scopeHover = null; $("scope-cursor-readout").textContent = "游标: —"; });
    cvs.addEventListener("click", (ev) => {
      if (!state.scopeFrame) return;
      const r = cvs.getBoundingClientRect();
      const rx = (ev.clientX - r.left) / r.width;
      const ry = (ev.clientY - r.top) / r.height;
      if (rx < 0.12) {
        const vSpan = (state.scopeFrame.v_div || 1) * 8;
        const offset = state.scopeFrame.offset_v || 0;
        const volts = Number(((0.5 - ry) * vSpan - offset).toFixed(4));
        $("sc-tlev-num").value = volts;
        sendScopeConfig({ trigger_level_v: volts });
        showToast(`触发电平 -> ${fmtSI(volts, "V", 3)}`, 1000);
      }
    });
  }
}
bindScopeCanvasInteraction($("scope-canvas"), true);
bindScopeCanvasInteraction($("combo-scope-canvas"), false);

$("btn-scope-hd").addEventListener("click", async () => {
  const btn = $("btn-scope-hd");
  btn.disabled = true; btn.textContent = "⏳ 抓波中...";
  try {
    const res = await api("/api/scope/capture", {
      method: "POST",
      body: JSON.stringify({ source_mode: "record", max_points: 4000, save_plot: true, save_csv: true, compute_fft: true }),
    });
    const c = res.computed;
    $("hd-result-bar").classList.remove("hidden");
    $("hd-result-text").textContent = `已抓取 ${res.points} 点 | Vpp=${c.vpp_fmt} Vrms=${c.vrms_fmt} Vavg=${c.vavg_fmt} 纹波=${c.vac_rms_fmt}`;
    if (res.plot_url) $("hd-png-link").href = res.plot_url;
    if (res.csv_url) $("hd-csv-link").href = res.csv_url;
    showToast("高清 10-bit 波形图与 CSV 已保存！");
  } catch (e) { showToast("抓波失败: " + e.message); }
  finally { btn.disabled = false; btn.textContent = "🎯 抓高清 10-bit (PNG+CSV)"; }
});

$("btn-decode-run").addEventListener("click", async () => {
  try {
    const res = await api("/api/decode", {
      method: "POST",
      body: JSON.stringify({ protocol: $("dec-proto").value, baud: $("dec-baud").value }),
    });
    $("dec-output").textContent =
      `协议: ${res.protocol} | 识别波特率: ${res.detected_rate} | 统计: ${res.counts}\n` +
      (res.frames.length ? res.frames.join("\n") : "(当前波形中未解码到数据帧)");
  } catch (e) { $("dec-output").textContent = "解码失败: " + e.message; }
});

/* ==================== ON-DEMAND LCD TOUCH & FULLSCREEN ==================== */
function bindTouchSurface(stageEl, rippleEl, coordEl) {
  let downPos = null;
  const toXY = (ev) => {
    const r = stageEl.getBoundingClientRect();
    return {
      x: Math.round(Math.max(0, Math.min(1, (ev.clientX - r.left) / r.width)) * 479),
      y: Math.round(Math.max(0, Math.min(1, (ev.clientY - r.top) / r.height)) * 319),
      px: ev.clientX - r.left, py: ev.clientY - r.top,
    };
  };
  stageEl.addEventListener("mousemove", (ev) => { if (coordEl) { const p = toXY(ev); coordEl.textContent = `(${p.x}, ${p.y})`; } });
  stageEl.addEventListener("mousedown", (ev) => { if (ev.button === 0) downPos = { ...toXY(ev), t: performance.now() }; });
  stageEl.addEventListener("mouseup", async (ev) => {
    if (!downPos) return;
    const up = toXY(ev), st = downPos; downPos = null;
    rippleEl.style.left = `${up.px}px`; rippleEl.style.top = `${up.py}px`;
    rippleEl.classList.remove("show"); void rippleEl.offsetWidth; rippleEl.classList.add("show");
    const dist = Math.hypot(up.x - st.x, up.y - st.y);
    try {
      if (dist >= 16) {
        await api("/api/touch/drag", { method: "POST", body: JSON.stringify({ x0: st.x, y0: st.y, x1: up.x, y1: up.y, ms: Math.max(80, Math.min(800, Math.round(performance.now() - st.t))) }) });
      } else {
        await api("/api/touch/tap", { method: "POST", body: JSON.stringify({ x: up.x, y: up.y }) });
      }
    } catch (e) { showToast("触控失败: " + e.message); }
  });
}
bindTouchSurface($("lcd-stage"), $("lcd-ripple"), $("lcd-coord"));
bindTouchSurface($("fs-stage"), $("fs-ripple"), null);

document.querySelectorAll("[data-key]").forEach((b) => {
  b.addEventListener("click", async () => {
    await api("/api/touch/key", { method: "POST", body: JSON.stringify({ key: b.dataset.key, hold_ms: b.dataset.hold ? Number(b.dataset.hold) : null }) }).catch(() => {});
  });
});
document.querySelectorAll("[data-swipe]").forEach((b) => {
  b.addEventListener("click", async () => {
    await api("/api/touch/swipe", { method: "POST", body: JSON.stringify({ direction: b.dataset.swipe, fingers: b.dataset.fingers ? Number(b.dataset.fingers) : 1 }) }).catch(() => {});
  });
});
const snapLcd = async () => {
  try { const r = await api("/api/lcd/snapshot.png", { method: "POST" }); showToast(`截屏已存: ${r.url.split("/").pop()}`); }
  catch (e) { showToast("截屏失败: " + e.message); }
};
$("btn-lcd-snap").addEventListener("click", snapLcd);
$("btn-fs-snap").addEventListener("click", snapLcd);
$("btn-fullscreen-lcd").addEventListener("click", async () => {
  $("fs-modal").classList.remove("hidden");
  await syncLcdBandwidth();
  $("fs-img").src = `/api/lcd/stream?fs=${Date.now()}`;
});
function closeFs() { $("fs-modal").classList.add("hidden"); $("fs-img").removeAttribute("src"); syncLcdBandwidth(); }
$("btn-fs-close").addEventListener("click", closeFs);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("fs-modal").classList.contains("hidden")) closeFs(); });

/* ==================== GENERATOR & POWER METER ==================== */
document.querySelectorAll(".btn-wave").forEach((b) => {
  b.addEventListener("click", () => {
    state.genWave = b.dataset.wave;
    document.querySelectorAll(".btn-wave").forEach((x) => x.classList.toggle("active", x === b));
  });
});
document.querySelectorAll(".chip-preset").forEach((b) => b.addEventListener("click", () => { $("gen-freq").value = b.dataset.gfreq; }));

async function refreshGeneratorStatus() {
  try {
    const g = await api("/api/generator/status");
    state.genWave = g.waveform;
    document.querySelectorAll(".btn-wave").forEach((x) => x.classList.toggle("active", x.dataset.wave === g.waveform));
    $("gen-freq").value = Math.round(g.freq_hz);
    $("gen-vpp").value = g.vpp;
    $("gen-offs").value = g.offset_v;
    $("gen-duty").value = Math.round(g.duty_pct);
    const b = $("gen-state-badge");
    b.className = g.output_on ? "pill pill-ok" : "pill pill-muted";
    b.textContent = g.output_on ? "⚡ 输出已开启 (ON)" : "输出关闭 (OFF)";
  } catch (e) {}
}

async function applyGenerator(outputOn = null) {
  const payload = {
    waveform: state.genWave,
    freq_hz: parseFloat($("gen-freq").value),
    vpp: parseFloat($("gen-vpp").value),
    offset_v: $("gen-offs").value.trim(),
    duty_pct: parseFloat($("gen-duty").value),
  };
  if (outputOn !== null) payload.output_on = outputOn;
  try {
    const g = await api("/api/generator/set", { method: "POST", body: JSON.stringify(payload) });
    const b = $("gen-state-badge");
    b.className = g.output_on ? "pill pill-ok" : "pill pill-muted";
    b.textContent = g.output_on ? "⚡ 输出已开启 (ON)" : "输出关闭 (OFF)";
    showToast(`信号源: ${g.waveform} ${g.freq_hz}Hz ${g.vpp}Vpp [${g.output_on ? "ON" : "OFF"}]`);
  } catch (e) { showToast("信号源设置失败: " + e.message); }
}
$("btn-gen-apply").addEventListener("click", () => applyGenerator(null));
$("btn-gen-on").addEventListener("click", () => applyGenerator(true));
$("btn-gen-off").addEventListener("click", () => applyGenerator(false));

$("btn-pow-read").addEventListener("click", async () => {
  const btn = $("btn-pow-read"); btn.disabled = true;
  try {
    const res = await api("/api/power/read", { method: "POST", body: JSON.stringify({ coupling: $("pow-coup").value }) });
    const p = res.power || {};
    $("pw-P").textContent = p.P_W_fmt ?? String(p.P_W ?? "—");
    $("pw-S").textContent = p.S_VA_fmt ?? String(p.S_VA ?? "—");
    $("pw-Q").textContent = p.Q_var_fmt ?? String(p.Q_var ?? "—");
    $("pw-PF").textContent = typeof p.PF === "number" ? p.PF.toFixed(4) : String(p.PF ?? "—");
    $("pw-Vrms").textContent = p.Vrms_V_fmt ?? String(p.Vrms_V ?? "—");
    $("pw-Irms").textContent = p.Irms_A_fmt ?? String(p.Irms_A ?? "—");
    $("pw-Vdc").textContent = p.Vdc_V_fmt ?? String(p.Vdc_V ?? "—");
    $("pw-Idc").textContent = p.Idc_A_fmt ?? String(p.Idc_A ?? "—");
    $("pw-Freq").textContent = p.Freq_Hz_fmt ?? String(p.Freq_Hz ?? "—");
    $("pw-Wh").textContent = p.Energy_Wh_fmt ?? String(p.Energy_Wh ?? "—");
    $("pw-Time").textContent = p.Elapsed_s_fmt ?? String(p.Elapsed_s ?? "—");
    $("pw-Burden").textContent = p.Burden_V_fmt ?? String(p.Burden_V ?? "—");
  } catch (e) { showToast("读取功率计失败: " + e.message); }
  finally { btn.disabled = false; }
});

/* ==================== AI LOGS & SCPI ==================== */
function updateAiCounter(count) {
  $("ai-count").textContent = count;
  if (count > state.lastAiCount) {
    state.lastAiCount = count;
    const p = $("pill-ai"); p.classList.remove("pulse"); void p.offsetWidth; p.classList.add("pulse");
  }
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function renderLogLine(ev) {
  const cls = !ev.ok ? "tag-err" : ev.caller.startsWith("AI") ? "tag-ai" : ev.caller === "CLI" ? "tag-cli" : ev.caller === "SYSTEM" ? "tag-sys" : "tag-ui";
  const div = document.createElement("div");
  div.className = "log-line";
  div.innerHTML = `<span class="log-time">${ev.time}</span><span class="log-tag ${cls}">[${ev.caller}]</span><span><b>${ev.action}</b> ${escapeHtml(ev.summary)}</span>`;
  return div;
}
async function pollLogs() {
  try {
    const res = await api(`/api/logs?since=${state.lastLogId}`, { headers: { "X-DM40-Caller": "POLL" } });
    updateAiCounter(res.ai_calls || 0);
    const full = $("full-log-box"), mini = $("mini-log-list");
    for (const ev of res.events || []) {
      state.lastLogId = Math.max(state.lastLogId, ev.id);
      full.appendChild(renderLogLine(ev));
      mini.appendChild(renderLogLine(ev));
      while (mini.children.length > 2) mini.removeChild(mini.firstChild);
    }
    if ((res.events || []).length) { full.scrollTop = full.scrollHeight; mini.scrollTop = mini.scrollHeight; }
  } catch (e) {}
}
$("btn-log-clear").addEventListener("click", async () => {
  await api("/api/logs/clear", { method: "POST" }).catch(() => {});
  $("full-log-box").innerHTML = ""; $("mini-log-list").innerHTML = "";
});
$("btn-log-copy").addEventListener("click", () => navigator.clipboard.writeText($("full-log-box").innerText).then(() => showToast("日志已复制")));
$("btn-copy-mcp").addEventListener("click", () => navigator.clipboard.writeText($("mcp-json-pre").innerText).then(() => showToast("MCP JSON 已复制")));

async function sendScpi(cmd) {
  const c = cmd.trim(); if (!c) return;
  state.scpiHistory.unshift(c); state.scpiHistIdx = -1;
  const out = $("scpi-output"), isQ = c.endsWith("?");
  try {
    const res = await api("/api/scpi", { method: "POST", body: JSON.stringify({ command: c, is_query: isQ }) });
    const line = document.createElement("div"); line.className = "log-line";
    line.innerHTML = `<span class="tag-ui">&gt; ${escapeHtml(c)}</span> <span>⇒ <b>${escapeHtml(isQ ? res.reply : "OK")}</b>${res.errors?.length ? " [ERR: " + escapeHtml(res.errors.join("; ")) + "]" : ""}</span>`;
    out.appendChild(line); out.scrollTop = out.scrollHeight;
  } catch (e) {
    const line = document.createElement("div"); line.className = "log-line";
    line.innerHTML = `<span class="tag-err">&gt; ${escapeHtml(c)} !! ${escapeHtml(e.message)}</span>`;
    out.appendChild(line); out.scrollTop = out.scrollHeight;
  }
}
$("btn-scpi-send").addEventListener("click", () => { sendScpi($("scpi-input").value); $("scpi-input").value = ""; });
$("scpi-input").addEventListener("keydown", (e) => {
  if (e.key === "Enter") { sendScpi($("scpi-input").value); $("scpi-input").value = ""; }
  else if (e.key === "ArrowUp" && state.scpiHistory.length) { state.scpiHistIdx = Math.min(state.scpiHistory.length - 1, state.scpiHistIdx + 1); $("scpi-input").value = state.scpiHistory[state.scpiHistIdx]; }
  else if (e.key === "ArrowDown") { state.scpiHistIdx = Math.max(-1, state.scpiHistIdx - 1); $("scpi-input").value = state.scpiHistIdx >= 0 ? state.scpiHistory[state.scpiHistIdx] : ""; }
});
document.querySelectorAll(".chip-scpi").forEach((b) => b.addEventListener("click", () => sendScpi(b.dataset.cmd)));

/* ==================== HIGH-SPEED CHAINED ACQUISITION LOOP (NO LAG!) ==================== */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function acquisitionLoop() {
  let comboTick = 0;
  while (true) {
    if (document.hidden) {
      await sleep(300);
      continue;
    }
    try {
      if (state.activeTab === "scope") {
        if (state.scopeStreaming) {
          const frame = await api("/api/scope/live?fft=1", { headers: { "X-DM40-Caller": "POLL" } });
          updateScopeUI(frame);
          const fps = recordFps(state.scopeFpsTimes);
          $("scope-fps").textContent = `${fps.toFixed(1)} FPS`;
          $("pill-fps").textContent = `${fps.toFixed(1)} FPS`;
          await sleep(4); // Yield 4ms to browser UI events -> ~25-35 FPS silky smooth!
        } else {
          await sleep(250);
        }
      } else if (state.activeTab === "dmm" && state.dmmView === "combo") {
        // Interleave fast scope frames with DMM polls (5:1 ratio -> smooth 20+ FPS waveform + live DMM!)
        const frame = await api("/api/scope/live?fft=0", { headers: { "X-DM40-Caller": "POLL" } });
        updateScopeUI(frame);
        const fps = recordFps(state.scopeFpsTimes);
        $("pill-fps").textContent = `${fps.toFixed(1)} FPS`;
        comboTick++;
        if (comboTick % 5 === 0) {
          const d = await api("/api/dmm/poll", { headers: { "X-DM40-Caller": "POLL" } });
          updateDmmUI(d);
        }
        await sleep(8);
      } else if (state.activeTab === "dmm" && state.dmmView === "native") {
        const d = await api("/api/dmm/poll", { headers: { "X-DM40-Caller": "POLL" } });
        updateDmmUI(d);
        const hz = recordFps(state.fpsTimes);
        $("pill-fps").textContent = `${hz.toFixed(1)} Hz`;
        // Ultra-fast zero-pause polling in Continuity / Diode mode so PC beeper reacts immediately!
        const delayMs = (state.dmmFunc === "CONT" || state.dmmFunc === "DIOD")
          ? 2
          : (state.transport === "bt" ? 18 : 38);
        await sleep(delayMs);
      } else {
        // LCD mirror mode or Gen/AI tab: poll DMM at 3 Hz so USB stays free for LCD / user ops
        const d = await api("/api/dmm/poll", { headers: { "X-DM40-Caller": "POLL" } });
        updateDmmUI(d);
        if (state.dmmView === "lcd" && d.lcd) $("pill-fps").textContent = `LCD ${d.lcd.fps.toFixed(1)} FPS`;
        await sleep(320);
      }
    } catch (e) {
      const conn = $("pill-conn");
      conn.className = "pill pill-danger";
      conn.innerHTML = `<span class="dot"></span>连接中断，重连中...`;
      await sleep(900);
    }
  }
}

setInterval(pollLogs, 1800);
setInterval(() => { if (state.activeTab === "dmm" && state.transport !== "bt") refreshHwState(); }, 10000);

async function refreshMcpSnippet() {
  try {
    const h = await api("/api/health", { method: "GET" });
    if (h.mcp_config && $("mcp-json-pre")) {
      $("mcp-json-pre").textContent = JSON.stringify(h.mcp_config, null, 2);
    }
  } catch (e) {}
}

// Boot
refreshConnectionInfo();
refreshMcpSnippet();
syncLcdBandwidth();
refreshHwState();
pollLogs();
acquisitionLoop();
