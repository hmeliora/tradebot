/**
 * Trade Pro Max — Quantum Terminal 3D · V3.3 PRO
 * Default: Quantum Void 3D (#040711) <-> 1-Click Pure Quantum White (#FFFFFF)
 * Additive Bloom 3D Core + Hologram Pedestal + Tabbed 8-Node AI Mesh + Isolated Tab 06 Manual Sniper
 * Code & identifiers strictly in English; UI copy concise Vietnamese.
 * Security: 100% XSS-safe DOM builders (zero untrusted innerHTML).
 */

const STRATEGIES = {
  funding: {
    key: "funding",
    kind: "arbitrage_funding",
    deck: "arb",
    title: "Phí Funding",
    kineticEyebrow: "⚛ HYPERCORE 3D · DELTA-NEUTRAL",
    kineticSub: "CROSS-VENUE FUNDING HARVESTER · 360°",
    listTitle: "Kèo Phí Funding",
    timeframe: "15m",
  },
  spread: {
    key: "spread",
    kind: "arbitrage_spread",
    deck: "arb",
    title: "Chênh Lệch Sàn",
    kineticEyebrow: "⚛ HYPERCORE 3D · STAT-ARB 5-EX",
    kineticSub: "5-EXCHANGE MICROSTRUCTURE ENGINE · 360°",
    listTitle: "Kèo Chênh Lệch Liên Sàn",
    timeframe: "15m",
  },
  trend: {
    key: "trend",
    kind: "directional_trend",
    deck: "dir",
    title: "Xu Hướng H1+M15",
    kineticEyebrow: "⚛ HYPERCORE 3D · MOMENTUM H1",
    kineticSub: "HTF H1+M15 · BTC-Z · DVOL REGIME",
    timeframe: "15m",
  },
  scalp: {
    key: "scalp",
    kind: "maker_scalp",
    deck: "dir",
    title: "Lướt Sóng M5",
    kineticEyebrow: "⚛ HYPERCORE 3D · HFT SCALP M5",
    kineticSub: "M5 MICRO-VOLATILITY · ATR ≥ 5× FEE",
    timeframe: "5m",
  },
  reversion: {
    key: "reversion",
    kind: "mean_reversion",
    deck: "dir",
    title: "Đảo Chiều M15",
    kineticEyebrow: "⚛ HYPERCORE 3D · MEAN-REVERT",
    kineticSub: "Z-SCORE ELASTICITY · ADX ≤ 20",
    timeframe: "15m",
  },
  sniper: {
    key: "sniper",
    kind: "manual_sniper",
    deck: "sniper",
    title: "⚡ Sniper M1–M5 (Thủ công)",
    kineticEyebrow: "⚛ HYPERCORE 3D · SNIPER MATRIX",
    kineticSub: "Phí theo cấu hình · BINARY GATE 0/1 · CROSS ≤50×",
    listTitle: "Sổ Kèo đủ điểm & A+",
    timeframe: "5m",
  },
};

const AGENT_VI = {
  SCAN: { short: "ARB RADAR", role: "Trục quét chênh lệch 5 sàn" },
  FUND: { short: "YIELD 2σ", role: "Trục độ bền Funding 2-Sigma" },
  MACRO: { short: "DVOL PULSE", role: "Trục xung BTC Z-Score & DVOL" },
  BOOK: { short: "L2 DEPTH", role: "Trục độ sâu sổ lệnh VWAP & OBI" },
  SKEPTIC: { short: "TRAP GUARD", role: "Trục chặn bẫy lệch giá & k-NN" },
  SIZER: { short: "HWM VAULT", role: "Trục khóa vốn HWM 4 tầng & C/S" },
  EXECUTOR: { short: "CLOID CORE", role: "Trục thực thi CLOID & Dead-Man" },
};

const STRATEGY_VI = {
  arbitrage_funding: "Phí Funding",
  arbitrage_spread: "Chênh Lệch",
  directional_trend: "Xu Hướng",
  maker_scalp: "Lướt M5",
  mean_reversion: "Đảo Chiều",
};

function viVote(vote) {
  if (vote === "YES") return "ĐẠT";
  if (vote === "VETO") return "CHẶN";
  if (vote === "CAUTION") return "CHÚ Ý";
  return String(vote || "—");
}

function viVerdict(verdict) {
  if (verdict === "APPROVED") return "DUYỆT";
  if (verdict === "VETOED") return "CHẶN";
  if (verdict === "CAUTION") return "CHÚ Ý";
  return String(verdict || "SẴN SÀNG");
}

function viSeverity(sev) {
  if (sev === "pass") return "ĐẠT";
  if (sev === "red_alert") return "BÁO ĐỎ";
  if (sev === "blocked") return "CHẶN";
  return "CHÚ Ý";
}

function viRegime(reg) {
  const s = String(reg || "").toLowerCase();
  if (s === "trending") return "CÓ SÓNG";
  if (s === "ranging") return "ĐI NGANG";
  if (s === "high_volatility") return "BIẾN ĐỘNG";
  return "ÊM";
}

function viBias(bias) {
  const s = String(bias || "").toLowerCase();
  if (s === "bullish") return "TĂNG";
  if (s === "bearish") return "GIẢM";
  return "NGANG";
}

function viSide(side) {
  const s = String(side || "").toLowerCase();
  if (s === "long") return "MUA";
  if (s === "short") return "BÁN";
  return "2 CHIỀU";
}

function viMarket(mtype) {
  return String(mtype || "").toLowerCase() === "spot" ? "Spot" : "Fut";
}

function viSource(src) {
  if (src === "private_api") return "API riêng";
  if (src === "public_api") return "API sàn";
  if (src === "floor_enforced") return "Khóa sàn MEXC";
  return "Cấu hình";
}

const AGENT_VI_SNIPER = {
  SCAN: { short: "LIQ VECTOR", role: "Trục quét thanh khoản SFP & Flush (#1, #2)" },
  MACRO: { short: "VOL COIL", role: "Trục nén biến động Squeeze · ORB · BTC (#5–#7)" },
  FUND: { short: "VOL COIL", role: "Trục nén biến động Squeeze · ORB · BTC (#5–#7)" },
  BOOK: { short: "DELTA FLOW", role: "Trục dòng tiền khớp thật CVD & OBI" },
  SKEPTIC: { short: "SENTINEL", role: "Trục phòng thủ Tin Mỹ CPI/FOMC & Trend Day" },
  SIZER: { short: "MARGIN GUARD", role: "Trục sizing Cross 50× theo mức lỗ tại Hard SL" },
  EXECUTOR: { short: "EXEC CORE", role: "Trục phán quyết A+ & báo tín hiệu" },
};

const AGENT_VI_DIR = {
  SCAN: { short: "TREND AXIS", role: "Trục tín hiệu nến đóng V2" },
  MACRO: { short: "BTC PULSE", role: "Trục xung BTC Z-Score · DVOL · CB" },
  FUND: { short: "BTC PULSE", role: "Trục xung BTC Z-Score · DVOL · CB" },
  BOOK: { short: "L2 FLOW", role: "Trục thanh khoản sổ lệnh L2 & OBI" },
  SKEPTIC: { short: "SENTINEL", role: "Trục phòng thủ tin tức & ADX/Vol" },
  SIZER: { short: "RISK VAULT", role: "Trục vốn 1% · BE 1.2R · Trail 1.8R" },
  EXECUTOR: { short: "MAKER CORE", role: "Trục thực thi Limit Maker / Tele" },
};

function agentShort(name) {
  const deck = state && STRATEGIES[state.strategy] ? STRATEGIES[state.strategy].deck : "arb";
  if (deck === "sniper" && AGENT_VI_SNIPER[name]) return AGENT_VI_SNIPER[name].short;
  if (deck === "dir" && AGENT_VI_DIR[name]) return AGENT_VI_DIR[name].short;
  return (AGENT_VI[name] && AGENT_VI[name].short) || name;
}

const state = {
  strategy: "funding",
  theme: "dark", // Quantum Void 3D (#040711) default per V3.3 Quantum Terminal
  lowGpuMode: localStorage.getItem("tpm_low_gpu") === "1",
  showIndicators: localStorage.getItem("tpm_show_ind") === "1", // Default OFF for maximum lightness; 1-click toggle anytime
  showOrderflow: localStorage.getItem("tpm_show_of") !== "0", // Default ON: lightweight live CVD + L2 Walls + 28-pair Whale Tape
  orderflowTimer: null,
  orderflowFetchSeq: 0,
  orderflowTapeScope: localStorage.getItem("tpm_of_scope") === "symbol" ? "symbol" : "all",
  orderflowTapeHistory: false,
  orderflowHistoryEvents: [],
  orderflowHistoryLoadedKey: "",
  orderflowHistoryRequestedKey: "",
  orderflowHistoryFetchSeq: 0,
  latestOrderflow: null,
  tvIndSeries: null,
  tvLevelLines: [],
  effectsSleeping: false, // Auto-Presence: true when tab hidden, blurred 15s, or idle 45s -> 0 FPS!
  windowFocused: true,
  lastUserActivityAt: Date.now(),
  signalModal: {
    open: false,
    standalone: false,
    sig: null,
    tf: "5m",
    chart: null,
    candleSeries: null,
    indSeries: null,
    priceLines: [],
    candles: [],
    tickTimer: null,
    fetchSeq: 0,
    lastMexcTickAt: 0,
  },
  reportModal: {
    open: false,
    standalone: false,
    days: 0,
    loading: false,
    data: null,
  },
  inspector: {
    enabled: true, // Default ON: bot autonomously inspects 1 pair end-to-end before switching to the next
    busy: false,
    runToken: 0,
    pauseUntil: 0,
    aPlusLockUntil: 0,
    cursor: 0,
    queue: [],
    currentSymbol: null,
    currentTf: "5m",
    currentPhase: "",
    timerId: null,
    priceLines: [],
  },
  aiOverlayEnabled: true,
  focusedAgent: null,
  arbChartMode: "candles",
  dirChartMode: "candles",
  selectedNotional: 500,
  selectedOppId: null,
  selectedSniperId: null,
  journalTab: "waiting",
  opportunities: [],
  council: null,
  positions: [],
  pendingOrders: [],
  posTab: "open", // 'open' | 'pending'
  qoSide: "LONG",
  riskState: null,
  riskLimits: null,
  readiness: null,
  health: null,
  learning: null,
  universe: null,
  macro: null,
  sniper: null,
  aiPulse: null,
  liveFeedOffline: false,
  dirScan: null,
  backtestReport: null,
  candlesData: null,
  lastLiveTickAt: 0,
  lastTickPrice: 0,
  liveTickInFlight: false,
  candleFetchSeq: 0,
  liveScanNote: "",
  sniperScanLog: [],
  replay: {
    active: false,
    autoBotMode: false,
    playing: false,
    paceMs: 900, // Realistic slow candle-close pacing: 2000ms (Chậm) | 900ms (Vừa) | 350ms (Nhanh)
    zeroFeeWeb: false,
    index: 0,
    subStep: 2,
    timer: null,
    realizedPnl: 0,
    openTrade: null, // Manual replay trade
    botCandles: [],
    botTrades: [],
    botMetrics: null,
    botDays: 1,
    botTotalBars: 0,
    botCapital: 10000,
    botStrategyKind: "directional_trend",
    botSymbol: "BTC/USDT",
    lastEventKey: "",
    priceLines: [],
    activeLineTradeId: null,
  },
  tvChart: null,
  tvCandleSeries: null,
  tvEquitySeries: null,
  ws: null,
  apiToken: (() => {
    const saved = localStorage.getItem("tpm_api_token") || "";
    return saved === "change-me-local-dev-token" ? "" : saved;
  })(),
};

function hasAdwinAlert(lrn) {
  const v = lrn && lrn.adwin_retrain_recommended;
  if (!v) return false;
  if (typeof v === "object") return Object.values(v).some(Boolean);
  return Boolean(v);
}

const $ = (id) => document.getElementById(id);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function clear(node) {
  while (node && node.firstChild) node.removeChild(node.firstChild);
}

function fmtUsd(val, digits = 2) {
  const n = Number(val || 0);
  const abs = Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  return n < 0 ? `-$${abs}` : `$${abs}`;
}

function fmtSignedUsd(val) {
  const n = Number(val || 0);
  return `${n >= 0 ? "+" : "-"}$${Math.abs(n).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  })}`;
}

function fmtPx(val) {
  const n = Number(val || 0);
  if (n === 0) return "0";
  const abs = Math.abs(n);
  if (abs >= 1000) return n.toLocaleString("en-US", { maximumFractionDigits: 2 });
  if (abs >= 1) return n.toFixed(4);
  if (abs < 0.001) return n.toFixed(8);
  return n.toFixed(6);
}

let toastTimer = null;
function showToast(msg) {
  const banner = $("toast-banner");
  if (!banner) return;
  banner.textContent = msg;
  banner.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => banner.classList.add("hidden"), 4000);
}

async function apiFetch(path, options = {}) {
  const headers = { "Content-Type": "application/json", ...(options.headers || {}) };
  if (options.auth && state.apiToken) headers["X-API-Token"] = state.apiToken;
  const resp = await fetch(path, { credentials: "same-origin", cache: "no-store", ...options, headers });
  const data = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    if (resp.status === 401 && options.auth) {
      setDrawerOpen(true);
      setTimeout(() => {
        const inp = $("input-api-token");
        if (inp) {
          inp.focus();
          inp.select();
        }
      }, 80);
      throw new Error("🔒 Cần nhập Mã Bảo Mật API (DASHBOARD_API_TOKEN trong file .env) ở Cài Đặt mục 5!");
    }
    throw new Error(data.detail || `Lỗi ${resp.status}`);
  }
  return data;
}

// ============================================================================
// AUTO BOT HISTORICAL REPLAY + 3-SUBSTEP MANUAL REPLAY (100% REAL CANDLES)
// ============================================================================
function _replayPaceLabel(ms) {
  if (ms >= 1800) return "Chậm 2.0s";
  if (ms >= 700) return "Vừa 0.9s";
  return "Nhanh 0.35s";
}

function _replayIntervalMs() {
  return Math.max(250, Number(state.replay.paceMs || 900));
}

const VN_OFFSET_MS = 7 * 3600 * 1000;

function _vnDateFromMs(ms) {
  return new Date(Number(ms) + VN_OFFSET_MS);
}

function fmtVnClock(input = null) {
  let ms = Date.now();
  if (typeof input === "number" && Number.isFinite(input)) {
    ms = input > 1e12 ? input : input * 1000;
  } else if (typeof input === "string" && input.trim()) {
    const parsed = Date.parse(input);
    if (Number.isFinite(parsed)) ms = parsed;
  }
  const d = _vnDateFromMs(ms);
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`;
}

function fmtVnDateTime(epochSec) {
  if (!epochSec) return "—";
  const d = _vnDateFromMs(Number(epochSec) * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${pad(d.getUTCDate())}/${pad(d.getUTCMonth() + 1)} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}

function fmtVnTickMark(epochSec, tickMarkType) {
  if (!epochSec) return "";
  const d = _vnDateFromMs(Number(epochSec) * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  // TickMarkType: 0=Year, 1=Month, 2=DayOfMonth, 3=Time, 4=TimeWithSeconds
  if (tickMarkType <= 2) {
    return `${pad(d.getUTCDate())}/${pad(d.getUTCMonth() + 1)}`;
  }
  return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
}

function _fmtReplayTs(epochSec) {
  if (!epochSec) return "—";
  const d = _vnDateFromMs(Number(epochSec) * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())} VN`;
}

function _viExitReason(reason) {
  if (reason === "take_profit") return "CHỐT TP";
  if (reason === "breakeven_stop") return "HÒA VỐN";
  if (reason === "trailing_stop") return "TRAILING LÃI";
  if (reason === "stop_loss") return "CẮT SL";
  if (reason === "time_exit") return "HẾT GIỜ";
  return String(reason || "ĐÓNG");
}

function clearReplayPriceLines() {
  if (state.tvCandleSeries && typeof state.tvCandleSeries.removePriceLine === "function") {
    for (const ln of state.replay.priceLines) {
      try { state.tvCandleSeries.removePriceLine(ln); } catch (_) { }
    }
  }
  state.replay.priceLines = [];
  state.replay.activeLineTradeId = null;
}

function syncReplayActiveTradeLines(activeEntry) {
  const rp = state.replay;
  if (!state.tvCandleSeries || typeof state.tvCandleSeries.createPriceLine !== "function") return;
  const targetId = activeEntry ? activeEntry.trade_id : null;
  if (rp.activeLineTradeId === targetId) return;

  clearReplayPriceLines();
  if (!activeEntry) return;

  const isLong = activeEntry.side === "long";
  const sideTxt = isLong ? "MUA" : "BÁN";
  const entryPx = Number(activeEntry.entry_price || 0);
  const tpPx = Number(activeEntry.take_profit || 0);
  const slPx = Number(activeEntry.stop_loss || 0);

  if (entryPx > 0) {
    rp.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: entryPx,
        color: "#38BDF8",
        lineWidth: 2,
        lineStyle: 0,
        axisLabelVisible: true,
        title: `VÀO ${sideTxt} #${activeEntry.trade_id}`,
      })
    );
  }
  if (tpPx > 0) {
    rp.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: tpPx,
        color: "#34D399",
        lineWidth: 2,
        lineStyle: 2,
        axisLabelVisible: true,
        title: `TP #${activeEntry.trade_id}`,
      })
    );
  }
  if (slPx > 0) {
    rp.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: slPx,
        color: "#FB7185",
        lineWidth: 2,
        lineStyle: 2,
        axisLabelVisible: true,
        title: `SL #${activeEntry.trade_id}`,
      })
    );
  }
  rp.activeLineTradeId = targetId;
}

// ============================================================================
// AUTONOMOUS LIVE INSPECTOR (SEQUENTIAL PER-PAIR CHECK -> NEXT PAIR, ZERO 1s FLICKER)
// ============================================================================
const SNIPER_SETUP_EXPLAIN = {
  SWING_RETEST: {name:"Kiểm định lại swing",why:"Giá phá đỉnh hoặc đáy đã xác nhận, quay lại thử và giữ được mức vừa phá với volume tăng."},
  EQUAL_LEVEL_FAKEOUT: {name:"Quét đỉnh đáy ngang",why:"Râu nến vượt hai cực trị gần nhau rồi đóng lại bên trong với volume tăng."},
  VWAP_BAND_REVERSION: {name:"Hồi về VWAP",why:"Trong vùng đi ngang, giá rút qua biên hai độ lệch chuẩn và đóng trở lại bên trong."},
  BTC_RELATIVE_BREAK: {name:"Phá biên so với BTC",why:"Giá phá biên theo xu hướng với chênh lệch lợi suất cùng hướng ở cả 5, 15 và 60 phút."},
  MICRO_FLAG: {
    name: "Phá cờ thuận xu hướng",
    why: "Sau nhịp mạnh, giá tích lũy hẹp với khối lượng giảm rồi đóng nến phá cờ theo hướng M5.",
  },
  COMPRESSION_FAKEOUT: {
    name: "Quét giả biên nén",
    why: "Giá xuyên một biên vùng nén rồi rút râu và đóng lại trong vùng.",
  },
  SFP_LIQUIDITY_SWEEP: {
    name: "Quét Râu Thanh Khoản (SFP)",
    why: "Giá đâm xuyên đáy/đỉnh gần nhất để quét Stop-Loss đám đông rồi đóng nến rút chân mạnh ngược lại — bẫy thanh khoản đảo chiều nhanh.",
  },
  VWAP_EMA9_PULLBACK: {
    name: "Kéo Hồi VWAP / EMA9",
    why: "Xu hướng M15 rõ ràng, giá hồi nhẹ về vùng giá trị VWAP/EMA9 rồi đóng nến bật lại thuận sóng lớn.",
  },
  MICRO_FLUSH_RECLAIM: {
    name: "Xả Hoảng Loạn & Thu Hồi M1",
    why: "Cây nến M1 giật/xả mạnh bất thường kèm Volume lớn rồi cây kế tiếp nuốt lại ≥50% thân nến cùng sổ lệnh đảo chiều.",
  },
  FUNDING_COUNTDOWN_REBOUND: {
    name: "Đảo Chiều Đếm Ngược Funding",
    why: "Quanh mốc trả phí Funding (07h/15h/23h VN), bên trả phí cao bị ép chốt lệnh tạo lực bật ngược ngắn hạn.",
  },
  VOLATILITY_SQUEEZE_BREAKOUT: {
    name: "Nén Lò Xo Phá Biên (Squeeze)",
    why: "Bollinger bị nén chặt bên trong Keltner nhiều nến liên tiếp rồi phá biên dứt khoát kèm Volume bùng nổ ≥1.8×.",
  },
  SESSION_ORB_BREAKOUT: {
    name: "Phá Biên Mở Phiên Âu / Mỹ (ORB)",
    why: "Giá phá vỡ dứt khoát biên độ 15 phút đầu phiên London (15h VN) hoặc New York (20h30 VN) có dòng tiền xác nhận.",
  },
  BTC_LEADER_ALT_LAGGARD: {
    name: "BTC Dẫn Sóng → Altcoin Chạy Bù",
    why: "BTC vừa bứt phá mạnh kèm Volume lớn, trong khi cặp Altcoin này chạy trễ nhịp nên ăn cú chạy bù thuận sóng lớn (2–10p).",
  },
  CVD_ABSORPTION_REVERSAL: {
    name: "Cá Mập Hấp Thụ CVD Khớp Thật",
    why: "Giá quét râu tạo cực trị mới nhưng lực mua/bán chủ động khớp thật (CVD 60s) đảo chiều hấp thụ sạch — chống lệnh kê ảo.",
  },
  VWAP_STRUCTURE_BREAKOUT: {
    name: "Phá Cấu Trúc VWAP + EMA21 (Đầu Sóng 24/7)",
    why: "Nến M3/M5 thân đặc ≥55%, Volume ≥1.6× và ADX ≥20 phá vỡ đồng thời VWAP + EMA9/21 + đáy/đỉnh 10 nến (khóa chống đu ≤0.85%).",
  },
  BREAK_AND_RETEST_FLIP: {
    name: "Phá Cản & Test Lại Đổi Vai S/R (24/7)",
    why: "Sau khi phá vỡ vùng cản mạnh bằng Volume lớn, giá quay lại test đúng mốc đổi vai S/R rồi rút chân bật thuận chiều — an toàn hơn đuổi breakout.",
  },
  FVG_VWAP_MITIGATION: {
    name: "Lấp Khoảng Trống FVG Hội Tụ VWAP (ICT)",
    why: "Nến xung lực để lại khoảng trống giá 3 nến (Fair Value Gap) thuận VWAP & M15, giá hồi lấp 50% FVG rồi bật lại kèm dòng tiền đỡ — tối ưu vào Limit.",
  },
  VALUE_AREA_FAILED_AUCTION: {
    name: "Phá Giả Biên Volume Profile VAH/VAL → POC",
    why: "Giá đâm vượt biên VAH/VAL của vùng giá trị 2h rồi tụt ngược vào trong kèm phân kỳ CVD/OBI (Failed Auction) — đánh hồi thẳng về nam châm POC.",
  },
  OI_TRAPPED_SQUEEZE_CASCADE: {
    name: "Bẫy Đòn Bẩy ΔOI & Ép Cắt Lỗ Dây Chuyền",
    why: "Giá quét đáy/đỉnh 10 nến kèm biến động ΔOI 5p cực đoan (nhốt đội FOMO hoặc quét thanh lý hàng loạt) và CVD đảo pha — ép cắt lỗ chạy nhanh 3–10 phút.",
  },
  WHALE_WALL_BOUNCE: {
    name: "Tường Cá Mập L2 Đỡ Giá (Chống Spoof)",
    why: "Giá tiếp cận vùng tường thanh khoản L2 thật (Bid/Ask Wall sâu đã được xác nhận bởi CVD khớp thật chống kê ảo) rồi bật nảy gọn với SL đặt ngay sau tường.",
  },
  STAT_BTC_ZSCORE_SNAPBACK: {
    name: "Hồi Quy Thống Kê BTC Z-Score (Chống Dao Rơi)",
    why: "Altcoin bị kéo lệch quá mức so với BTC (Z-Score cực trị) nhưng nến đã ổn định ngừng rơi & CVD bắt đầu gom lại — ăn nhịp đàn hồi thống kê về trung bình.",
  },
  DUAL_RSI_CVD_DIVERGENCE: {
    name: "Phân Kỳ Kép RSI + CVD Khớp Thật",
    why: "Giá tạo đáy/đỉnh mới nhưng đồng thời cả động lượng RSI lẫn dòng tiền khớp thật CVD đều tạo phân kỳ ngược chiều — xác suất đảo chiều ngắn hạn cao.",
  },
  NEWS_REACTION_BREAKOUT: {
    name: "Phản Ứng Tin Tức + Phá Biên M1",
    why: "Chỉ xét headline mới hoặc tin vĩ mô vừa công bố; nến M1 phải phá biên 5 nến với volume bùng nổ và OBI/CVD xác nhận cùng hướng.",
  },
};

function explainSniperSetup(setupName) {
  const key = String(setupName || "").toUpperCase().trim();
  return SNIPER_SETUP_EXPLAIN[key] || {
    name: setupName || "Sniper M1–M5",
    why: "Hội tụ cấu trúc nến đóng, sổ lệnh L2 và dòng tiền khớp thật trên khung ngắn M1/M3/M5.",
  };
}

function entryCancelled(sig) {
  return sig.entry_review?.invalid && !(sig.forward?.touch < sig.entry_review.end);
}

function entryClock(until) {
  const seconds = Math.ceil((until - Date.now()) / 1000);
  if (seconds <= 0) return "Chờ xác nhận nến cuối";
  return "Chờ Entry · " + String(Math.floor(seconds/60)).padStart(2,"0") + ":" +
    String(seconds%60).padStart(2,"0");
}

function entryPill(node, outcome) {
  node.textContent = outcome.text;
  node.className = "lux-pill mono " + outcome.cls;
  if (outcome.until) node.dataset.entryUntil = outcome.until;
  else delete node.dataset.entryUntil;
  return node;
}

setInterval(() => {
  if (document.hidden) return;
  document.querySelectorAll("[data-entry-until]").forEach(node => {
    node.textContent = entryClock(Number(node.dataset.entryUntil));
  });
}, 1000);

function signalOutcome(sig) {
  if (sig.analysis_only || sig.outcome_status === "SIGNAL_ONLY") {
    const warn = text => ({text,cls:"pill-warn"});
    const veto = text => ({text,cls:"pill-veto"});
    const pass = text => ({text,cls:"pill-pass"});
    if (sig.delivery === "PRE_SEND_REJECTED") return veto("Loại trước khi gửi");
    if (entryCancelled(sig)) return veto("Hủy Entry · " + sig.entry_review.score + "đ");
    const r = sig.forward;
    switch (r?.status) {
      case "TP": return pass("Đạt TP1");
      case "SL": return veto("Chạm SL");
      case "TIME": return warn("Time-Exit");
      case "TRACKING": return pass(r.beyond ? "Đạt Entry vượt vùng · Theo dõi TP/SL" : "Đã chạm Entry · Đang theo dõi");
      case "CANCELLED": return veto(r.reason === "STOP_BEFORE_ENTRY" ? "Hủy · SL trước Entry" : "Hủy Entry");
      case "NO_TOUCH": return warn(r.crossed ? "Hết hạn · Vượt vùng chưa xác nhận" : "Bỏ lỡ Entry");
      case "AMBIGUOUS": return warn("Không rõ thứ tự chạm");
      case "GAP": return warn("Mất luồng MEXC · Đang đối chiếu nến");
    }
    if (r?.source && r.status === "PENDING") {
      if (Date.now() >= (sig.created_epoch+sig.ttl_seconds)*1000) return warn("Hết hạn · Đối chiếu MEXC");
      const reasons = {QUOTE:"Chờ Bid/Ask MEXC",SPREAD:"Spread rộng",STOP_DISTANCE:"Quá gần SL",CANDLE:"Chờ rà nến",ADVERSE:"Nến ngược mạnh"};
      if (r.wait_reason) return warn("Vượt vùng · " + (reasons[r.wait_reason] || "Đang rà soát"));
      if (r.quote && Date.now()/1000-r.quote.at < 4) return warn((sig.side==="SHORT"?"Bid":"Ask")+" đạt giá · Chờ giao dịch");
      if (r.zone) return warn("Đã vào vùng · Chờ giá Entry");
    }
    if (sig.delivery === "UNKNOWN") return warn("Chưa xác nhận gửi");
    if (sig.delivery === "RATE_LIMITED") return warn("Giới hạn gửi");
    if (sig.delivery === "FAILED") return veto("Gửi thất bại");
    const until = Date.parse(sig.created_at) + Number(sig.ttl_seconds || 120)*1000;
    if (!Number.isFinite(until)) return warn("Thiếu giờ tạo");
    if (!r && Date.now() >= until) return warn("Phiếu cũ · Chưa có kết quả");
    if (Date.now() >= until+240000) return warn("Chờ dữ liệu MEXC");
    return {...warn(entryClock(until)), until};
  }
  if (sig.outcome_status !== "CLOSED") return viSniperOutcome(sig.outcome_status, sig.realized_r);
  const reason = {TIME_EXIT:"Hết giờ",SL:"Cắt lỗ",TP1:"Chốt TP1",TP2:"Chốt TP2",LIQ:"Thanh lý"}[sig.exit_reason] || sig.exit_reason || "Đã đóng";
  const gap = sig.post_fill_gap || sig.funding_gap;
  const pnl = Number.isFinite(sig.net_usdt) ? " · " + sig.net_usdt.toFixed(2) + " USDT" : "";
  return {text:"Đã đóng · " + reason + pnl + (gap ? " · Thiếu dữ liệu" : ""),
          cls:gap ? "pill-warn" : sig.net_usdt > 0 ? "pill-pass" : "pill-veto"};
}

function renderCorrelation(host, sig) {
  const corr = sig.correlation;
  if (!corr?.btc && !corr?.peers?.length) return;
  const box = el("div", "lr-meta");
  box.append(el("strong", "", "Tương quan M1 · 60 phút"));
  for (const item of [...(corr.peers || []), corr.btc].filter(Boolean)) {
    box.append(el("div", item.warning ? "warn" : "", item.label));
  }
  box.append(el("div", "muted", "Phiếu cách nhau ≤ 5 phút · Tối thiểu 30 mẫu · |r| từ 0,40 là vừa, từ 0,70 là mạnh"));
  host.append(box);
}

function addLabel(sig) {
  return ({LOSS:"Bồi khi lỗ",PROFIT:"Bồi khi lãi"})[sig.add_mode] || "Phiếu bồi";
}

function renderPaperFill(host,sig) {
  if (sig.delivery_reason && sig.delivery==="PRE_SEND_REJECTED")
    host.append(el("div","v9-warning",viSniperCode(sig.delivery_reason)));
  if (sig.parent_id) host.append(el("div","lr-meta mono",addLabel(sig)+" · Entry gốc "+fmtPx(sig.parent_entry)+(Number.isFinite(sig.parent_net_pct)?" · Gốc khi phát "+sig.parent_net_pct+"% sau phí":"")+" · Đánh giá riêng"));
  if (sig.opposite?.length) host.append(el("div","lr-meta mono","Khi phát có phiếu đối hướng · Hai kịch bản độc lập"));
  const stopCtx=sig.stop_context;
  if (stopCtx?.level!=null) {
    const box=el("div","lr-meta mono");
    box.append(el("strong","","Cấu trúc MEXC · "+(sig.side==="LONG"?"Đáy ":"Đỉnh ")+fmtPx(stopCtx.level)+
      (stopCtx.cluster?" · Cụm thanh khoản":"")+(stopCtx.sweep?" · Đã quét":"")));
    box.append(el("div",stopCtx.tight?"warn":"","ATR14 "+fmtPx(stopCtx.atr)+" · Đệm SL "+stopCtx.clearance+" ATR"+
      (stopCtx.tight?" · Chưa đủ 0,25 ATR":"")));
    box.append(el("div","muted","Mốc cấu trúc có đệm 0,25 ATR · "+fmtPx(stopCtx.reference)+" · Chỉ đối chiếu"));
    host.append(box);
  }
  if (sig.forward?.status==="SL" && sig.forward.post_sl) {
    const box=el("div","lr-meta mono");
    box.append(el("strong","","Sau SL · Nến MEXC trọn phút · Giữ kết quả SL"));
    for (const [n,r] of Object.entries(sig.forward.post_sl)) {
      const label=r.gap?"Thiếu dữ liệu":(r.tp?"Chạm TP":r.flat?"Hòa sau phí":r.entry?"Về Entry":"Chưa về Entry")+" · Vượt SL tối đa "+r.excess+"%";
      box.append(el("div","",n+" phút · "+label));
      if (r.before_return) {
        const [lo,hi]=r.before_return;
        box.append(el("div","muted","Vượt SL trước khi về Entry · "+(lo===hi?lo+"%":lo+"–"+hi+"% (chưa rõ thứ tự trong nến)")));
      }
    }
    host.append(box);
  }
  const check = sig.candle_check;
  const review = sig.entry_review;
  if (sig.session_trends) {
    const box = el("div","lr-meta mono");
    box.append(el("strong","","Xu hướng trước tín hiệu · Binance · Nến đã đóng"));
    const cells = ["M1","M3","M5"].map(tf => {
      const v = sig.session_trends[tf]?.["6"];
      return tf + " " + (v ? ({UP:"↗ Tăng",DOWN:"↘ Giảm",RANGE:"↔ Ngang"}[v.direction] + " " + (v.change>0?"+":"") + v.change+"%") : "—");
    });
    box.append(el("div","","6 giờ · "+cells.join(" · ")));
    box.append(el("div","muted","Chỉ dùng làm bối cảnh · — thiếu nến liên tục"));
    host.append(box);
  }
  if (sig.shadow) {
    const p = sig.shadow.parts;
    host.append(el("div","lr-meta mono",`Điểm thử ${sig.shadow.score}/100 · Cấu trúc ${p.structure}/20 · Entry ${p.entry}/20 · Nến ${p.candle}/15 · Dòng tiền ${p.flow}/15 · BTC ${p.btc}/10 · Thanh khoản ${p.liquidity}/10 · R:R ${p.reward}/10`));
  }
  if (sig.forward?.source) host.append(el("div","lr-meta mono",(sig.forward.source==="MEXC_M1_RECOVERED"?"Khôi phục bằng nến MEXC":"Giao dịch MEXC") +
      (sig.forward.zone ? " · Vào vùng lúc " + fmtVnClock(sig.forward.zone) + " VN" : " · Chưa ghi nhận vào vùng")));
  if (sig.forward?.crossed) host.append(el("div","lr-meta mono","Vượt vùng lúc "+fmtVnClock(sig.forward.crossed)+" VN · "+(sig.forward.beyond ? "Đã kiểm tra Bid/Ask, nến và SL" : "Không giả định khớp khi giá nhảy qua vùng")));
  if (sig.forward?.observed_price) host.append(el("div","lr-meta mono","Giao dịch quan sát "+fmtPx(sig.forward.observed_price)+" · Entry tham chiếu "+fmtPx(sig.entry_price)));
  if (sig.forward && sig.forward.status !== "PENDING") {
    const r=sig.forward;
    const status={CANCELLED:"Hủy trước Entry",TRACKING:"Đang theo dõi TP/SL",TP:"Chạm TP trước",SL:"Chạm SL trước",TIME:"Hết giờ",GAP:"Mất luồng · Đang đối chiếu MEXC",AMBIGUOUS:"Không rõ thứ tự",NO_TOUCH:"Chưa chạm Entry"}[r.status];
    const touch = r.touch ? " · Chạm Entry " + fmtVnClock(r.touch) + " VN" : "";
    const end = r.end || r.deadline;
    const timing = end ? (r.end ? " · Kết thúc " : " · Theo dõi tới ") + fmtVnClock(end) + " VN" : "";
    host.append(el("div","lr-meta mono",(entryCancelled(sig) ? "Giả định sau hủy · " : "Quan sát MEXC · ")+status+
      (r.source==="MEXC_M1_RECOVERED" ? " · Phục hồi bằng nến M1" : "")+
      (r.estimated ? " · giá Time Exit ước tính" : "")+touch+timing+
      (r.net!=null?" · Sau phí "+r.net+"% · MFE "+Number(r.mfe).toFixed(3)+"% · MAE "+Number(r.mae).toFixed(3)+"%":"")));
  }
  if (check) host.append(el("div", "lr-meta mono", "Nến lúc phát · " + check.label + " · Trừ thêm " + check.extra + "đ"));
  if (review) {
    const box = el("div", "lr-meta mono " + (review.invalid ? "neg" : "warn"));
    box.append(el("strong", "", "Rà soát Entry · " + sig.confluence_score + " → " + review.score + "đ · Ngưỡng " + review.threshold));
    box.append(el("div", "", fmtVnClock(new Date(review.end*1000).toISOString()) + " VN · " + review.latest.label));
    if (review.worst) box.append(el("div", "", "Mức trừ lớn nhất · " + review.worst.label + " · −" + review.debit + "đ"));
    host.append(box);
  }
  renderCorrelation(host, sig);
  if (sig.paper_reason) host.appendChild(el("div","v9-warning",viSniperCode(sig.paper_reason)));
  if (!sig.filled_at) return;
  const stamp = ts => new Date(ts*1000).toLocaleString("vi-VN",{timeZone:"Asia/Ho_Chi_Minh"});
  host.appendChild(el("div","lr-meta mono","Khớp mô phỏng " + fmtPx(sig.fill_price) + " · " + stamp(sig.filled_at)));
  if (sig.resolved_at) host.appendChild(el("div","lr-meta mono","Đóng " + fmtPx(sig.exit_price) + " · " + stamp(sig.resolved_at)));
  if (sig.post_fill_gap || sig.funding_gap) {
    const missing = [sig.post_fill_gap && "giá sau khớp",sig.funding_gap && "phí funding"].filter(Boolean);
    host.appendChild(el("div","v9-warning","Thiếu " + missing.join(" và ") + " · PnL tạm tính, loại khỏi tỷ lệ thắng."));
  }
}

function viSniperOutcome(status, realizedR) {
  const st = String(status || "").toUpperCase();
  const rTxt = realizedR != null && Number.isFinite(Number(realizedR))
    ? ` (${Number(realizedR) >= 0 ? "+" : ""}${Number(realizedR).toFixed(2)}R)`
    : "";
  if (st === "CLOSED") return { text: "Mô phỏng đã đóng" + rTxt, cls: Number(realizedR) > 0 ? "pill-pass" : "pill-veto" };
  const lifecycle = {SIGNAL_EXPIRED:"Phiếu đã hết thời gian vào", SIGNAL_TOO_LATE:"Trễ hạn nến (bản cũ)", RATE_LIMITED:"Chạm giới hạn đã cấu hình", FAILED:"Gửi thất bại", UNKNOWN:"Chưa rõ đã gửi", NOT_SENT:"Chưa gửi", SENT:"Đã gửi · chờ giá", APPROVED:"Đã duyệt", ENTRY_AVAILABLE:"Có giá vào",
    SIMULATED_FILLED:"Đã khớp mô phỏng", REJECTED:"Bị chặn", MISSED_ENTRY:"Lỡ giá vào", INVALIDATED:"Mất hiệu lực",
    DATA_GAP:"Gián đoạn dữ liệu", AMBIGUOUS:"Kết quả chưa xác định"};
  if (lifecycle[st]) return {text:lifecycle[st], cls:"pill-warn"};
  if (st === "HIT_TP2") return { text: `🏆 ĐẠT TP2${rTxt}`, cls: "pill-pass" };
  if (st === "HIT_TP1") return { text: `✅ ĐẠT TP1${rTxt}`, cls: "pill-pass" };
  if (st === "HIT_SL") return { text: `❌ CHẠM SL${rTxt}`, cls: "pill-veto" };
  if (st === "TIME_EXIT") {
    const rv = Number(realizedR || 0);
    const cls = rv > 0 ? "pill-pass" : "pill-veto";
    return { text: `⏱ HẾT GIỜ${rTxt}`, cls };
  }
  if (st === "UNFILLED") return { text: "⚪ KHÔNG KHỚP", cls: "pill-warn" };
  if (st === "PENDING") return { text: "⏳ ĐANG CHẠY", cls: "pill-warn" };
  return null;
}

function clearInspectorPriceLines() {
  const ins = state.inspector;
  if (state.tvCandleSeries) {
    if (ins.priceLines.length) {
      for (const pl of ins.priceLines) {
        try {
          state.tvCandleSeries.removePriceLine(pl);
        } catch (_) { }
      }
    }
    if (!state.replay.active && typeof state.tvCandleSeries.setMarkers === "function") {
      try {
        state.tvCandleSeries.setMarkers([]);
      } catch (_) { }
    }
  }
  ins.priceLines = [];
}

function syncSniperSignalOnChart(sig) {
  clearInspectorPriceLines();
  if (!sig || (sig.analysis_only && journalGroup(sig)==="history") || !state.tvCandleSeries || typeof state.tvCandleSeries.createPriceLine !== "function") return;
  const ins = state.inspector;
  const sideTxt = viSide(sig.side);
  const isLong = String(sig.side || "").toLowerCase() === "long";
  const eLow = Number(sig.entry_low || 0);
  const eHigh = Number(sig.entry_high || 0);
  const entryMid = Number(sig.entry_price || 0) || (eLow > 0 && eHigh > 0 ? (eLow + eHigh) / 2 : eLow || eHigh);
  const maxChase = Number(sig.max_chase_price || 0);
  const tp1 = Number(sig.tp1 || 0);
  const tp2 = Number(sig.tp2 || 0);
  const sl = Number(sig.stop_loss || 0);
  const score = (sig.entry_review?.score ?? Math.round(Number(sig.confluence_score || 0)));
  const tp1Pct = Number(sig.tp1_close_pct || 70);
  const roe1 = Number(sig.expected_tp1_roe_pct || 0);
  const roe2 = Number(sig.expected_tp2_roe_pct || 0);
  const slPct = Number(sig.sl_distance_pct || 0);

  if (entryMid > 0) {
    ins.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: entryMid,
        color: "#38BDF8",
        lineWidth: 2,
        lineStyle: 0,
        axisLabelVisible: true,
        title: `VÀO ${sideTxt} (${fmtPx(eLow || entryMid)}–${fmtPx(eHigh || entryMid)})`,
      })
    );
  }
  if (maxChase > 0 && Math.abs(maxChase - entryMid) / Math.max(1e-9, entryMid) >= 0.0003) {
    ins.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: maxChase,
        color: "#94A3B8",
        lineWidth: 1,
        lineStyle: 3,
        axisLabelVisible: true,
        title: "CẤM ĐUỔI",
      })
    );
  }
  if (tp1 > 0) {
    ins.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: tp1,
        color: "#34D399",
        lineWidth: 2,
        lineStyle: 2,
        axisLabelVisible: true,
        title: `TP1 (${tp1Pct}%${roe1 > 0 ? ` +${roe1.toFixed(0)}%` : ""})`,
      })
    );
  }
  if (sig.show_tp2 !== false && tp2 > 0) {
    ins.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: tp2,
        color: "#22D3EE",
        lineWidth: 2,
        lineStyle: 3,
        axisLabelVisible: true,
        title: tp1Pct === 100 ? "TP2 (tham khảo)" : `TP2 (${100 - tp1Pct}%${tp1Pct !== 100 && roe2 > 0 ? ` +${roe2.toFixed(0)}%` : ""})`,
      })
    );
  }
  if (sl > 0) {
    ins.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: sl,
        color: "#FB7185",
        lineWidth: 2,
        lineStyle: 0,
        axisLabelVisible: true,
        title: `HARD SL${slPct > 0 ? ` (-${slPct.toFixed(2)}%)` : ""}`,
      })
    );
  }

  // Place exact entry candle marker on TradingView chart if signal timestamp falls within loaded candles
  const candles = (state.candlesData && Array.isArray(state.candlesData.candles)) ? state.candlesData.candles : [];
  if (candles.length && sig.created_at && typeof state.tvCandleSeries.setMarkers === "function") {
    const sigSec = Math.floor(new Date(sig.created_at).getTime() / 1000);
    if (Number.isFinite(sigSec) && sigSec > 0) {
      let bestBar = null;
      let bestDiff = Infinity;
      for (const c of candles) {
        const diff = Math.abs(Number(c.time) - sigSec);
        if (diff < bestDiff) {
          bestDiff = diff;
          bestBar = c;
        }
      }
      const tfSec = _tfToSeconds(state.candlesData.timeframe || sig.timeframe || "5m");
      if (bestBar && bestDiff <= tfSec * 3) {
        try {
          state.tvCandleSeries.setMarkers([
            {
              time: bestBar.time,
              position: isLong ? "belowBar" : "aboveBar",
              color: isLong ? "#34D399" : "#FB7185",
              shape: isLong ? "arrowUp" : "arrowDown",
              text: `${isLong ? "VÀO MUA" : "VÀO BÁN"} ${score}đ`,
            },
          ]);
        } catch (_) { }
      }
    }
  }
}

function syncInspectorPriceLines(entryPx, tpPx, slPx, side, label) {
  clearInspectorPriceLines();
  if (!state.tvCandleSeries || typeof state.tvCandleSeries.createPriceLine !== "function") return;
  const ins = state.inspector;
  const sideTxt = viSide(side);
  if (Number(entryPx) > 0) {
    ins.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: Number(entryPx),
        color: "#38BDF8",
        lineWidth: 2,
        lineStyle: 0,
        axisLabelVisible: true,
        title: `VÀO ${sideTxt} ${label}`,
      })
    );
  }
  if (Number(tpPx) > 0) {
    ins.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: Number(tpPx),
        color: "#34D399",
        lineWidth: 2,
        lineStyle: 2,
        axisLabelVisible: true,
        title: `TP ${label}`,
      })
    );
  }
  if (Number(slPx) > 0) {
    ins.priceLines.push(
      state.tvCandleSeries.createPriceLine({
        price: Number(slPx),
        color: "#FB7185",
        lineWidth: 2,
        lineStyle: 2,
        axisLabelVisible: true,
        title: `SL ${label}`,
      })
    );
  }
}

function updateBotInspectorBtnUI() {
  const btn = $("btn-bot-inspector");
  if (!btn) return;
  const on = Boolean(state.inspector.enabled);
  btn.classList.toggle("active", on);
  btn.textContent = on ? "🤖 Tự Soi: BẬT" : "⏸ Đang Giữ Yên";
}

function pauseInspectorTemporarily(ms = 30000) {
  const ins = state.inspector;
  ins.runToken += 1;
  ins.pauseUntil = Math.max(ins.pauseUntil, Date.now() + ms);
}

function formatTfBiasCompact(tfBias) {
  if (!tfBias || typeof tfBias !== "object") return "M15·M5·M3·M1";
  const arrow = (v) => {
    const s = String(v || "").toUpperCase();
    if (s.includes("TĂNG") || s.includes("UP") || s.includes("↑")) return "↑";
    if (s.includes("GIẢM") || s.includes("DOWN") || s.includes("↓")) return "↓";
    return "→";
  };
  return `M15:${arrow(tfBias["15m"])} M5:${arrow(tfBias["5m"])} M3:${arrow(tfBias["3m"])} M1:${arrow(tfBias["1m"])}`;
}

function setInspectorHud(badgeText) {
  state.liveScanNote = badgeText;
  if ($("chart-ai-badge") && !state.replay.active) {
    $("chart-ai-badge").textContent = badgeText;
  }
}

function enqueueScanForInspector(scanItem) {
  if (!scanItem || !scanItem.symbol) return;
  const ins = state.inspector;
  ins.queue = ins.queue.filter((x) => x.symbol !== scanItem.symbol);
  if (Number(scanItem.best_score || 0) >= 50) {
    ins.queue.unshift(scanItem);
  } else {
    ins.queue.push(scanItem);
  }
  if (ins.queue.length > 24) ins.queue.length = 24;
}

function waitInspectorMs(ms, token) {
  return new Promise((resolve) => {
    setTimeout(() => {
      resolve(
        token === state.inspector.runToken &&
        state.inspector.enabled &&
        !state.replay.active
      );
    }, ms);
  });
}

function scheduleNextInspector(delayMs = 800) {
  const ins = state.inspector;
  if (ins.timerId) {
    clearTimeout(ins.timerId);
    ins.timerId = null;
  }
  ins.timerId = setTimeout(() => {
    ins.timerId = null;
    runAutonomousInspectorStep();
  }, delayMs);
}

function startAutonomousInspector() {
  updateBotInspectorBtnUI();
  scheduleNextInspector(1800);
}

async function interruptInspectorForAPlus(sig) {
  if (!sig || !sig.symbol || state.replay.active) return;
  const ins = state.inspector;
  ins.runToken += 1;
  ins.aPlusLockUntil = Date.now() + 25000;
  ins.currentSymbol = sig.symbol;
  const tf = ["1m", "3m", "5m", "15m"].includes(String(sig.timeframe || "").toLowerCase())
    ? String(sig.timeframe).toLowerCase()
    : "5m";
  ins.currentTf = tf;

  addCustomSymbolToDropdowns(sig.symbol);
  if (state.strategy === "sniper") {
    state.journalTab = journalGroup(sig);
    state.selectedSniperId = sig.signal_id || state.selectedSniperId;
    state.selectedScanSymbol = sig.symbol;
    if ($("sniper-chart-symbol")) $("sniper-chart-symbol").value = sig.symbol;
    if ($("sniper-chart-tf")) $("sniper-chart-tf").value = tf;
    $("strat-focus-chip").textContent = `🏆 A+ ${sig.symbol} · Phí theo cấu hình · ${tf.toUpperCase()}`;
    await loadCandlesIntoMainChart("mexc", sig.symbol, tf, true);
    const entry = Number(sig.entry_price || sig.entry_low || 0);
    const tp = Number(sig.tp1 || sig.take_profit_1 || 0);
    const sl = Number(sig.stop_loss || 0);
    syncInspectorPriceLines(entry, tp, sl, sig.side, "A+");
    const msg = `🏆 KÈO A+ ${Math.round(Number(sig.confluence_score || 80))}đ · ${sig.symbol} ${viSide(sig.side)} (${tf.toUpperCase()}) · KHÓA 25S`;
    setInspectorHud(msg, msg);
    pulsePanels("trade", `🏆 A+ ${sig.symbol} ${viSide(sig.side)}`);
    renderSniperDeck();
  }
  scheduleNextInspector(25500);
}

function pickNextInspectorTarget() {
  const ins = state.inspector;
  const meta = STRATEGIES[state.strategy];
  if (!meta) return null;

  if (meta.deck === "sniper") {
    let scanItem = null;
    if (ins.queue.length) {
      scanItem = ins.queue.shift();
    } else {
      const syms =
        (state.sniper && Array.isArray(state.sniper.symbols) && state.sniper.symbols.length
          ? state.sniper.symbols
          : Array.from($("sniper-chart-symbol")?.options || []).map((o) => o.value)) || ["BTC/USDT"];
      const sym = syms[ins.cursor % syms.length];
      ins.cursor += 1;
      scanItem =
        (state.sniperScanLog || []).find((x) => x.symbol === sym) || {
          symbol: sym,
          exchange: "mexc",
          best_score: 0,
          best_tf: $("sniper-chart-tf")?.value || "5m",
          obi: 0,
        };
    }
    const tf =
      Number(scanItem.best_score || 0) >= 50 && scanItem.best_tf
        ? String(scanItem.best_tf).toLowerCase()
        : ($("sniper-chart-tf")?.value || "5m");
    return {
      deck: "sniper",
      exchange: scanItem.exchange || "mexc",
      symbol: scanItem.symbol,
      timeframe: tf,
      scanItem,
    };
  }

  if (meta.deck === "dir") {
    const syms = Array.from($("dir-symbol")?.options || []).map((o) => o.value);
    if (!syms.length) return null;
    const sym = syms[ins.cursor % syms.length];
    ins.cursor += 1;
    const ex = $("dir-exchange")?.value || "mexc";
    const tf = meta.timeframe || $("dir-tf")?.value || "15m";
    return { deck: "dir", exchange: ex, symbol: sym, timeframe: tf, scanItem: null };
  }

  const opps = filteredOpportunities();
  if (!opps.length) return null;
  const opp = opps[ins.cursor % opps.length];
  ins.cursor += 1;
  return {
    deck: "arb",
    exchange: opp.primary_exchange || "mexc",
    symbol: opp.symbol,
    timeframe: "15m",
    opp,
  };
}

async function runAutonomousInspectorStep() {
  const ins = state.inspector;
  if (ins.busy) return;
  const now = Date.now();
  if (!ins.enabled || state.replay.active || document.hidden || state.effectsSleeping || now < ins.pauseUntil || now < ins.aPlusLockUntil) {
    scheduleNextInspector(state.effectsSleeping || document.hidden ? 4000 : 1800);
    return;
  }

  const target = pickNextInspectorTarget();
  if (!target || !target.symbol) {
    scheduleNextInspector(2500);
    return;
  }

  ins.busy = true;
  const token = ++ins.runToken;
  ins.currentSymbol = target.symbol;
  ins.currentTf = target.timeframe;

  try {
    // ── STEP 1/3: LOAD HIGHER-TIMEFRAME CONTEXT FIRST (SYNC PRICE + CHART BEFORE UPDATING LABELS!) ──
    if (target.deck === "sniper") {
      addCustomSymbolToDropdowns(target.symbol);
      const tf1 = "15m";
      ins.currentTf = tf1;
      ins.currentPhase = "1/3 KHUNG M15";
      const loaded1 = await loadCandlesIntoMainChart(target.exchange, target.symbol, tf1, true);
      if (token !== state.inspector.runToken || !state.inspector.enabled || state.replay.active) return;
      // Preserve user's selected >=70pt signal in Sổ Kèo so the detail panel & Chart button NEVER vanish mid-read!
      state.selectedScanSymbol = target.symbol;
      if ($("sniper-chart-symbol")) $("sniper-chart-symbol").value = target.symbol;
      if ($("sniper-chart-tf")) $("sniper-chart-tf").value = tf1;
      $("strat-focus-chip").textContent = `${target.symbol} · Phí theo cấu hình · M15`;
      const biasTxt = formatTfBiasCompact(target.scanItem?.tf_bias);
      const pxTxt = loaded1 && loaded1.last_price ? `$${fmtPx(loaded1.last_price)}` : "";
      setInspectorHud(
        `🔍 [1/3] ${target.symbol} ${pxTxt} · Khung M15 (Xu hướng lớn · ${biasTxt})`,
        `Soi ${target.symbol} [1/3]: Khung M15 bối cảnh (${biasTxt})`
      );
      renderSniperDeck();
      updateKineticOverlay();
      syncAgentMesh();
    } else if (target.deck === "dir") {
      const tf1 = "1h";
      ins.currentTf = tf1;
      ins.currentPhase = "1/3 KHUNG H1";
      const loaded1 = await loadCandlesIntoMainChart(target.exchange, target.symbol, tf1, true);
      if (token !== state.inspector.runToken || !state.inspector.enabled || state.replay.active) return;
      if ($("dir-symbol")) $("dir-symbol").value = target.symbol;
      if ($("dir-tf")) $("dir-tf").value = tf1;
      $("strat-focus-chip").textContent = `${target.symbol} · ${target.exchange.toUpperCase()} · H1`;
      const pxTxt = loaded1 && loaded1.last_price ? `$${fmtPx(loaded1.last_price)}` : "";
      setInspectorHud(
        `🔍 [1/3] ${target.symbol} ${pxTxt} · Khung H1 (Lọc xu hướng EMA21/55/200)`,
        `Soi ${target.symbol} [1/3]: Lọc xu hướng chính trên khung H1`
      );
      updateKineticOverlay();
      syncAgentMesh();
    } else if (target.deck === "arb" && target.opp) {
      state.selectedOppId = target.opp.opportunity_id;
      ins.currentPhase = "1/3 SỔ LỆNH";
      renderArbDeck();
      await loadCouncilAndChartForSelectedOpp();
      if (token !== state.inspector.runToken || !state.inspector.enabled || state.replay.active) return;
      setInspectorHud(
        `🔍 [1/3] ${target.symbol} · Funding & VWAP Sổ lệnh L2`,
        `Soi ${target.symbol} [1/3]: Kiểm tra sổ lệnh 2 sàn & APR thực`
      );
    }

    pulsePanels("scan", `🔍 ${target.symbol}`);
    if (agentMeshEngine) agentMeshEngine.triggerTracePulse();
    if (!(await waitInspectorMs(2300, token))) return;

    // ── STEP 2/3: STEP DOWN TO ENTRY TIMEFRAME (M5 FOR SNIPER / M15 OR M5 FOR DIR) + STRATEGY GATES ──
    ins.currentPhase = "2/3 KHUNG M5";
    if (target.deck === "sniper") {
      const tf2 = "5m";
      ins.currentTf = tf2;
      const loaded2 = await loadCandlesIntoMainChart(target.exchange, target.symbol, tf2, true);
      if (token !== state.inspector.runToken || !state.inspector.enabled || state.replay.active) return;
      if ($("sniper-chart-tf")) $("sniper-chart-tf").value = tf2;
      $("strat-focus-chip").textContent = `${target.symbol} · Phí theo cấu hình · M5`;
      const it = target.scanItem || {};
      const obiVal = Number(it.obi || 0);
      const liqUsd = Number(it.liq_60s_usd || 0);
      const liqTxt = liqUsd >= 1000 ? ` · Cháy 60s $${(liqUsd / 1000).toFixed(0)}K` : "";
      const pxTxt = loaded2 && loaded2.last_price ? `$${fmtPx(loaded2.last_price)}` : "";
      setInspectorHud(
        `🧠 [2/3] ${target.symbol} ${pxTxt} · Khung M5 · OBI ${obiVal >= 0 ? "+" : ""}${obiVal.toFixed(2)}${liqTxt} · các chiến lược`,
        `Soi ${target.symbol} [2/3]: Khung M5 (Quét râu / Nén / ORB / VWAP)`
      );
      renderSniperDeck();
      updateKineticOverlay();
      syncAgentMesh();
    } else if (target.deck === "dir") {
      const tf2 = target.timeframe || "15m";
      ins.currentTf = tf2;
      ins.currentPhase = `2/3 KHUNG ${tf2.toUpperCase()}`;
      if ($("dir-symbol")) $("dir-symbol").value = target.symbol;
      if ($("dir-tf")) $("dir-tf").value = tf2;
      await loadDirectionalView();
      if (token !== state.inspector.runToken || !state.inspector.enabled || state.replay.active) return;
      const btcZ = Number(state.btcContext?.btc_15m_zscore ?? state.btcContext?.btc_z_score ?? 0);
      setInspectorHud(
        `🧠 [2/3] ${target.symbol} · Khung ${tf2.toUpperCase()} · BTC z=${btcZ >= 0 ? "+" : ""}${btcZ.toFixed(2)} · Hội đồng 6 Agent`,
        `Soi ${target.symbol} [2/3]: Khung ${tf2.toUpperCase()} + Vĩ mô BTC + 6 Agent`
      );
    } else if (target.deck === "arb" && target.opp) {
      ins.currentPhase = "2/3 PHÒNG THỦ";
      const apr = Number(target.opp.net_apr_pct || 0);
      setInspectorHud(
        `🧠 [2/3] ${target.symbol} · APR ${apr.toFixed(1)}% · Kiểm 5 lớp phòng thủ`,
        `Soi ${target.symbol} [2/3]: 5 lớp phòng thủ + Hoàn phí ${Number(target.opp.fee_payback_hours || 0).toFixed(1)}h`
      );
    }
    pulsePanels("check", `🧠 ${target.symbol}`);
    if (!(await waitInspectorMs(2300, token))) return;

    // ── STEP 3/3: STEP TO MICRO ENTRY M1/M3 + VERDICT (HOLD 25s IF A+, ELSE MOVE TO NEXT PAIR) ──
    if (target.deck === "sniper") {
      const it = target.scanItem || {};
      const score = Number(it.best_score || 0);
      const tf3 =
        score >= 50 && ["1m", "3m", "5m", "15m"].includes(String(it.best_tf || "").toLowerCase())
          ? String(it.best_tf).toLowerCase()
          : "1m";
      ins.currentTf = tf3;
      ins.currentPhase = `3/3 KHUNG ${tf3.toUpperCase()}`;
      if (tf3 !== "5m") {
        await loadCandlesIntoMainChart(target.exchange, target.symbol, tf3, true);
        if (token !== state.inspector.runToken || !state.inspector.enabled || state.replay.active) return;
        if ($("sniper-chart-tf")) $("sniper-chart-tf").value = tf3;
        $("strat-focus-chip").textContent = `${target.symbol} · Phí theo cấu hình · ${tf3.toUpperCase()}`;
      }
      if (score >= 80 && Number(it.best_entry || 0) > 0) {
        syncInspectorPriceLines(it.best_entry, it.best_tp, it.best_sl, it.best_side, "A+");
        const vTxt = `🏆 [A+ ${score.toFixed(0)}đ] ${target.symbol} (${tf3.toUpperCase()}) · ${it.best_setup || "Sniper"} · KHÓA 25S`;
        setInspectorHud(vTxt, vTxt);
        pulsePanels("trade", `🏆 A+ ${target.symbol}`);
        ins.aPlusLockUntil = Date.now() + 25000;
        renderSniperDeck();
        updateKineticOverlay();
        syncAgentMesh();
        await waitInspectorMs(25000, token);
      } else if (score >= 50) {
        if (Number(it.best_entry || 0) > 0) {
          syncInspectorPriceLines(it.best_entry, it.best_tp, it.best_sl, it.best_side, "THEO DÕI");
        } else {
          clearInspectorPriceLines();
        }
        const vTxt = `⚡ [TIỆM CẬN ${score.toFixed(0)}/100đ] ${target.symbol} (${tf3.toUpperCase()}) · ${it.best_setup || "Đang hình thành"} → Sang cặp kế`;
        setInspectorHud(vTxt, vTxt);
        renderSniperDeck();
        updateKineticOverlay();
        syncAgentMesh();
        await waitInspectorMs(2800, token);
      } else {
        clearInspectorPriceLines();
        const vTxt = `✓ [XONG M15→M5→${tf3.toUpperCase()}] ${target.symbol} · Chưa đạt A+ → Chuyển cặp kế`;
        setInspectorHud(vTxt, vTxt);
        renderSniperDeck();
        updateKineticOverlay();
        syncAgentMesh();
        await waitInspectorMs(2100, token);
      }
    } else if (target.deck === "dir") {
      ins.currentPhase = "3/3 PHÁN QUYẾT";
      clearInspectorPriceLines();
      const verdict = state.directionalSignal ? `Đạt tín hiệu ${viSide(state.directionalSignal.side)}` : "Chưa đủ điểm vào lệnh";
      setInspectorHud(
        `✓ [XONG H1→${(target.timeframe || "M15").toUpperCase()}] ${target.symbol} · ${verdict} → Chuyển cặp kế`,
        `Xong ${target.symbol}: ${verdict}`
      );
      await waitInspectorMs(2100, token);
    } else {
      ins.currentPhase = "3/3 PHÁN QUYẾT";
      clearInspectorPriceLines();
      setInspectorHud(
        `✓ [XONG] ${target.symbol} · Đã kiểm định xong → Chuyển kèo kế`,
        `Xong ${target.symbol}: Chuyển kèo tiếp theo`
      );
      await waitInspectorMs(2100, token);
    }
  } catch (_) {
    // Fail-safe: never stall autonomous inspection loop on transient error
  } finally {
    ins.busy = false;
    if (ins.enabled && !state.replay.active) {
      scheduleNextInspector(450);
    }
  }
}

function renderReplayTradeLog(curTime) {
  const host = $("dir-trades-list");
  if (!host) return;
  const rp = state.replay;
  const seen = rp.botTrades.filter((tr) => tr.entry_ts <= curTime).slice(-25).reverse();
  clear(host);
  if ($("dir-trades-count")) {
    $("dir-trades-count").textContent = `${seen.length} lệnh (${rp.zeroFeeWeb ? "0% Web" : "Phí API"})`;
  }
  if (!seen.length) {
    host.appendChild(el("div", "empty-msg", "Bot đang soi nến... chưa tới điểm vào lệnh đạt chuẩn V2."));
    return;
  }
  seen.forEach((tr) => {
    const isClosed = tr.exit_ts <= curTime;
    const row = el("div", "trade-row mono");
    const left = el("div");
    const tag = isClosed ? _viExitReason(tr.exit_reason) : "ĐANG MỞ";
    left.appendChild(el("div", "", `#${tr.trade_id} ${viSide(tr.side)} · ${tag}`));
    const tIn = _fmtReplayTs(tr.entry_ts).slice(5);
    const tpStr = tr.take_profit ? fmtPx(tr.take_profit) : "—";
    const slStr = tr.stop_loss ? fmtPx(tr.stop_loss) : "—";
    left.appendChild(
      el(
        "div",
        "pos-meta",
        `${tIn} · Vào ${fmtPx(tr.entry_price)} | TP ${tpStr} | SL ${slStr}${isClosed ? ` → Ra ${fmtPx(tr.exit_price)}` : ""}`
      )
    );
    row.appendChild(left);
    if (isClosed) {
      row.appendChild(el("strong", tr.net_pnl_usd >= 0 ? "pos" : "neg", fmtSignedUsd(tr.net_pnl_usd)));
    } else {
      row.appendChild(el("strong", "warn", "MỞ"));
    }
    host.appendChild(row);
  });
}

function renderReplayFrame() {
  const rp = state.replay;
  const full = rp.autoBotMode ? rp.botCandles : ((state.candlesData && state.candlesData.candles) || []);
  if (!rp.active || !full.length) return;

  const idx = Math.max(0, Math.min(full.length - 1, rp.index));
  const cur = full[idx];
  const visible = full.slice(0, idx);
  let synthCandle;
  let curLow = Number(cur.open);
  let curHigh = Number(cur.open);
  let markPx = Number(cur.open);

  if (!rp.autoBotMode && rp.subStep === 0) {
    synthCandle = { ...cur, high: cur.open, low: cur.open, close: cur.open };
  } else if (!rp.autoBotMode && rp.subStep === 1) {
    const bull = Number(cur.close) >= Number(cur.open);
    curHigh = bull ? Number(cur.high) : Number(cur.open);
    curLow = bull ? Number(cur.open) : Number(cur.low);
    markPx = bull ? curHigh : curLow;
    synthCandle = { ...cur, high: curHigh, low: curLow, close: markPx };
  } else {
    curHigh = Number(cur.high);
    curLow = Number(cur.low);
    markPx = Number(cur.close);
    synthCandle = { ...cur };
  }
  visible.push(synthCandle);

  // Mode A: Auto Bot Historical Replay (calm bar-by-bar pacing synced with 3D Core & 8-Node AI Mesh)
  if (rp.autoBotMode) {
    const curTime = Number(cur.time);
    const markers = [];
    let closedCount = 0;
    let wins = 0;
    let botPnl = 0;
    let activeEntry = null;
    let justOpened = null;
    let justClosed = null;

    for (const tr of rp.botTrades) {
      if (tr.entry_ts <= curTime) {
        const isLong = tr.side === "long";
        markers.push({
          time: tr.entry_ts,
          position: isLong ? "belowBar" : "aboveBar",
          color: isLong ? "#34D399" : "#FB7185",
          shape: isLong ? "arrowUp" : "arrowDown",
          text: `${isLong ? "MUA" : "BÁN"} #${tr.trade_id}`,
        });
        if (tr.entry_ts === curTime) justOpened = tr;
        if (tr.exit_ts > curTime) activeEntry = tr;
      }
      if (tr.exit_ts <= curTime) {
        closedCount += 1;
        botPnl += Number(tr.net_pnl_usd || 0);
        if (Number(tr.net_pnl_usd || 0) > 0) wins += 1;
        if (tr.exit_ts === curTime) justClosed = tr;
        const win = Number(tr.net_pnl_usd || 0) >= 0;
        markers.push({
          time: tr.exit_ts,
          position: tr.side === "long" ? "aboveBar" : "belowBar",
          color: win ? "#22D3EE" : "#F59E0B",
          shape: "circle",
          text: `${win ? "TP" : "SL"} ${fmtSignedUsd(tr.net_pnl_usd)}`,
        });
      }
    }
    markers.sort((a, b) => a.time - b.time);

    if (state.tvCandleSeries) {
      state.tvEquitySeries?.applyOptions({ visible: false });
      state.tvCandleSeries.applyOptions({ visible: true });
      state.tvCandleSeries.setData(visible);
      state.setVolume(visible, "Replay");
      if (typeof state.tvCandleSeries.setMarkers === "function") {
        state.tvCandleSeries.setMarkers(markers);
      }
      syncReplayActiveTradeLines(activeEntry);
    } else if (chartAIOverlay && $("fallback-candle-canvas")) {
      chartAIOverlay.drawFallbackCandles(visible);
    }

    const barClock = _fmtReplayTs(curTime);
    const eqNow = rp.botCapital + botPnl;
    const wr = closedCount > 0 ? `${Math.round((wins / closedCount) * 100)}%` : "—";
    const openTag = activeEntry
      ? ` · Giữ ${viSide(activeEntry.side)} @ ${fmtPx(activeEntry.entry_price)} (TP ${fmtPx(activeEntry.take_profit)} / SL ${fmtPx(activeEntry.stop_loss)})`
      : "";
    const yrSummary = rp.botMetrics && rp.botDays >= 90
      ? ` · Tổng ${rp.botDays}N: ${rp.botMetrics.total_trades} lệnh (${fmtSignedUsd(rp.botMetrics.net_pnl_usd)})`
      : "";
    if ($("replay-status-text")) {
      $("replay-status-text").textContent =
        `${barClock} · Nến ${idx + 1}/${full.length} · ${closedCount} lệnh (Win ${wr}) · Vốn ${fmtUsd(eqNow)} (${fmtSignedUsd(botPnl)})${openTag}${yrSummary}`;
    }

    // Sync calm bar-by-bar calculation feedback + Entry/TP/SL log to 3D Core & 8-Node AI Mesh
    const eventKey = justOpened ? `open-${justOpened.trade_id}` : justClosed ? `close-${justClosed.trade_id}` : "";
    if (eventKey && eventKey !== rp.lastEventKey) {
      rp.lastEventKey = eventKey;
      renderReplayTradeLog(curTime);
      if (justOpened) {
        const msg = `[${barClock}] VÀO ${viSide(justOpened.side)} #${justOpened.trade_id} @ $${fmtPx(justOpened.entry_price)} | TP $${fmtPx(justOpened.take_profit)} | SL $${fmtPx(justOpened.stop_loss)}`;
        if ($("chart-ai-badge")) $("chart-ai-badge").textContent = msg;
        if (agentMeshEngine) agentMeshEngine.triggerTracePulse();
        pulsePanels("trade", `⚡ ${viSide(justOpened.side)} #${justOpened.trade_id}`);
      } else if (justClosed) {
        const msg = `[${barClock}] ${_viExitReason(justClosed.exit_reason)} #${justClosed.trade_id} @ $${fmtPx(justClosed.exit_price)} (${fmtSignedUsd(justClosed.net_pnl_usd)}) · Phí ${fmtUsd(justClosed.fee_usd)}`;
        if ($("chart-ai-badge")) $("chart-ai-badge").textContent = msg;
        if (agentMeshEngine) agentMeshEngine.triggerTracePulse();
        pulsePanels(Number(justClosed.net_pnl_usd) >= 0 ? "close" : "veto", `${Number(justClosed.net_pnl_usd) >= 0 ? "✓" : "✕"} ${fmtSignedUsd(justClosed.net_pnl_usd)}`);
      }
    } else if (!activeEntry && idx % 5 === 0) {
      const scanMsg = `[${barClock}] Đang tính nến đóng ${rp.botSymbol} ($${fmtPx(markPx)}) — chờ đủ điều kiện V2...`;
      if ($("chart-ai-badge")) $("chart-ai-badge").textContent = scanMsg;
    }
    return;
  }

  // Mode B: Manual 3-Substep Replay (Conservative SL-before-TP)
  if (rp.openTrade) {
    const tr = rp.openTrade;
    let exitPx = null;
    let exitReason = "";
    if (tr.side === "LONG") {
      if (curLow <= tr.sl) { exitPx = tr.sl; exitReason = "SL"; }
      else if (curHigh >= tr.tp) { exitPx = tr.tp; exitReason = "TP"; }
    } else {
      if (curHigh >= tr.sl) { exitPx = tr.sl; exitReason = "SL"; }
      else if (curLow <= tr.tp) { exitPx = tr.tp; exitReason = "TP"; }
    }
    if (exitPx !== null) {
      const pct = tr.side === "LONG" ? (exitPx - tr.entry) / tr.entry : (tr.entry - exitPx) / tr.entry;
      const pnl = pct * tr.notional - tr.notional * 0.0008;
      rp.realizedPnl += pnl;
      rp.openTrade = null;
      showToast(`Replay chạm ${exitReason} @ ${fmtPx(exitPx)} (${fmtSignedUsd(pnl)})`);
    }
  }

  if (state.tvCandleSeries) {
    state.tvCandleSeries.setData(visible);
    state.setVolume(visible, "Replay");
  } else if (chartAIOverlay && $("fallback-candle-canvas")) {
    chartAIOverlay.drawFallbackCandles(visible);
  }

  const unreal = rp.openTrade
    ? ((rp.openTrade.side === "LONG"
      ? (markPx - rp.openTrade.entry) / rp.openTrade.entry
      : (rp.openTrade.entry - markPx) / rp.openTrade.entry) * rp.openTrade.notional)
    : 0;
  const openTag = rp.openTrade ? ` · ${rp.openTrade.side} (${fmtSignedUsd(unreal)})` : "";
  if ($("replay-status-text")) {
    $("replay-status-text").textContent = `Nến ${idx + 1}/${full.length} (bước ${rp.subStep + 1}/3) · Đã chốt ${fmtSignedUsd(rp.realizedPnl)}${openTag}`;
  }
}

function stopReplayTimer() {
  if (state.replay.timer) {
    clearInterval(state.replay.timer);
    state.replay.timer = null;
  }
  state.replay.playing = false;
  if ($("btn-replay-play")) $("btn-replay-play").textContent = "▶ Phát";
}

function startReplayPlayback() {
  if (!state.replay.active) return;
  stopReplayTimer();
  state.replay.playing = true;
  if ($("btn-replay-play")) $("btn-replay-play").textContent = "⏸ Dừng";
  state.replay.timer = setInterval(() => stepReplayForward(state.replay.autoBotMode), _replayIntervalMs());
}

function enterReplayMode() {
  const full = (state.candlesData && state.candlesData.candles) || [];
  if (full.length < 30) {
    showToast("Chưa đủ nến lịch sử thật để chạy Replay.");
    return;
  }
  stopReplayTimer();
  state.replay.active = true;
  state.replay.autoBotMode = false;
  state.replay.index = Math.floor(full.length * 0.65);
  state.replay.subStep = 2;
  state.replay.realizedPnl = 0;
  state.replay.openTrade = null;
  $("replay-bar")?.classList.remove("hidden");
  $("btn-replay-toggle")?.classList.add("active");
  $("btn-dir-replay-toggle")?.classList.add("active");
  renderReplayFrame();
}

async function runAutoBotHistoricalReplay() {
  const btn = $("btn-replay-auto");
  const days = Number($("replay-days")?.value || 1);
  if (btn) { btn.disabled = true; btn.textContent = days >= 90 ? `Đang tải ${days}N thật...` : "Đang tải nến thật..."; }
  try {
    const sym = getCurrentFocusSymbol();
    const ex = $("dir-exchange")?.value || "mexc";
    const meta = STRATEGIES[state.strategy];
    const kind = ["directional_trend", "maker_scalp", "mean_reversion"].includes(meta.kind)
      ? meta.kind
      : "directional_trend";

    const data = await apiFetch("/api/replay/auto-run", {
      method: "POST",
      body: JSON.stringify({
        exchange: ex,
        symbol: sym,
        strategy_kind: kind,
        days,
        zero_fee_web: Boolean(state.replay.zeroFeeWeb),
        initial_capital_usd: 10000,
      }),
    });

    stopReplayTimer();
    clearReplayPriceLines();
    ensureTvChart();
    $("main-tv-chart")?.classList.remove("hidden");
    $("payoff-canvas")?.classList.add("hidden");

    const candles = data.candles || [];
    const trades = data.trades || [];
    // Start ~12 bars before the first visible trade so the user calmly watches Entry + TP/SL lines appear
    let startIdx = Math.min(40, Math.max(0, candles.length - 1));
    if (trades.length > 0 && candles.length > 20) {
      const firstTs = Number(trades[0].entry_ts || 0);
      const found = candles.findIndex((c) => Number(c.time) >= firstTs);
      if (found > 10) startIdx = found - 10;
    }

    state.replay.active = true;
    state.replay.autoBotMode = true;
    state.replay.botCandles = candles;
    state.replay.botTrades = trades;
    state.replay.botMetrics = data.metrics || null;
    state.replay.botDays = Number(data.days || days);
    state.replay.botTotalBars = Number(data.total_bars || candles.length);
    state.replay.botCapital = Number(data.initial_capital_usd || 10000);
    state.replay.botStrategyKind = data.strategy_kind;
    state.replay.botSymbol = data.symbol;
    state.replay.index = startIdx;
    state.replay.subStep = 2;
    state.replay.lastEventKey = "";

    $("replay-bar")?.classList.remove("hidden");
    $("btn-replay-toggle")?.classList.add("active");
    $("btn-dir-replay-toggle")?.classList.add("active");
    if ($("btn-replay-speed")) $("btn-replay-speed").textContent = _replayPaceLabel(state.replay.paceMs);
    if ($("btn-replay-fee")) $("btn-replay-fee").textContent = state.replay.zeroFeeWeb ? "Web 0%" : "Phí API";
    renderReplayFrame();
    if (candles[startIdx]) renderReplayTradeLog(Number(candles[startIdx].time));
    startReplayPlayback();
    const noteSuffix = data.window_note ? ` · ${data.window_note}` : "";
    showToast(
      `Bot chạy chậm (${_replayPaceLabel(state.replay.paceMs)}/nến) ${data.symbol} ${data.exchange.toUpperCase()}${noteSuffix} (${trades.length} lệnh hiển thị).`
    );
  } catch (err) {
    showToast(`Lỗi chạy quá khứ thật: ${err.message}`);
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "🤖 Bot Tự Chạy"; }
  }
}

function exitReplayMode() {
  stopReplayTimer();
  clearReplayPriceLines();
  state.replay.active = false;
  state.replay.autoBotMode = false;
  state.replay.openTrade = null;
  $("replay-bar")?.classList.add("hidden");
  $("btn-replay-toggle")?.classList.remove("active");
  $("btn-dir-replay-toggle")?.classList.remove("active");
  const full = (state.candlesData && state.candlesData.candles) || [];
  if (state.tvCandleSeries) {
    if (typeof state.tvCandleSeries.setMarkers === "function") {
      state.tvCandleSeries.setMarkers([]);
    }
    if (full.length) {
      state.tvCandleSeries.setData(full);
      state.setVolume(full, state.candlesData?.exchange);
      state.tvChart?.timeScale().fitContent();
    }
  } else if (full.length && chartAIOverlay) {
    chartAIOverlay.drawFallbackCandles(full);
  }
}

function stepReplayForward(fullCandle = false) {
  const rp = state.replay;
  const full = rp.autoBotMode ? rp.botCandles : ((state.candlesData && state.candlesData.candles) || []);
  if (!rp.active || !full.length) return;
  if (fullCandle || rp.autoBotMode) {
    if (rp.index >= full.length - 1) {
      stopReplayTimer();
      showToast(rp.autoBotMode ? "Bot đã chạy xong toàn bộ quá khứ thật!" : "Đã tua tới nến mới nhất.");
      return;
    }
    rp.index += 1;
    rp.subStep = 2;
  } else if (rp.subStep < 2) {
    rp.subStep += 1;
  } else {
    if (rp.index >= full.length - 1) {
      stopReplayTimer();
      showToast("Đã tua tới nến mới nhất.");
      return;
    }
    rp.index += 1;
    rp.subStep = 0;
  }
  renderReplayFrame();
}

function openReplayTestTrade(side) {
  const rp = state.replay;
  const full = (state.candlesData && state.candlesData.candles) || [];
  if (!rp.active || !full.length) return;
  const cur = full[Math.min(full.length - 1, rp.index)];
  const entry = rp.subStep === 0 ? Number(cur.open) : Number(cur.close);
  const slDist = entry * 0.008;
  const tpDist = entry * 0.016;
  rp.openTrade = {
    side,
    entry,
    sl: side === "LONG" ? entry - slDist : entry + slDist,
    tp: side === "LONG" ? entry + tpDist : entry - tpDist,
    notional: state.selectedNotional || 500,
  };
  renderReplayFrame();
  showToast(`Replay mở ${side} @ ${fmtPx(entry)} (SL 0.8% / TP 1.6%)`);
}

/** True only when user is actively viewing & has not locked 2D Eco mode. */
function shouldAnimateEffects() {
  return !document.hidden && !state.lowGpuMode && !state.effectsSleeping;
}

/** Zero-reflow synchronized 3-panel border glow & chart event ripple (skipped while sleeping). */
function pulsePanels(kind = "check", label = "") {
  if (!shouldAnimateEffects()) {
    if (chartAIOverlay) chartAIOverlay.drawOnce(false);
    return;
  }
  const cls = kind === "veto" ? "panel-surge-veto" : "panel-surge";
  ["panel-mesh", "panel-quantum", "panel-chart"].forEach((pid, idx) => {
    const card = $(pid);
    if (!card) return;
    setTimeout(() => {
      card.classList.remove("panel-surge", "panel-surge-veto");
      card.classList.add(cls);
      setTimeout(() => card.classList.remove(cls), kind === "trade" ? 800 : 520);
    }, idx * 90);
  });
  if (chartAIOverlay && label) {
    chartAIOverlay.triggerEventRipple(kind, label);
  }
}

function updateOfflineBanner(isOffline, isSynthetic = false, activeCount = 5) {
  state.liveFeedOffline = Boolean(isOffline);
  const banner = $("offline-alert-banner");
  if (banner) banner.classList.toggle("hidden", !state.liveFeedOffline);

  const badge = $("badge-data-source");
  if (!badge) return;
  badge.classList.remove("badge-offline");
  if (state.liveFeedOffline) {
    badge.textContent = "MẤT KẾT NỐI SÀN";
    badge.classList.add("badge-offline");
  } else if (isSynthetic) {
    badge.textContent = "DỮ LIỆU MẪU";
  } else {
    badge.textContent = `TRỰC TIẾP · ${activeCount || 5} SÀN`;
  }
}

// ============================================================================
// TRUE 3D QUANTUM BRAIN ENGINE (AUTO-SLEEP 0 FPS / VIEWING 30 FPS · COOL GPU)
// ============================================================================
class Quantum3DEngine {
  constructor(canvas, stageEl) {
    this.canvas = canvas;
    this.stageEl = stageEl;
    this.ctx = canvas.getContext("2d");
    this.w = 380;
    this.h = 298;
    this.t = 0;
    this._rafId = null;
    this._lastFrameMs = 0;
    this._palKey = "";
    this._palCache = null;

    this.yaw = 0.4;
    this.pitch = 0.26;
    this.velYaw = 0.0045;
    this.velPitch = 0.0;
    this.dragging = false;
    this.lastX = 0;
    this.lastY = 0;

    this.spherePts = this._buildGeodesicPoints(52);
    this.sphereEdges = this._buildNearestEdges(this.spherePts, 0.72);
    this.particles = Array.from({ length: 48 }, (_, idx) => ({
      theta: (idx / 48) * Math.PI * 2,
      phi: ((idx * 1.6180339) % 1) * Math.PI - Math.PI / 2,
      radius: 1.06 + (idx % 5) * 0.13,
      speed: 0.011 + (idx % 7) * 0.0042,
      ring: idx % 3,
      size: 1.3 + (idx % 3) * 0.7,
    }));

    this.resize();
    this._bindOrbitControls();
    window.addEventListener("resize", () => this.resize());
    this.syncRunState();
  }

  _buildGeodesicPoints(count) {
    const pts = [];
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < count; i++) {
      const y = 1 - (i / (count - 1)) * 2;
      const r = Math.sqrt(Math.max(0, 1 - y * y));
      const theta = golden * i;
      pts.push({ x: Math.cos(theta) * r, y, z: Math.sin(theta) * r });
    }
    return pts;
  }

  _buildNearestEdges(pts, maxDist) {
    const edges = [];
    for (let i = 0; i < pts.length; i++) {
      for (let j = i + 1; j < pts.length; j++) {
        const d = Math.hypot(pts[i].x - pts[j].x, pts[i].y - pts[j].y, pts[i].z - pts[j].z);
        if (d <= maxDist) edges.push([i, j]);
      }
    }
    return edges;
  }

  _bindOrbitControls() {
    if (!this.stageEl) return;
    this.stageEl.addEventListener("pointerdown", (e) => {
      this.dragging = true;
      this.lastX = e.clientX;
      this.lastY = e.clientY;
      this.stageEl.setPointerCapture?.(e.pointerId);
    });
    this.stageEl.addEventListener("pointermove", (e) => {
      if (!this.dragging) return;
      const dx = e.clientX - this.lastX;
      const dy = e.clientY - this.lastY;
      this.lastX = e.clientX;
      this.lastY = e.clientY;
      this.yaw += dx * 0.009;
      this.pitch = Math.max(-1.1, Math.min(1.1, this.pitch + dy * 0.009));
      this.velYaw = dx * 0.0014;
      this.velPitch = dy * 0.0014;
      if (!this._rafId) this.drawOnce();
    });
    const endDrag = () => { this.dragging = false; };
    this.stageEl.addEventListener("pointerup", endDrag);
    this.stageEl.addEventListener("pointercancel", endDrag);
  }

  resize() {
    if (!this.canvas || !this.canvas.parentElement) return;
    const rect = this.canvas.parentElement.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    this.w = Math.max(260, rect.width);
    this.h = Math.max(220, rect.height);
    this.canvas.width = Math.round(this.w * dpr);
    this.canvas.height = Math.round(this.h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.drawOnce();
  }

  project(x, y, z, scale, cx, cy) {
    const cosY = Math.cos(this.yaw);
    const sinY = Math.sin(this.yaw);
    const x1 = x * cosY - z * sinY;
    const z1 = x * sinY + z * cosY;

    const cosX = Math.cos(this.pitch);
    const sinX = Math.sin(this.pitch);
    const y2 = y * cosX - z1 * sinX;
    const z2 = y * sinX + z1 * cosX;

    const fov = 3.45;
    const depth = fov / Math.max(0.65, fov + z2);
    return { sx: cx + x1 * scale * depth, sy: cy + y2 * scale * depth, depth, z: z2 };
  }

  getPalette() {
    const regime = getActiveRegime();
    const key = `${state.theme}|${state.strategy}|${regime}`;
    if (this._palCache && this._palKey === key) return this._palCache;

    const style = getComputedStyle(document.documentElement);
    const dark = state.theme === "dark";
    const accentRgb = (style.getPropertyValue("--accent-rgb") || "52, 211, 153").trim();
    const accent2Rgb = (style.getPropertyValue("--accent-2-rgb") || "34, 211, 238").trim();

    let regimeRgb = accentRgb;
    if (state.strategy === "sniper") regimeRgb = accentRgb;
    else if (regime === "high_volatility") regimeRgb = dark ? "251, 146, 60" : "217, 119, 6";
    else if (regime === "ranging") regimeRgb = dark ? "167, 139, 250" : "124, 58, 237";
    else if (regime === "trending") regimeRgb = dark ? "52, 211, 153" : "5, 150, 105";

    this._palKey = key;
    this._palCache = {
      dark,
      accentRgb,
      accent2Rgb,
      regimeRgb,
      dangerRgb: dark ? "251, 113, 133" : "190, 18, 60",
      warnRgb: dark ? "251, 191, 36" : "180, 83, 9",
      ink: dark ? "241, 245, 249" : "15, 23, 42",
    };
    return this._palCache;
  }

  invalidatePalette() {
    this._palKey = "";
  }

  getTelemetrySignals() {
    const lrn = state.learning;
    const weights = (lrn && lrn.agent_weights) || {};
    const driftAlerts = (lrn && lrn.drift_alerts) || {};
    const shortfallAlerts = (lrn && lrn.shortfall_alerts) || {};
    const anyDrift =
      hasAdwinAlert(lrn) ||
      Object.values(driftAlerts).some((d) => d && d.drift_detected) ||
      Object.keys(shortfallAlerts).length > 0;

    const activeVotes = getActiveCouncilVotes();
    const anyVeto = activeVotes.some((v) => v.vote === "VETO");
    const regime = getActiveRegime();
    const speedBoost = regime === "high_volatility" ? 1.75 : regime === "trending" ? 1.25 : 0.88;
    return { weights, anyDrift, anyVeto, activeVotes, speedBoost };
  }

  drawOnce() {
    this.render(this.getTelemetrySignals());
  }

  syncRunState() {
    if (shouldAnimateEffects()) {
      if (this._rafId === null) {
        this._lastFrameMs = 0;
        this._rafId = requestAnimationFrame((ts) => this.loop(ts));
      }
    } else {
      if (this._rafId !== null) {
        cancelAnimationFrame(this._rafId);
        this._rafId = null;
      }
      if (!document.hidden) this.drawOnce();
    }
  }

  loop(ts = 0) {
    if (!shouldAnimateEffects()) {
      this._rafId = null;
      return;
    }
    // Smooth 30 FPS cap (33ms) -> half GPU load vs 60 FPS while remaining silky-smooth
    if (!this._lastFrameMs || ts - this._lastFrameMs >= 33) {
      const dt = this._lastFrameMs ? Math.min(0.06, (ts - this._lastFrameMs) / 1000) : 0.033;
      this._lastFrameMs = ts;
      this.t += dt;
      const sig = this.getTelemetrySignals();
      if (!this.dragging) {
        const step = dt / 0.016;
        this.velYaw = this.velYaw * 0.94 + (0.0042 * sig.speedBoost) * 0.06;
        this.velPitch = this.velPitch * 0.92;
        this.yaw += this.velYaw * step;
        this.pitch = this.pitch * 0.992 + (0.24 + Math.sin(this.t * 0.45) * 0.12) * 0.008 + this.velPitch;
      }
      this.render(sig);
    }
    this._rafId = requestAnimationFrame((nextTs) => this.loop(nextTs));
  }

  drawHologramPedestal(ctx, cx, baseY, scale, pal, coreRgb) {
    // Rotating 3D Perspective Hologram Emitter Base beneath floating sphere
    const rxOuter = scale * 1.18;
    const ryOuter = scale * 0.25;

    // Upward volumetric hologram light cone
    const cone = ctx.createLinearGradient(cx, baseY, cx, baseY - scale * 1.45);
    cone.addColorStop(0, `rgba(${coreRgb}, ${pal.dark ? 0.22 : 0.11})`);
    cone.addColorStop(0.55, `rgba(${pal.accent2Rgb}, ${pal.dark ? 0.07 : 0.03})`);
    cone.addColorStop(1, "rgba(0,0,0,0)");
    ctx.beginPath();
    ctx.moveTo(cx - rxOuter * 0.72, baseY);
    ctx.lineTo(cx - scale * 0.42, baseY - scale * 1.35);
    ctx.lineTo(cx + scale * 0.42, baseY - scale * 1.35);
    ctx.lineTo(cx + rxOuter * 0.72, baseY);
    ctx.closePath();
    ctx.fillStyle = cone;
    ctx.fill();

    // 3 Concentric rotating holo rings + radial ticks
    [
      { f: 1.0, a: pal.dark ? 0.55 : 0.30, w: 1.3, dash: [10, 6], phase: this.t * 0.65 },
      { f: 0.72, a: pal.dark ? 0.45 : 0.24, w: 1.1, dash: [4, 5], phase: -this.t * 0.95 },
      { f: 0.40, a: pal.dark ? 0.65 : 0.32, w: 1.5, dash: [], phase: 0 },
    ].forEach((r) => {
      ctx.save();
      ctx.beginPath();
      if (r.dash.length) ctx.setLineDash(r.dash);
      ctx.ellipse(cx, baseY, rxOuter * r.f, ryOuter * r.f, 0, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(${r.f === 0.72 ? pal.accent2Rgb : coreRgb}, ${r.a})`;
      ctx.lineWidth = r.w;
      ctx.stroke();
      ctx.restore();
    });

    for (let k = 0; k < 12; k++) {
      const ang = (k / 12) * Math.PI * 2 + this.t * 0.45;
      const x1 = cx + Math.cos(ang) * rxOuter * 0.76;
      const y1 = baseY + Math.sin(ang) * ryOuter * 0.76;
      const x2 = cx + Math.cos(ang) * rxOuter * 0.96;
      const y2 = baseY + Math.sin(ang) * ryOuter * 0.96;
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.strokeStyle = `rgba(${coreRgb}, ${pal.dark ? 0.45 : 0.25})`;
      ctx.lineWidth = 1.0;
      ctx.stroke();
    }
  }

  render(sig) {
    const ctx = this.ctx;
    const { w, h } = this;
    const cx = w * 0.5;
    // Elevated floating center to leave space for Hologram Pedestal + Bottom HUD bar
    const cy = h * 0.41;
    const scale = Math.min(w, h) * 0.305;
    const pal = this.getPalette();
    const coreRgb = sig.anyVeto ? pal.dangerRgb : pal.regimeRgb;

    ctx.clearRect(0, 0, w, h);

    // 1. Hologram Pedestal under the levitating Quantum Core
    this.drawHologramPedestal(ctx, cx, h - 56, scale, pal, coreRgb);

    // 2. Deep Quantum Core Aura
    const aura = ctx.createRadialGradient(cx, cy, 2, cx, cy, scale * 1.48);
    aura.addColorStop(0, `rgba(${coreRgb}, ${pal.dark ? 0.34 : 0.16})`);
    aura.addColorStop(0.45, `rgba(${pal.accent2Rgb}, ${pal.dark ? 0.14 : 0.06})`);
    aura.addColorStop(1, "rgba(0,0,0,0)");
    ctx.fillStyle = aura;
    ctx.fillRect(0, 0, w, h);

    // Activate Additive Bloom ("lighter") on Dark Quantum Void for genuine luminous glow
    ctx.save();
    if (pal.dark) ctx.globalCompositeOperation = "lighter";

    if (sig.anyDrift || sig.anyVeto) {
      const pulse = (this.t * 0.85) % 1;
      ctx.beginPath();
      ctx.arc(cx, cy, scale * (0.85 + pulse * 0.65), 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(${sig.anyVeto ? pal.dangerRgb : pal.warnRgb}, ${(1 - pulse) * 0.72})`;
      ctx.lineWidth = 2.0;
      ctx.stroke();
    }

    // 3. 3D Gyroscope Rings
    const ringTilts = [
      { rx: 0.55, ry: this.t * 0.5, rgb: pal.accentRgb, r: 1.22 },
      { rx: -0.78, ry: -this.t * 0.38, rgb: pal.accent2Rgb, r: 1.10 },
      { rx: 1.22, ry: this.t * 0.25, rgb: pal.regimeRgb, r: 1.32 },
    ];
    ringTilts.forEach((ring) => {
      ctx.beginPath();
      for (let i = 0; i <= 64; i++) {
        const a = (i / 64) * Math.PI * 2;
        const x0 = Math.cos(a) * ring.r;
        const y0 = Math.sin(a) * ring.r * Math.cos(ring.rx);
        const z0 = Math.sin(a) * ring.r * Math.sin(ring.rx);
        const cr = Math.cos(ring.ry);
        const sr = Math.sin(ring.ry);
        const p = this.project(x0 * cr - z0 * sr, y0, x0 * sr + z0 * cr, scale, cx, cy);
        if (i === 0) ctx.moveTo(p.sx, p.sy);
        else ctx.lineTo(p.sx, p.sy);
      }
      ctx.strokeStyle = `rgba(${ring.rgb}, ${pal.dark ? 0.34 : 0.24})`;
      ctx.lineWidth = 1.1;
      ctx.stroke();
    });

    // 4. Geodesic Quantum Lattice
    const projPts = this.spherePts.map((pt) => this.project(pt.x, pt.y, pt.z, scale * 0.86, cx, cy));
    this.sphereEdges.forEach(([i, j]) => {
      const a = projPts[i];
      const b = projPts[j];
      const avgDepth = (a.depth + b.depth) * 0.5;
      const alpha = Math.max(0.05, Math.min(0.50, (avgDepth - 0.65) * (pal.dark ? 0.92 : 0.72)));
      ctx.beginPath();
      ctx.moveTo(a.sx, a.sy);
      ctx.lineTo(b.sx, b.sy);
      ctx.strokeStyle = `rgba(${pal.accentRgb}, ${alpha.toFixed(3)})`;
      ctx.lineWidth = avgDepth > 1.02 ? 1.15 : 0.65;
      ctx.stroke();
    });

    // 5. Strategy-Specific Inner Morph Core (6 Strategies incl. Sniper Crosshair)
    this.drawStrategyInnerCore(ctx, cx, cy, scale, pal);

    // 6. Luminous Additive Photon Field
    const drawDots = projPts.map((p) => ({
      sx: p.sx,
      sy: p.sy,
      z: p.z,
      r: 1.2 + p.depth * 1.1,
      rgb: pal.accentRgb,
      a: 0.25 + (p.depth - 0.7) * 0.85,
      bloom: false,
    }));

    this.particles.forEach((pt) => {
      pt.theta += pt.speed * sig.speedBoost;
      const x = Math.cos(pt.theta) * Math.cos(pt.phi) * pt.radius;
      const y = Math.sin(pt.phi + Math.sin(this.t * 0.6 + pt.ring) * 0.25) * pt.radius * 0.75;
      const z = Math.sin(pt.theta) * Math.cos(pt.phi) * pt.radius;
      const p = this.project(x, y, z, scale, cx, cy);
      drawDots.push({
        sx: p.sx,
        sy: p.sy,
        z: p.z,
        r: pt.size * p.depth,
        rgb: pt.ring === 0 ? pal.accentRgb : pt.ring === 1 ? pal.accent2Rgb : pal.regimeRgb,
        a: Math.min(0.95, 0.30 + (p.depth - 0.65) * 1.05),
        bloom: pal.dark && pt.size > 1.6,
      });
    });

    drawDots.sort((a, b) => b.z - a.z);
    drawDots.forEach((d) => {
      const rr = Math.max(0.7, d.r);
      if (d.bloom) {
        // Lightweight 2-circle additive halo (10x faster than per-particle createRadialGradient)
        ctx.beginPath();
        ctx.arc(d.sx, d.sy, rr * 2.8, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${d.rgb}, ${(Math.min(0.85, d.a) * 0.22).toFixed(3)})`;
        ctx.fill();
      }
      ctx.beginPath();
      ctx.arc(d.sx, d.sy, rr, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${d.rgb}, ${Math.max(0.08, Math.min(0.95, d.a)).toFixed(3)})`;
      ctx.fill();
    });

    // 7. 6-Agent Council Beams (scaled by Brier weights, Additive Bloom beams)
    this.drawCouncilBeams3D(ctx, cx, cy, scale, pal, sig);
    ctx.restore();

    // 8. Crisp readable satellite labels drawn in normal composite mode above glow
    this.drawCouncilLabels3D(ctx, cx, cy, scale, pal, sig);
  }

  drawStrategyInnerCore(ctx, cx, cy, scale, pal) {
    const strat = state.strategy;
    const innerScale = scale * 0.56;

    if (strat === "sniper") {
      // 3D Sniper Target Lock Crosshair + Counter-rotating Rangefinder Arcs
      const r1 = innerScale * 0.92;
      const r2 = innerScale * 0.58;
      ctx.beginPath();
      ctx.arc(cx, cy, r1, this.t * 1.4, this.t * 1.4 + Math.PI * 1.35);
      ctx.strokeStyle = `rgba(${pal.accentRgb}, 0.85)`;
      ctx.lineWidth = 2.0;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(cx, cy, r2, -this.t * 2.1, -this.t * 2.1 + Math.PI * 1.15);
      ctx.strokeStyle = `rgba(${pal.accent2Rgb}, 0.85)`;
      ctx.lineWidth = 1.6;
      ctx.stroke();

      [0, Math.PI / 2, Math.PI, (3 * Math.PI) / 2].forEach((a) => {
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(a) * (r2 * 0.45), cy + Math.sin(a) * (r2 * 0.45));
        ctx.lineTo(cx + Math.cos(a) * (r1 * 1.15), cy + Math.sin(a) * (r1 * 1.15));
        ctx.strokeStyle = `rgba(${pal.accentRgb}, 0.78)`;
        ctx.lineWidth = 1.3;
        ctx.stroke();
      });
      ctx.beginPath();
      ctx.arc(cx, cy, 4 + Math.sin(this.t * 7) * 1.2, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${pal.accentRgb}, 1)`;
      ctx.fill();
      return;
    }

    if (strat === "funding") {
      const R = 0.72, r = 0.28;
      ctx.beginPath();
      for (let i = 0; i <= 140; i++) {
        const u = (i / 140) * Math.PI * 2;
        const v = u * 7 + this.t * 2.2;
        const p = this.project((R + r * Math.cos(v)) * Math.cos(u), r * Math.sin(v), (R + r * Math.cos(v)) * Math.sin(u), innerScale, cx, cy);
        if (i === 0) ctx.moveTo(p.sx, p.sy);
        else ctx.lineTo(p.sx, p.sy);
      }
      ctx.strokeStyle = `rgba(${pal.accent2Rgb}, ${pal.dark ? 0.75 : 0.48})`;
      ctx.lineWidth = 1.45;
      ctx.stroke();
      return;
    }

    if (strat === "spread") {
      const vProj = Array.from({ length: 5 }, (_, idx) => {
        const ang = (idx / 5) * Math.PI * 2 + this.t * 0.55;
        return this.project(Math.cos(ang) * 0.92, Math.sin(ang * 2) * 0.34, Math.sin(ang) * 0.92, innerScale, cx, cy);
      });
      for (let i = 0; i < 5; i++) {
        const a = vProj[i];
        const b = vProj[(i + 2) % 5];
        ctx.beginPath();
        ctx.moveTo(a.sx, a.sy);
        ctx.lineTo(b.sx, b.sy);
        ctx.strokeStyle = `rgba(${pal.accent2Rgb}, ${pal.dark ? 0.58 : 0.35})`;
        ctx.lineWidth = 1.25;
        ctx.stroke();
      }
      return;
    }

    if (strat === "trend") {
      const bias = state.dirScan && state.dirScan.regime ? state.dirScan.regime.trend_bias : "bullish";
      const dir = bias === "bearish" ? -1 : 1;
      for (let s = 0; s < 3; s++) {
        ctx.beginPath();
        for (let i = 0; i <= 50; i++) {
          const frac = i / 50;
          const ang = frac * Math.PI * 4 + s * 2.1 + this.t * 2.0 * dir;
          const rad = 0.25 + (1 - Math.abs(frac - 0.5) * 1.6) * 0.55;
          const p = this.project(Math.cos(ang) * rad, (frac - 0.5) * 1.5 * -dir, Math.sin(ang) * rad, innerScale, cx, cy);
          if (i === 0) ctx.moveTo(p.sx, p.sy);
          else ctx.lineTo(p.sx, p.sy);
        }
        ctx.strokeStyle = `rgba(${pal.regimeRgb}, ${pal.dark ? 0.68 : 0.42})`;
        ctx.lineWidth = 1.4;
        ctx.stroke();
      }
      return;
    }

    if (strat === "scalp") {
      ctx.beginPath();
      for (let i = 0; i <= 100; i++) {
        const a = (i / 100) * Math.PI * 2;
        const amp = 0.18 * Math.sin(a * 10 - this.t * 5.2);
        const p = this.project(Math.cos(a) * (0.78 + amp), amp * 1.3, Math.sin(a) * (0.78 + amp), innerScale, cx, cy);
        if (i === 0) ctx.moveTo(p.sx, p.sy);
        else ctx.lineTo(p.sx, p.sy);
      }
      ctx.strokeStyle = `rgba(${pal.accentRgb}, ${pal.dark ? 0.80 : 0.55})`;
      ctx.lineWidth = 1.55;
      ctx.stroke();
      return;
    }

    ctx.beginPath();
    for (let i = 0; i <= 140; i++) {
      const a = (i / 140) * Math.PI * 2;
      const p = this.project(Math.sin(a * 3 + this.t * 1.1) * 0.85, Math.cos(a * 2 - this.t * 0.7) * 0.65, Math.sin(a * 4 + this.t * 0.9) * 0.65, innerScale, cx, cy);
      if (i === 0) ctx.moveTo(p.sx, p.sy);
      else ctx.lineTo(p.sx, p.sy);
    }
    ctx.strokeStyle = `rgba(${pal.accentRgb}, ${pal.dark ? 0.76 : 0.50})`;
    ctx.lineWidth = 1.4;
    ctx.stroke();
  }

  _getCouncilOrbitSpec(sig) {
    const isDir = STRATEGIES[state.strategy].deck === "dir";
    const defaultNames = isDir
      ? ["SCAN", "MACRO", "BOOK", "SKEPTIC", "SIZER", "EXECUTOR"]
      : ["SCAN", "FUND", "BOOK", "SKEPTIC", "SIZER", "EXECUTOR"];
    const votesByName = {};
    sig.activeVotes.forEach((v) => { votesByName[v.agent_name] = v; });
    return { defaultNames, votesByName };
  }

  drawCouncilBeams3D(ctx, cx, cy, scale, pal, sig) {
    const { defaultNames, votesByName } = this._getCouncilOrbitSpec(sig);
    defaultNames.forEach((name, idx) => {
      const voteObj = votesByName[name];
      const vote = voteObj ? voteObj.vote : "YES";
      const weight = Number(sig.weights[name] || 1.0);
      const ang = (idx / 6) * Math.PI * 2 - Math.PI / 2 + this.t * 0.16;
      const sat = this.project(Math.cos(ang) * 1.44, Math.sin(ang * 2) * 0.22, Math.sin(ang) * 1.44, scale, cx, cy);

      const isVeto = vote === "VETO";
      const isCaution = vote === "CAUTION";
      const focused = state.focusedAgent && state.focusedAgent === name;
      const dimmed = state.focusedAgent && state.focusedAgent !== name;
      const beamRgb = isVeto ? pal.dangerRgb : isCaution ? pal.warnRgb : pal.accentRgb;
      const thickness = Math.max(0.9, Math.min(3.4, 0.9 + (weight - 0.5) * 1.6)) + (focused ? 1.8 : 0);
      const beamAlpha = focused ? 0.98 : dimmed ? 0.14 : isVeto ? 0.88 : Math.min(0.80, 0.28 + (weight - 0.4) * 0.36);

      const grad = ctx.createLinearGradient(sat.sx, sat.sy, cx, cy);
      grad.addColorStop(0, `rgba(${beamRgb}, ${beamAlpha.toFixed(2)})`);
      grad.addColorStop(1, `rgba(${beamRgb}, ${focused ? 0.42 : 0.08})`);
      ctx.beginPath();
      ctx.moveTo(sat.sx, sat.sy);
      ctx.lineTo(cx, cy);
      ctx.strokeStyle = grad;
      ctx.lineWidth = isVeto ? thickness + 0.9 : thickness;
      ctx.stroke();

      const pulseFrac = (this.t * (focused ? 1.6 : 0.75 + weight * 0.3) + idx * 0.17) % 1;
      const px = sat.sx + (cx - sat.sx) * pulseFrac;
      const py = sat.sy + (cy - sat.sy) * pulseFrac;
      ctx.beginPath();
      ctx.arc(px, py, focused ? 4.0 : isVeto ? 3.0 : 2.3, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${beamRgb}, ${dimmed ? 0.25 : 0.98})`;
      ctx.fill();

      const nr = (3.4 + (weight - 0.5) * 2.0 + (focused ? 2.4 : 0)) * sat.depth;
      if (pal.dark) {
        ctx.beginPath();
        ctx.arc(sat.sx, sat.sy, nr * 2.6, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${beamRgb}, ${dimmed ? 0.08 : 0.24})`;
        ctx.fill();
      }
      ctx.beginPath();
      ctx.arc(sat.sx, sat.sy, Math.max(2.6, nr), 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${beamRgb}, ${dimmed ? 0.32 : 0.96})`;
      ctx.fill();
      if (focused) {
        ctx.beginPath();
        ctx.arc(sat.sx, sat.sy, nr + 6 + Math.sin(this.t * 8) * 1.8, 0, Math.PI * 2);
        ctx.strokeStyle = `rgba(${beamRgb}, 0.90)`;
        ctx.lineWidth = 1.5;
        ctx.stroke();
      }
    });
  }

  drawCouncilLabels3D(ctx, cx, cy, scale, pal, sig) {
    const { defaultNames, votesByName } = this._getCouncilOrbitSpec(sig);
    defaultNames.forEach((name, idx) => {
      const weight = Number(sig.weights[name] || 1.0);
      const ang = (idx / 6) * Math.PI * 2 - Math.PI / 2 + this.t * 0.16;
      const sat = this.project(Math.cos(ang) * 1.44, Math.sin(ang * 2) * 0.22, Math.sin(ang) * 1.44, scale, cx, cy);
      const focused = state.focusedAgent && state.focusedAgent === name;
      const dimmed = state.focusedAgent && state.focusedAgent !== name;
      const nr = (3.4 + (weight - 0.5) * 2.0 + (focused ? 2.4 : 0)) * sat.depth;
      ctx.font = focused ? "700 10px 'JetBrains Mono', monospace" : "700 8.5px 'JetBrains Mono', monospace";
      ctx.fillStyle = `rgba(${pal.ink}, ${focused ? 1 : dimmed ? 0.3 : Math.min(0.95, 0.5 + sat.depth * 0.45).toFixed(2)})`;
      ctx.textAlign = "center";
      ctx.fillText(agentShort(name), sat.sx, sat.sy - nr - 5);
    });
  }
}

let quantumEngine = null;
let agentMeshEngine = null;
let chartAIOverlay = null;

// ============================================================================
// CHART LIVE AI TRADING OVERLAY (AUTO-SLEEP 0 FPS / VIEWING 24 FPS · COOL GPU)
// ============================================================================
class ChartAITradingOverlay {
  constructor(overlayCanvas, fallbackCanvas) {
    this.canvas = overlayCanvas;
    this.fallbackCanvas = fallbackCanvas;
    this.ctx = overlayCanvas.getContext("2d");
    this.w = 720;
    this.h = 385;
    this.t = 0;
    this.ripples = [];
    this._rafId = null;
    this._lastFrameMs = 0;
    this._palKey = "";
    this._palCache = null;
    this.resize();
    window.addEventListener("resize", () => this.resize());
    this.syncRunState();
  }

  triggerEventRipple(kind, label) {
    if (!shouldAnimateEffects()) {
      this.drawOnce(false);
      return;
    }
    this.ripples.push({ kind, label: label || "", progress: 0 });
    this.syncRunState();
  }

  resize() {
    if (!this.canvas || !this.canvas.parentElement) return;
    const rect = this.canvas.parentElement.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    this.w = Math.max(320, rect.width);
    this.h = Math.max(240, rect.height);
    this.canvas.width = Math.round(this.w * dpr);
    this.canvas.height = Math.round(this.h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (state.candlesData && !window.LightweightCharts) {
      this.drawFallbackCandles(state.candlesData.candles || []);
    }
    this.drawOnce(shouldAnimateEffects());
  }

  drawFallbackCandles(candles) {
    const fc = this.fallbackCanvas;
    if (!fc || !candles || !candles.length) return;
    const rect = fc.parentElement.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const w = Math.max(320, rect.width);
    const h = Math.max(240, rect.height);
    fc.width = Math.round(w * dpr);
    fc.height = Math.round(h * dpr);
    const ctx = fc.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const dark = state.theme === "dark";
    ctx.fillStyle = dark ? "#060B18" : "#FFFFFF";
    ctx.fillRect(0, 0, w, h);

    const slice = candles.slice(-90);
    const highs = slice.map((c) => Number(c.high));
    const lows = slice.map((c) => Number(c.low));
    const maxP = Math.max(...highs);
    const minP = Math.min(...lows);
    const span = Math.max(1e-9, maxP - minP);
    const pad = { l: 14, r: 64, t: 28, b: 24 };
    const cw = (w - pad.l - pad.r) / slice.length;
    const mapY = (p) => pad.t + (1 - (p - minP) / span) * (h - pad.t - pad.b);

    ctx.strokeStyle = dark ? "rgba(56,189,248,0.08)" : "#F1F5F9";
    ctx.lineWidth = 1;
    ctx.font = "10px 'JetBrains Mono', monospace";
    for (let g = 0; g <= 5; g++) {
      const y = pad.t + (g / 5) * (h - pad.t - pad.b);
      ctx.beginPath();
      ctx.moveTo(pad.l, y);
      ctx.lineTo(w - pad.r, y);
      ctx.stroke();
      const px = maxP - (g / 5) * span;
      ctx.fillStyle = dark ? "#64748B" : "#94A3B8";
      ctx.fillText(fmtPx(px), w - pad.r + 6, y + 3);
    }

    let ema = Number(slice[0].close);
    const emaPts = [];
    slice.forEach((c, idx) => {
      const x = pad.l + idx * cw + cw * 0.5;
      const o = mapY(Number(c.open));
      const cl = mapY(Number(c.close));
      const hi = mapY(Number(c.high));
      const lo = mapY(Number(c.low));
      const up = Number(c.close) >= Number(c.open);
      const col = up ? (dark ? "#34D399" : "#059669") : (dark ? "#FB7185" : "#E11D48");

      ctx.strokeStyle = col;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x, hi);
      ctx.lineTo(x, lo);
      ctx.stroke();

      const bodyW = Math.max(2, cw * 0.62);
      ctx.fillStyle = col;
      ctx.fillRect(x - bodyW / 2, Math.min(o, cl), bodyW, Math.max(1.5, Math.abs(cl - o)));

      ema = Number(c.close) * 0.2 + ema * 0.8;
      emaPts.push({ x, y: mapY(ema) });
    });

    const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#34D399";
    ctx.beginPath();
    emaPts.forEach((pt, i) => {
      if (i === 0) ctx.moveTo(pt.x, pt.y);
      else ctx.lineTo(pt.x, pt.y);
    });
    ctx.strokeStyle = accent;
    ctx.lineWidth = 1.6;
    ctx.stroke();
  }

  getPalette() {
    const key = `${state.theme}|${state.strategy}`;
    if (this._palCache && this._palKey === key) return this._palCache;
    const style = getComputedStyle(document.documentElement);
    const dark = state.theme === "dark";
    this._palKey = key;
    this._palCache = {
      dark,
      accentRgb: (style.getPropertyValue("--accent-rgb") || "52, 211, 153").trim(),
      accent2Rgb: (style.getPropertyValue("--accent-2-rgb") || "34, 211, 238").trim(),
      posRgb: dark ? "52, 211, 153" : "5, 150, 105",
      negRgb: dark ? "251, 113, 133" : "190, 18, 60",
      warnRgb: dark ? "251, 191, 36" : "217, 119, 6",
      ink: dark ? "#F1F5F9" : "#0B1220",
      muted: dark ? "#94A3B8" : "#64748B",
    };
    return this._palCache;
  }

  invalidatePalette() {
    this._palKey = "";
  }

  drawOnce(withLaser = false) {
    this.render(withLaser);
  }

  syncRunState() {
    if (shouldAnimateEffects()) {
      if (this._rafId === null) {
        this._lastFrameMs = 0;
        this._rafId = requestAnimationFrame((ts) => this.loop(ts));
      }
    } else {
      if (this._rafId !== null) {
        cancelAnimationFrame(this._rafId);
        this._rafId = null;
      }
      this.ripples = [];
      if (!document.hidden) this.drawOnce(false);
    }
  }

  loop(ts = 0) {
    if (!shouldAnimateEffects()) {
      this._rafId = null;
      return;
    }
    // Smooth 24 FPS laser scan while viewing (0 FPS when sleeping)
    if (!this._lastFrameMs || ts - this._lastFrameMs >= 42) {
      const dt = this._lastFrameMs ? Math.min(0.08, (ts - this._lastFrameMs) / 1000) : 0.042;
      this._lastFrameMs = ts;
      this.t += dt;
      this.render(true);
    }
    this._rafId = requestAnimationFrame((nextTs) => this.loop(nextTs));
  }

  render(withLaser = true) {
    const ctx = this.ctx;
    const { w, h } = this;
    ctx.clearRect(0, 0, w, h);

    const badge = $("chart-ai-badge");
    const isPayoff = STRATEGIES[state.strategy].deck === "arb" && state.arbChartMode === "payoff";
    if (!state.aiOverlayEnabled || isPayoff) {
      if (badge) badge.classList.add("hidden");
      return;
    }
    if (badge) badge.classList.remove("hidden");

    const pal = this.getPalette();
    const candles = (state.candlesData && state.candlesData.candles) || [];

    if (!candles.length) {
      if (withLaser) this.drawQuantumBootScanner(ctx, w, h, pal);
      if (badge) {
        badge.textContent = state.liveFeedOffline
          ? "⚠ SÀN OFFLINE — KHÓA GIẢ LẬP"
          : "✦ AI ĐANG ĐỒNG BỘ 5 SÀN...";
      }
      return;
    }

    const rightMargin = 66;
    const plotW = Math.max(120, w - rightMargin);

    // Smooth Quantum Laser Scan Sweep (active only when viewing; skipped in Sleep 0 FPS mode)
    if (withLaser) {
      const scanX = ((this.t * 92) % (plotW + 120)) - 60;
      const sweep = ctx.createLinearGradient(scanX - 56, 0, scanX + 18, 0);
      sweep.addColorStop(0, `rgba(${pal.accentRgb}, 0)`);
      sweep.addColorStop(0.75, `rgba(${pal.accentRgb}, ${pal.dark ? 0.13 : 0.08})`);
      sweep.addColorStop(1, `rgba(${pal.accent2Rgb}, 0)`);
      ctx.fillStyle = sweep;
      ctx.fillRect(Math.max(0, scanX - 56), 0, 74, h);

      if (scanX > 0 && scanX < plotW) {
        ctx.beginPath();
        ctx.moveTo(scanX, 0);
        ctx.lineTo(scanX, h);
        ctx.strokeStyle = `rgba(${pal.accentRgb}, ${pal.dark ? 0.34 : 0.22})`;
        ctx.lineWidth = 1.15;
        ctx.stroke();

        const startIdx = Math.max(0, candles.length - 90);
        const len = candles.length - startIdx;
        const idx = startIdx + Math.max(0, Math.min(len - 1, Math.floor((scanX / plotW) * len)));
        let maxP = -Infinity;
        let minP = Infinity;
        for (let k = startIdx; k < candles.length; k += 1) {
          const hi = Number(candles[k].high);
          const lo = Number(candles[k].low);
          if (hi > maxP) maxP = hi;
          if (lo < minP) minP = lo;
        }
        const span = Math.max(1e-9, maxP - minP);
        const sy = 28 + (1 - (Number(candles[idx].close) - minP) / span) * (h - 54);

        ctx.beginPath();
        ctx.arc(scanX, sy, 4.2, 0, Math.PI * 2);
        ctx.fillStyle = `rgba(${pal.accentRgb}, 0.9)`;
        ctx.fill();
      }
    }

    const deck = STRATEGIES[state.strategy].deck;
    if (deck === "arb") {
      const opp = getSelectedOpp();
      if (opp) {
        const yShort = h * 0.34;
        const yLong = h * 0.56;
        const ribbonGrad = ctx.createLinearGradient(0, yShort, 0, yLong);
        ribbonGrad.addColorStop(0, `rgba(${pal.negRgb}, ${pal.dark ? 0.13 : 0.08})`);
        ribbonGrad.addColorStop(0.5, `rgba(${pal.accentRgb}, ${pal.dark ? 0.05 : 0.03})`);
        ribbonGrad.addColorStop(1, `rgba(${pal.posRgb}, ${pal.dark ? 0.13 : 0.08})`);
        ctx.fillStyle = ribbonGrad;
        ctx.fillRect(0, yShort, plotW, yLong - yShort);

        this._drawLevelLine(ctx, plotW, yShort, `BÁN ${opp.short_leg.exchange.toUpperCase()} · ${fmtPx(opp.short_leg.vwap_price)}`, pal.negRgb, pal.dark);
        this._drawLevelLine(ctx, plotW, yLong, `MUA ${opp.long_leg.exchange.toUpperCase()} · ${fmtPx(opp.long_leg.vwap_price)}`, pal.posRgb, pal.dark);

        if (badge) {
          const aprTxt = `${opp.net_apr_pct >= 0 ? "+" : ""}${opp.net_apr_pct.toFixed(1)}%`;
          badge.textContent = opp.overall_severity === "red_alert"
            ? `✦ AI CHẶN: LỆCH ${opp.spread_pct.toFixed(1)}% (>5%)`
            : `✦ AI KHỚP 2 CHÂN · ${opp.symbol} · ${aprTxt}/NĂM`;
        }
      } else if (badge) {
        badge.textContent = "✦ AI ĐANG SOI NẾN & SỔ LỆNH";
      }
    } else if (deck === "sniper") {
      const sig = getSelectedSniperSignal();
      if (sig) {
        // When LightweightCharts is active, real exact price lines are drawn directly on the price axis
        // via syncSniperSignalOnChart(sig) — only draw fallback proportional guide lines when TV chart isn't active.
        if (!state.tvCandleSeries) {
          const isLong = String(sig.side).toLowerCase() === "long";
          const yTp2 = isLong ? h * 0.18 : h * 0.82;
          const yTp1 = isLong ? h * 0.31 : h * 0.69;
          const yEntry = h * 0.50;
          const ySl = isLong ? h * 0.74 : h * 0.26;

          ctx.fillStyle = `rgba(${pal.posRgb}, ${pal.dark ? 0.12 : 0.07})`;
          const targetY = Number(sig.tp1_close_pct) === 100 ? yTp1 : yTp2;
          ctx.fillRect(plotW * 0.52, Math.min(yEntry, targetY), plotW * 0.48, Math.abs(yEntry - targetY));
          ctx.fillStyle = `rgba(${pal.negRgb}, ${pal.dark ? 0.12 : 0.07})`;
          ctx.fillRect(plotW * 0.52, Math.min(yEntry, ySl), plotW * 0.48, Math.abs(yEntry - ySl));

          if (sig.show_tp2 !== false) this._drawLevelLine(ctx, plotW, yTp2, `TP2${Number(sig.tp1_close_pct) === 100 ? " tham khảo" : ""} · ${fmtPx(sig.tp2)}`, pal.posRgb, pal.dark);
          this._drawLevelLine(ctx, plotW, yTp1, `TP1 · ${fmtPx(sig.tp1)}`, pal.accent2Rgb, pal.dark);
          this._drawLevelLine(ctx, plotW, yEntry, `ENTRY ${viSide(sig.side)} · ${fmtPx(sig.entry_low)}–${fmtPx(sig.entry_high)}`, pal.accentRgb, pal.dark);
          this._drawLevelLine(ctx, plotW, ySl, `HARD SL · ${fmtPx(sig.stop_loss)}`, pal.negRgb, pal.dark);
        }

        if (badge) {
          const curChartSym = state.inspector.currentSymbol || $("sniper-chart-symbol")?.value || "";
          const savedCnt = ((state.sniper && Array.isArray(state.sniper.signals)) ? state.sniper.signals.length : 0);
          if (sig.symbol === curChartSym) {
            const sc = (sig.entry_review?.score ?? Math.round(Number(sig.confluence_score || 0)));
            const grUp = String(sig.grade || "").toUpperCase();
            const tier = (grUp === "S" || sc >= 90) && grUp !== "REJECTED"
              ? "💎 S-TIER"
              : (sc >= 80 && grUp !== "REJECTED" ? "🏆 A+" : `🔥 ${sc}đ`);
            badge.textContent = `${tier} · ${sig.symbol} ${viSide(sig.side)} (${sig.suggested_leverage}×) · Vào ${fmtPx(sig.entry_low)}–${fmtPx(sig.entry_high)} | TP1 ${fmtPx(sig.tp1)} | SL ${fmtPx(sig.stop_loss)}`;
          } else {
            badge.textContent = state.liveScanNote || `⚛ QUANT SCAN · ${curChartSym || "28 CẶP"} · các chiến lược (${savedCnt} KÈO đủ điểm)`;
          }
        }
      } else if (badge) {
        badge.textContent = state.liveScanNote || "⚛ QUANT SCAN · 28 CẶP · các chiến lược (BINARY GATE 0/1)";
      }
    } else {
      const meta = STRATEGIES[state.strategy];
      const matched = state.dirScan && Array.isArray(state.dirScan.signals)
        ? state.dirScan.signals.find((s) => s.strategy_kind === meta.kind)
        : null;
      if (matched) {
        const isLong = matched.side === "long";
        const yTp = isLong ? h * 0.22 : h * 0.78;
        const yEntry = h * 0.50;
        const ySl = isLong ? h * 0.74 : h * 0.26;

        ctx.fillStyle = `rgba(${pal.posRgb}, ${pal.dark ? 0.13 : 0.08})`;
        ctx.fillRect(plotW * 0.55, Math.min(yEntry, yTp), plotW * 0.45, Math.abs(yEntry - yTp));
        ctx.fillStyle = `rgba(${pal.negRgb}, ${pal.dark ? 0.13 : 0.08})`;
        ctx.fillRect(plotW * 0.55, Math.min(yEntry, ySl), plotW * 0.45, Math.abs(yEntry - ySl));

        this._drawLevelLine(ctx, plotW, yTp, `CHỐT LỜI · ${fmtPx(matched.take_profit)}`, pal.posRgb, pal.dark);
        this._drawLevelLine(ctx, plotW, yEntry, `AI ${viSide(matched.side)} · ${fmtPx(matched.entry_price)}`, pal.accentRgb, pal.dark);
        this._drawLevelLine(ctx, plotW, ySl, `CẮT LỖ · ${fmtPx(matched.stop_loss)}`, pal.negRgb, pal.dark);

        if (badge) badge.textContent = `✦ TÍN HIỆU AI: ${viSide(matched.side)} ${matched.symbol}`;
      } else {
        const regime = state.dirScan && state.dirScan.regime ? state.dirScan.regime : null;
        if (badge) {
          badge.textContent = regime
            ? `✦ AI DÒ SÓNG · ${viRegime(regime.state)} · ADX ${regime.adx}`
            : "✦ AI ĐANG DÒ ĐIỂM VÀO";
        }
      }
    }

    if (state.focusedAgent) {
      const fLabel = `✦ ĐANG SOI: ${agentShort(state.focusedAgent)}`;
      ctx.font = "700 10px 'JetBrains Mono', monospace";
      const tw = ctx.measureText(fLabel).width + 14;
      const fx = Math.max(12, plotW - tw - 12);
      ctx.fillStyle = pal.dark ? "rgba(4, 7, 17, 0.90)" : "rgba(255, 255, 255, 0.94)";
      ctx.fillRect(fx, 10, tw, 19);
      ctx.strokeStyle = `rgba(${pal.accentRgb}, 0.8)`;
      ctx.lineWidth = 1.2;
      ctx.strokeRect(fx, 10, tw, 19);
      ctx.fillStyle = `rgba(${pal.accentRgb}, 1)`;
      ctx.fillText(fLabel, fx + 7, 23);
    }

    const keepRipples = [];
    for (const rp of this.ripples) {
      rp.progress += 0.024;
      if (rp.progress >= 1.0) continue;
      keepRipples.push(rp);

      const rRgb = rp.kind === "veto" ? pal.negRgb : rp.kind === "telegram" ? pal.warnRgb : pal.accentRgb;
      const rx = plotW * 0.68;
      const ry = h * 0.48;
      const rad = 12 + rp.progress * 115;
      ctx.beginPath();
      ctx.arc(rx, ry, rad, 0, Math.PI * 2);
      ctx.strokeStyle = `rgba(${rRgb}, ${(1 - rp.progress) * 0.72})`;
      ctx.lineWidth = 2.2;
      ctx.stroke();

      if (rp.label) {
        ctx.font = "700 11px 'JetBrains Mono', monospace";
        const tw = ctx.measureText(rp.label).width + 16;
        const tx = Math.max(12, rx - tw * 0.5);
        const ty = Math.max(24, ry - 18 - rp.progress * 26);
        ctx.globalAlpha = Math.max(0, 1 - rp.progress * 0.9);
        ctx.fillStyle = pal.dark ? "rgba(4, 7, 17, 0.92)" : "rgba(255, 255, 255, 0.95)";
        ctx.fillRect(tx, ty, tw, 20);
        ctx.strokeStyle = `rgba(${rRgb}, 0.85)`;
        ctx.lineWidth = 1.2;
        ctx.strokeRect(tx, ty, tw, 20);
        ctx.fillStyle = `rgba(${rRgb}, 1)`;
        ctx.fillText(rp.label, tx + 8, ty + 14);
        ctx.globalAlpha = 1;
      }
    }
    this.ripples = keepRipples;
  }

  _drawLevelLine(ctx, plotW, y, label, rgb, dark) {
    ctx.save();
    ctx.setLineDash([5, 4]);
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(plotW, y);
    ctx.strokeStyle = `rgba(${rgb}, ${dark ? 0.72 : 0.62})`;
    ctx.lineWidth = 1.15;
    ctx.stroke();
    ctx.restore();

    ctx.font = "700 9.5px 'JetBrains Mono', monospace";
    const tw = ctx.measureText(label).width + 12;
    const rx = Math.max(8, plotW - tw - 24);
    ctx.fillStyle = dark ? "rgba(4, 7, 17, 0.88)" : "rgba(255, 255, 255, 0.92)";
    ctx.fillRect(rx, y - 16, tw, 15);
    ctx.strokeStyle = `rgba(${rgb}, 0.58)`;
    ctx.lineWidth = 1;
    ctx.strokeRect(rx, y - 16, tw, 15);
    ctx.fillStyle = `rgba(${rgb}, 1)`;
    ctx.fillText(label, rx + 6, y - 5);
  }

  drawQuantumBootScanner(ctx, w, h, pal) {
    const cx = w * 0.5;
    const cy = h * 0.50;
    for (let layer = 0; layer < 2; layer++) {
      ctx.beginPath();
      for (let x = 0; x <= w; x += 6) {
        const y =
          cy +
          Math.sin(x * 0.016 + this.t * (2.2 + layer) + layer * 1.4) * (24 - layer * 7) +
          Math.cos(x * 0.035 - this.t * 1.6) * 10;
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle = `rgba(${layer === 0 ? pal.accentRgb : pal.accent2Rgb}, ${pal.dark ? 0.45 : 0.30})`;
      ctx.lineWidth = 1.6;
      ctx.stroke();
    }
    const r = ((this.t * 65) % 110) + 18;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.strokeStyle = `rgba(${pal.accentRgb}, ${Math.max(0, 0.45 - r / 260)})`;
    ctx.lineWidth = 1.4;
    ctx.stroke();

    ctx.font = "700 11px 'JetBrains Mono', monospace";
    ctx.fillStyle = pal.ink;
    ctx.textAlign = "center";
    ctx.fillText(
      state.liveFeedOffline
        ? "MẤT KẾT NỐI SÀN — PRODUCTION ĐANG KHÓA DỮ LIỆU GIẢ LẬP"
        : "AI ĐANG ĐỒNG BỘ DỮ LIỆU NẾN & SỔ LỆNH 5 SÀN...",
      cx,
      h - 24
    );
    ctx.textAlign = "left";
  }
}

// ============================================================================
// INDEPENDENT 10-NODE QUANTUM BINARY NEURAL MESH (6-STAGE QUANT PIPELINE)
// ============================================================================
class AgentNeuralMeshEngine {
  constructor(canvas, stageEl) {
    this.canvas = canvas;
    this.stageEl = stageEl;
    this.ctx = canvas.getContext("2d");
    this.w = 960;
    this.h = 204;
    this.t = 0;
    this.selectedId = "BINARY";
    this.hoveredId = null;
    this.pulseWave = -1;
    this.cachedNodes = [];
    this._rafId = null;
    this._lastFrameMs = 0;
    this._palKey = "";
    this._palCache = null;

    this.edges = [
      // Stage 0 -> Stage 1 (3 Parallel Alpha Engines)
      { from: "UNIVERSE", to: "SCAN", stage: 0, curve: -18 },
      { from: "UNIVERSE", to: "SPEC2", stage: 0, curve: 0 },
      { from: "UNIVERSE", to: "BOOK", stage: 0, curve: 18 },
      // Stage 1 -> Stage 2 (OI/PDH Liquidity & Macro Shield)
      { from: "SCAN", to: "OI_LIQ", stage: 1, curve: -10 },
      { from: "SPEC2", to: "OI_LIQ", stage: 1, curve: -8 },
      { from: "SPEC2", to: "SKEPTIC", stage: 1, curve: 8 },
      { from: "BOOK", to: "OI_LIQ", stage: 1, curve: -14 },
      { from: "BOOK", to: "SKEPTIC", stage: 1, curve: 10 },
      // Stage 2 -> Stage 3 (Kelly Risk & Binary Gate 0/1)
      { from: "OI_LIQ", to: "SIZER", stage: 2, curve: -10 },
      { from: "OI_LIQ", to: "BINARY", stage: 2, curve: 10 },
      { from: "SKEPTIC", to: "SIZER", stage: 2, curve: -10, guard: true },
      { from: "SKEPTIC", to: "BINARY", stage: 2, curve: 10, guard: true },
      // Stage 3 -> Stage 4 (Adversarial Bull-Bear AI / Quant Exec)
      { from: "SIZER", to: "EXECUTOR", stage: 3, curve: -12 },
      { from: "BINARY", to: "EXECUTOR", stage: 3, curve: 12 },
      // Stage 4 -> Stage 5 (Closed-Loop Self-Learning Quant Brain)
      { from: "EXECUTOR", to: "BRAIN", stage: 4, curve: 0 },
      // Closed-loop Self-Learning Feedback Rays (Brain -> Kelly Risk & Alpha Engine)
      { from: "BRAIN", to: "SIZER", stage: 4, curve: -44, feedback: true },
      { from: "BRAIN", to: "BINARY", stage: 4, curve: 44, feedback: true },
    ];

    this.packets = this.edges.map((e, idx) => ({
      edgeIdx: idx,
      progress: (idx * 0.19) % 1,
      speed: e.feedback ? 0.0045 : 0.0085 + (idx % 3) * 0.0018,
    }));

    this.resize();
    this._bindInteractions();
    window.addEventListener("resize", () => this.resize());
    this.syncRunState();
  }

  resize() {
    if (!this.canvas || !this.canvas.parentElement) return;
    const rect = this.canvas.parentElement.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    this.w = Math.max(300, rect.width);
    this.h = Math.max(180, rect.height);
    this.canvas.width = Math.round(this.w * dpr);
    this.canvas.height = Math.round(this.h * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.buildLiveNodes();
    this.drawOnce();
  }

  triggerTracePulse() {
    this.pulseWave = 0.0;
  }

  _bindInteractions() {
    if (!this.stageEl) return;
    const hitNode = (clientX, clientY) => {
      const rect = this.canvas.getBoundingClientRect();
      const x = clientX - rect.left;
      const y = clientY - rect.top;
      for (const n of this.cachedNodes) {
        if (Math.hypot(x - n.x, y - n.y) <= n.r + 12) return n.id;
      }
      return null;
    };
    this.stageEl.addEventListener("pointermove", (e) => {
      const id = hitNode(e.clientX, e.clientY);
      if (id !== this.hoveredId) {
        this.hoveredId = id;
        state.focusedAgent = this._mapNodeToAgentName(id);
        if (id) {
          this.renderInspector(id);
        }
      }
    });
    this.stageEl.addEventListener("pointerleave", () => {
      this.hoveredId = null;
      state.focusedAgent = null;
      this.renderInspector(this.selectedId);
    });
    this.stageEl.addEventListener("click", (e) => {
      const id = hitNode(e.clientX, e.clientY);
      if (id) {
        this.selectedId = id;
        state.focusedAgent = this._mapNodeToAgentName(id);
        this.renderInspector(id);
        const n = this.cachedNodes.find((x) => x.id === id);
        if (n) pulsePanels(n.vote === "VETO" ? "veto" : "check", `SOI ${n.label}`);
      }
    });
  }

  _mapNodeToAgentName(nodeId) {
    if (!nodeId) return null;
    if (nodeId === "SPEC2") return STRATEGIES[state.strategy].deck === "dir" ? "MACRO" : "FUND";
    if (nodeId === "OI_LIQ") return "BOOK";
    if (nodeId === "BINARY") return "EXECUTOR";
    if (["SCAN", "BOOK", "SKEPTIC", "SIZER", "EXECUTOR"].includes(nodeId)) return nodeId;
    return null;
  }

  buildLiveNodes() {
    const deck = STRATEGIES[state.strategy].deck;
    const isSniper = deck === "sniper";
    const isDir = deck === "dir";
    const specKey = isDir || isSniper ? "MACRO" : "FUND";
    const weights = (state.learning && state.learning.agent_weights) || {};
    const votes = getActiveCouncilVotes();
    const voteMap = {};
    votes.forEach((v) => { voteMap[v.agent_name] = v; });

    const uni = state.universe;
    const lrn = state.learning;
    const opp = getSelectedOpp();
    const scanned = uni ? uni.total_symbols_scanned : state.opportunities.length;
    const arbN = uni ? (uni.arbitrage_symbols || []).length : 12;
    const dirN = uni ? (uni.directional_symbols || []).length : 7;
    const closedN = lrn ? Number(lrn.total_closed_trades || 0) : 0;
    const adwinFlag = hasAdwinAlert(lrn);
    const driftCount = lrn ? Object.values(lrn.drift_alerts || {}).filter((d) => d && d.drift_detected).length : 0;

    if (isSniper) {
      const sn = state.sniper || {};
      const scanLog = (state.sniperScanLog && state.sniperScanLog.length)
        ? state.sniperScanLog
        : (Array.isArray(sn.recent_scan_log) ? sn.recent_scan_log : []);
      const curSym = state.inspector.currentSymbol || $("sniper-chart-symbol")?.value || "BTC/USDT";
      const curItem = scanLog.find((x) => x.symbol === curSym) || null;
      const curScore = Number(curItem?.best_score || 0);
      const curSetup = String(curItem?.best_setup || "").toUpperCase();
      const curObi = Number(curItem?.obi || 0);
      const curCvd = Number(curItem?.cvd_60s_usd || 0);
      const curCvdBuy = Number(curItem?.cvd_buy_ratio_60s ?? 0.5);
      const curLiq = Number(curItem?.liq_60s_usd || 0);
      const curOi = curItem?.oi_delta_5m_pct;
      const hasPdhPdl = Boolean(curItem?.pdh_price && curItem?.pdl_price);
      const curTf = String(state.inspector.currentTf || $("sniper-chart-tf")?.value || "5m").toUpperCase();
      const signalCount = sn.analysis?.diagnostics?.signals_24h ?? 0;
      const shieldAllow = state.intel?.market_shield?.sniper_level === "CLEAR";
      const approved = ["LONG","SHORT"].includes(curItem?.decision_action);

      const isSweepHit = curScore >= 50 && (curSetup.includes("SFP") || curSetup.includes("FLUSH") || curSetup.includes("CVD") || curSetup.includes("VALUE_AREA") || curSetup.includes("OI_TRAPPED"));
      const isBreakHit = curScore >= 50 && (curSetup.includes("SQUEEZE") || curSetup.includes("ORB") || curSetup.includes("LAGGARD") || curSetup.includes("STRUCTURE") || curSetup.includes("RETEST") || curSetup.includes("FVG"));
      const isFlowHit = curScore >= 50 || Math.abs(curObi) >= 0.2 || Math.abs(curCvd) >= 25000;
      const isOiActive = (curOi != null && Math.abs(Number(curOi)) >= 0.25) || curLiq >= 100000 || hasPdhPdl;
      const binaryBit = approved ? 1 : curItem?.short_reason_vi === "HARD_BLOCK" ? 0 : -1;

      const sniperDefs = [
        {
          id: "UNIVERSE", label: "QUANT MATRIX", code: "Q", nx: 0.055, ny: 0.48, stage: 0,
          vote: "YES", score: 0.98, weight: 1.0, role: "Ma trận lượng tử đa khung theo universe",
          shortTask: `${curSym.replace("/USDT", "")} · ${curTf}`,
          reason: `Đang quét lượng tử ${curSym} (${curTf} · ${formatTfBiasCompact(curItem?.tf_bias)}) · Đã đồng bộ ${scanLog.length}/${Number(curItem?.total || 28)} cặp thời gian thực.`,
        },
        {
          id: "SCAN", label: "SFP/FLUSH α1", code: "α1", nx: 0.205, ny: 0.16, stage: 1,
          vote: isSweepHit ? "YES" : "CAUTION", score: isSweepHit ? 0.92 : 0.48, weight: 1.0,
          role: "Động cơ Quét Râu SFP & Micro Flush (#1, #2)",
          shortTask: isSweepHit ? `${curScore.toFixed(0)}đ [1]` : "SCAN [~]",
          reason: isSweepHit ? `${curSym}: Kích hoạt ${curItem.best_setup} (${curScore.toFixed(0)}/100đ).` : `${curSym}: Chưa xuất hiện bẫy quét thanh khoản SFP / Micro Flush.`,
        },
        {
          id: "SPEC2", label: "SQUEEZE/ORB", code: "α2", nx: 0.205, ny: 0.48, stage: 1,
          vote: isBreakHit ? "YES" : "CAUTION", score: isBreakHit ? 0.92 : 0.48, weight: 1.0,
          role: "Động cơ Nén Squeeze · Phiên ORB · BTC Laggard (#5–#7)",
          shortTask: isBreakHit ? `${curScore.toFixed(0)}đ [1]` : "SCAN [~]",
          reason: isBreakHit ? `${curSym}: Phát hiện phá biên ${curItem.best_setup} (${curScore.toFixed(0)}/100đ).` : `${curSym}: Chưa phá biên nén Squeeze / Phiên Âu-Mỹ / Alt chạy bù BTC.`,
        },
        {
          id: "BOOK", label: "CVD / OBI α3", code: "α3", nx: 0.205, ny: 0.80, stage: 1,
          vote: isFlowHit ? "YES" : "CAUTION",
          score: Math.abs(curCvd) >= 25000 || Math.abs(curObi) >= 0.2 ? 0.90 : 0.62,
          weight: 1.0,
          role: "Động cơ Dòng tiền khớp thật CVD + OBI L2 (#3, #4, #8)",
          shortTask: Math.abs(curCvd) >= 1000 ? `CVD ${curCvd >= 0 ? "+" : "-"}$${(Math.abs(curCvd) / 1000).toFixed(0)}K` : `OBI ${curObi >= 0 ? "+" : ""}${curObi.toFixed(2)}`,
          reason: `${curSym}: CVD 60s ${curCvd >= 0 ? "+" : "-"}$${Math.round(Math.abs(curCvd)).toLocaleString("en-US")} (Mua ${Math.round(curCvdBuy * 100)}%) · OBI ${curObi >= 0 ? "+" : ""}${curObi.toFixed(2)}.`,
        },
        {
          id: "OI_LIQ", label: "OI · PDH/PDL", code: "Ω", nx: 0.385, ny: 0.26, stage: 2,
          vote: isOiActive ? "YES" : "CAUTION", score: isOiActive ? 0.88 : 0.64, weight: 1.0,
          role: "Bộ lọc Phái sinh ΔOI 5m · Đỉnh/Đáy ngày PDH/PDL · Thanh lý 60s",
          shortTask: curOi != null ? `ΔOI ${Number(curOi) >= 0 ? "+" : ""}${Number(curOi).toFixed(1)}%` : (hasPdhPdl ? "PDH/PDL [1]" : `LIQ $${Math.round(curLiq / 1000)}K`),
          reason: `${curSym}: ΔOI 5p ${curOi != null ? `${Number(curOi) >= 0 ? "+" : ""}${Number(curOi).toFixed(2)}%` : "đang nạp"} · Cụm cháy 60s $${Math.round(curLiq).toLocaleString("en-US")} · ${hasPdhPdl ? `PDH ${fmtPx(curItem.pdh_price)} / PDL ${fmtPx(curItem.pdl_price)}` : "Đang cập nhật PDH/PDL"}.`,
        },
        {
          id: "SKEPTIC", label: "MACRO SHIELD", code: "Σ", nx: 0.385, ny: 0.72, stage: 2,
          vote: shieldAllow ? "YES" : "CAUTION", score: shieldAllow ? 0.96 : 0.10, weight: 1.0,
          role: "Lá chắn lượng tử Tin Mỹ (CPI/FOMC), Hack & Trend Day BTC",
          shortTask: shieldAllow ? "CLEAR" : "CHECK",
          reason: state.intel?.market_shield?.summary_line_vi || "Chưa có xác nhận tin tức.",
        },
        {
          id: "SIZER", label: "THANH KHOẢN", code: "λ", nx: 0.565, ny: 0.26, stage: 3,
          vote: approved ? "YES" : "CAUTION", score: Number(curItem?.components?.execution || 0)/100, weight: 1.0, role: "Độ sâu sổ lệnh và chi phí",
          shortTask: approved ? "ĐẠT" : "ĐANG XÉT",
          reason: "Kiểm tra chênh lệch giá, phí và độ sâu theo khối lượng tham chiếu.",
        },
        {
          id: "BINARY", label: "BINARY GATE", code: "01", nx: 0.565, ny: 0.72, stage: 3,
          vote: binaryBit === 1 ? "YES" : binaryBit === 0 ? "VETO" : "CAUTION",
          score: Math.min(0.99, Math.max(0.15, curScore / 100)),
          weight: 1.0,
          role: "Cổng kiểm tra điểm hội tụ, điều kiện entry và chuẩn A+",
          shortTask: binaryBit === 1 ? `BIT [1] ${curScore.toFixed(0)}đ` : curScore >= (state.sniper?.analysis?.threshold ?? 70) ? `BIT [~] ${curScore.toFixed(0)}đ` : `BIT [0] ${curScore.toFixed(0)}đ`,
          reason: curItem?.short_reason_vi || "Chờ dữ liệu để kiểm tra điều kiện phát phiếu.",
        },
        {
          id: "EXECUTOR", label: "AI SHADOW", code: "Ψ", nx: 0.755, ny: 0.48, stage: 4,
          vote: "CAUTION", score: 0, weight: 0,
          role: "AI phản biện sau khi Telegram xác nhận gửi",
          shortTask: "SHADOW",
          reason: "AI đọc bản chụp đã lưu. Nhận xét chỉ để tham khảo và không phủ quyết phiếu.",
        },
        {
          id: "BRAIN", label: "TÍN HIỆU", code: "∞", nx: 0.925, ny: 0.48, stage: 5,
          vote: "CAUTION", score: 0, weight: 0, role: "Nhật ký phân tích",
          shortTask: signalCount + " / 24H",
          reason: "Số tín hiệu đạt điều kiện trong 24 giờ qua. Xem nhật ký để biết lý do loại các tín hiệu khác.",
        },
      ];

      this.cachedNodes = sniperDefs.map((d) => ({
        ...d,
        x: d.nx * this.w,
        y: d.ny * this.h,
        r: (d.id === "EXECUTOR" || d.id === "BRAIN") ? 17.5 : (d.stage === 1 ? 13.5 : 15),
      }));
      return this.cachedNodes;
    }

    const getVote = (name, fallbackRole, fallbackReason) => {
      const v = voteMap[name];
      return {
        vote: v ? v.vote : "YES",
        score: v ? Number(v.score || 0.8) : 0.82,
        role: (AGENT_VI[name] && AGENT_VI[name].role) || fallbackRole,
        reason: v ? v.reason : fallbackReason,
        weight: Number(weights[name] || 1.0),
      };
    };

    const dirStratLabel =
      state.strategy === "trend"
        ? "DONCHIAN α1"
        : state.strategy === "scalp"
          ? "SCALP M5 α1"
          : "REVERT α1";
    const scanInfo = getVote("SCAN", isDir ? dirStratLabel : "Động cơ Alpha 5 sàn", opp ? `${opp.symbol} · ${opp.net_apr_pct.toFixed(1)}%` : "Đang quét 5 sàn");
    const specInfo = getVote(specKey, isDir ? "BTC Z-Score & DVOL" : "Độ bền Funding 2σ", isDir ? "Theo dõi BTC + DVOL" : "Đo độ bền phí Funding");
    const bookInfo = getVote("BOOK", "Sổ lệnh L2 VWAP & OBI", "Kiểm tra độ sâu L2 & trượt giá");
    const skepticInfo = getVote("SKEPTIC", "Lá chắn phản biện & k-NN", "Soi bẫy lệch giá & hồi ức k-NN");
    const sizerInfo = getVote("SIZER", isDir ? "Vốn Kelly 1% & BE/Trail" : "Kelly HWM 4 tầng & Core 60/40", isDir ? "1% vốn · BE 1.2R · Trail 1.8R" : "HWM 4 tầng + Core 60/40");
    const execInfo = getVote("EXECUTOR", isDir ? "Thực thi Limit Maker" : "Thực thi CLOID + Dead-Man 90s", isDir ? "Limit Maker / Báo Tele" : "CLOID + Dead-Man 90s");
    const modeTxt = $("select-mode")?.value === "live" ? "LIVE [1]" : "TELE [1]";
    const dvolVal = state.btcContext?.deribit_dvol ?? lrn?.btc_context?.deribit_dvol;
    const allVotesPass = ![scanInfo, specInfo, bookInfo, skepticInfo, sizerInfo, execInfo].some((x) => x.vote === "VETO");
    const anyVoteWarn = [scanInfo, specInfo, bookInfo, skepticInfo, sizerInfo, execInfo].some((x) => x.vote === "CAUTION");
    const binaryVote = !allVotesPass ? "VETO" : anyVoteWarn ? "CAUTION" : "YES";

    // Clean 10-Node Quantum Binary Neural Topology for Arbitrage & Directional Desks
    const defs = [
      {
        id: "UNIVERSE", label: isDir ? "HTF MATRIX" : "QUANT MATRIX", code: "Q", nx: 0.055, ny: 0.48, stage: 0,
        vote: "YES", score: 0.98, weight: 1.0, role: isDir ? "Ma trận xu hướng lớn H1" : "Ma trận quét động 5 sàn",
        shortTask: isDir ? `${($("dir-tf")?.value || "15m").toUpperCase()}` : `${arbN}A / ${dirN}D`,
        reason: isDir ? "Lọc xu hướng chính trên khung H1 (EMA21/55/200) trước khi kích hoạt Alpha." : (uni ? `Quét động ${scanned} cặp → ${arbN} Arb / ${dirN} Xu hướng.` : "Quét toàn sàn 5 venue."),
      },
      {
        id: "SCAN", label: isDir ? dirStratLabel : "FUNDING α1", code: "α1", nx: 0.205, ny: 0.16, stage: 1,
        ...scanInfo,
        shortTask: opp && !isDir ? opp.symbol.replace("/USDT", "") : ($("dir-symbol")?.value || "BTC").replace("/USDT", ""),
      },
      {
        id: "SPEC2", label: isDir ? "MACRO BTC α2" : "SPREAD 2σ α2", code: "α2", nx: 0.205, ny: 0.48, stage: 1,
        ...specInfo,
        shortTask: isDir ? `z=${Number(state.btcContext?.btc_15m_zscore ?? lrn?.btc_context?.btc_15m_zscore ?? 0).toFixed(1)}` : (opp ? `σ=${opp.stability_score.toFixed(2)}` : "2σ"),
      },
      {
        id: "BOOK", label: "L2 DEPTH α3", code: "α3", nx: 0.205, ny: 0.80, stage: 1,
        ...bookInfo,
        shortTask: `${bookInfo.weight.toFixed(2)}×`,
      },
      {
        id: "OI_LIQ", label: "DVOL · LIQ", code: "Ω", nx: 0.385, ny: 0.26, stage: 2,
        vote: dvolVal && Number(dvolVal) >= 75 ? "CAUTION" : "YES",
        score: dvolVal && Number(dvolVal) >= 75 ? 0.58 : 0.90,
        weight: 1.0,
        role: "Cảm biến Biến động Deribit DVOL & Cụm Thanh Lý",
        shortTask: dvolVal ? `DVOL ${Number(dvolVal).toFixed(0)}` : "CALM [1]",
        reason: `Deribit DVOL: ${dvolVal ? Number(dvolVal).toFixed(1) : "ổn định"} · Theo dõi biến động ẩn & áp lực thanh lý liên sàn.`,
      },
      {
        id: "SKEPTIC", label: "MACRO SHIELD", code: "Σ", nx: 0.385, ny: 0.72, stage: 2,
        ...skepticInfo,
        shortTask: skepticInfo.vote === "VETO" ? "VETO [0]" : `${skepticInfo.weight.toFixed(2)}×`,
      },
      {
        id: "SIZER", label: "KELLY RISK", code: "λ", nx: 0.565, ny: 0.26, stage: 3,
        ...sizerInfo,
        shortTask: `${viVote(sizerInfo.vote)}`,
      },
      {
        id: "BINARY", label: "BINARY GATE", code: "01", nx: 0.565, ny: 0.72, stage: 3,
        vote: binaryVote,
        score: binaryVote === "YES" ? 0.96 : binaryVote === "CAUTION" ? 0.62 : 0.12,
        weight: 1.0,
        role: "Cổng Quyết Định Nhị Phân Lượng Tử (0/1 Hard Gate)",
        shortTask: binaryVote === "YES" ? "BIT [1] PASS" : binaryVote === "VETO" ? "BIT [0] LOCK" : "BIT [~] WAIT",
        reason: binaryVote === "YES"
          ? "BIT [1] ĐỒNG THUẬN: Toàn bộ bộ lọc lượng tử thông qua."
          : binaryVote === "VETO"
            ? "BIT [0] KHÓA CỨNG: Có ít nhất 1 bộ lọc phát hiện bẫy / rủi ro."
            : "BIT [~] THẬN TRỌNG: Đang chờ đủ điều kiện xác nhận sạch.",
      },
      {
        id: "EXECUTOR", label: isDir ? "QUANT EXEC" : "CLOID EXEC", code: "Ψ", nx: 0.755, ny: 0.48, stage: 4,
        ...execInfo,
        shortTask: execInfo.vote === "VETO" ? "LOCK [0]" : modeTxt,
      },
      {
        id: "BRAIN", label: "ADWIN BRAIN", code: "∞", nx: 0.925, ny: 0.48, stage: 5,
        vote: adwinFlag || driftCount > 0 ? "CAUTION" : "YES",
        score: adwinFlag || driftCount > 0 ? 0.58 : 0.95,
        weight: 1.0,
        role: "Lõi tự học lượng tử V3.4 (ADWIN · Meta-Labeler · k-NN)",
        shortTask: adwinFlag ? "DRIFT!" : `${closedN} mẫu ∞`,
        reason: `${lrn?.mode === "active" ? "TỰ ĐỘNG" : "QUAN SÁT"} · ${closedN} lệnh đã học · ADWIN ${adwinFlag ? "Cảnh báo lệch phân phối" : "Ổn định"}.`,
      },
    ];

    this.cachedNodes = defs.map((d) => ({
      ...d,
      x: d.nx * this.w,
      y: d.ny * this.h,
      r: (d.id === "EXECUTOR" || d.id === "BRAIN") ? 17.5 : (d.stage === 1 ? 13.5 : 15),
    }));
    return this.cachedNodes;
  }

  getPalette() {
    const key = `${state.theme}|${state.strategy}`;
    if (this._palCache && this._palKey === key) return this._palCache;
    const style = getComputedStyle(document.documentElement);
    const dark = state.theme === "dark";
    this._palKey = key;
    this._palCache = {
      dark,
      accentRgb: (style.getPropertyValue("--accent-rgb") || "52, 211, 153").trim(),
      accent2Rgb: (style.getPropertyValue("--accent-2-rgb") || "34, 211, 238").trim(),
      warnRgb: dark ? "251, 191, 36" : "217, 119, 6",
      vetoRgb: dark ? "251, 113, 133" : "190, 18, 60",
      surface: dark ? "#0A1124" : "#FFFFFF",
      text: dark ? "#F1F5F9" : "#0B1220",
      muted: dark ? "#94A3B8" : "#64748B",
    };
    return this._palCache;
  }

  invalidatePalette() {
    this._palKey = "";
  }

  syncInspectorAndHeader() {
    const nodes = this.buildLiveNodes();
    const anyVeto = nodes.some((n) => n.vote === "VETO");
    const anyCaution = nodes.some((n) => n.vote === "CAUTION");
    const pill = $("mesh-verdict-pill");
    if (pill) {
      pill.textContent = anyVeto ? "ĐÃ CHẶN" : anyCaution ? "CHÚ Ý" : "ĐỒNG BỘ";
      pill.className = `lux-pill mono ${anyVeto ? "pill-veto" : anyCaution ? "pill-warn" : "pill-pass"}`;
    }

    this.renderInspector(this.hoveredId || this.selectedId);
  }

  renderInspector(nodeId) {
    const nodes = this.cachedNodes.length ? this.cachedNodes : this.buildLiveNodes();
    const node = nodes.find((n) => n.id === nodeId) || nodes[nodes.length - 2];
    if (!node) return;

    const pct = Math.round(Math.max(0, Math.min(1, node.score)) * 100);
    if ($("insp-role")) $("insp-role").textContent = node.role.toUpperCase();
    if ($("insp-name")) $("insp-name").textContent = node.label;
    const badge = $("insp-badge");
    if (badge) {
      badge.textContent = `${viVote(node.vote)} · ${Number(node.weight || 1).toFixed(2)}×`;
      badge.className = `lux-pill mono ${node.vote === "VETO" ? "pill-veto" : node.vote === "CAUTION" ? "pill-warn" : "pill-pass"}`;
    }
    if ($("insp-score")) $("insp-score").textContent = `${pct}%`;
    if ($("insp-bar-fill")) $("insp-bar-fill").style.width = `${pct}%`;
    if ($("insp-reason")) $("insp-reason").textContent = node.reason;

    const feed = $("mesh-live-feed");
    if (!feed) return;
    clear(feed);
    const tape = (state.council && Array.isArray(state.council.tape) ? state.council.tape : []).slice(0, 3);
    if (tape.length) {
      tape.forEach((ev) => {
        const ts = ev.timestamp ? fmtVnClock(ev.timestamp) : "";
        feed.appendChild(el("div", "insp-feed-line", `[${ts}] ${ev.message}`));
      });
    } else {
      nodes.slice(1, 4).forEach((n) => {
        feed.appendChild(el("div", "insp-feed-line", `${n.label} [${viVote(n.vote)}] · ${n.shortTask}`));
      });
    }
  }

  quadPoint(p0, cp, p1, t) {
    const u = 1 - t;
    return {
      x: u * u * p0.x + 2 * u * t * cp.x + t * t * p1.x,
      y: u * u * p0.y + 2 * u * t * cp.y + t * t * p1.y,
    };
  }

  _isBodyVisible() {
    const body = $("ai-mesh-body");
    return !body || !body.classList.contains("hidden");
  }

  drawOnce() {
    if (this._isBodyVisible()) this.render(false);
  }

  syncRunState() {
    if (shouldAnimateEffects() && this._isBodyVisible()) {
      if (this._rafId === null) {
        this._lastFrameMs = 0;
        this._rafId = requestAnimationFrame((ts) => this.loop(ts));
      }
    } else {
      if (this._rafId !== null) {
        cancelAnimationFrame(this._rafId);
        this._rafId = null;
      }
      if (!document.hidden && this._isBodyVisible()) this.drawOnce();
    }
  }

  loop(ts = 0) {
    if (!shouldAnimateEffects() || !this._isBodyVisible()) {
      this._rafId = null;
      return;
    }
    // Smooth 20 FPS packet flow while viewing (0 FPS when sleeping or collapsed)
    if (!this._lastFrameMs || ts - this._lastFrameMs >= 50) {
      const dt = this._lastFrameMs ? Math.min(0.08, (ts - this._lastFrameMs) / 1000) : 0.05;
      this._lastFrameMs = ts;
      this.t += dt;
      if (this.pulseWave >= 0) {
        this.pulseWave += dt * 0.95;
        if (this.pulseWave > 1.45) this.pulseWave = -1;
      }
      this.render(true, dt / 0.016);
    }
    this._rafId = requestAnimationFrame((nextTs) => this.loop(nextTs));
  }

  render(advancePackets = true, stepMult = 1.0) {
    const ctx = this.ctx;
    const { w, h } = this;
    const pal = this.getPalette();
    const nodes = this.cachedNodes.length ? this.cachedNodes : this.buildLiveNodes();
    const nodeById = {};
    nodes.forEach((n) => { nodeById[n.id] = n; });
    const focusId = this.hoveredId || this.selectedId;

    ctx.clearRect(0, 0, w, h);

    this.edges.forEach((edge, idx) => {
      const a = nodeById[edge.from];
      const b = nodeById[edge.to];
      if (!a || !b) return;
      const cp = {
        x: (a.x + b.x) * 0.5,
        y: Math.max(12, Math.min(h - 14, (a.y + b.y) * 0.5 + edge.curve)),
      };
      const isVetoFlow = a.vote === "VETO" || (edge.guard && b.vote === "VETO");
      const isCautionFlow = !isVetoFlow && (a.vote === "CAUTION" || b.vote === "CAUTION");
      const isConnectedFocus = focusId && (edge.from === focusId || edge.to === focusId);
      const inPulse = this.pulseWave >= 0 && Math.abs(this.pulseWave - edge.stage / 4) < 0.25;
      const rgb = edge.feedback ? pal.accent2Rgb : isVetoFlow ? pal.vetoRgb : isCautionFlow ? pal.warnRgb : pal.accentRgb;

      ctx.save();
      if (edge.feedback || isVetoFlow) ctx.setLineDash(edge.feedback ? [4, 4] : [3, 3]);
      ctx.beginPath();
      ctx.moveTo(a.x, a.y);
      ctx.quadraticCurveTo(cp.x, cp.y, b.x, b.y);
      ctx.strokeStyle = `rgba(${rgb}, ${isConnectedFocus || inPulse ? 0.85 : 0.36})`;
      ctx.lineWidth = isConnectedFocus || inPulse ? 2.0 : 1.25;
      ctx.stroke();
      ctx.restore();

      const pkt = this.packets[idx];
      if (advancePackets) {
        pkt.progress = (pkt.progress + pkt.speed * stepMult * (inPulse ? 2.0 : 1.0)) % 1;
      }
      const pos = this.quadPoint(a, cp, b, pkt.progress);
      ctx.beginPath();
      ctx.arc(pos.x, pos.y, isConnectedFocus || inPulse ? 3.0 : 2.1, 0, Math.PI * 2);
      ctx.fillStyle = `rgba(${rgb}, 0.96)`;
      ctx.fill();
    });

    nodes.forEach((n, idx) => {
      const isFocused = n.id === focusId;
      const isVeto = n.vote === "VETO";
      const isCaution = n.vote === "CAUTION";
      const rgb = n.id === "BRAIN" ? pal.accent2Rgb : isVeto ? pal.vetoRgb : isCaution ? pal.warnRgb : pal.accentRgb;

      const spin = this.t * (isVeto ? -2.6 : 1.6) + idx * 0.9;
      ctx.beginPath();
      ctx.arc(n.x, n.y, n.r + 3.5, spin, spin + Math.PI * 1.15);
      ctx.strokeStyle = `rgba(${rgb}, ${isFocused ? 0.95 : 0.58})`;
      ctx.lineWidth = isFocused ? 2.0 : 1.25;
      ctx.stroke();

      ctx.beginPath();
      ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
      ctx.fillStyle = pal.surface;
      ctx.fill();
      ctx.strokeStyle = `rgba(${rgb}, ${isFocused ? 1 : 0.72})`;
      ctx.lineWidth = isFocused ? 2.0 : 1.3;
      ctx.stroke();

      ctx.font = n.code.length >= 2 ? "700 9.5px 'JetBrains Mono', monospace" : "700 11px 'JetBrains Mono', monospace";
      ctx.fillStyle = `rgba(${rgb}, 1)`;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillText(n.code, n.x, n.y + 0.5);

      ctx.textBaseline = "alphabetic";
      ctx.font = "700 8px 'JetBrains Mono', monospace";
      ctx.fillStyle = pal.text;
      ctx.fillText(n.label, n.x, n.y + n.r + 11);

      ctx.font = "600 7.5px 'JetBrains Mono', monospace";
      ctx.fillStyle = isVeto ? `rgba(${pal.vetoRgb}, 1)` : pal.muted;
      ctx.fillText(n.shortTask, n.x, n.y + n.r + 20);
    });
  }
}

function getActiveRegime() {
  if (STRATEGIES[state.strategy].deck === "dir" && state.dirScan && state.dirScan.regime) {
    return state.dirScan.regime.state || "unknown";
  }
  if (state.candlesData && state.candlesData.regime) {
    return state.candlesData.regime.state || "unknown";
  }
  return "calm";
}

function getActiveCouncilVotes() {
  if (STRATEGIES[state.strategy].deck === "dir" && state.dirScan && state.dirScan.directional_councils) {
    const kind = STRATEGIES[state.strategy].kind;
    const dc = state.dirScan.directional_councils[kind];
    if (dc && Array.isArray(dc.votes)) return dc.votes;
    const anyDc = Object.values(state.dirScan.directional_councils)[0];
    if (anyDc && Array.isArray(anyDc.votes)) return anyDc.votes;
  }
  if (state.council && state.council.decision && Array.isArray(state.council.decision.votes)) {
    return state.council.decision.votes;
  }
  return [];
}

// ============================================================================
// STRATEGY FILTERING & SWITCHING (6 TABS: 01..05 AUTO + 06 ISOLATED SNIPER)
// ============================================================================
function getFilteredArbOpportunities() {
  const query = ($("radar-search")?.value || "").trim().toLowerCase();
  return state.opportunities.filter((o) => {
    const matchStrategy =
      state.strategy === "funding"
        ? o.strategy_kind === "arbitrage_funding" || o.tier !== "tier3_cross_exchange_futures"
        : o.strategy_kind === "arbitrage_spread" || o.tier === "tier3_cross_exchange_futures";
    const matchQuery = !query || o.symbol.toLowerCase().includes(query);
    return matchStrategy && matchQuery;
  });
}

function getSelectedOpp() {
  const list = getFilteredArbOpportunities();
  const exact = list.find((o) => o.opportunity_id === state.selectedOppId);
  return exact || list[0] || state.opportunities[0] || null;
}

function journalGroup(sig, now = Date.now()) {
  if (!sig.analysis_only && sig.outcome_status !== "SIGNAL_ONLY") return "history";
  if (entryCancelled(sig) || ["PRE_SEND_REJECTED","FAILED","RATE_LIMITED","UNKNOWN"].includes(sig.delivery)) return "history";
  const status = sig.forward?.status;
  if (status === "TRACKING") return "tracking";
  if (status && status !== "PENDING") return "history";
  const expires = Date.parse(sig.created_at) + Number(sig.ttl_seconds || 120)*1000;
  return now < expires ? "waiting" : "history";
}

function getSelectedSniperSignal() {
  const list = (state.sniper?.signals || []).filter(s => journalGroup(s) === state.journalTab);
  if (!list.length || state.selectedSniperId === "__scan__") return null;
  const exact = list.find((s) => s.signal_id === state.selectedSniperId);
  return exact || list[0];
}

async function switchStrategy(stratKey) {
  if (!STRATEGIES[stratKey]) return;
  state.strategy = stratKey;
  state.inspector.runToken += 1;
  state.inspector.cursor = 0;
  clearInspectorPriceLines();
  const meta = STRATEGIES[stratKey];

  document.documentElement.setAttribute("data-strategy", stratKey);
  if (quantumEngine) quantumEngine.invalidatePalette();
  if (agentMeshEngine) agentMeshEngine.invalidatePalette();
  if (chartAIOverlay) chartAIOverlay.invalidatePalette();
  document.querySelectorAll(".deck-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.strat === stratKey);
  });

  $("strat-title").textContent = meta.title;
  $("kinetic-eyebrow").textContent = meta.kineticEyebrow;
  $("kinetic-sub").textContent = meta.kineticSub;

  const isArb = meta.deck === "arb";
  const isDir = meta.deck === "dir";
  const isSniper = meta.deck === "sniper";

  $("arb-hero-controls").classList.toggle("hidden", !isArb);
  $("dir-hero-controls").classList.toggle("hidden", !isDir);
  $("sniper-hero-controls").classList.toggle("hidden", !isSniper);

  $("deck-arbitrage").classList.toggle("hidden", !isArb);
  $("deck-directional").classList.toggle("hidden", !isDir);
  $("deck-sniper").classList.toggle("hidden", !isSniper);

  if (isArb) {
    $("arb-list-title").textContent = meta.listTitle;
    const opp = getSelectedOpp();
    if (opp) state.selectedOppId = opp.opportunity_id;
    renderArbDeck();
    await loadCouncilAndChartForSelectedOpp();
  } else if (isDir) {
    if ($("dir-tf")) $("dir-tf").value = meta.timeframe || "15m";
    renderDirectionalDeck();
    await loadDirectionalView();
  } else {
    // Fast parallel startup: fetch initial chart candles simultaneously with Sniper journal so chart paints <0.5s!
    const initSig = getSelectedSniperSignal();
    const initSym = (initSig && initSig.symbol) || $("sniper-chart-symbol")?.value || "BTC/USDT";
    const initTf = (initSig && ["1m", "3m", "5m", "15m"].includes(String(initSig.timeframe || "").toLowerCase()))
      ? String(initSig.timeframe).toLowerCase()
      : ($("sniper-chart-tf")?.value || "5m");
    if ($("sniper-chart-symbol")) {
      addCustomSymbolToDropdowns(initSym);
      $("sniper-chart-symbol").value = initSym;
    }
    if ($("sniper-chart-tf")) $("sniper-chart-tf").value = initTf;
    $("strat-focus-chip").textContent = `${initSym} · Phí theo cấu hình · ${initTf.toUpperCase()}`;

    await Promise.all([
      refreshSniperStatus(),
      loadCandlesIntoMainChart("mexc", initSym, initTf, true),
    ]);

    const selSig = getSelectedSniperSignal();
    const sym = (selSig && selSig.symbol) || initSym;
    const tf = (selSig && ["1m", "3m", "5m", "15m"].includes(String(selSig.timeframe || "").toLowerCase()))
      ? String(selSig.timeframe).toLowerCase()
      : initTf;
    if (sym !== initSym || tf !== initTf) {
      if ($("sniper-chart-symbol")) {
        addCustomSymbolToDropdowns(sym);
        $("sniper-chart-symbol").value = sym;
      }
      if ($("sniper-chart-tf")) $("sniper-chart-tf").value = tf;
      $("strat-focus-chip").textContent = `${sym} · Phí theo cấu hình · ${tf.toUpperCase()}`;
      await loadCandlesIntoMainChart("mexc", sym, tf, true);
    }
    if (selSig) syncSniperSignalOnChart(selSig);
    renderSniperDeck();
  }
  updateKineticOverlay();
  if (state.inspector.enabled && !state.replay.active) {
    scheduleNextInspector(1600);
  }
  syncAgentMesh();
  if (agentMeshEngine) agentMeshEngine.triggerTracePulse();
  pulsePanels("scan", meta.title.toUpperCase());
}

// ============================================================================
// TRADINGVIEW LIGHTWEIGHT CHART + 7D PAYOFF
// ============================================================================
function createVolumePanel(chart, host) {
  const options = { priceScaleId: "volume", priceFormat: { type: "volume" },
    priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false };
  const histogram = chart.addHistogramSeries(options);
  const average = chart.addLineSeries({ ...options, color: "#e9a527", lineWidth: 2 });
  chart.priceScale("volume").applyOptions({ scaleMargins: { top: .82, bottom: .01 } });
  if (getComputedStyle(host).position === "static") host.style.position = "relative";
  const legend = el("div", "mono");
  legend.style.cssText = "position:absolute;left:6px;bottom:21%;z-index:3;pointer-events:none;font-size:11px;line-height:16px;background:#0b1424eb;color:#e2e8f0;border-radius:4px;padding:1px 6px;max-width:95%;";
  const vol = el("span"), ma = el("span"), ratio = el("span");
  ma.style.color = "#fbbf24";
  legend.append(vol, ma, ratio);
  host.appendChild(legend);
  const fmt = new Intl.NumberFormat("vi-VN", {notation:"compact", maximumFractionDigits:2});
  const rows = new Map();
  let last, hover, venue = "";
  function display() {
    const point = rows.get(hover ?? last);
    const stamp = hover ?? last;
    const clock = stamp ? fmtVnClock(new Date(stamp*1000).toISOString()).slice(0,5) : "";
    vol.textContent = "VOL " + venue + " " + clock + " · " + (point ? fmt.format(point.value) : "—");
    ma.textContent = " · MA20 " + (point?.mean != null ? fmt.format(point.mean) : "—");
    ratio.textContent = " · RVOL " + (point?.mean > 0 ? (point.value / point.mean).toFixed(2) + "×" : "—");
  }
  chart.subscribeCrosshairMove(event => { hover = event.time; display(); });
  return function setVolume(candles, source = "") {
    rows.clear();
    const columns = [], line = [], window20 = [];
    last = undefined;
    venue = String(source || "").toUpperCase();
    for (const bar of candles || []) {
      const value = Number(bar.volume), time = bar.time;
      if (bar.volume == null || !Number.isFinite(value) || value < 0) {
        window20.length = 0;
        continue;
      }
      const mean = window20.length === 20 ? window20.reduce((a,b) => a+b, 0)/20 : null;
      const color = bar.close >= bar.open ? "rgba(16,185,129,.76)" : "rgba(244,63,94,.76)";
      columns.push({ time, value, color });
      if (mean != null) line.push({time, value:mean});
      rows.set(time, {value, mean});
      last = time;
      window20.push(value);
      if (window20.length > 20) window20.shift();
    }
    histogram.setData(columns);
    average.setData(line);
    legend.hidden = !candles?.length;
    chart.priceScale("right").applyOptions({scaleMargins:{top:.08,bottom:legend.hidden ? .1 : .28}});
    display();
  };
}

function ensureTvChart() {
  const host = $("main-tv-chart");
  if (!host || !window.LightweightCharts) return null;
  if (state.tvChart) return state.tvChart;

  const dark = state.theme === "dark";
  const chart = window.LightweightCharts.createChart(host, {
    width: host.clientWidth || 760,
    height: host.clientHeight || 385,
    layout: {
      background: { type: "solid", color: dark ? "#060B18" : "#FFFFFF" },
      textColor: dark ? "#94A3B8" : "#475569",
      fontFamily: "'JetBrains Mono', monospace",
      fontSize: 11,
    },
    grid: {
      vertLines: { color: dark ? "rgba(56,189,248,0.08)" : "#F1F5F9" },
      horzLines: { color: dark ? "rgba(56,189,248,0.08)" : "#F1F5F9" },
    },
    rightPriceScale: { borderColor: dark ? "rgba(148,163,184,0.16)" : "#E2E8F0" },
    localization: {
      locale: "vi-VN",
      timeFormatter: (time) => fmtVnDateTime(time),
    },
    timeScale: {
      borderColor: dark ? "rgba(148,163,184,0.16)" : "#E2E8F0",
      timeVisible: true,
      secondsVisible: false,
      tickMarkFormatter: (time, tickMarkType) => fmtVnTickMark(time, tickMarkType),
    },
  });

  state.tvChart = chart;
  state.tvCandleSeries = chart.addCandlestickSeries({
    upColor: dark ? "#34D399" : "#059669",
    downColor: dark ? "#FB7185" : "#E11D48",
    borderVisible: false,
    wickUpColor: dark ? "#34D399" : "#059669",
    wickDownColor: dark ? "#FB7185" : "#E11D48",
  });
  state.setVolume = createVolumePanel(chart, host);
  state.tvEquitySeries = chart.addAreaSeries({
    lineColor: dark ? "#38BDF8" : "#0284C7",
    topColor: dark ? "rgba(56,189,248,0.28)" : "rgba(2,132,199,0.20)",
    bottomColor: "rgba(2,132,199,0.0)",
    lineWidth: 2,
    visible: false,
  });

  // Real Strategy Indicators rendered directly from Backend OHLCV (VWAP, EMA9, EMA21, Bollinger Bands 20/2.0)
  const commonIndOpts = {
    priceLineVisible: false,
    lastValueVisible: false,
    crosshairMarkerVisible: false,
    visible: Boolean(state.showIndicators),
  };
  state.tvIndSeries = {
    vwap: chart.addLineSeries({ ...commonIndOpts, color: "#FBBF24", lineWidth: 2 }),
    ema9: chart.addLineSeries({ ...commonIndOpts, color: "#38BDF8", lineWidth: 1 }),
    ema21: chart.addLineSeries({ ...commonIndOpts, color: "#A78BFA", lineWidth: 1 }),
    bbUpper: chart.addLineSeries({ ...commonIndOpts, color: "rgba(148,163,184,0.48)", lineWidth: 1, lineStyle: 2 }),
    bbLower: chart.addLineSeries({ ...commonIndOpts, color: "rgba(148,163,184,0.48)", lineWidth: 1, lineStyle: 2 }),
  };

  window.addEventListener("resize", () => {
    if (state.tvChart && host.clientWidth > 0) {
      state.tvChart.applyOptions({ width: host.clientWidth, height: host.clientHeight || 385 });
    }
  });
  return chart;
}

function applyChartTheme() {
  if (!state.tvChart) return;
  const dark = state.theme === "dark";
  const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#34D399";
  state.tvChart.applyOptions({
    layout: {
      background: { type: "solid", color: dark ? "#060B18" : "#FFFFFF" },
      textColor: dark ? "#94A3B8" : "#475569",
    },
    grid: {
      vertLines: { color: dark ? "rgba(56,189,248,0.08)" : "#F1F5F9" },
      horzLines: { color: dark ? "rgba(56,189,248,0.08)" : "#F1F5F9" },
    },
    rightPriceScale: { borderColor: dark ? "rgba(148,163,184,0.16)" : "#E2E8F0" },
    timeScale: { borderColor: dark ? "rgba(148,163,184,0.16)" : "#E2E8F0" },
  });
  if (state.tvEquitySeries) state.tvEquitySeries.applyOptions({ lineColor: accent });
  if (state.signalModal.chart) {
    state.signalModal.chart.applyOptions({
      layout: {
        background: { type: "solid", color: dark ? "#060B18" : "#FFFFFF" },
        textColor: dark ? "#94A3B8" : "#475569",
      },
      grid: {
        vertLines: { color: dark ? "rgba(56,189,248,0.08)" : "#F1F5F9" },
        horzLines: { color: dark ? "rgba(56,189,248,0.08)" : "#F1F5F9" },
      },
      rightPriceScale: { borderColor: dark ? "rgba(148,163,184,0.16)" : "#E2E8F0" },
      timeScale: { borderColor: dark ? "rgba(148,163,184,0.16)" : "#E2E8F0" },
    });
  }
}

// ============================================================================
// DEDICATED SIGNAL CHART SCREEN (FULLSCREEN OVERLAY + STANDALONE POPOUT)
// ============================================================================
function copyPriceValue(valText, label) {
  if (!valText) return;
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    navigator.clipboard.writeText(String(valText)).then(
      () => showToast(`📋 Đã copy ${label}: ${valText}`),
      () => showToast(`${label}: ${valText}`)
    );
  } else {
    showToast(`${label}: ${valText}`);
  }
}

function ensureDedicatedSignalChart() {
  const host = $("scm-tv-host");
  if (!host || !window.LightweightCharts) return null;
  if (state.signalModal.chart) {
    if (host.clientWidth > 0 && host.clientHeight > 0) {
      state.signalModal.chart.applyOptions({ width: host.clientWidth, height: host.clientHeight });
    }
    return state.signalModal.chart;
  }
  const dark = state.theme === "dark";
  const chart = window.LightweightCharts.createChart(host, {
    width: host.clientWidth || 880,
    height: host.clientHeight || 520,
    layout: {
      background: { type: "solid", color: dark ? "#060B18" : "#FFFFFF" },
      textColor: dark ? "#94A3B8" : "#475569",
      fontFamily: "'JetBrains Mono', monospace",
      fontSize: 11,
    },
    grid: {
      vertLines: { color: dark ? "rgba(56,189,248,0.08)" : "#F1F5F9" },
      horzLines: { color: dark ? "rgba(56,189,248,0.08)" : "#F1F5F9" },
    },
    rightPriceScale: { borderColor: dark ? "rgba(148,163,184,0.16)" : "#E2E8F0" },
    localization: {
      locale: "vi-VN",
      timeFormatter: (time) => fmtVnDateTime(time),
    },
    timeScale: {
      borderColor: dark ? "rgba(148,163,184,0.16)" : "#E2E8F0",
      timeVisible: true,
      secondsVisible: false,
      tickMarkFormatter: (time, tickMarkType) => fmtVnTickMark(time, tickMarkType),
    },
  });
  const candleSeries = chart.addCandlestickSeries({
    upColor: dark ? "#34D399" : "#059669",
    downColor: dark ? "#FB7185" : "#E11D48",
    borderVisible: false,
    wickUpColor: dark ? "#34D399" : "#059669",
    wickDownColor: dark ? "#FB7185" : "#E11D48",
  });
  const indOpts = {
    priceLineVisible: false,
    lastValueVisible: false,
    crosshairMarkerVisible: false,
    visible: true,
  };
  const indSeries = {
    vwap: chart.addLineSeries({ ...indOpts, color: "#FBBF24", lineWidth: 2 }),
    ema9: chart.addLineSeries({ ...indOpts, color: "#38BDF8", lineWidth: 1 }),
    ema21: chart.addLineSeries({ ...indOpts, color: "#A78BFA", lineWidth: 1 }),
    bbUpper: chart.addLineSeries({ ...indOpts, color: "rgba(148,163,184,0.42)", lineWidth: 1, lineStyle: 2 }),
    bbLower: chart.addLineSeries({ ...indOpts, color: "rgba(148,163,184,0.42)", lineWidth: 1, lineStyle: 2 }),
  };

  state.signalModal.chart = chart;
  state.signalModal.candleSeries = candleSeries;
  state.signalModal.setVolume = createVolumePanel(chart, host);
  state.signalModal.indSeries = indSeries;
  const modal = state.signalModal;
  installProfile(host,modal);
  for (const id of ["scm-profile","scm-patterns","scm-flow"]) {
    $(id).onchange = () => {
      drawDedicatedSignalLinesAndMarkers(modal.sig,modal.candles,modal.levels);
      renderFlowPanel(modal.structure);
    };
  }

  const syncModalSize = () => {
    if (state.signalModal.open && state.signalModal.chart && host.clientWidth > 0 && host.clientHeight > 0) {
      state.signalModal.chart.applyOptions({ width: host.clientWidth, height: host.clientHeight });
    }
  };
  window.addEventListener("resize", syncModalSize);
  if (typeof ResizeObserver === "function") {
    const ro = new ResizeObserver(syncModalSize);
    ro.observe(host);
  }
  return chart;
}

// Distribute each candle's volume across the price bins it overlaps.
function volumeProfile(bars) {
  if (!bars.length) return null;
  const bottom = Math.min(...bars.map(b => b.low));
  const step = (Math.max(...bars.map(b => b.high))-bottom)/32;
  if (!(step > 0)) return null;
  const bins = Array(32).fill(0);
  const index = p => Math.max(0,Math.min(31, Math.floor((p-bottom)/step)));
  for (const b of bars) {
    const l = index(b.low), h = index(b.high);
    for (let i=l;i<=h;i++) bins[i] += Number(b.volume || 0)/(h-l+1);
  }
  const peak = Math.max(...bins);
  if (!peak) return null;
  const poc = bins.indexOf(peak);
  let l=poc,h=poc,total=peak;
  const threshold = .7*bins.reduce((a,b)=>a+b,0);
  while (total<threshold && (l>0 || h<31)) {
    if (l===0 || (h<31 && bins[h+1]>bins[l-1])) total+=bins[++h];
    else total+=bins[--l];
  }
  return {bins,peak,poc,bottom,step,levels:{POC:bottom+(poc+.5)*step,VAH:bottom+(h+1)*step,VAL:bottom+l*step}};
}

function drawStructure(sm, markers) {
  const ctx = sm.structure;
  const series = sm.candleSeries;
  const lines = (values,color) => {
    for (const [title,price] of Object.entries(values)) {
      sm.priceLines.push(series.createPriceLine({price,color,lineStyle:2,lineWidth:1,title,axisLabelVisible:true}));
    }
  };
  if ($("scm-patterns").checked && ctx) {
    for (const event of ctx.events.slice(-6)) {
      const [name,dir] = Object.entries(event.patterns).pop();
      markers.push({time:event.time, position:dir>0?"belowBar":"aboveBar",shape:"circle",
        color:dir>0?"#22cfa1":dir<0?"#fb7185":"#eab308",text:name,size:.55});
    }
    if (ctx.levels) lines({"Đỉnh 10":ctx.levels.high,"Đáy 10":ctx.levels.low},"#8b9bb5");
  }
  sm.profile = $("scm-profile").checked ? volumeProfile(sm.candles.filter(
    b=>b.time+_tfToSeconds(sm.tf)<=Date.now()/1000).slice(-120)) : null;
  if (sm.profile) lines(sm.profile.levels,"#e6a23c");
  sm.paintProfile();
}

function installProfile(host,sm) {
  const canvas = el("canvas");
  canvas.style.cssText="position:absolute;inset:0;pointer-events:none;z-index:2";
  host.appendChild(canvas);
  sm.paintProfile = () => {
    canvas.width = Math.floor(host.clientWidth*.17);
    canvas.height = Math.max(0,host.clientHeight-28);
    const p=sm.profile;
    if (!p) return;
    const g=canvas.getContext("2d");
    p.bins.forEach((vol,i)=>{
      const y=sm.candleSeries.priceToCoordinate(p.bottom+(i+1)*p.step);
      const y2=sm.candleSeries.priceToCoordinate(p.bottom+i*p.step);
      if (y==null || y2==null) return;
      g.fillStyle=i===p.poc?"#e6a23ca8":"#38bdf855";
      g.fillRect(0,y,canvas.width*vol/p.peak,Math.max(1,y2-y-1));
    });
  };
  sm.chart.timeScale().subscribeVisibleLogicalRangeChange(sm.paintProfile);
  new ResizeObserver(sm.paintProfile).observe(host);
  host.addEventListener("pointermove",e=>{ if(e.buttons && sm.profile) sm.paintProfile(); });
}

function renderFlowPanel(ctx) {
  const host=$("scm-flow-view");
  clear(host);
  host.hidden=!$("scm-flow").checked;
  host.style.display=host.hidden?"none":"grid";
  if (host.hidden) return;
  host.style.display="grid";
  host.style.gridTemplateColumns="repeat(3,1fr)";
  host.style.gap="8px";
  for (const [label,values] of [["Δ USD",ctx?.flow?.map(v=>v.delta)],["CVD USD",ctx?.flow?.map(v=>v.cvd)],["OI",ctx?.oi]]) {
    const box=el("div","mono",label+" · "+(values?.length ? new Intl.NumberFormat("vi-VN",{notation:"compact"}).format(values.at(-1)) : "Chờ dữ liệu"));
    host.append(box);
    if (!values?.length) continue;
    const canvas=el("canvas");
    canvas.width=240; canvas.height=42;
    canvas.style.cssText="display:block;width:100%;height:38px";
    box.append(canvas);
    const g=canvas.getContext("2d"), base=label==="OI"?Math.min(...values):0;
    const max=Math.max(...values.map(v=>Math.abs(v-base)))||1;
    values.forEach((v,i)=>{
      const w=240/values.length;
      g.fillStyle=v>=base?"#10b981":"#f43f5e";
      g.fillRect(i*w,base?41:21,Math.max(1,w-1),-(v-base)/max*(base?39:20)||-1);
    });
  }
}

function clearDedicatedSignalLines() {
  const sm = state.signalModal;
  if (sm.candleSeries) {
    for (const pl of sm.priceLines) {
      try {
        sm.candleSeries.removePriceLine(pl);
      } catch (_) { }
    }
    if (typeof sm.candleSeries.setMarkers === "function") {
      try {
        sm.candleSeries.setMarkers([]);
      } catch (_) { }
    }
  }
  sm.priceLines = [];
}

function drawDedicatedSignalLinesAndMarkers(sig, candles, levels) {
  clearDedicatedSignalLines();
  const sm = state.signalModal;
  if (!sig || !sm.candleSeries) return;

  const sideTxt = viSide(sig.side);
  const isLong = String(sig.side || "").toLowerCase() === "long";
  const eLow = Number(sig.entry_low || 0);
  const eHigh = Number(sig.entry_high || 0);
  const entryMid = Number(sig.entry_price || 0) || (eLow > 0 && eHigh > 0 ? (eLow + eHigh) / 2 : eLow || eHigh);
  const maxChase = Number(sig.max_chase_price || 0);
  const tp1 = Number(sig.tp1 || 0);
  const tp2 = Number(sig.tp2 || 0);
  const sl = Number(sig.stop_loss || 0);
  const score = (sig.entry_review?.score ?? Math.round(Number(sig.confluence_score || 0)));
  const tp1Pct = Number(sig.tp1_close_pct || 70);
  const roe1 = Number(sig.expected_tp1_roe_pct || 0);
  const roe2 = Number(sig.expected_tp2_roe_pct || 0);
  const slPct = Number(sig.sl_distance_pct || 0);

  if (entryMid > 0) {
    sm.priceLines.push(
      sm.candleSeries.createPriceLine({
        price: entryMid,
        color: "#38BDF8",
        lineWidth: 2,
        lineStyle: 0,
        axisLabelVisible: true,
        title: sig.analysis_only ? "ENTRY THAM CHIẾU" : `🎯 VÀO ${sideTxt} (${fmtPx(eLow || entryMid)}–${fmtPx(eHigh || entryMid)})`,
      })
    );
  }
  if (maxChase > 0 && Math.abs(maxChase - entryMid) / Math.max(1e-9, entryMid) >= 0.0002) {
    sm.priceLines.push(
      sm.candleSeries.createPriceLine({
        price: maxChase,
        color: "#94A3B8",
        lineWidth: 1,
        lineStyle: 3,
        axisLabelVisible: true,
        title: "🚫 CẤM ĐUỔI",
      })
    );
  }
  if (tp1 > 0) {
    sm.priceLines.push(
      sm.candleSeries.createPriceLine({
        price: tp1,
        color: "#34D399",
        lineWidth: 2,
        lineStyle: 2,
        axisLabelVisible: true,
        title: `✅ TP1 ${tp1Pct}%${roe1 > 0 ? ` (+${roe1.toFixed(0)}% ROE)` : ""}`,
      })
    );
  }
  if (sig.show_tp2 !== false && tp2 > 0) {
    sm.priceLines.push(
      sm.candleSeries.createPriceLine({
        price: tp2,
        color: "#22D3EE",
        lineWidth: 2,
        lineStyle: 3,
        axisLabelVisible: true,
        title: tp1Pct === 100 ? "TP2 (tham khảo)" : `🏆 TP2 ${100 - tp1Pct}%${tp1Pct !== 100 && roe2 > 0 ? ` (+${roe2.toFixed(0)}% ROE)` : ""}`,
      })
    );
  }
  if (sl > 0) {
    sm.priceLines.push(
      sm.candleSeries.createPriceLine({
        price: sl,
        color: "#FB7185",
        lineWidth: 2,
        lineStyle: 0,
        axisLabelVisible: true,
        title: `🛑 HARD SL${slPct > 0 ? ` (-${slPct.toFixed(2)}%)` : ""}`,
      })
    );
  }

  // Optional PDH/PDL institutional liquidity guide lines
  if (levels && Number(levels.pdh) > 0) {
    sm.priceLines.push(
      sm.candleSeries.createPriceLine({
        price: Number(levels.pdh),
        color: "rgba(245, 158, 11, 0.55)",
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: "PDH",
      })
    );
  }
  if (levels && Number(levels.pdl) > 0) {
    sm.priceLines.push(
      sm.candleSeries.createPriceLine({
        price: Number(levels.pdl),
        color: "rgba(6, 182, 212, 0.55)",
        lineWidth: 1,
        lineStyle: 2,
        axisLabelVisible: true,
        title: "PDL",
      })
    );
  }

  if (candles?.length && typeof sm.candleSeries.setMarkers === "function") {
    const tfSec = _tfToSeconds(sm.tf || sig.timeframe || "5m");
    const markers = [];
    const mark = (stamp,up,text,color) => {
      const bar = candles.find(c => Number(c.time) <= stamp && stamp < Number(c.time) + tfSec);
      if (bar) markers.push({time:bar.time,position:up ? "belowBar" : "aboveBar",
        shape:up ? "arrowUp" : "arrowDown",text,color});
    };
    const entryAt = sig.filled_at || Date.parse(sig.created_at)/1000;
    mark(entryAt,isLong,(sig.filled_at ? "KHỚP " : "TÍN HIỆU ") + sideTxt + " " + sig.confluence_score + "đ",
      isLong ? "#34D399" : "#FB7185");
    if (entryCancelled(sig)) {
      mark(sig.entry_review.end, !isLong, "HỦY ENTRY · " + score + "đ", "#FBBF24");
    }
    if (sig.forward?.touch && !entryCancelled(sig)) {
      mark(sig.forward.touch,isLong,sig.forward.beyond?"ĐẠT GIÁ VƯỢT VÙNG":"CHẠM ENTRY","#38bdf8");
      if (sig.forward.end) mark(sig.forward.end-(sig.forward.source?0:1),!isLong,signalOutcome(sig).text,"#FBBF24");
    }
    if (sig.exit_price && sig.resolved_at) {
      mark(sig.resolved_at,!isLong,"ĐÓNG " + fmtPx(sig.exit_price), "#FBBF24");
    }
    drawStructure(sm,markers);
    sm.candleSeries.setMarkers(markers.sort((a,b)=>a.time-b.time));
  }
}

function updateDedicatedModalLivePriceBadge(livePx) {
  const elPx = $("scm-live-price");
  const sig = state.signalModal.sig;
  if (!elPx || !sig || !(Number(livePx) > 0)) return;
  const px = Number(livePx);
  if (sig.analysis_only && sig.forward?.status==="PENDING") {
    const long = sig.side==="LONG";
    const beyond = long ? px<sig.entry_low : px>sig.entry_high;
    const reached = (long ? 1 : -1)*(px-sig.entry_price) <= 8*Number.EPSILON*Math.abs(sig.entry_price);
    const text = entryCancelled(sig) || journalGroup(sig)==="history" ? signalOutcome(sig).text :
      beyond ? "Giá biểu đồ vượt vùng · Đối chiếu MEXC" : reached ? "Giá biểu đồ đạt mốc · Đối chiếu MEXC" : signalOutcome(sig).text;
    elPx.textContent = "Giá biểu đồ $" + fmtPx(px) + " · " + text;
    elPx.className = "scm-live-price mono";
    return;
  }
  if (sig.analysis_only || sig.resolved_at || ["CLOSED","UNFILLED","REJECTED","INVALIDATED","MISSED_ENTRY","DATA_GAP"].includes(sig.outcome_status)) {
    const outcome = signalOutcome(sig);
    if (!outcome?.until || Date.now() >= outcome.until) {
      elPx.textContent = "Giá hiện tại $" + fmtPx(px) + " · " + (outcome?.text || "Đã kết thúc");
      elPx.className = "scm-live-price mono";
      return;
    }
  }
  const eLow = Number(sig.entry_low || 0);
  const eHigh = Number(sig.entry_high || 0);
  const entryMid = Number(sig.entry_price || 0) || (eLow > 0 && eHigh > 0 ? (eLow + eHigh) / 2 : eLow || eHigh);
  const tp1 = Number(sig.tp1 || 0);
  const tp2 = Number(sig.tp2 || 0);
  const sl = Number(sig.stop_loss || 0);
  const isLong = String(sig.side || "").toLowerCase() === "long";
  const diffPct = entryMid > 0 ? ((px - entryMid) / entryMid) * 100 : 0;
  const favorable = isLong ? diffPct >= 0 : diffPct <= 0;
  const inZone = eLow > 0 && eHigh > 0 && px >= eLow * 0.9995 && px <= eHigh * 1.0005;
  const hitSl = sl > 0 && (isLong ? px <= sl : px >= sl);
  const hitTp2 = Number(sig.tp1_close_pct) !== 100 && tp2 > 0 && (isLong ? px >= tp2 : px <= tp2);
  const hitTp1 = tp1 > 0 && (isLong ? px >= tp1 : px <= tp1);
  let tag = "";
  let cls = favorable ? "pos" : "neg";
  if (hitSl) {
    tag = " · ❌ DƯỚI SL";
    cls = "neg";
  } else if (hitTp2) {
    tag = " · 🏆 VƯỢT TP2";
    cls = "pos";
  } else if (hitTp1) {
    tag = " · ✅ VƯỢT TP1";
    cls = "pos";
  } else if (inZone) {
    tag = " · 🎯 TRONG VÙNG VÀO";
    cls = "q-accent";
  }
  elPx.textContent = `LIVE ${fmtVnClock()}: $${fmtPx(px)} (${diffPct >= 0 ? "+" : ""}${diffPct.toFixed(2)}% vs Entry)${tag}`;
  elPx.className = `scm-live-price mono ${cls}`;
}

function applyLivePriceToDedicatedModal(livePx, sourceTag = "LIVE") {
  const sm = state.signalModal;
  const px = Number(livePx || 0);
  if (!sm.open || !sm.sig || !(px > 0)) return;
  updateDedicatedModalLivePriceBadge(px);

  if (sm.candleSeries && Array.isArray(sm.candles) && sm.candles.length) {
    const tfSec = _tfToSeconds(sm.tf || "5m");
    const lastBar = sm.candles[sm.candles.length - 1];
    const lastTime = Number(lastBar.time || 0);
    const nowBucket = Math.max(lastTime, Math.floor(Date.now() / 1000 / tfSec) * tfSec);
    if (nowBucket > lastTime) {
      const freshBar = {
        time: nowBucket,
        open: Number(lastBar.close),
        high: Math.max(Number(lastBar.close), px),
        low: Math.min(Number(lastBar.close), px),
        close: px,
        volume: null,
      };
      sm.candles.push(freshBar);
      if (sm.candles.length > 400) sm.candles.shift();
      try {
        sm.candleSeries.update({ ...freshBar });
      } catch (_) { }
    } else {
      const updatedBar = {
        time: lastTime,
        open: Number(lastBar.open),
        high: Math.max(Number(lastBar.high), px),
        low: Math.min(Number(lastBar.low), px),
        close: px,
        volume: lastBar.volume ?? null,
      };
      sm.candles[sm.candles.length - 1] = updatedBar;
      try {
        sm.candleSeries.update({ ...updatedBar });
      } catch (_) { }
    }
  }
}

function stopDedicatedModalLiveTick() {
  clearInterval(state.signalModal.volumeTimer);
  clearInterval(state.signalModal.outcomeTimer);
  if (state.signalModal.tickTimer) {
    clearInterval(state.signalModal.tickTimer);
    state.signalModal.tickTimer = null;
  }
}

function startDedicatedModalLiveTick() {
  stopDedicatedModalLiveTick();
  const pullTick = async () => {
    const sm = state.signalModal;
    if (!sm.open || !sm.sig || document.hidden) return;
    try {
      const tick = await apiFetch(
        `/api/market/live-tick?exchange=mexc&symbol=${encodeURIComponent(sm.sig.symbol)}`
      );
      const px = Number(tick?.price || 0);
      if (!(px > 0) || !sm.open) return;
      if (String(tick?.source || "").toLowerCase() === "live_mexc") {
        sm.lastMexcTickAt = Date.now();
      }
      applyLivePriceToDedicatedModal(px, tick?.source || "LIVE");
      refreshDedicatedModalOrderflow();
    } catch (_) { }
  };
  refreshModalSignal();
  state.signalModal.outcomeTimer = setInterval(refreshModalSignal, 4000);
  state.signalModal.volumeTimer = setInterval(() => {
    if (!document.hidden && state.signalModal.open) loadDedicatedSignalChartCandles(null, true);
  }, 20000);
  setTimeout(pullTick, 150);
  state.signalModal.tickTimer = setInterval(pullTick, 1500);
}

async function loadDedicatedSignalChartCandles(tfOverride = null, background = false) {
  const sm = state.signalModal;
  const sig = sm.sig;
  if (!sig || !sm.open) return;
  const tf = tfOverride || sm.tf || "5m";
  sm.tf = tf;
  document.querySelectorAll("#scm-tf-bar [data-scm-tf]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.scmTf === tf);
  });

  const seq = ++sm.fetchSeq;
  const legend = $("scm-ind-legend");
  if (!background && legend) legend.textContent = `Đang tải nến MEXC ${sig.symbol} (${tf.toUpperCase()}) & vẽ đường Entry / TP / SL...`;

  try {
    const data = await apiFetch(
      `/api/market/candles?exchange=mexc&symbol=${encodeURIComponent(sig.symbol)}&timeframe=${encodeURIComponent(tf)}&limit=260&prefer_live=true&structure=true`
    );
    if (seq !== sm.fetchSeq || !sm.open) return;

    const chart = ensureDedicatedSignalChart();
    const rawCandles = Array.isArray(data.candles) ? data.candles : [];
    const candles = rawCandles.map((c) => ({ ...c }));
    sm.candles = candles;
    if (chart && sm.candleSeries) {
      sm.candleSeries.setData(candles);
      sm.setVolume(candles, data.is_synthetic ? "Mô phỏng" : data.exchange);
      const ind = data.indicators || {};
      if (sm.indSeries) {
        sm.indSeries.vwap.setData(Array.isArray(ind.vwap) ? ind.vwap : []);
        sm.indSeries.ema9.setData(Array.isArray(ind.ema9) ? ind.ema9 : []);
        sm.indSeries.ema21.setData(Array.isArray(ind.ema21) ? ind.ema21 : []);
        sm.indSeries.bbUpper.setData(Array.isArray(ind.bb_upper) ? ind.bb_upper : []);
        sm.indSeries.bbLower.setData(Array.isArray(ind.bb_lower) ? ind.bb_lower : []);
      }
      sm.structure = data.structure;
      renderFlowPanel(sm.structure);
      sm.levels = data.levels || null;
      drawDedicatedSignalLinesAndMarkers(sm.sig, candles, sm.levels);
      try {
        chart.priceScale("right").applyOptions({ autoScale: true });
      } catch (_) { }
      if (!background) chart.timeScale().fitContent();
    }

    if (!background && Number(data.last_price || 0) > 0) {
      updateDedicatedModalLivePriceBadge(data.last_price);
    }
    if (legend) {
      const ind = data.indicators || {};
      const lv = data.levels || {};
      const lastVal = (arr) => (Array.isArray(arr) && arr.length ? arr[arr.length - 1].value : null);
      const parts = [`${(data.exchange || "mexc").toUpperCase()} ${sig.symbol} · ${tf.toUpperCase()}`];
      const vwapV = lastVal(ind.vwap);
      const ema9V = lastVal(ind.ema9);
      const ema21V = lastVal(ind.ema21);
      if (vwapV != null) parts.push(`VWAP ${fmtPx(vwapV)}`);
      if (ema9V != null) parts.push(`EMA9 ${fmtPx(ema9V)}`);
      if (ema21V != null) parts.push(`EMA21 ${fmtPx(ema21V)}`);
      if (ind.rsi14 != null) parts.push(`RSI ${Number(ind.rsi14).toFixed(1)}`);
      if (lv.pdh != null) parts.push(`PDH ${fmtPx(lv.pdh)}`);
      if (lv.pdl != null) parts.push(`PDL ${fmtPx(lv.pdl)}`);
      legend.textContent = parts.join(" · ");
    }
  } catch (err) {
    if (seq === sm.fetchSeq && legend) legend.textContent = `Lỗi tải nến ${sig.symbol}: ${err.message}`;
  }
}

function renderDedicatedSignalSidebar(sig) {
  const host = $("scm-sidebar");
  if (!host || !sig) return;
  clear(host);

  const score = (sig.entry_review?.score ?? Math.round(Number(sig.confluence_score || 0)));
  const isRejected = String(sig.grade || "").toUpperCase() === "REJECTED";
  const isAPlus = !isRejected && ((!sig.entry_review && sig.is_a_plus) || score >= 80);
  const setupInfo = explainSniperSetup(sig.setup_name);
  const eLow = Number(sig.entry_low || 0);
  const eHigh = Number(sig.entry_high || 0);
  const entryMid = Number(sig.entry_price || 0) || (eLow > 0 && eHigh > 0 ? (eLow + eHigh) / 2 : eLow || eHigh);
  const tp1Pct = Number(sig.tp1_close_pct || 70);
  const tp2Pct = Math.max(0, 100 - tp1Pct);
  const roe1 = Number(sig.expected_tp1_roe_pct || 0);
  const roe2 = Number(sig.expected_tp2_roe_pct || 0);
  const slDist = Number(sig.sl_distance_pct || 0);
  const tp1Dist = Number(sig.tp1_distance_pct || 0);
  const tp2Dist = Number(sig.tp2_distance_pct || 0);

  const subHdr = el(
    "div",
    "lr-meta mono",
    `${setupInfo.name} · ${String(sig.timeframe || "5m").toUpperCase()} · Lúc ${sig.created_at ? `${fmtVnClock(sig.created_at)} VN` : "—"}`
  );
  host.appendChild(subHdr);
  host.appendChild(el("div", "lr-meta mono", sniperEntryStatus(sig)));
  renderPaperFill(host,sig);

  // Price plan rows with 1-click Copy for fast MEXC execution
  const box = el("div", "scm-price-box mono");
  const addPriceRow = (cls, lbl, val, copyVal, copyLbl) => {
    const r = el("div", `scm-price-row ${cls}`);
    const left = el("div");
    left.appendChild(el("span", "scm-price-lbl", lbl));
    left.appendChild(el("span", "scm-price-val", val));
    r.appendChild(left);
    if (copyVal) {
      const btn = el("button", "scm-copy-btn mono", "📋 Copy");
      btn.type = "button";
      btn.addEventListener("click", () => copyPriceValue(copyVal, copyLbl));
      r.appendChild(btn);
    }
    box.appendChild(r);
  };

  addPriceRow(
    "row-entry",
    "🎯 Vào Giá Nào (Entry Limit)",
    `${fmtPx(eLow)} – ${fmtPx(eHigh)} (tâm ${fmtPx(entryMid)})`,
    fmtPx(entryMid),
    "Entry"
  );
  addPriceRow(
    "",
    "🚫 Cấm Đuổi Quá (Max Chase)",
    `${fmtPx(sig.max_chase_price)} · Đòn bẩy ${sig.suggested_leverage || 10}× ${sig.margin_mode || "Isolated"}`,
    fmtPx(sig.max_chase_price),
    "Max Chase"
  );
  addPriceRow(
    "row-sl",
    "🛑 Cắt Lỗ Cứng (Hard SL)",
    `${fmtPx(sig.stop_loss)} (-${slDist.toFixed(2)}% · ~-${Number(sig.expected_sl_roe_pct || slDist * Number(sig.suggested_leverage || 50)).toFixed(0)}% ROE)`,
    fmtPx(sig.stop_loss),
    "Hard SL"
  );
  addPriceRow(
    "row-tp1",
    `✅ Chốt Lời 1 (TP1 · ${tp1Pct}%${tp1Pct < 100 ? " → Hòa vốn có phí" : " · Đóng hết"})`,
    `${fmtPx(sig.tp1)}${tp1Dist > 0 ? ` (+${tp1Dist.toFixed(2)}%)` : ""}${roe1 > 0 ? ` · +${roe1.toFixed(0)}% ROE` : ""}`,
    fmtPx(sig.tp1),
    "TP1"
  );
  if (sig.show_tp2 !== false) addPriceRow(
    "row-tp2",
    tp1Pct === 100 ? "TP2 · Chỉ tham khảo, không giữ lệnh" : `🏆 Chốt Lời 2 (TP2 · ${tp2Pct}% còn lại)`,
    `${fmtPx(sig.tp2)}${tp2Dist > 0 ? ` (+${tp2Dist.toFixed(2)}%)` : ""}${tp1Pct !== 100 && roe2 > 0 ? ` · +${roe2.toFixed(0)}% ROE` : ""}`,
    fmtPx(sig.tp2),
    "TP2"
  );
  addPriceRow(
    "",
    "⏱ Hạn Thoát & Rủi Ro",
    `Time-Exit ${sig.time_exit_minutes || 12}p · ${sig.net_rr != null ? `TP1 ròng ${Number(sig.net_rr).toFixed(2)}R` : `RR ${Number(sig.rr_tp1 || 1.0).toFixed(1)}R / ${Number(sig.rr_tp2 || 1.8).toFixed(1)}R`}`,
    null,
    ""
  );
  host.appendChild(box);

  // Live Real-Time Orderflow Box inside Dedicated Signal Screen (CVD + L2 Walls + Whale Prints)
  const ofBox = el("div", "scm-of-box mono");
  ofBox.id = "scm-orderflow-box";
  ofBox.appendChild(el("div", "of-head", "🌊 DÒNG LỆNH TRỰC TIẾP (CVD · TƯỜNG L2 · CÁ MẬP)"));
  ofBox.appendChild(el("div", "of-verdict", "Đang tải dòng lệnh thật cho cặp này..."));
  host.appendChild(ofBox);

  // Full Vietnamese explanation: WHY ENTER + ORDERFLOW + GATES + CAUTION + AI
  host.appendChild(el("div", "insp-sub mono", `🧠 GIẢI THÍCH TẠI SAO VÀO (${setupInfo.name.toUpperCase()}):`));
  host.appendChild(el("div", "lr-meta mono", `• Nguyên lý bài đánh: ${setupInfo.why}`));

  const cvdUsd = Number(sig.cvd_60s_usd || 0);
  const cvdBuy = Math.round(Number(sig.cvd_buy_ratio_60s ?? 0.5) * 100);
  const obiVal = Number(sig.obi || 0);
  const liqVal = Number(sig.liquidation_burst_usd || 0);
  const oiTxt = sig.oi_delta_5m_pct != null ? ` · OI Δ5p ${Number(sig.oi_delta_5m_pct) >= 0 ? "+" : ""}${Number(sig.oi_delta_5m_pct).toFixed(2)}%` : "";
  host.appendChild(
    el(
      "div",
      "lr-meta mono",
      `• Dòng tiền thật: CVD 60s ${cvdUsd >= 0 ? "+" : "-"}$${Math.round(Math.abs(cvdUsd)).toLocaleString("en-US")} (Mua ${cvdBuy}%) · OBI ${obiVal >= 0 ? "+" : ""}${obiVal.toFixed(2)} · Cháy 60s $${Math.round(liqVal).toLocaleString("en-US")}${oiTxt}`
    )
  );

  const combinedWhy = [];
  const seenWhy = new Set();
  [...(Array.isArray(sig.reasons) ? sig.reasons : []), ...(Array.isArray(sig.passed_gates) ? sig.passed_gates : [])]
    .forEach((line) => {
      const clean = String(line || "").trim();
      if (clean && !seenWhy.has(clean)) {
        seenWhy.add(clean);
        combinedWhy.push(clean);
      }
    });
  if (combinedWhy.length) {
    host.appendChild(el("div", "insp-sub mono", "✅ TIÊU CHÍ & CỬA ẢI ĐÃ ĐẠT:"));
    combinedWhy.forEach((g) => host.appendChild(el("div", "lr-meta mono pos", `• ${g}`)));
  }

  if (Array.isArray(sig.failed_gates) && sig.failed_gates.length) {
    host.appendChild(
      el(
        "div",
        "insp-sub mono",
          isAPlus ? "⚠️ LƯU Ý NHỎ KHI VÀO LỆNH:" : "⚠️ ĐIỂM CÒN THIẾU / CỬA KIỂM TRA:"
      )
    );
    sig.failed_gates.forEach((g) => host.appendChild(el("div", "lr-meta mono warn", `• ${g}`)));
  }
  if (sig.news_status_vi) {
    host.appendChild(el("div", "lr-meta mono", `📰 Tin tức: ${sig.news_status_vi}`));
  }
  if (sig.ai_verdict) {
    host.appendChild(
      el(
        "div",
        `lr-meta mono ${sig.ai_verdict === "REJECT" ? "neg" : "q-accent"}`,
        `🤖 AI phản biện (${sig.ai_verdict}): ${sig.ai_note_vi || ""}`
      )
    );
  }
  if (sig.telegram_preview) {
    host.appendChild(el("pre", "sniper-preview-pre mono", sig.telegram_preview));
  }
}

function renderModalOutcome(sig) {
  if (sig.entry_review && $("scm-score-pill")) {
    $("scm-score-pill").textContent = sig.confluence_score + " → " + sig.entry_review.score + "đ";
    $("scm-score-pill").className = "lux-pill mono " + (sig.entry_review.invalid ? "pill-veto" : "pill-warn");
  }
  const outPill = $("scm-outcome-pill");
  if (outPill) {
    const out = signalOutcome(sig);
    if (out) {
      entryPill(outPill,out);
      outPill.classList.remove("hidden");
    } else {
      outPill.classList.add("hidden");
    }
  }

  renderDedicatedSignalSidebar(sig);
}

async function refreshModalSignal() {
  const sm = state.signalModal;
  const id = sm.sig?.signal_id;
  if (!sm.open || !id || sm.loadingOutcome || document.hidden || sm.sig.outcome_status === "CLOSED" && sm.sig.exit_reason) return;
  sm.loadingOutcome = true;
  try {
    const fresh = await apiFetch("/api/sniper/signal?signal_id=" + encodeURIComponent(id));
    if (!sm.open || sm.sig?.signal_id !== id || fresh?.signal_id !== id) return;
    if (JSON.stringify(sm.sig) === JSON.stringify(fresh) &&
        (!fresh.analysis_only || $("scm-outcome-pill")?.textContent === signalOutcome(fresh).text)) return;
    sm.sig = fresh;
    renderModalOutcome(fresh);
    drawDedicatedSignalLinesAndMarkers(fresh, sm.candles, sm.levels);
  } catch (_) {
    // Retain the last known state until the next refresh.
  } finally {
    sm.loadingOutcome = false;
  }
}

async function openDedicatedSignalChart(sig, standalone = false) {
  if (!sig) return;
  const sm = state.signalModal;
  sm.open = true;
  sm.standalone = Boolean(standalone);
  sm.sig = sig;
  const initTf = ["1m", "3m", "5m", "15m", "1h"].includes(String(sig.timeframe || "").toLowerCase())
    ? String(sig.timeframe).toLowerCase()
    : "5m";
  sm.tf = initTf;

  if (standalone) {
    document.body.classList.add("standalone-signal-mode");
    document.title = `${sig.symbol} ${viSide(sig.side)} · Biểu Đồ & TP/SL — Trade Pro Max`;
    $("btn-scm-popout")?.classList.add("hidden");
    $("btn-scm-close")?.classList.add("hidden");
  } else {
    $("sniper-modal-backdrop")?.classList.remove("hidden");
  }
  $("sniper-chart-modal")?.classList.remove("hidden");

  const score = (sig.entry_review?.score ?? Math.round(Number(sig.confluence_score || 0)));
  const gradeUp = entryCancelled(sig) || sig.delivery === "PRE_SEND_REJECTED" ? "REJECTED" : sig.entry_review ? "" : String(sig.grade || "").toUpperCase();
  const isRejected = gradeUp === "REJECTED";
  const isSTier = !isRejected && (gradeUp === "S" || score >= 90);
  const isAPlus = !isRejected && !isSTier && ((!sig.entry_review && sig.is_a_plus) || score >= 80);
  const icon = isSTier ? "💎" : isAPlus ? "🏆" : isRejected ? "🛑" : "🔥";
  if ($("scm-title")) $("scm-title").textContent = `${icon} ${sig.symbol} · ${viSide(sig.side)}`;
  const scPill = $("scm-score-pill");
  if (scPill) {
    scPill.textContent = `${isSTier ? "S-TIER" : isAPlus ? "A+" : isRejected ? "BỊ CHẶN" : "đủ điểm"} · ${score}/100đ`;
    scPill.className = `lux-pill mono ${isRejected ? "pill-veto" : (isSTier || isAPlus) ? "pill-pass" : "pill-warn"}`;
  }
  if ($("scm-lev-pill")) $("scm-lev-pill").textContent = `${sig.suggested_leverage || 10}× ${sig.margin_mode || "Isolated"}`;
  renderModalOutcome(sig);
  refreshDedicatedModalOrderflow();
  await loadDedicatedSignalChartCandles(initTf);
  startDedicatedModalLiveTick();
}

function fmtUsdCompact(v) {
  const n = Number(v || 0);
  const abs = Math.abs(n);
  const sign = n >= 0 ? "+" : "-";
  if (abs >= 1e6) return `${sign}$${(abs / 1e6).toFixed(2)}M`;
  if (abs >= 1e3) return `${sign}$${(abs / 1e3).toFixed(1)}K`;
  return `${sign}$${Math.round(abs)}`;
}

function ensureSelectHasOption(sel, val) {
  if (!sel || !val) return;
  const exists = Array.from(sel.options || []).some((o) => o.value === val);
  if (!exists) {
    const opt = document.createElement("option");
    opt.value = val;
    opt.textContent = val;
    sel.appendChild(opt);
  }
}

function activeOrderflowSymbol() {
  if (state.strategy === "sniper") {
    return $("sniper-chart-symbol")?.value || state.inspector?.currentSymbol || "BTC/USDT";
  }
  if (STRATEGIES[state.strategy]?.deck === "dir") {
    return $("dir-symbol")?.value || "BTC/USDT";
  }
  const opp = getSelectedOpp();
  return (opp && opp.symbol) || state.inspector?.currentSymbol || "BTC/USDT";
}

function _fmtWallStatusTag(wall) {
  const st = String(wall?.status || "").toUpperCase();
  const lbl = wall?.status_vi || "";
  if (!lbl) return null;
  const cls = st === "REAL" ? "tag-real" : st === "RELOADING" ? "tag-reload" : st === "NEW" ? "tag-new" : "";
  return el("span", `of-wall-tag ${cls}`.trim(), lbl);
}

function _fmtAgeShort(sec) {
  const s = Math.max(0, Math.round(Number(sec || 0)));
  if (s < 60) return `${s}s`;
  const m = Math.floor(s / 60);
  return `${m}p`;
}

function renderOrderflowStrip(data) {
  if (!data) return;
  const symPill = $("of-symbol-pill");
  const fill = $("of-pressure-fill");
  const met = $("of-metrics-line");
  const verd = $("of-verdict-line");
  const wallsHost = $("of-l2-walls");
  const tapeHost = $("of-whale-tape");
  if (!symPill || !wallsHost || !tapeHost) return;

  const cvdEx = String(data.cvd_exchange || "binance").toUpperCase();
  const subCnt = Number(data.cvd_subscribed_count || data.tracked_symbols_count || 28);
  symPill.textContent = `${data.symbol || "BTC/USDT"} · CVD ${cvdEx} (${subCnt} cặp)`;
  const buyPct = Math.max(5, Math.min(95, Math.round(Number(data.buy_ratio_60s ?? 0.5) * 100)));
  if (fill) fill.style.width = `${buyPct}%`;

  const cvd60 = fmtUsdCompact(data.cvd_60s_usd || 0);
  const cvd3m = fmtUsdCompact(data.cvd_3m_usd || 0);
  const wNet = fmtUsdCompact(data.whale_net_60s_usd || 0);
  const oiTxt = data.oi_delta_5m_pct != null ? ` · ΔOI ${Number(data.oi_delta_5m_pct) >= 0 ? "+" : ""}${Number(data.oi_delta_5m_pct).toFixed(2)}%` : "";
  if (met) {
    met.textContent = data.symbol_tracked_for_cvd === false
      ? `Ngoài luồng WS CVD (${subCnt} cặp) · Đang đọc cụm L2${oiTxt}`
      : `Mua ${buyPct}% · CVD60 ${cvd60} · 3p ${cvd3m} · Cá mập ${wNet}${oiTxt}`;
  }
  if (verd) {
    verd.textContent = data.verdict_vi || "⚪ Đang đồng bộ dòng lệnh...";
    verd.className = `of-verdict ${data.bias === "BULL" ? "pos" : data.bias === "BEAR" ? "neg" : ""}`;
  }

  // Column 2: Clustered L2 Orderbook Walls (±0.65% depth=100, ContractSize normalized, Anti-Spoof tagged)
  clear(wallsHost);
  const ob = data.orderbook || {};
  const l2Ex = String(data.l2_exchange || ob.exchange || "mexc").toUpperCase();
  const obi = Number(ob.obi || 0);
  const spr = Number(ob.spread_bps || 0);
  const bidWall = ob.bid_wall;
  const askWall = ob.ask_wall;
  if ($("of-l2-meta-pill")) {
    const cov = Number(ob.coverage_pct || 0);
    $("of-l2-meta-pill").textContent = cov > 0 ? `[${l2Ex}] ±${cov.toFixed(2)}% · CHỐNG SPOOF` : `[${l2Ex}] CỤM ±0.65%`;
  }
  if (bidWall || askWall) {
    const maxWallUsd = Math.max(1, Number(askWall?.usd || 0), Number(bidWall?.usd || 0));
    const appendWallRow = (w, isBid) => {
      const r = el("div", `of-wall-row ${isBid ? "wall-bid" : "wall-ask"}`);
      const bar = el("div", "of-wall-bar");
      bar.style.width = `${Math.min(100, Math.max(8, Math.round((Number(w.usd || 0) / maxWallUsd) * 100)))}%`;
      r.appendChild(bar);
      const distTxt = w.dist_pct != null ? ` (${Number(w.dist_pct) >= 0 ? "+" : ""}${Number(w.dist_pct).toFixed(2)}%)` : "";
      const left = el("span", isBid ? "pos" : "neg", `${isBid ? "Tường MUA" : "Tường BÁN"} ${fmtPx(w.price)}${distTxt}`);
      const tag = _fmtWallStatusTag(w);
      if (tag) left.appendChild(tag);
      const ratioTxt = w.ratio != null ? `${Number(w.ratio).toFixed(1)}× · ` : "";
      const right = el("span", "", `${ratioTxt}$${(Number(w.usd || 0) / 1000).toFixed(1)}K`);
      r.appendChild(left);
      r.appendChild(right);
      wallsHost.appendChild(r);
    };
    if (askWall) appendWallRow(askWall, false);
    if (bidWall) appendWallRow(bidWall, true);
    if (ob.spoof_alert_vi) {
      wallsHost.appendChild(el("div", "of-spoof-warn", ob.spoof_alert_vi));
    }
    const rMeta = el("div", "of-wall-row");
    rMeta.appendChild(el("span", obi >= 0.15 ? "pos" : obi <= -0.15 ? "neg" : "", `[${l2Ex}] OBI ${obi >= 0 ? "+" : ""}${obi.toFixed(2)}`));
    rMeta.appendChild(el("span", "", `Spr ${spr.toFixed(1)}bps · B $${(Number(ob.bid_depth_usd || 0) / 1000).toFixed(0)}K / A $${(Number(ob.ask_depth_usd || 0) / 1000).toFixed(0)}K`));
    wallsHost.appendChild(rMeta);
  } else {
    wallsHost.appendChild(el("div", "of-empty", `Chưa có độ sâu L2 từ ${l2Ex} — đang kết nối lại...`));
  }

  // Column 3: Institutional Whale Sweeps (350ms aggregated) + Liquidations (All pairs OR Current Symbol only)
  const scopeBtn = $("btn-of-tape-scope");
  const historyBtn = $("btn-of-tape-history");
  const scopeSym = state.orderflowTapeScope === "symbol";
  const shortFocus = String(data.symbol || "BTC/USDT").replace("/USDT", "");
  if (scopeBtn) {
    scopeBtn.textContent = scopeSym ? `Chỉ ${shortFocus}` : `Tất cả (${subCnt})`;
    scopeBtn.classList.toggle("active", scopeSym);
  }
  if (historyBtn) {
    historyBtn.textContent = state.orderflowTapeHistory ? "↩ Live" : "📚 24h";
    historyBtn.classList.toggle("active", state.orderflowTapeHistory);
  }

  clear(tapeHost);
  if (state.orderflowTapeHistory) {
    const historyKey = scopeSym ? String(data.symbol || "").toUpperCase() : "*";
    if (historyKey && state.orderflowHistoryLoadedKey !== historyKey && state.orderflowHistoryRequestedKey !== historyKey) {
      refreshOrderflowHistory(scopeSym ? data.symbol : null);
    }
    const events = Array.isArray(state.orderflowHistoryEvents) ? state.orderflowHistoryEvents : [];
    if (!events.length) {
      tapeHost.appendChild(el(
        "div",
        "of-empty",
        state.orderflowHistoryRequestedKey === historyKey
          ? "Đang tải lịch sử orderflow..."
          : "Chưa có sự kiện lưu trong 24 giờ qua."
      ));
      return;
    }
    events.slice(0, 100).forEach((event) => {
      const isLiq = event.event_type === "LIQUIDATION";
      const side = String(event.side || "").toUpperCase();
      const isBuy = side === "BUY" || (isLiq && side === "SHORT");
      const symbol = String(event.symbol || "");
      const ts = new Date(String(event.captured_at || ""));
      const dateTxt = Number.isNaN(ts.getTime()) ? "—" : ts.toLocaleString("vi-VN", { hour12: false });
      const timeTxt = Number.isNaN(ts.getTime()) ? "—" : ts.toLocaleTimeString("vi-VN", { hour12: false });
      const tier = String(event.payload?.tier || "WHALE");
      const fills = Number(event.payload?.fills_count || 1);
      const action = isBuy ? "MÚC" : "XẢ";
      const badge = isLiq
        ? `🔥 CHÁY ${side}`
        : tier.includes("MEGA")
          ? `🐳 MEGA${fills > 1 ? ` ${fills}×` : ""} ${action}`
          : fills > 1
            ? `⚡ SWEEP ${fills}× ${action}`
            : `🐋 ${action}`;
      const row = document.createElement("button");
      row.type = "button";
      row.className = `of-tape-row ${isLiq ? "tape-liq" : tier.includes("MEGA") ? "tape-mega" : ""}`.trim();
      row.title = `${dateTxt} · ${event.exchange || ""} · ${symbol}`;
      row.appendChild(el("span", isLiq ? "warn" : isBuy ? "pos" : "neg", `${badge} ${symbol.replace("/USDT", "")}`));
      const right = el("span", "", `$${(Number(event.notional_usd || 0) / 1000).toFixed(0)}K @ ${fmtPx(event.price)}`);
      right.appendChild(el("span", "of-age", timeTxt));
      row.appendChild(right);
      row.addEventListener("click", () => {
        if (!symbol) return;
        pauseInspectorTemporarily(25000);
        if ($("sniper-chart-symbol")) {
          ensureSelectHasOption($("sniper-chart-symbol"), symbol);
          $("sniper-chart-symbol").value = symbol;
        }
        const ex = getCurrentFocusExchange();
        const tf = $("sniper-chart-tf")?.value || "5m";
        loadCandlesIntoMainChart(ex, symbol, tf, true);
        showToast(`Đang mở dữ liệu lịch sử ${symbol} (${dateTxt})`);
      });
      tapeHost.appendChild(row);
    });
    return;
  }

  const srcWhales = scopeSym
    ? (Array.isArray(data.symbol_whales) ? data.symbol_whales : [])
    : (Array.isArray(data.global_whales) ? data.global_whales : []);
  const srcLiqs = (Array.isArray(data.recent_liquidations) ? data.recent_liquidations : [])
    .filter((lq) => !scopeSym || lq.symbol === data.symbol);

  const items = [];
  srcWhales.slice(0, 10).forEach((w) => {
    items.push({
      kind: "whale",
      ts: w.timestamp || "",
      symbol: w.symbol,
      side: w.side,
      price: w.price,
      usd: Number(w.notional_usd || 0),
      tier: String(w.tier || "WHALE"),
      fills: Number(w.fills_count || 1),
      impact: Number(w.impact_bps || 0),
      age: Number(w.age_seconds || 0),
    });
  });
  srcLiqs.slice(0, 5).forEach((lq) => {
    items.push({
      kind: "liq",
      ts: lq.timestamp || "",
      symbol: lq.symbol,
      side: lq.liquidated_side,
      price: lq.price,
      usd: Number(lq.notional_usd || 0),
      tier: "LIQ",
      fills: 1,
      impact: 0,
      age: Number(lq.age_seconds || 0),
    });
  });
  items.sort((a, b) => String(b.ts).localeCompare(String(a.ts)));

  if (!items.length) {
    const statusTxt = data.connected_cvd
      ? `Đang gom Sweep Cá Mập ≥$${Math.round(Number(data.whale_threshold_usd || 15000) / 1000)}K (${scopeSym ? shortFocus : `${subCnt} cặp`})...`
      : `Đang kết nối WebSocket aggTrade & forceOrder (${subCnt} cặp)...`;
    tapeHost.appendChild(el("div", "of-empty", statusTxt));
    return;
  }

  items.slice(0, 6).forEach((it) => {
    const btn = document.createElement("button");
    btn.type = "button";
    const isMega = it.tier.includes("MEGA");
    const isStale = it.age > 120;
    btn.className = `of-tape-row ${it.kind === "liq" ? "tape-liq" : isMega ? "tape-mega" : ""}${isStale ? " tape-stale" : ""}`.trim();
    const isBuy = it.side === "BUY" || it.side === "SHORT";
    let badge = "";
    if (it.kind === "liq") {
      badge = `🔥 CHÁY ${it.side}`;
    } else if (it.tier === "MEGA_SWEEP") {
      badge = `🐳 MEGA ${it.fills}× ${isBuy ? "MÚC" : "XẢ"}`;
    } else if (it.tier === "MEGA") {
      badge = `🐳 MEGA ${isBuy ? "MÚC" : "XẢ"}`;
    } else if (it.tier === "SWEEP") {
      badge = `⚡ SWEEP ${it.fills}× ${isBuy ? "MÚC" : "XẢ"}`;
    } else {
      badge = isBuy ? "🐋 MÚC" : "🐋 XẢ";
    }
    const left = el("span", it.kind === "liq" ? "warn" : (isBuy ? "pos" : "neg"), `${badge} ${String(it.symbol || "").replace("/USDT", "")}`);
    const impTxt = it.fills >= 2 && Math.abs(it.impact) >= 0.5 ? ` (${it.impact >= 0 ? "+" : ""}${it.impact.toFixed(1)}bp)` : "";
    const right = el("span", "", `$${(it.usd / 1000).toFixed(0)}K @ ${fmtPx(it.price)}${impTxt}`);
    right.appendChild(el("span", "of-age", _fmtAgeShort(it.age)));
    btn.appendChild(left);
    btn.appendChild(right);
    btn.addEventListener("click", () => {
      if (!it.symbol) return;
      pauseInspectorTemporarily(25000);
      if ($("sniper-chart-symbol")) {
        ensureSelectHasOption($("sniper-chart-symbol"), it.symbol);
        $("sniper-chart-symbol").value = it.symbol;
      }
      if ($("dir-symbol")) {
        ensureSelectHasOption($("dir-symbol"), it.symbol);
        $("dir-symbol").value = it.symbol;
      }
      const ex = getCurrentFocusExchange();
      const tf = state.strategy === "sniper" ? ($("sniper-chart-tf")?.value || "5m") : ($("dir-tf")?.value || "15m");
      loadCandlesIntoMainChart(ex, it.symbol, tf, true);
      refreshOrderflowStrip(it.symbol);
      showToast(`Đang soi dòng lệnh ${it.symbol} (${ex.toUpperCase()})`);
    });
    tapeHost.appendChild(btn);
  });
}

async function refreshOrderflowStrip(symbolOverride = null) {
  if (!state.showOrderflow || document.hidden) return;
  const sym = symbolOverride || activeOrderflowSymbol();
  if (!sym) return;
  const ex = getCurrentFocusExchange();
  const seq = ++state.orderflowFetchSeq;
  try {
    const data = await apiFetch(`/api/market/orderflow?exchange=${encodeURIComponent(ex)}&symbol=${encodeURIComponent(sym)}`);
    if (seq !== state.orderflowFetchSeq) return; // Discard stale response after fast symbol switch!
    state.latestOrderflow = data;
    renderOrderflowStrip(data);
  } catch (_) { }
}

async function refreshOrderflowHistory(symbolOverride = null) {
  const params = new URLSearchParams({ limit: "100" });
  const symbol = state.orderflowTapeScope === "symbol" ? (symbolOverride || activeOrderflowSymbol()) : null;
  const historyKey = symbol ? String(symbol).toUpperCase() : "*";
  const seq = ++state.orderflowHistoryFetchSeq;
  if (state.orderflowHistoryLoadedKey !== historyKey) state.orderflowHistoryEvents = [];
  state.orderflowHistoryRequestedKey = historyKey;
  if (state.orderflowTapeScope === "symbol") {
    if (symbol) params.set("symbol", symbol);
  }
  try {
    const data = await apiFetch(`/api/market/orderflow/history?${params.toString()}`);
    if (seq !== state.orderflowHistoryFetchSeq) return;
    state.orderflowHistoryEvents = Array.isArray(data.events) ? data.events : [];
    state.orderflowHistoryLoadedKey = historyKey;
    state.orderflowHistoryRequestedKey = "";
    if (state.latestOrderflow) renderOrderflowStrip(state.latestOrderflow);
  } catch (_) {
    if (seq !== state.orderflowHistoryFetchSeq) return;
    state.orderflowHistoryEvents = [];
    state.orderflowHistoryLoadedKey = historyKey;
    state.orderflowHistoryRequestedKey = "";
    if (state.latestOrderflow) renderOrderflowStrip(state.latestOrderflow);
  }
}

async function refreshDedicatedModalOrderflow() {
  const sm = state.signalModal;
  const host = $("scm-orderflow-box");
  if (!sm.open || !sm.sig || !host || document.hidden) return;
  const targetSym = sm.sig.symbol;
  try {
    const data = await apiFetch(`/api/market/orderflow?exchange=mexc&symbol=${encodeURIComponent(targetSym)}`);
    if (!sm.open || !sm.sig || sm.sig.symbol !== targetSym || !$("scm-orderflow-box")) return;
    clear(host);
    const sigSide = String(sm.sig.side || "").toUpperCase();
    const aligned = (sigSide === "LONG" && data.bias === "BULL") || (sigSide === "SHORT" && data.bias === "BEAR");
    const opposed = (sigSide === "LONG" && data.bias === "BEAR") || (sigSide === "SHORT" && data.bias === "BULL");
    const cvdEx = String(data.cvd_exchange || "binance").toUpperCase();
    const l2Ex = String(data.l2_exchange || data.orderbook?.exchange || "mexc").toUpperCase();
    const head = el("div", "of-head");
    head.appendChild(el("span", "", `🌊 DÒNG LỆNH · ${data.symbol} (CVD ${cvdEx} · L2 ${l2Ex})`));
    head.appendChild(
      el(
        "span",
        aligned ? "pos" : opposed ? "neg" : "",
        aligned ? "✅ ĐỒNG PHA KÈO" : opposed ? "⚠️ NGƯỢC PHA KÈO" : "⚪ TRUNG TÍNH"
      )
    );
    host.appendChild(head);

    const buyPct = Math.max(5, Math.min(95, Math.round(Number(data.buy_ratio_60s ?? 0.5) * 100)));
    const track = el("div", "of-bar-track");
    const bar = el("div", "of-bar-fill");
    bar.style.width = `${buyPct}%`;
    track.appendChild(bar);
    host.appendChild(track);

    const ob = data.orderbook || {};
    const bwSt = ob.bid_wall?.status_vi ? ` [${ob.bid_wall.status_vi}]` : "";
    const awSt = ob.ask_wall?.status_vi ? ` [${ob.ask_wall.status_vi}]` : "";
    const bidW = ob.bid_wall ? `Tường Bid ${fmtPx(ob.bid_wall.price)} ($${(ob.bid_wall.usd / 1000).toFixed(1)}K${bwSt})` : "Bid —";
    const askW = ob.ask_wall ? `Tường Ask ${fmtPx(ob.ask_wall.price)} ($${(ob.ask_wall.usd / 1000).toFixed(1)}K${awSt})` : "Ask —";
    host.appendChild(
      el(
        "div",
        "of-metrics",
        `Mua ${buyPct}% · CVD60 ${fmtUsdCompact(data.cvd_60s_usd)} · Cá mập ${fmtUsdCompact(data.whale_net_60s_usd)} · OBI ${Number(ob.obi || 0) >= 0 ? "+" : ""}${Number(ob.obi || 0).toFixed(2)}`
      )
    );
    host.appendChild(el("div", "lr-meta mono", `🧱 [${l2Ex}] ${bidW} · ${askW}`));
    if (ob.spoof_alert_vi) {
      host.appendChild(el("div", "of-spoof-warn", ob.spoof_alert_vi));
    }
    host.appendChild(el("div", `of-verdict ${data.bias === "BULL" ? "pos" : data.bias === "BEAR" ? "neg" : ""}`, data.verdict_vi || ""));

    const symWhales = Array.isArray(data.symbol_whales) ? data.symbol_whales.slice(0, 3) : [];
    if (symWhales.length) {
      symWhales.forEach((w) => {
        const isBuy = w.side === "BUY";
        const fills = Number(w.fills_count || 1);
        const kindTag = String(w.tier || "").includes("MEGA")
          ? `🐳 MEGA${fills >= 2 ? ` ${fills}×` : ""}`
          : (fills >= 2 ? `⚡ SWEEP ${fills}×` : "🐋");
        host.appendChild(
          el(
            "div",
            `lr-meta mono ${isBuy ? "pos" : "neg"}`,
            `• ${kindTag} ${isBuy ? "MÚC" : "XẢ"} $${(Number(w.notional_usd || 0) / 1000).toFixed(0)}K @ ${fmtPx(w.price)} (${_fmtAgeShort(w.age_seconds || 0)} trước)`
          )
        );
      });
    }
  } catch (_) { }
}

function syncOrderflowStripVisibility() {
  const strip = $("orderflow-strip");
  const btn = $("btn-orderflow-toggle");
  if (strip) strip.classList.toggle("hidden", !state.showOrderflow);
  if (btn) btn.classList.toggle("active", state.showOrderflow);
  if (state.showOrderflow) {
    refreshOrderflowStrip();
    if (!state.orderflowTimer) {
      state.orderflowTimer = setInterval(() => {
        if (state.showOrderflow && !document.hidden && !state.effectsSleeping) {
          refreshOrderflowStrip();
        }
      }, 3000);
    }
  } else if (state.orderflowTimer) {
    clearInterval(state.orderflowTimer);
    state.orderflowTimer = null;
  }
}

function closeDedicatedSignalChart() {
  if (state.signalModal.standalone) return;
  state.signalModal.open = false;
  stopDedicatedModalLiveTick();
  $("sniper-modal-backdrop")?.classList.add("hidden");
  $("sniper-chart-modal")?.classList.add("hidden");
}

// ============================================================================
// PERMANENT WIN-RATE REPORT SCREEN (IMMORTAL SQLITE LEDGER · 0 FPS STATIC)
// ============================================================================
function _evoStatusVi(code) {
  const s = String(code || "COLLECTING").toUpperCase();
  if (s === "HOT") return { text: "👑 HOT +8đ", cls: "pill-pass" };
  if (s === "HEALTHY") return { text: "✅ KHỎE", cls: "pill-pass" };
  if (s === "SUSPENDED") return { text: "⛔ TỰ KHÓA", cls: "pill-veto" };
  return { text: "⏳ ĐANG HỌC", cls: "pill-warn" };
}

function _updateReportCsvLink(days) {
  const a = $("btn-rep-csv");
  if (!a) return;
  const d = Number(days || 0);
  a.href = `/api/export/sniper-report.csv?days=${d}`;
  a.download = d > 0 ? `trade_pro_max_winrate_${d}d.csv` : "trade_pro_max_winrate_all.csv";
}

function _syncReportPeriodButtons(days) {
  const target = String(Number(days || 0));
  document.querySelectorAll("#rep-period-bar [data-rep-days]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.repDays === target);
  });
}

async function openWinrateReportModal(standalone = false) {
  state.reportModal.open = true;
  state.reportModal.standalone = Boolean(standalone);
  if (standalone) {
    document.body.classList.add("standalone-report-mode");
    $("btn-rep-popout")?.classList.add("hidden");
    $("btn-rep-close")?.classList.add("hidden");
  } else {
    document.body.classList.remove("standalone-report-mode");
    $("btn-rep-popout")?.classList.remove("hidden");
    $("btn-rep-close")?.classList.remove("hidden");
    $("report-modal-backdrop")?.classList.remove("hidden");
  }
  $("report-modal")?.classList.remove("hidden");
  await loadWinrateReport(state.reportModal.days);
}

function closeWinrateReportModal() {
  if (state.reportModal.standalone) return;
  state.reportModal.open = false;
  $("report-modal-backdrop")?.classList.add("hidden");
  $("report-modal")?.classList.add("hidden");
}

async function loadWinrateReport(days = 0) {
  const d = Math.max(0, Number(days || 0));
  state.reportModal.days = d;
  _syncReportPeriodButtons(d);
  _updateReportCsvLink(d);

  if (state.reportModal.loading) return;
  state.reportModal.loading = true;
  const upd = $("rep-updated-at");
  if (upd) upd.textContent = "Đang tải & đối soát lịch sử M1 từ SQLite vĩnh viễn...";
  try {
    const data = await apiFetch(`/api/sniper/report?days=${d}`);
    state.reportModal.data = data;
    renderWinrateReport(data);
  } catch (err) {
    if (upd) upd.textContent = `Lỗi tải báo cáo: ${err.message}`;
    showToast(`Lỗi tải báo cáo tỷ lệ thắng: ${err.message}`);
  } finally {
    state.reportModal.loading = false;
  }
}

function drawReportEquityCurve(points, startCumR = 0) {
  const canvas = $("rep-equity-canvas");
  if (!canvas) return;
  const wrap = canvas.parentElement;
  const rect = wrap ? wrap.getBoundingClientRect() : { width: 760, height: 190 };
  const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
  const w = Math.max(320, Math.round(rect.width || 760));
  const h = Math.max(150, Math.round(rect.height || 190));
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const dark = state.theme === "dark";
  ctx.fillStyle = dark ? "#070D1D" : "#F8FAFC";
  ctx.fillRect(0, 0, w, h);

  const pts = Array.isArray(points) ? points : [];
  if (!pts.length) {
    ctx.strokeStyle = dark ? "rgba(148,163,184,0.22)" : "rgba(100,116,139,0.25)";
    ctx.setLineDash([5, 5]);
    ctx.beginPath();
    ctx.moveTo(46, h / 2);
    ctx.lineTo(w - 20, h / 2);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = dark ? "#94A3B8" : "#64748B";
    ctx.font = "600 11.5px 'JetBrains Mono', monospace";
    ctx.textAlign = "center";
    ctx.fillText(
      "Chưa có lệnh đã chấm TP/SL — Đường cong R tích lũy vĩnh viễn sẽ tự vẽ khi kèo đầu tiên đóng.",
      w / 2,
      h / 2 - 10
    );
    ctx.textAlign = "left";
    return;
  }

  const anchorR = Number.isFinite(Number(startCumR)) ? Number(startCumR) : 0;
  const series = [{ idx: Math.max(0, Number(pts[0].idx || 1) - 1), cum_r: anchorR, status: "START" }, ...pts];
  const vals = series.map((p) => Number(p.cum_r || 0));
  const rawMin = Math.min(0, ...vals);
  const rawMax = Math.max(0.5, ...vals);
  const span = Math.max(0.5, rawMax - rawMin);
  const minY = rawMin - span * 0.14;
  const maxY = rawMax + span * 0.14;
  const pad = { l: 50, r: 18, t: 18, b: 24 };
  const plotW = Math.max(40, w - pad.l - pad.r);
  const plotH = Math.max(40, h - pad.t - pad.b);
  const mapX = (i) => pad.l + (i / Math.max(1, series.length - 1)) * plotW;
  const mapY = (v) => pad.t + (1 - (v - minY) / Math.max(1e-6, maxY - minY)) * plotH;

  // Horizontal grid + 0.0R zero line
  const gridSteps = 4;
  ctx.font = "500 10px 'JetBrains Mono', monospace";
  for (let g = 0; g <= gridSteps; g += 1) {
    const val = minY + (g / gridSteps) * (maxY - minY);
    const y = mapY(val);
    ctx.strokeStyle = dark ? "rgba(148,163,184,0.10)" : "rgba(15,23,42,0.08)";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(pad.l, y);
    ctx.lineTo(w - pad.r, y);
    ctx.stroke();
    ctx.fillStyle = dark ? "#94A3B8" : "#64748B";
    ctx.fillText(`${val >= 0 ? "+" : ""}${val.toFixed(1)}R`, 6, y + 3.5);
  }

  const zeroY = mapY(0);
  ctx.save();
  ctx.strokeStyle = dark ? "rgba(148,163,184,0.45)" : "rgba(71,85,105,0.45)";
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(pad.l, zeroY);
  ctx.lineTo(w - pad.r, zeroY);
  ctx.stroke();
  ctx.restore();

  const lastR = vals[vals.length - 1];
  const lineColor = lastR >= 0 ? (dark ? "#34D399" : "#059669") : (dark ? "#FB7185" : "#E11D48");
  const fillGrad = ctx.createLinearGradient(0, pad.t, 0, h - pad.b);
  fillGrad.addColorStop(0, lastR >= 0 ? "rgba(52,211,153,0.26)" : "rgba(251,113,133,0.24)");
  fillGrad.addColorStop(1, "rgba(52,211,153,0.0)");

  ctx.beginPath();
  series.forEach((p, i) => {
    const x = mapX(i);
    const y = mapY(Number(p.cum_r || 0));
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.lineTo(mapX(series.length - 1), zeroY);
  ctx.lineTo(mapX(0), zeroY);
  ctx.closePath();
  ctx.fillStyle = fillGrad;
  ctx.fill();

  ctx.beginPath();
  series.forEach((p, i) => {
    const x = mapX(i);
    const y = mapY(Number(p.cum_r || 0));
    if (i === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = lineColor;
  ctx.lineWidth = 2.2;
  ctx.stroke();

  if (series.length <= 90) {
    for (let i = 1; i < series.length; i += 1) {
      const p = series[i];
      const x = mapX(i);
      const y = mapY(Number(p.cum_r || 0));
      const rVal = Number(p.r || 0);
      ctx.beginPath();
      ctx.arc(x, y, 2.7, 0, Math.PI * 2);
      ctx.fillStyle = rVal >= 0.10 ? "#34D399" : rVal <= -0.10 ? "#FB7185" : "#F59E0B";
      ctx.fill();
    }
  }

  const firstIdx = Number(pts[0].idx || 1);
  const lastIdx = Number(pts[pts.length - 1].idx || pts.length);
  ctx.fillStyle = dark ? "#94A3B8" : "#64748B";
  ctx.fillText(`Lệnh #${firstIdx}`, pad.l, h - 7);
  const endLbl = `Lệnh #${lastIdx} · ${lastR >= 0 ? "+" : ""}${lastR.toFixed(2)}R`;
  ctx.textAlign = "right";
  ctx.fillStyle = lineColor;
  ctx.fillText(endLbl, w - pad.r, h - 7);
  ctx.textAlign = "left";
}

function buildSignalFromLedgerRow(r) {
  const cached = (state.sniper && Array.isArray(state.sniper.signals) ? state.sniper.signals : [])
    .find((s) => s.signal_id === r.signal_id);
  if (cached) return cached;
  const entryMid = Number(r.entry_mid || 0);
  const sl = Number(r.stop_loss || 0);
  const slAbs = Math.abs(entryMid - sl);
  const tp1 = Number(r.tp1 || 0);
  const tp2 = Number(r.tp2 || 0);
  const isLong = String(r.side || "LONG").toUpperCase() === "LONG";
  const halfBand = entryMid * 0.0004;
  return {
    signal_id: r.signal_id,
    symbol: r.symbol,
    setup_name: r.setup_name,
    timeframe: r.timeframe || "5m",
    side: r.side || "LONG",
    grade: r.grade || "A",
    is_a_plus: String(r.grade || "").toUpperCase() === "S" || String(r.grade || "").toUpperCase() === "A+" || Number(r.confluence_score || 0) >= 80,
    confluence_score: Number(r.confluence_score || 70),
    entry_price: entryMid,
    entry_low: Math.max(0, entryMid - halfBand),
    entry_high: entryMid + halfBand,
    max_chase_price: isLong ? entryMid + halfBand * 2.5 : Math.max(0, entryMid - halfBand * 2.5),
    stop_loss: sl,
    tp1,
    tp2,
    tp1_close_pct: Number(r.tp1_close_pct || 70),
    tp2_reference_only: Number(r.tp1_close_pct || 70) === 100,
    suggested_leverage: Number(r.suggested_leverage || 10),
    sl_distance_pct: Number(r.sl_distance_pct || (entryMid > 0 ? (slAbs / entryMid) * 100 : 0)),
    tp1_distance_pct: entryMid > 0 ? (Math.abs(tp1 - entryMid) / entryMid) * 100 : 0,
    tp2_distance_pct: entryMid > 0 ? (Math.abs(tp2 - entryMid) / entryMid) * 100 : 0,
    rr_tp1: slAbs > 0 ? Math.abs(tp1 - entryMid) / slAbs : 1.0,
    rr_tp2: slAbs > 0 ? Math.abs(tp2 - entryMid) / slAbs : 1.6,
    time_exit_minutes: Number(r.time_exit_minutes || 15),
    outcome_status: r.status || r.outcome_status || "PENDING",
    realized_r: r.realized_r,
    confluent_setups: Array.isArray(r.confluent_setups) ? r.confluent_setups : [],
    created_at: r.created_at,
    resolved_at: r.resolved_at,
    reasons: ["Bản lưu vĩnh viễn từ sổ SQLite sniper_outcomes_ledger"],
    passed_gates: [],
    failed_gates: [],
  };
}

function sniperEntryStatus(sig) {
  if (sig.analysis_only) {
    const until = Date.parse(sig.created_at) + Number(sig.ttl_seconds || 120)*1000;
    const delivery = sig.telegram_sent ? "Đã gửi Telegram" : viSniperOutcome(sig.delivery || "NOT_SENT")?.text || viSniperCode(sig.delivery);
    const timing = sig.market_timing;
    const detail = timing ? " · Entry động " + sig.ttl_seconds + " giây từ lúc đóng nến · Giữ tối đa " +
      sig.time_exit_minutes + " phút từ khi khớp · Biên độ M1 (5 nến / 24 nến trước) " +
      Number(timing.speed).toFixed(2) + "×" : "";
    const out = signalOutcome(sig);
    return (out.until ? "Hạn entry " : out.text + " · Hạn entry ") + fmtVnClock(new Date(until).toISOString()) + " VN · " + delivery + detail;
  }
  if (sig.outcome_status === "APPROVED") return "Đã duyệt · Chờ giá khớp mô phỏng";
  if (["8.8","9.0","10.0","10.1"].includes(sig.strategy_version) && !["NOT_SENT","SENT"].includes(sig.outcome_status)) {
    return signalOutcome(sig)?.text || "Chưa xác nhận khớp";
  }
  const expires = Date.parse(sig.created_at || "") + Number(sig.ttl_seconds || 120) * 1000;
  if (!Number.isFinite(expires) || Date.now() >= expires) return "HẾT HẠN · Không vào theo phiếu này";
  const check = sig.entry_check;
  if (!check) return "Chưa có xác nhận entry mới · Tự kiểm tra bid/ask";
  if (!check.allowed) return `CHỜ ENTRY · ${check.reason || "Chưa đạt điều kiện"}`;
  return `Đã kiểm tra entry lúc ${fmtVnClock(check.checked_at)} · Phí/spread dự kiến ${Number(check.cost_bps || 0).toFixed(1)} bps · Cần kiểm tra lại giá trước khi đặt`;
}

function renderWinrateReport(data) {
  if (!data) return;
  const ov = data.overall || {};
  const tiers = data.active_by_tier || data.by_tier || {};
  const setups = Array.isArray(data.by_setup) ? data.by_setup : [];
  const curve = Array.isArray(data.equity_curve) ? data.equity_curve : [];
  const hours = Array.isArray(data.by_hour_vn) ? data.by_hour_vn : [];
  const syms = Array.isArray(data.by_symbol) ? data.by_symbol : [];
  const bots = Array.isArray(data.autobot_strategies) ? data.autobot_strategies : [];
  const recent = Array.isArray(data.recent_resolved) ? data.recent_resolved : [];

  const daysNum = Number(data.days || 0);
  const daysLbl = daysNum === 1
    ? "Hôm nay (00:00 giờ VN)"
    : daysNum > 1
      ? `${daysNum} ngày gần nhất`
      : "Toàn thời gian (Vĩnh viễn)";
  if ($("rep-updated-at")) {
    const active = (data.by_version || []).find((v) => v.strategy_version === data.active_strategy_version);
    const activeN = Number(active?.evaluated || 0);
    $("rep-updated-at").textContent = `${daysLbl} · TP +100% ROE / SL −300% ROE @ Cross 50×: ${activeN} kèo đã chấm, ${Number(active?.avg_r || 0).toFixed(3)}R/kèo · Cập nhật ${fmtVnClock(data.generated_at)} VN`;
  }

  // 1. 6 Hero KPI Cards
  const kpiHost = $("rep-kpi-grid");
  if (kpiHost) {
    clear(kpiHost);
    const evalN = Number(ov.evaluated || 0);
    const wr = Number(ov.win_rate_pct || 0);
    const tpRate = Number(ov.tp_hit_rate_pct || 0);
    const totR = Number(ov.total_r || 0);
    const avgR = Number(ov.avg_r || 0);
    const pf = Number(ov.profit_factor || 0);
    const roe = Number(ov.avg_roe_pct || 0);
    const decisiveN = Number(ov.wins || 0) + Number(ov.losses || 0);
    const wrColor = decisiveN === 0
      ? ""
      : (totR < 0 || wr < 50 ? "neg" : wr >= 60 ? "pos" : "warn");

    const makeKpi = (lbl, valTxt, valCls, subTxt) => {
      const card = el("div", "rep-kpi-card");
      card.appendChild(el("span", "rep-kpi-lbl", lbl));
      card.appendChild(el("strong", `rep-kpi-val ${valCls || ""}`, valTxt));
      if (subTxt) card.appendChild(el("span", "rep-kpi-sub", subTxt));
      return card;
    };

    kpiHost.appendChild(
      makeKpi(
        "Win-Rate Chấm Theo Nến",
        decisiveN > 0 ? `${wr.toFixed(1)}%` : "—",
        wrColor,
        evalN > 0
          ? `${ov.wins || 0}W / ${ov.losses || 0}L · Chạm TP: ${tpRate.toFixed(0)}%`
          : "Chờ lệnh đầu tiên đóng"
      )
    );
    kpiHost.appendChild(
      makeKpi(
        "Tổng R Tích Lũy",
        `${totR >= 0 ? "+" : ""}${totR.toFixed(2)}R`,
        totR > 0 ? "pos" : totR < 0 ? "neg" : "",
        `Avg ${avgR >= 0 ? "+" : ""}${avgR.toFixed(2)}R · ROE TB ${roe >= 0 ? "+" : ""}${roe.toFixed(1)}%`
      )
    );
    kpiHost.appendChild(
      makeKpi(
        "Profit Factor",
        evalN > 0 ? pf.toFixed(2) : "—",
        pf >= 1.5 ? "pos" : pf > 0 && pf < 1.0 ? "neg" : "warn",
        `TP2:${ov.tp2_hits || 0} · TP1:${ov.tp1_hits || 0} · SL:${ov.sl_hits || 0} · Hết giờ:${ov.time_exit_wins || 0}W/${ov.time_exit_losses || 0}L`
      )
    );
    kpiHost.appendChild(
      makeKpi(
        "Quy Mô Sổ Vĩnh Viễn",
        `${evalN} đã chấm`,
        "q-accent",
        `${ov.pending || 0} đang chạy · ${ov.unfilled || 0} không khớp · Tổng ${ov.total_tracked || 0}`
      )
    );

    const tierCard = el("div", "rep-kpi-card");
    tierCard.appendChild(el("span", "rep-kpi-lbl", "Win-Rate Theo Hạng"));
    const tierList = el("div", "rep-tier-row");
    [
      ["💎 S-Tier (≥90đ)", tiers.S_TIER],
      ["🏆 A+ (80–89đ)", tiers.A_PLUS],
      ["🔥 A (70–79đ)", tiers.A_70_79],
    ].forEach(([lbl, obj]) => {
      const n = Number(obj?.evaluated || 0);
      const d = Number(obj?.wins || 0) + Number(obj?.losses || 0);
      const tWr = Number(obj?.win_rate_pct || 0);
      const tR = Number(obj?.total_r || 0);
      const tCls = n === 0 ? "rep-sub" : (tR < 0 ? "neg" : d > 0 && tWr >= 60 ? "pos" : "warn");
      tierList.appendChild(
        el(
          "div",
          tCls,
          n > 0
            ? `${lbl}: ${d > 0 ? `${tWr.toFixed(0)}%` : "—"} (${obj.wins || 0}W/${obj.losses || 0}L · ${tR >= 0 ? "+" : ""}${tR.toFixed(2)}R)`
            : `${lbl}: 0 kèo`
        )
      );
    });
    tierCard.appendChild(tierList);
    kpiHost.appendChild(tierCard);

    kpiHost.appendChild(
      makeKpi(
        "Chuỗi Thắng / Thua",
        `+${ov.max_win_streak || 0} / -${ov.max_loss_streak || 0}`,
        (ov.max_win_streak || 0) >= (ov.max_loss_streak || 0) ? "pos" : "warn",
        "Bất tử qua chu kỳ dọn DB 5 ngày"
      )
    );
  }

  // 2. Static 0-FPS Equity Curve
  if ($("rep-equity-meta")) {
    $("rep-equity-meta").textContent = curve.length
      ? `${curve.length} lệnh đã chấm · Tổng hiện tại ${Number(ov.total_r || 0) >= 0 ? "+" : ""}${Number(ov.total_r || 0).toFixed(2)}R`
      : "Chưa có lệnh đã chấm · Tự vẽ ngay khi lệnh đóng TP/SL";
  }
  drawReportEquityCurve(curve, Number(data.equity_curve_start_r || 0));

  // 3. Full 16-Strategy Permanent Leaderboard
  const tbody = $("rep-setup-tbody");
  if (tbody) {
    clear(tbody);
    const hotN = setups.filter((s) => s.evolution_status === "HOT").length;
    const healthyN = setups.filter((s) => s.evolution_status === "HEALTHY").length;
    const suspN = setups.filter((s) => s.evolution_status === "SUSPENDED").length;
    if ($("rep-setup-summary")) {
      $("rep-setup-summary").textContent = `${setups.length} chiến lược · 👑 ${hotN} HOT · ✅ ${healthyN} KHỎE · ⛔ ${suspN} TỰ KHÓA`;
    }

    setups.forEach((s, idx) => {
      const n = Number(s.evaluated || 0);
      const evoN = Number(s.evo_samples ?? n);
      const pend = Number(s.pending || 0);
      const wr = Number(s.win_rate_pct || 0);
      const avgR = Number(s.avg_r || 0);
      const totR = Number(s.total_r || 0);
      const pf = Number(s.profit_factor || 0);
      const teW = Number(s.time_exit_wins || 0);
      const teF = Number(s.time_exit_flat || 0);
      const teL = Number(s.time_exit_losses || 0);
      const info = explainSniperSetup(s.setup_name);
      const evo = _evoStatusVi(s.evolution_status);

      const tr = el("tr", n === 0 && pend === 0 ? "rep-row-dim" : "");
      tr.appendChild(el("td", "", String(idx + 1)));

      const nameTd = el("td");
      nameTd.appendChild(el("span", "rep-setup-name", info.name));
      nameTd.appendChild(el("span", "rep-setup-code", s.setup_name));
      tr.appendChild(nameTd);

      tr.appendChild(el("td", "num", pend > 0 ? `${n} (+${pend} chạy)` : String(n)));
      tr.appendChild(el("td", "num pos", `${s.tp2_hits || 0} / ${s.tp1_hits || 0}`));
      tr.appendChild(el("td", `num ${(s.sl_hits || 0) > 0 ? "neg" : ""}`, String(s.sl_hits || 0)));

      const teTot = Number(s.time_exits || 0);
      const teCls = teTot === 0 ? "" : (teW > teL ? "pos" : teL > teW ? "neg" : "warn");
      tr.appendChild(el("td", `num ${teCls}`, teTot > 0 ? `${teW}W / ${teL}L` : "0"));

      const dec = Number(s.wins || 0) + Number(s.losses || 0);
      const wrTd = el("td");
      const wrWrap = el("div", "rep-wr-cell");
      const track = el("div", "rep-wr-track");
      const fill = el("div", `rep-wr-fill${(totR < 0 || wr < 50) ? " wr-low" : wr < 62 ? " wr-mid" : ""}`);
      fill.style.width = `${dec > 0 ? Math.max(4, Math.min(100, wr)).toFixed(0) : 0}%`;
      track.appendChild(fill);
      wrWrap.appendChild(track);
      const rowWrCls = dec === 0 ? "rep-sub" : (totR < 0 || wr < 50 ? "neg" : wr >= 60 ? "pos" : "warn");
      wrWrap.appendChild(el("strong", rowWrCls, dec > 0 ? `${wr.toFixed(1)}%` : "—"));
      wrTd.appendChild(wrWrap);
      tr.appendChild(wrTd);

      tr.appendChild(el("td", `num ${n > 0 ? (avgR >= 0 ? "pos" : "neg") : ""}`, n > 0 ? `${avgR >= 0 ? "+" : ""}${avgR.toFixed(2)}R` : "—"));
      tr.appendChild(el("td", `num ${n > 0 ? (totR >= 0 ? "pos" : "neg") : ""}`, n > 0 ? `${totR >= 0 ? "+" : ""}${totR.toFixed(2)}R` : "—"));
      tr.appendChild(el("td", "num", n > 0 ? pf.toFixed(2) : "—"));

      const evoTd = el("td");
      evoTd.appendChild(el("span", `lux-pill ${evo.cls}`, evoN < 8 ? `⏳ HỌC (${evoN}/8)` : evo.text));
      tr.appendChild(evoTd);

      tbody.appendChild(tr);
    });
  }

  // 4. Golden Hours (VN 00h–23h)
  const hrHost = $("rep-hours-host");
  if (hrHost) {
    clear(hrHost);
    if (!hours.length) {
      hrHost.appendChild(
        el(
          "div",
          "rep-empty-banner",
          "Chưa đủ dữ liệu giờ vàng. Khi các kèo đủ điểm được tự chấm TP/SL, bảng sẽ tự lọc ra các khung giờ Việt Nam (00h–23h) có tỷ lệ thắng cao nhất và giờ hay dính bẫy nhất."
        )
      );
    } else {
      const sortedH = [...hours].sort((a, b) => Number(b.total_r || 0) - Number(a.total_r || 0));
      const bestH = sortedH[0];
      if ($("rep-hours-meta") && bestH) {
        $("rep-hours-meta").textContent = `Giờ vàng nhất: ${String(bestH.hour_vn).padStart(2, "0")}h VN (${Number(bestH.win_rate_pct).toFixed(0)}% · ${Number(bestH.total_r) >= 0 ? "+" : ""}${Number(bestH.total_r).toFixed(2)}R)`;
      }
      sortedH.forEach((h) => {
        const wr = Number(h.win_rate_pct || 0);
        const totR = Number(h.total_r || 0);
        const row = el("div", "rep-insight-row");
        const hh = `${String(h.hour_vn).padStart(2, "0")}:00–${String(h.hour_vn).padStart(2, "0")}:59 VN`;
        row.appendChild(el("span", "", `${totR > 0 && wr >= 60 ? "🌟 " : totR < 0 ? "⚠ " : ""}${hh} (${h.evaluated} kèo)`));
        row.appendChild(
          el(
            "strong",
            totR >= 0 ? "pos" : "neg",
            `WR ${wr.toFixed(0)}% · ${totR >= 0 ? "+" : ""}${totR.toFixed(2)}R`
          )
        );
        hrHost.appendChild(row);
      });
    }
  }

  // 5. Top Symbols + Auto-Bot Permanent Strategies
  const symHost = $("rep-symbols-host");
  if (symHost) {
    clear(symHost);
    if (!syms.length) {
      symHost.appendChild(el("div", "rep-empty-banner", "Chưa có thống kê theo cặp coin — sẽ tự cập nhật sau khi có lệnh đã chấm."));
    } else {
      syms.slice(0, 10).forEach((s) => {
        const totR = Number(s.total_r || 0);
        const wr = Number(s.win_rate_pct || 0);
        const row = el("div", "rep-insight-row");
        row.appendChild(el("span", "", `${totR >= 0 ? "🟢 " : "🔴 "}${s.symbol} (${s.evaluated} kèo · ${s.wins}W/${s.losses}L)`));
        row.appendChild(el("strong", totR >= 0 ? "pos" : "neg", `WR ${wr.toFixed(0)}% · ${totR >= 0 ? "+" : ""}${totR.toFixed(2)}R`));
        symHost.appendChild(row);
      });
    }
  }

  const botHost = $("rep-autobot-host");
  if (botHost) {
    clear(botHost);
    if (!bots.length) {
      botHost.appendChild(el("div", "rep-sub", "Chưa có lệnh đóng của Auto-Bot (Funding / Chênh / Sóng H1 / Lướt M5 / Đảo Chiều)."));
    } else {
      bots.forEach((b) => {
        const pnl = Number(b.net_pnl_usd || 0);
        const row = el("div", "rep-insight-row");
        row.appendChild(el("span", "", `${STRATEGY_VI[b.strategy_kind] || b.strategy_kind} (${b.evaluated} lệnh · ${b.wins}W/${b.losses}L)`));
        row.appendChild(el("strong", pnl >= 0 ? "pos" : "neg", `WR ${Number(b.win_rate_pct || 0).toFixed(0)}% · ${fmtSignedUsd(pnl)}`));
        botHost.appendChild(row);
      });
    }
  }

  // 6. Recent 30 Resolved Signals
  const recHost = $("rep-recent-host");
  if ($("rep-recent-count")) $("rep-recent-count").textContent = `${recent.length} kèo đã chấm`;
  if (recHost) {
    clear(recHost);
    if (!recent.length) {
      recHost.appendChild(
        el(
          "div",
          "rep-empty-banner",
          "Sổ vĩnh viễn sniper_outcomes_ledger đã bật & bất tử qua chu kỳ dọn DB 5 ngày. Ngay khi các kèo đủ điểm chạm TP1 / TP2 / SL / Hết giờ, kết quả sẽ ghi vĩnh viễn tại đây."
        )
      );
    } else {
      recent.forEach((r) => {
        const info = explainSniperSetup(r.setup_name);
        const out = viSniperOutcome(r.status, r.realized_r);
        const rv = Number(r.realized_r || 0);
        const gradeTxt = String(r.grade || "A");
        const gradeIcon = gradeTxt === "S" ? "💎" : gradeTxt === "A+" ? "🏆" : "🔥";
        const row = el("div", "rep-recent-row");
        const left = el(
          "span",
          "",
          `${fmtVnDateTime(r.resolved_at || r.created_at)} · ${gradeIcon} ${r.symbol} ${viSide(r.side)} (${String(r.timeframe || "5m").toUpperCase()}) · ${info.name} · ${Math.round(Number(r.confluence_score || 0))}đ`
        );
        const rightWrap = el("div", "rep-recent-actions");
        const pill = el("span", `lux-pill ${out ? out.cls : (rv >= 0.10 ? "pill-pass" : rv <= -0.10 ? "pill-veto" : "pill-warn")}`, out ? out.text : `${rv >= 0 ? "+" : ""}${rv.toFixed(2)}R`);
        const chartBtn = el("button", "lux-btn-sm btn-accent", "📍 Biểu Đồ");
        chartBtn.type = "button";
        chartBtn.title = "Mở ngay biểu đồ nến & đường Vào / TP / SL của lệnh này";
        chartBtn.addEventListener("click", () => openDedicatedSignalChart(buildSignalFromLedgerRow(r), false));
        rightWrap.appendChild(pill);
        rightWrap.appendChild(chartBtn);
        row.appendChild(left);
        row.appendChild(rightWrap);
        recHost.appendChild(row);
      });
    }
  }
}

function drawPayoffProjection(opp) {
  const canvas = $("payoff-canvas");
  if (!canvas || !opp) return;
  const rect = canvas.parentElement.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = Math.max(320, rect.width);
  const h = Math.max(240, rect.height);
  canvas.width = Math.round(w * dpr);
  canvas.height = Math.round(h * dpr);
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const dark = state.theme === "dark";
  const accent = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim() || "#34D399";
  ctx.fillStyle = dark ? "#060B18" : "#FFFFFF";
  ctx.fillRect(0, 0, w, h);

  const notional = state.selectedNotional;
  const dailyYield = (opp.funding_diff_daily_pct / 100) * notional;
  const feePct = (opp.long_leg.fee_rate + opp.short_leg.fee_rate) * 2 + (opp.long_leg.slippage_bps + opp.short_leg.slippage_bps) / 10000;
  const initCost = -notional * feePct;
  const pts = [];
  for (let d = 0; d <= 7; d++) {
    pts.push({ d, pnl: initCost + dailyYield * d + (d >= 1 ? (opp.net_spread_pct / 100) * notional * 0.35 : 0) });
  }
  const minY = Math.min(initCost * 1.4, -2);
  const maxY = Math.max(...pts.map((p) => p.pnl), 4) * 1.15;
  const pad = { l: 54, r: 22, t: 24, b: 32 };
  const mapX = (d) => pad.l + (d / 7) * (w - pad.l - pad.r);
  const mapY = (v) => pad.t + (1 - (v - minY) / Math.max(1e-6, maxY - minY)) * (h - pad.t - pad.b);

  const yZero = mapY(0);
  ctx.strokeStyle = dark ? "rgba(148,163,184,0.28)" : "#CBD5E1";
  ctx.setLineDash([4, 4]);
  ctx.beginPath();
  ctx.moveTo(pad.l, yZero);
  ctx.lineTo(w - pad.r, yZero);
  ctx.stroke();
  ctx.setLineDash([]);

  ctx.beginPath();
  pts.forEach((p, idx) => {
    const x = mapX(p.d), y = mapY(p.pnl);
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.strokeStyle = accent;
  ctx.lineWidth = 2.6;
  ctx.stroke();

  ctx.fillStyle = dark ? "#94A3B8" : "#64748B";
  ctx.font = "11px 'JetBrains Mono', monospace";
  pts.forEach((p) => {
    const x = mapX(p.d), y = mapY(p.pnl);
    ctx.beginPath();
    ctx.arc(x, y, 3.6, 0, Math.PI * 2);
    ctx.fillStyle = p.pnl >= 0 ? accent : "#FB7185";
    ctx.fill();
    ctx.fillStyle = dark ? "#94A3B8" : "#64748B";
    ctx.fillText(`N${p.d}`, x - 7, h - 10);
  });
  ctx.fillText(`Ước tính 7 ngày ($${notional}): ${fmtSignedUsd(pts[7].pnl)}`, pad.l, 16);
}

async function loadCandlesIntoMainChart(exchange, symbol, timeframe, preferLive) {
  const tvHost = $("main-tv-chart");
  const fbCanvas = $("fallback-candle-canvas");
  $("payoff-canvas").classList.add("hidden");
  const seq = ++state.candleFetchSeq;
  state.lastLiveTickAt = 0;
  state.lastTickPrice = 0;

  try {
    const data = await apiFetch(
      `/api/market/candles?exchange=${encodeURIComponent(exchange)}&symbol=${encodeURIComponent(symbol)}&timeframe=${encodeURIComponent(timeframe)}&prefer_live=${preferLive}`
    );
    // Drop stale response if user already switched symbol/timeframe while request was in flight
    if (seq !== state.candleFetchSeq) return null;
    state.candlesData = data;
    const chart = ensureTvChart();
    if (chart && state.tvCandleSeries && Array.isArray(data.candles) && data.candles.length) {
      tvHost.classList.remove("hidden");
      if (fbCanvas) fbCanvas.classList.add("hidden");
      state.tvEquitySeries.applyOptions({ visible: false });
      state.tvCandleSeries.applyOptions({ visible: true });
      state.tvCandleSeries.setData(data.candles);
      state.setVolume(data.candles, data.is_synthetic ? "Mô phỏng" : data.exchange);
      const indData = data.indicators || (state.showIndicators ? computeLocalIndicatorsFromCandles(data.candles) : null);
      applyChartIndicators(indData, state.showIndicators);
      // Force right price scale autoScale on every symbol/TF switch so price range never sticks to previous coin
      try {
        chart.priceScale("right").applyOptions({ autoScale: true });
      } catch (_) { }
      chart.timeScale().fitContent();
    } else if (fbCanvas && chartAIOverlay && Array.isArray(data.candles) && data.candles.length) {
      tvHost.classList.add("hidden");
      fbCanvas.classList.remove("hidden");
      chartAIOverlay.drawFallbackCandles(data.candles || []);
    }
    if (chartAIOverlay && !shouldAnimateEffects()) chartAIOverlay.drawOnce(false);
    if (state.showOrderflow) refreshOrderflowStrip(symbol);
    return data;
  } catch (err) {
    if (seq === state.candleFetchSeq) showToast(`Lỗi tải nến ${symbol}: ${err.message}`);
    return null;
  }
}

function computeLocalIndicatorsFromCandles(candles) {
  if (!Array.isArray(candles) || !candles.length) return null;
  const vwap = [], ema9 = [], ema21 = [], bb_upper = [], bb_lower = [], closes = [];
  let e9 = null, e21 = null, curDay = null, cumPv = 0, cumVol = 0;
  for (let i = 0; i < candles.length; i += 1) {
    const c = candles[i];
    const t = Number(c.time), cl = Number(c.close), hi = Number(c.high), lo = Number(c.low), vol = Math.max(0, Number(c.volume || 0));
    closes.push(cl);
    const dayKey = Math.floor(t / 86400);
    if (dayKey !== curDay) { curDay = dayKey; cumPv = 0; cumVol = 0; }
    const typ = (hi + lo + cl) / 3;
    cumPv += typ * vol;
    cumVol += vol;
    vwap.push({ time: t, value: cumVol > 0 ? cumPv / cumVol : typ });
    e9 = e9 === null ? cl : (cl * 0.2 + e9 * 0.8);
    e21 = e21 === null ? cl : (cl * (2 / 22) + e21 * (1 - 2 / 22));
    if (i >= 8) ema9.push({ time: t, value: e9 });
    if (i >= 20) ema21.push({ time: t, value: e21 });
    if (i >= 19) {
      let sum = 0;
      for (let j = i - 19; j <= i; j += 1) sum += closes[j];
      const mean = sum / 20;
      let vSum = 0;
      for (let j = i - 19; j <= i; j += 1) vSum += (closes[j] - mean) ** 2;
      const std = Math.sqrt(Math.max(0, vSum / 20));
      bb_upper.push({ time: t, value: mean + 2 * std });
      bb_lower.push({ time: t, value: mean - 2 * std });
    }
  }
  return {
    vwap, ema9, ema21, bb_upper, bb_lower,
    latest: {
      vwap: vwap.length ? vwap[vwap.length - 1].value : null,
      ema9: ema9.length ? ema9[ema9.length - 1].value : null,
      ema21: ema21.length ? ema21[ema21.length - 1].value : null,
      bb_upper: bb_upper.length ? bb_upper[bb_upper.length - 1].value : null,
      bb_lower: bb_lower.length ? bb_lower[bb_lower.length - 1].value : null,
    },
  };
}

function clearChartLevelLines() {
  if (state.tvCandleSeries && Array.isArray(state.tvLevelLines)) {
    for (const pl of state.tvLevelLines) {
      try {
        state.tvCandleSeries.removePriceLine(pl);
      } catch (_) { }
    }
  }
  state.tvLevelLines = [];
}

function applyChartIndicators(indPayload, show) {
  const legend = $("chart-ind-legend");
  const visible = Boolean(show);
  clearChartLevelLines();

  if (state.tvIndSeries) {
    const s = state.tvIndSeries;
    Object.values(s).forEach((ser) => ser.applyOptions({ visible }));
    if (visible && indPayload && typeof indPayload === "object") {
      if (Array.isArray(indPayload.vwap)) s.vwap.setData(indPayload.vwap);
      if (Array.isArray(indPayload.ema9)) s.ema9.setData(indPayload.ema9);
      if (Array.isArray(indPayload.ema21)) s.ema21.setData(indPayload.ema21);
      if (Array.isArray(indPayload.bb_upper)) s.bbUpper.setData(indPayload.bb_upper);
      if (Array.isArray(indPayload.bb_lower)) s.bbLower.setData(indPayload.bb_lower);
    }
  }

  const latest = indPayload && indPayload.latest ? indPayload.latest : null;
  if (visible && latest && state.tvCandleSeries && typeof state.tvCandleSeries.createPriceLine === "function") {
    const pdh = Number(latest.pdh || 0);
    const pdl = Number(latest.pdl || 0);
    if (pdh > 0) {
      state.tvLevelLines.push(
        state.tvCandleSeries.createPriceLine({
          price: pdh,
          color: "rgba(245,158,11,0.58)",
          lineWidth: 1,
          lineStyle: 3,
          axisLabelVisible: true,
          title: "PDH",
        })
      );
    }
    if (pdl > 0) {
      state.tvLevelLines.push(
        state.tvCandleSeries.createPriceLine({
          price: pdl,
          color: "rgba(6,182,212,0.58)",
          lineWidth: 1,
          lineStyle: 3,
          axisLabelVisible: true,
          title: "PDL",
        })
      );
    }
  }

  if (!legend) return;
  clear(legend);
  if (!visible || !latest) {
    legend.classList.add("hidden");
    return;
  }
  legend.classList.remove("hidden");
  if (latest.vwap) legend.appendChild(el("span", "ind-vwap", `VWAP ${fmtPx(latest.vwap)}`));
  if (latest.ema9) legend.appendChild(el("span", "ind-ema9", `EMA9 ${fmtPx(latest.ema9)}`));
  if (latest.ema21) legend.appendChild(el("span", "ind-ema21", `EMA21 ${fmtPx(latest.ema21)}`));
  if (latest.bb_upper && latest.bb_lower) {
    legend.appendChild(el("span", "ind-bb", `BB ${fmtPx(latest.bb_lower)}–${fmtPx(latest.bb_upper)}`));
  }
  if (latest.rsi14 !== null && latest.rsi14 !== undefined) {
    legend.appendChild(el("span", "", `RSI ${Number(latest.rsi14).toFixed(0)}`));
  }
  if (latest.adx14 !== null && latest.adx14 !== undefined) {
    legend.appendChild(el("span", "", `ADX ${Number(latest.adx14).toFixed(0)}`));
  }
  if (latest.pdh && latest.pdl) {
    legend.appendChild(el("span", "ind-lvl", `PDH ${fmtPx(latest.pdh)} / PDL ${fmtPx(latest.pdl)}`));
  }
  if (latest.oi_delta_5m_pct !== null && latest.oi_delta_5m_pct !== undefined) {
    const oiD = Number(latest.oi_delta_5m_pct);
    legend.appendChild(el("span", oiD >= 0 ? "pos" : "neg", `ΔOI5m ${oiD >= 0 ? "+" : ""}${oiD.toFixed(2)}%`));
  }
}

function renderEquityCurveOnMainChart(btResult) {
  if (!btResult || !btResult.equity_curve || !btResult.equity_curve.length) {
    showToast("Bấm 'Kiểm Thử' trước để xem đường vốn.");
    return;
  }
  $("main-tv-chart").classList.remove("hidden");
  $("payoff-canvas").classList.add("hidden");
  const chart = ensureTvChart();
  if (!chart || !state.tvEquitySeries) return;
  applyChartIndicators(null, false);
  state.setVolume(null);
  state.tvCandleSeries.applyOptions({ visible: false });
  state.tvEquitySeries.applyOptions({ visible: true });
  state.tvEquitySeries.setData(btResult.equity_curve.map((pt) => ({ time: pt.timestamp, value: pt.equity })));
  chart.timeScale().fitContent();
}

// ============================================================================
// TELEMETRY V3.3 (4-TIER HWM, CORE/SATELLITE, DVOL, COINBASE, ADWIN, READINESS)
// ============================================================================
function renderRiskTelemetry(risk, limits = null) {
  if (limits) state.riskLimits = limits;
  if (!risk) return;
  state.riskState = risk;

  $("kpi-equity").textContent = fmtUsd(risk.equity_usd);
  const pnlEl = $("kpi-daily-pnl");
  pnlEl.textContent = fmtSignedUsd(risk.daily_pnl_usd);
  pnlEl.className = risk.daily_pnl_usd >= 0 ? "pos" : "neg";
  $("kpi-daily-loss").textContent = `(${Number(risk.daily_loss_pct || 0).toFixed(1)}%/3%)`;

  // 4-Tier Drawdown HWM Badge (GREEN / YELLOW / ORANGE / RED)
  const tier = String(risk.drawdown_tier || "green").toLowerCase();
  const dd = Number(risk.drawdown_from_hwm_pct || 0);
  const hwmEl = $("kpi-hwm-tier");
  if (hwmEl) {
    hwmEl.textContent = `${tier.toUpperCase()} ${dd.toFixed(1)}%${risk.hwm_red_locked ? " 🔒" : ""}`;
    hwmEl.className = `hwm-badge hwm-${["green", "yellow", "orange", "red"].includes(tier) ? tier : "green"}`;
  }

  if ($("drawer-pos-pill")) $("drawer-pos-pill").textContent = String(risk.open_positions_count || 0);

  if ($("btn-pause")) $("btn-pause").textContent = risk.paused ? "Chạy tiếp" : "Tạm dừng";
  if ($("btn-kill-switch")) $("btn-kill-switch").textContent = risk.kill_switch_active ? "ĐÃ CẮT" : "Cắt Hết";
}

function renderMacroTelemetry(macroResp) {
  state.macro = macroResp;
  const scanLog = (state.sniperScanLog && state.sniperScanLog.length)
    ? state.sniperScanLog
    : (Array.isArray(state.sniper?.recent_scan_log) ? state.sniper.recent_scan_log : []);
  const symbol = state.selectedScanSymbol || state.inspector.currentSymbol || $("sniper-chart-symbol")?.value || "BTC/USDT";
  renderSniperSignalContext(scanLog.find((x) => x.symbol === symbol) || null, symbol, macroResp);
}

function renderSniperSignalContext(scanItem, symbol, macroResp = state.macro) {
  const symbolEl = $("sniper-context-symbol");
  if (symbolEl) symbolEl.textContent = `TÍN HIỆU GIAO DỊCH · ${symbol || "ĐANG CHỜ QUÉT"}`;

  const scoreValue = $("sniper-score-value");
  const scoreNeedle = $("sniper-score-needle");
  const scoreStatus = $("sniper-score-status");
  const scoreReason = $("sniper-score-reason");
  const hasScan = Boolean(scanItem);
  const score = hasScan ? Math.max(0, Math.min(100, Number(scanItem.best_score || 0))) : 0;
  if (scoreValue) {
    if (scoreValue._scoreFrame) cancelAnimationFrame(scoreValue._scoreFrame);
    scoreValue._scoreFrame = 0;
    const target = Math.round(score);
    const from = hasScan ? Number(scoreValue.dataset.score || 0) : 0;
    if (!hasScan) {
      scoreValue.dataset.score = "0";
      scoreValue.textContent = "—";
    }
    else if (from === target || window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches) {
      scoreValue.dataset.score = scoreValue.textContent = String(target);
    }
    else {
      const started = performance.now();
      const animateCount = (now) => {
        const progress = Math.min(1, (now - started) / 420);
        const eased = 1 - Math.pow(1 - progress, 3);
        const shown = Math.round(from + (target - from) * eased);
        scoreValue.textContent = String(shown);
        scoreValue.dataset.score = String(shown);
        if (progress < 1) scoreValue._scoreFrame = requestAnimationFrame(animateCount);
        else scoreValue._scoreFrame = 0;
      };
      scoreValue._scoreFrame = requestAnimationFrame(animateCount);
    }
  }
  if (scoreNeedle) {
    scoreNeedle.style.transform = `rotate(${hasScan ? -90 + score * 1.8 : -90}deg)`;
    scoreNeedle.style.opacity = hasScan ? "1" : ".56";
  }

  renderSniperPhase(scanItem?.context);
  if (scoreNeedle) scoreNeedle.ownerSVGElement?.setAttribute("aria-label", hasScan ? "Điểm hội tụ " + Math.round(score) + " trên 100" : "Chờ điểm hội tụ");
  const parts = $("sniper-components");
  if (parts) {
    clear(parts);
    for (const [key,label] of Object.entries({setup:"Mẫu hình",context:"Bối cảnh",execution:"Thực thi",historical:"Lịch sử"})) {
      const v = scanItem?.components?.[key];
      const row = el("div", "score-part", label);
      const meter = el("meter");
      meter.max = 100;
      meter.value = v ?? 0;
      row.append(meter, el("span", "", v == null ? "—" : String(v)));
      parts.appendChild(row);
    }
  }
  const action = String(scanItem?.decision_action || "").toUpperCase();
  let statusText = "Đang đợi vòng quét";
  if (hasScan) {
    if (["LONG","SHORT","QUAN SÁT"].includes(action)) statusText = action;
    else if (action.includes("CHỐT A+") || action.includes("S-TIER")) statusText = `ENTRY ĐẠT · ${scanItem.decision_action}`;
    else if (action.includes("ĐỦ CHUẨN A")) statusText = "ENTRY ĐẠT · HẠNG A";
    else if (action.includes("CHỜ ENTRY") || action.includes("CHỜ XÁC NHẬN ENTRY")) statusText = "CHỜ XÁC NHẬN ENTRY";
    else if (action.includes("KHÔNG ĐẶT")) statusText = "ĐANG BỊ LỌC · CHƯA ĐỦ ĐIỀU KIỆN";
    else if (score >= (state.sniper?.analysis?.threshold ?? 70)) statusText = "CHỜ KIỂM TRA GIÁ";
    else if (score >= 50) statusText = "ĐANG CHỜ THÊM XÁC NHẬN";
    else statusText = "CHƯA CÓ SETUP ĐẠT NGƯỠNG";
  }
  if (scoreStatus) {
    scoreStatus.textContent = statusText;
    scoreStatus.classList.toggle("is-ready", hasScan && ["LONG","SHORT"].includes(action));
  }
  if (scoreReason) {
    const reason = scanItem?.short_reason_vi || scanItem?.missing_reasons?.[0]
      || (hasScan ? "Đang chờ nến đóng và xác nhận giá vào." : "Điểm setup sẽ hiện khi Sniper quét cặp đang chọn.");
    scoreReason.textContent = viSniperCode(reason);
  }

  const counter = scanItem?.counter_watch;
  const watchEl = $("sniper-counter-watch");
  if (watchEl) {
    watchEl.classList.toggle("hidden", !counter);
    if (counter) {
      const status = { OPEN: "Đang theo dõi", TP: "Chạm TP", SL: "Chạm SL", TIME: "Hết giờ", GAP: "Thiếu nến" };
      const stats = scanItem.counter_stats?.[counter.setup];
      watchEl.textContent = [
        `Theo dõi ngược xu hướng · ${status[counter.status] || counter.status}`,
        `${counter.setup} · ${counter.side} M${counter.minutes} · ${counter.risk_r}R`,
        `Vào ${fmtPx(counter.entry)} · SL ${fmtPx(counter.stop)} · TP ${fmtPx(counter.target)}`,
        `Bắt đầu ${fmtVnDateTime(typeof counter.opened_at === "number" ? counter.opened_at : Date.parse(counter.opened_at)/1000)} · Giới hạn ${8 * counter.minutes} phút`,
        counter.net_r != null ? `Kết quả sau chi phí ${counter.net_r.toFixed(2)}R` : "",
        stats ? `Cùng mẫu trên cặp này: ${stats.wins}/${stats.count} có lãi · ${stats.net_r.toFixed(2)}R` : "",
      ].filter(Boolean).join(" · ");
    }
  }
  const alignment = scanItem?.context?.alignment || {};
  const context = { ...scanItem?.phase_context };
  for (const tf of ["H1","M15","M5"]) if (alignment[tf]) context[tf.toLowerCase()] = alignment[tf];
  const labels = {
    UP: "Tăng", DOWN: "Giảm", RANGE: "Ngang", strong_uptrend: "Tăng mạnh", strong_downtrend: "Giảm mạnh",
    developing_uptrend: "Tăng nhẹ", developing_downtrend: "Giảm nhẹ",
    TRENDING_BULL: "Tăng", TRENDING_BEAR: "Giảm", RANGING: "Ngang",
    ranging: "Ngang", volatility_compression: "Nén", high_volatility: "Biến động cao",
    transition: "Chưa rõ", NEUTRAL: "Trung tính",
  };
  const entryTitle = $("sniper-entry-title");
  if (entryTitle) entryTitle.textContent = context?.m5
    ? `KHUNG VÀO LỆNH · Pha M5: ${labels[context.m5] || "—"}` : "KHUNG VÀO LỆNH";
  const phaseEl = $("sniper-phase-context");
  if (phaseEl) phaseEl.textContent = `H1 ${labels[context?.h1] || "—"} · M15 ${labels[context?.m15] || "—"}`;
  const tfBias = scanItem?.tf_bias || {};
  [["m1", "1m"], ["m3", "3m"], ["m5", "5m"]].forEach(([id, key]) => {
    const elTrend = $(`sniper-trend-${id}`);
    if (!elTrend) return;
    const bias = String(alignment[id.toUpperCase()] || tfBias[key] || "").toUpperCase();
    let label = "Chưa quét";
    let cls = "is-flat";
    if (bias.includes("TĂNG") || bias.includes("UP")) { label = "↗ Tăng"; cls = "is-up"; }
    else if (bias.includes("GIẢM") || bias.includes("DOWN")) { label = "↘ Giảm"; cls = "is-down"; }
    else if (["NGANG","RANGE","FLAT"].includes(bias)) { label = "↔ Ngang"; cls = "is-flat"; }
    elTrend.textContent = label;
    elTrend.className = cls;
    const history = $("sniper-session-"+id);
    if (history) {
      const trend = scanItem?.session_trends?.[id.toUpperCase()]?.["6"];
      history.textContent = "6h "+({UP:"↗",DOWN:"↘",RANGE:"↔"}[trend?.direction] || "—");
      history.title = "6 giờ · "+(trend ? labels[trend.direction]+" · "+trend.change+"%" : "Thiếu nến")+" · Binance · Chỉ tham khảo";
    }
  });

  const macro = macroResp?.macro_feeds || {};
  const fngValue = Number(macro.fear_greed_value);
  const valueEl = $("sniper-fng-value");
  const fillEl = $("sniper-fng-fill");
  const dateEl = $("sniper-fng-date");
  if (Number.isFinite(fngValue) && macro.fear_greed_value != null) {
    const labels = {
      "Extreme Fear": "Sợ hãi cực độ",
      Fear: "Sợ hãi",
      Neutral: "Trung lập",
      Greed: "Hưng phấn",
      "Extreme Greed": "Hưng phấn cực độ",
    };
    const rawLabel = String(macro.fear_greed_label || "");
    const fngUpdated = new Date(macro.fear_greed_timestamp || "");
    const isFngStale = !Number.isNaN(fngUpdated.getTime()) && (Date.now() - fngUpdated.getTime()) > 48 * 3600 * 1000;
    if (valueEl) valueEl.textContent = `${Math.round(fngValue)}/100 · ${labels[rawLabel] || rawLabel || "Tâm lý BTC"}${isFngStale ? " · DỮ LIỆU CŨ" : ""}`;
    if (fillEl) {
      fillEl.style.left = `${Math.max(3, Math.min(97, fngValue))}%`;
      fillEl.style.opacity = "1";
    }
    if (dateEl) {
      const date = Number.isNaN(fngUpdated.getTime())
        ? "Ngày cập nhật chưa rõ"
        : new Intl.DateTimeFormat("vi-VN", { timeZone: "Asia/Ho_Chi_Minh", day: "2-digit", month: "2-digit", year: "numeric" }).format(fngUpdated);
      dateEl.textContent = `Dữ liệu ngày ${date}`;
    }
  } else {
    if (valueEl) valueEl.textContent = "Chưa có dữ liệu";
    if (fillEl) fillEl.style.opacity = "0";
    if (dateEl) dateEl.textContent = "Đang chờ nguồn dữ liệu";
  }
}

function renderLearningTelemetry(lrn) {
  state.learning = lrn;
  if (!lrn) return;

  const modeVi = lrn.mode === "active" ? "TỰ ĐỘNG" : "QUAN SÁT";
  const arms = Number(lrn.bandit_active_arms || 0);
  const adwinFlag = hasAdwinAlert(lrn);

  const heat = lrn.portfolio_heat || {};
  $("q-hud-heat").textContent = `Nóng: ${Math.round(Number(heat.net_heat_ratio || 0) * 100)}%`;
  $("q-hud-arms").textContent = `Nhánh: ${arms}`;

  const driftCount = Object.values(lrn.drift_alerts || {}).filter((d) => d && d.drift_detected).length;
  const sfCount = Object.keys(lrn.shortfall_alerts || {}).length;
  const driftEl = $("q-hud-drift");
  if (adwinFlag || driftCount > 0 || sfCount > 0) {
    driftEl.textContent = adwinFlag ? "Lệch: ADWIN!" : `Lệch: BÁO (${driftCount + sfCount})`;
    driftEl.className = "q-hud-alert";
  } else {
    driftEl.textContent = "Lệch: ỔN";
    driftEl.className = "q-hud-ok";
  }

  if ($("btn-learning-mode")) $("btn-learning-mode").textContent = modeVi;
  renderLearningDrawerSection();
}

function renderUniverseTelemetry(uni) {
  state.universe = uni;
  if (!uni) return;

  const sel = $("dir-symbol");
  if (sel && Array.isArray(uni.directional_symbols) && uni.directional_symbols.length > 0) {
    const prev = sel.value || "BTC/USDT";
    clear(sel);
    uni.directional_symbols.forEach((sym) => {
      const opt = el("option", "", sym);
      opt.value = sym;
      if (sym === prev) opt.selected = true;
      sel.appendChild(opt);
    });
    if (!uni.directional_symbols.includes(prev)) {
      const opt = el("option", "", prev);
      opt.value = prev;
      opt.selected = true;
      sel.insertBefore(opt, sel.firstChild);
    }
  }
  renderLearningDrawerSection();
}

function renderLearningDrawerSection() {
  const host = $("learning-drawer-grid");
  if (!host) return;
  clear(host);
  const lrn = state.learning;
  const uni = state.universe;

  const rows = [
    ["Chế độ tự học", lrn ? (lrn.mode === "active" ? "TỰ ĐỘNG" : "QUAN SÁT") : "—", lrn && lrn.mode === "active" ? "pos" : "q-accent"],
    ["Lệnh đã học", lrn ? `${lrn.total_closed_trades} đóng · ${lrn.stored_telemetry_count || 0} lưu` : "0", ""],
    ["ADWIN Drift", hasAdwinAlert(lrn) ? "ĐỀ XUẤT RETRAIN" : "ỔN ĐỊNH", hasAdwinAlert(lrn) ? "warn" : "pos"],
    ["Nhánh Bandit", lrn ? `${lrn.bandit_active_arms} nhánh` : "0", ""],
    [
      "Quét toàn sàn",
      uni ? `${uni.total_symbols_scanned} cặp → ${uni.arbitrage_symbols.length}A / ${uni.directional_symbols.length}D` : "Mặc định",
      uni && !uni.is_fallback_static ? "pos" : "warn",
    ],
  ];

  rows.forEach(([label, val, cls]) => {
    const row = el("div", "chk-item");
    row.appendChild(el("span", "", label));
    row.appendChild(el("strong", cls, val));
    host.appendChild(row);
  });

  if (lrn && lrn.agent_weights) {
    const wRow = el("div", "chk-item");
    wRow.appendChild(el("span", "", "Trọng số AI"));
    const wText = Object.entries(lrn.agent_weights)
      .map(([k, v]) => `${agentShort(k)}:${Number(v).toFixed(2)}`)
      .join(" ");
    wRow.appendChild(el("strong", "q-accent", wText));
    host.appendChild(wRow);
  }
}

function renderReadiness(r) {
  state.readiness = r;
  if (!r) return;
  $("lamp-paper").className = `lamp ${r.ready_for_paper ? "lamp-on" : ""}`;
  $("lamp-tg").className = `lamp ${r.ready_for_telegram_signal ? "lamp-on" : "lamp-warn"}`;
  $("lamp-ai").className = `lamp ${r.ai_available ? "lamp-on" : ""}`;
  $("lamp-live").className = `lamp ${r.ready_for_live ? "lamp-on" : "lamp-warn"}`;

  if (r.live_feed_offline) {
    updateOfflineBanner(true, false, (state.health?.active_exchanges || []).length);
  }

  const host = $("readiness-checklist");
  if (!host) return;
  clear(host);

  const items = [
    ["Strict No-Synthetic", !r.allow_synthetic_fallback ? "BẬT (CHUẨN PROD)" : "ĐANG CHO PHÉP MẪU", !r.allow_synthetic_fallback],
    ["Tầng HWM Drawdown", `${String(r.drawdown_tier || "green").toUpperCase()}${r.hwm_red_locked ? " (KHÓA LIVE)" : ""}`, !r.hwm_red_locked],
    ["Ghi L2 Microstructure", `${Number(r.l2_recorded_snapshots || 0).toLocaleString("en-US")} mẫu (14 ngày)`, true],
    ["Báo Telegram (0%)", r.ready_for_telegram_signal ? "ĐÃ NỐI" : "CHƯA CÀI", r.ready_for_telegram_signal],
    ["Đánh tiền thật (LIVE)", r.ready_for_live ? "MỞ KHÓA" : `KHÓA (${(r.missing_for_live || []).length} thiếu)`, r.ready_for_live],
  ];

  items.forEach(([label, val, ok]) => {
    const row = el("div", "chk-item");
    row.appendChild(el("span", "", label));
    row.appendChild(el("strong", ok ? "pos" : "warn", val));
    host.appendChild(row);
  });

  const exRow = el("div", "chk-item");
  exRow.appendChild(el("span", "", "Khóa API sàn"));
  const configured = Object.entries(r.exchange_keys_configured || {})
    .filter(([, v]) => v)
    .map(([k]) => k.toUpperCase());
  exRow.appendChild(el("strong", configured.length ? "pos" : "warn", configured.length ? configured.join(", ") : "Chưa nạp (.env)"));
  host.appendChild(exRow);
}

function renderFeeMatrix(health) {
  state.health = health;
  if (!health) return;
  const tbody = $("fee-matrix-tbody");
  if (!tbody) return;
  clear(tbody);
  const matrix = health.fee_matrix || {};
  const syncMap = health.fee_sync_status || {};
  Object.entries(matrix).forEach(([ex, f]) => {
    const tr = el("tr");
    tr.appendChild(el("td", "", ex.toUpperCase()));
    tr.appendChild(el("td", "num", `${Number(f.spot_maker_pct).toFixed(2)}%/${Number(f.spot_taker_pct).toFixed(2)}%`));
    tr.appendChild(el("td", "num", `${Number(f.futures_maker_pct).toFixed(3)}%/${Number(f.futures_taker_pct).toFixed(3)}%`));
    tr.appendChild(el("td", "", viSource((syncMap[ex] && syncMap[ex].source) || "config_yaml")));
    tbody.appendChild(tr);
  });
}

// ============================================================================
// ARBITRAGE DECK (01 & 02)
// ============================================================================
function renderArbDeck() {
  const list = getFilteredArbOpportunities();
  $("arb-list-sub").textContent = `${list.length} kèo`;

  const ladder = $("score-ladder");
  clear(ladder);
  if (!list.length) {
    ladder.appendChild(
      el("div", "empty-msg", state.liveFeedOffline ? "Sàn thật đang offline (đã khóa dữ liệu giả lập)." : "Không có kèo phù hợp.")
    );
  } else {
    const selected = getSelectedOpp();
    list.forEach((opp) => {
      const row = el("div", `ladder-row${selected && opp.opportunity_id === selected.opportunity_id ? " selected" : ""}`);
      const left = el("div");
      const symLine = el("div", "lr-sym mono", opp.symbol);
      if (opp.semi_auto_recommended) symLine.appendChild(el("span", "lux-pill pill-warn", "Phí theo cấu hình"));
      else if (opp.overall_severity === "red_alert") symLine.appendChild(el("span", "lux-pill pill-veto", "LỆCH >5%"));
      left.appendChild(symLine);
      left.appendChild(
        el(
          "div",
          "lr-meta mono",
          `M:${opp.long_leg.exchange.toUpperCase()} (${viMarket(opp.long_leg.market_type)}) · B:${opp.short_leg.exchange.toUpperCase()} · ${opp.payback_cycles.toFixed(1)} kỳ`
        )
      );

      const right = el("div", "lr-right mono");
      const metric = state.strategy === "funding" ? `${opp.net_apr_pct >= 0 ? "+" : ""}${opp.net_apr_pct.toFixed(1)}%` : `${opp.net_spread_pct >= 0 ? "+" : ""}${opp.net_spread_pct.toFixed(2)}%`;
      right.appendChild(el("div", `lr-apr ${opp.net_apr_pct >= 18 ? "pos" : ""}`, metric));
      right.appendChild(el("div", "lr-sub", state.strategy === "funding" ? `Lệch ${opp.spread_pct.toFixed(2)}%` : `Năm ${opp.net_apr_pct.toFixed(0)}%`));

      row.appendChild(left);
      row.appendChild(right);
      row.addEventListener("click", async () => {
        state.selectedOppId = opp.opportunity_id;
        renderArbDeck();
        await loadCouncilAndChartForSelectedOpp();
        pulsePanels(opp.overall_severity === "red_alert" ? "veto" : "check", `SOI ${opp.symbol}`);
      });
      ladder.appendChild(row);
    });
  }

  renderExecutionTicket(getSelectedOpp());
  renderInlinePositions();
}

function renderExecutionTicket(opp) {
  if (!opp) return;
  $("strat-focus-chip").textContent = `${opp.symbol} · ${opp.short_leg.exchange.toUpperCase()}`;
  $("tk-symbol").textContent = opp.symbol;
  $("tk-route").textContent = `Mua ${opp.long_leg.exchange.toUpperCase()} (${viMarket(opp.long_leg.market_type)}) · Bán ${opp.short_leg.exchange.toUpperCase()}`;

  const passed = (opp.defense_checks || []).filter((c) => c.passed).length;
  const total = (opp.defense_checks || []).length || 5;
  const pill = $("tk-status-pill");
  pill.textContent = `${passed}/${total} ${viSeverity(opp.overall_severity)}`;
  pill.className = `lux-pill mono ${opp.overall_severity === "pass" ? "pill-pass" : opp.overall_severity === "red_alert" || opp.overall_severity === "blocked" ? "pill-veto" : "pill-warn"
    }`;

  $("tk-long").textContent = `${fmtPx(opp.long_leg.vwap_price)} (${opp.long_leg.slippage_bps.toFixed(1)}bps)`;
  $("tk-short").textContent = `${fmtPx(opp.short_leg.vwap_price)} (${opp.short_leg.slippage_bps.toFixed(1)}bps)`;
  $("tk-payback").textContent = `${opp.payback_cycles.toFixed(1)} kỳ · Bền ${opp.stability_score.toFixed(2)}`;
  $("tk-vol").textContent = `$${(opp.min_24h_volume_usd / 1e6).toFixed(1)}M`;

  const adv = $("tk-advisory");
  if (opp.semi_auto_recommended) {
    adv.textContent = "Kiểm tra điều kiện giá và phí trước khi gửi. AI phản biện sau.";
    adv.classList.remove("hidden");
  } else if (opp.overall_severity === "red_alert") {
    adv.textContent = "Lệch >5% (bất thường) — AI đã khóa an toàn.";
    adv.classList.remove("hidden");
  } else {
    adv.classList.add("hidden");
  }
}

function renderMiniOrderbook(depth) {
  const asksHost = $("mini-ob-asks");
  const bidsHost = $("mini-ob-bids");
  clear(asksHost);
  clear(bidsHost);
  if (!depth || !depth.short_leg) return;

  const leg = depth.short_leg;
  $("ob-ex-name").textContent = `${leg.exchange.toUpperCase()} ${viMarket(leg.market_type)}`;
  $("ob-slip-label").textContent = `trượt ${Number(leg.slippage_bps || 0).toFixed(1)}bps`;

  const asks = (leg.asks || []).slice(0, 3).reverse();
  const bids = (leg.bids || []).slice(0, 3);
  const maxUsd = Math.max(1, ...asks.map((l) => l.usd), ...bids.map((l) => l.usd));

  asks.forEach((lvl) => {
    const r = el("div", "ob-r ob-ask");
    const bar = el("div", "ob-bar");
    bar.style.width = `${Math.min(100, (lvl.usd / maxUsd) * 100).toFixed(0)}%`;
    r.appendChild(bar);
    r.appendChild(el("span", "ob-px", fmtPx(lvl.price)));
    r.appendChild(el("span", "", `$${Math.round(lvl.usd).toLocaleString("en-US")}`));
    asksHost.appendChild(r);
  });
  bids.forEach((lvl) => {
    const r = el("div", "ob-r ob-bid");
    const bar = el("div", "ob-bar");
    bar.style.width = `${Math.min(100, (lvl.usd / maxUsd) * 100).toFixed(0)}%`;
    r.appendChild(bar);
    r.appendChild(el("span", "ob-px", fmtPx(lvl.price)));
    r.appendChild(el("span", "", `$${Math.round(lvl.usd).toLocaleString("en-US")}`));
    bidsHost.appendChild(r);
  });
}

function renderInlinePositions() {
  const host = $("inline-positions");
  clear(host);
  const openPos = state.positions.filter((p) => p.status === "open");
  if (!openPos.length) {
    host.appendChild(el("div", "empty-msg", "Chưa có lệnh mở."));
  } else {
    openPos.forEach((p) => {
      const row = el("div", "pos-row");
      const left = el("div");
      left.appendChild(el("div", "pos-sym mono", `${p.symbol} · ${viSide(p.side)}`));
      const tpslTxt = (p.take_profit || p.stop_loss)
        ? ` · TP:${p.take_profit ? fmtPx(p.take_profit) : "—"} SL:${p.stop_loss ? fmtPx(p.stop_loss) : "—"}`
        : "";
      const liqTxt = p.liquidation_distance_pct != null ? `Cách cháy ${Number(p.liquidation_distance_pct).toFixed(1)}%` : "An toàn";
      left.appendChild(el("div", "pos-meta mono", `${fmtUsd(p.notional_usd, 0)} · ${liqTxt}${tpslTxt}`));

      const right = el("div", "pos-right mono");
      right.appendChild(el("strong", p.unrealized_pnl_usd >= 0 ? "pos" : "neg", fmtSignedUsd(p.unrealized_pnl_usd)));

      const actRow = el("div", "pos-act-row");
      const halfBtn = el("button", "lux-btn-sm", "50%");
      halfBtn.type = "button";
      halfBtn.title = "Đóng 50% vị thế";
      halfBtn.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/paper/positions/${encodeURIComponent(p.position_id)}/close-partial`, {
            method: "POST",
            auth: true,
            body: JSON.stringify({ percent: 0.5, reason: "Close 50% from Web Desk" }),
          });
          showToast(`Đã đóng 50% vị thế ${p.symbol}.`);
          await Promise.all([refreshPositionsAndRisk(), refreshLearningSummary()]);
        } catch (err) {
          showToast(`Lỗi đóng 50%: ${err.message}`);
        }
      });

      const tpslBtn = el("button", "lux-btn-sm", "TP/SL");
      tpslBtn.type = "button";
      tpslBtn.addEventListener("click", async () => {
        const tpIn = prompt(`Chốt lời TP cho ${p.symbol} (để trống nếu giữ/bỏ):`, p.take_profit || "");
        if (tpIn === null) return;
        const slIn = prompt(`Cắt lỗ SL cho ${p.symbol} (để trống nếu giữ/bỏ):`, p.stop_loss || "");
        if (slIn === null) return;
        const tpVal = tpIn.trim() ? Number(tpIn.trim()) : null;
        const slVal = slIn.trim() ? Number(slIn.trim()) : null;
        try {
          await apiFetch(`/api/paper/positions/${encodeURIComponent(p.position_id)}/tpsl`, {
            method: "PUT",
            auth: true,
            body: JSON.stringify({ take_profit: tpVal, stop_loss: slVal }),
          });
          showToast(`Đã cập nhật TP/SL cho ${p.symbol}.`);
          await refreshPositionsAndRisk();
        } catch (err) {
          showToast(`Lỗi TP/SL: ${err.message}`);
        }
      });

      const closeBtn = el("button", "lux-btn-sm", "Đóng");
      closeBtn.type = "button";
      closeBtn.addEventListener("click", async () => {
        try {
          await apiFetch(`/api/paper/close/${encodeURIComponent(p.position_id)}`, { method: "POST", auth: true });
          if (agentMeshEngine) agentMeshEngine.triggerTracePulse();
          pulsePanels("close", `✓ ĐÓNG ${p.symbol}`);
          showToast(`Đã đóng ${p.symbol}.`);
          await Promise.all([refreshPositionsAndRisk(), refreshLearningSummary()]);
        } catch (err) {
          showToast(`Lỗi đóng lệnh: ${err.message}`);
        }
      });

      actRow.appendChild(halfBtn);
      actRow.appendChild(tpslBtn);
      actRow.appendChild(closeBtn);
      right.appendChild(actRow);

      row.appendChild(left);
      row.appendChild(right);
      host.appendChild(row);
    });
  }

  renderPendingOrdersList();
}

function renderPendingOrdersList() {
  const host = $("inline-pending-orders");
  if (!host) return;
  clear(host);
  const list = state.pendingOrders || [];
  if ($("lim-count-badge")) $("lim-count-badge").textContent = String(list.length);
  if (!list.length) {
    host.appendChild(el("div", "empty-msg", "Chưa có lệnh Limit chờ khớp."));
    return;
  }
  list.forEach((o) => {
    const row = el("div", "pos-row");
    const left = el("div");
    left.appendChild(el("div", "pos-sym mono", `${o.symbol} · LIMIT ${viSide(o.side)} x${Number(o.leverage).toFixed(0)}`));
    left.appendChild(el("div", "pos-meta mono", `Chờ @ ${fmtPx(o.limit_price)} · ${fmtUsd(o.notional_usd, 0)}`));

    const right = el("div", "pos-right mono");
    const cancelBtn = el("button", "lux-btn-sm", "Hủy");
    cancelBtn.type = "button";
    cancelBtn.addEventListener("click", async () => {
      try {
        await apiFetch(`/api/paper/orders/${encodeURIComponent(o.order_id)}`, { method: "DELETE", auth: true });
        showToast(`Đã hủy lệnh Limit ${o.symbol}.`);
        await refreshPositionsAndRisk();
      } catch (err) {
        showToast(`Lỗi hủy: ${err.message}`);
      }
    });
    right.appendChild(cancelBtn);
    row.appendChild(left);
    row.appendChild(right);
    host.appendChild(row);
  });
}

function setPositionsTab(tab) {
  state.posTab = tab === "pending" ? "pending" : "open";
  const isOpen = state.posTab === "open";
  $("btn-tab-pos")?.classList.toggle("active", isOpen);
  $("btn-tab-lim")?.classList.toggle("active", !isOpen);
  $("inline-positions")?.classList.toggle("hidden", !isOpen);
  $("inline-pending-orders")?.classList.toggle("hidden", isOpen);
}

// ============================================================================
// IN-WEB QUICK ORDER MODAL (MARKET/LIMIT, LEVERAGE, TP/SL, DCA)
// ============================================================================
function getCurrentChartPrice() {
  if (state.candlesData && Number(state.candlesData.last_price) > 0) {
    return Number(state.candlesData.last_price);
  }
  const opp = getSelectedOpp();
  return opp ? Number(opp.short_leg.vwap_price || 0) : 0;
}

function normalizeUserSymbol(raw) {
  const s = String(raw || "").trim().toUpperCase().replace(/-/g, "/").replace(/\s+/g, "");
  if (!s) return "";
  if (s.includes("/")) return s;
  if (s.endsWith("USDT") && s.length > 4) return `${s.slice(0, -4)}/USDT`;
  return `${s}/USDT`;
}

function addCustomSymbolToDropdowns(rawSym) {
  const sym = normalizeUserSymbol(rawSym);
  if (!sym) return "";
  ["dir-symbol", "sniper-chart-symbol"].forEach((id) => {
    const sel = $(id);
    if (!sel) return;
    const exists = Array.from(sel.options).some((o) => o.value === sym);
    if (!exists) {
      const opt = document.createElement("option");
      opt.value = sym;
      opt.textContent = sym;
      sel.appendChild(opt);
    }
  });
  try {
    const saved = JSON.parse(localStorage.getItem("tpm_custom_symbols") || "[]");
    if (Array.isArray(saved) && !saved.includes(sym)) {
      saved.push(sym);
      localStorage.setItem("tpm_custom_symbols", JSON.stringify(saved.slice(-30)));
    }
  } catch (_) { }
  return sym;
}

function restoreCustomSymbols() {
  try {
    const saved = JSON.parse(localStorage.getItem("tpm_custom_symbols") || "[]");
    if (Array.isArray(saved)) saved.forEach((s) => addCustomSymbolToDropdowns(s));
  } catch (_) { }
}

function getCurrentFocusSymbol() {
  const deck = STRATEGIES[state.strategy].deck;
  if (deck === "dir") return $("dir-symbol")?.value || "BTC/USDT";
  if (deck === "sniper") return $("sniper-chart-symbol")?.value || "BTC/USDT";
  const opp = getSelectedOpp();
  return (opp && opp.symbol) || "SOL/USDT";
}

// ============================================================================
// DIRECTIONAL / SCALP / REVERSION DECK (03, 04, 05)
// ============================================================================
function renderDirectionalDeck() {
  const meta = STRATEGIES[state.strategy];
  const sym = $("dir-symbol").value;
  const ex = $("dir-exchange").value;
  $("strat-focus-chip").textContent = `${sym} · ${ex.toUpperCase()} · ${meta.timeframe.toUpperCase()}`;

  const scan = state.dirScan;
  const regime = scan && scan.regime ? scan.regime : null;
  const btc = scan && scan.btc_context ? scan.btc_context : null;
  const phase = {
    developing_uptrend: "Tăng đang hình thành", developing_downtrend: "Giảm đang hình thành",
    UP: "Tăng", DOWN: "Giảm", RANGE: "Ngang", strong_uptrend: "Tăng mạnh", strong_downtrend: "Giảm mạnh",
    volatility_compression: "Nén biến động", ranging: "Đi ngang",
    high_volatility: "Biến động cao", transition: "Chưa rõ hướng",
  }[regime?.trend_state] || viRegime(regime?.state || "unknown");
  const allow = regime?.state === (state.strategy === "reversion" ? "ranging" : "trending");
  $("dir-regime-chip").textContent = regime
    ? `Sóng: ${phase} · ADX ${regime.adx} · BTC z=${btc ? btc.btc_15m_zscore.toFixed(2) : "0"}`
    : "Đang quét...";

  const gatePill = $("dir-gate-pill");
  if (regime) {
    gatePill.textContent = allow ? "ĐẠT SÓNG" : "CHỜ SÓNG";
    gatePill.className = `lux-pill mono ${allow ? "pill-pass" : "pill-warn"}`;
  }

  const sigHost = $("dir-signal-card");
  clear(sigHost);
  const matched = scan && Array.isArray(scan.signals)
    ? scan.signals.find((s) => s.strategy_kind === meta.kind)
    : null;
  const dc = scan && scan.directional_councils ? scan.directional_councils[meta.kind] : null;

  if (!scan) {
    sigHost.appendChild(el("div", "empty-msg", "Đang quét nến đóng..."));
  } else if (!matched) {
    const whyBox = el("div", "sig-box");
    const whHead = el("div", "sig-head");
    whHead.appendChild(el("strong", "mono", `${sym} · KHÔNG ĐẶT LỆNH`));
    whHead.appendChild(el("span", "lux-pill mono pill-warn", "QUAN SÁT"));
    whyBox.appendChild(whHead);
    const reasons = [];
    if (regime) {
      if (!allow) reasons.push(`${phase} · Tạm dừng mở lệnh cho nhóm này.`);
      else if (regime.trend_state === "volatility_compression") {
        reasons.push("Chờ nến M15 phá biên kèm khối lượng hoặc quét biên rồi đóng lại trong vùng nén.");
      } else reasons.push(`${phase} · Chưa đủ điều kiện vào lệnh.`);
    }
    if (btc && btc.shock_state && btc.shock_state !== "calm") {
      reasons.push(`⚠ BTC đang giật mạnh (${btc.shock_state}, z=${Number(btc.btc_15m_zscore || 0).toFixed(2)}) -> Tăng phòng thủ`);
    }
    if (!reasons.length) {
      reasons.push(`🔍 Đã kiểm tra cấu trúc ${meta.title}: chưa đủ hội tụ nên AI đứng ngoài bảo toàn vốn.`);
    }
    reasons.forEach((r) => whyBox.appendChild(el("div", "lr-meta mono", r)));
    sigHost.appendChild(whyBox);
  } else {
    const box = el("div", "sig-box");
    const head = el("div", "sig-head");
    head.appendChild(el("strong", "mono", `${matched.symbol} · ${viSide(matched.side)} (${matched.timeframe})`));
    const vText = dc ? `${viVerdict(dc.verdict)} ${dc.confidence_pct}%` : `${(matched.confidence_score * 100).toFixed(0)}%`;
    head.appendChild(el("span", `lux-pill mono ${dc && dc.verdict === "VETOED" ? "pill-veto" : "pill-pass"}`, vText));
    box.appendChild(head);

    const kv = el("div", "sig-kv mono");
    [
      ["Giá vào", fmtPx(matched.entry_price)],
      ["Cắt lỗ (SL)", fmtPx(matched.stop_loss)],
      ["Chốt lời (TP)", fmtPx(matched.take_profit)],
      ["Lệnh · ADX", `${matched.order_type === "limit_maker" ? "Maker" : "Market"} · ${matched.adx}`],
    ].forEach(([k, v]) => {
      const cell = el("div");
      cell.appendChild(el("span", "", k));
      cell.appendChild(el("strong", "", v));
      kv.appendChild(cell);
    });
    box.appendChild(kv);
    box.appendChild(el("div", "sniper-iso-banner mono", matched.reason));
    sigHost.appendChild(box);
  }

  const metricsHost = $("dir-metrics-grid");
  const tradesHost = $("dir-trades-list");
  clear(metricsHost);
  clear(tradesHost);

  const report = state.backtestReport;
  const currentRes = report && Array.isArray(report.results)
    ? report.results.find((r) => r.strategy_kind === meta.kind)
    : null;

  if (!currentRes) {
    $("dir-bt-verdict").textContent = "Chưa kiểm thử";
    $("dir-trades-count").textContent = "0 lệnh";
    metricsHost.appendChild(el("div", "empty-msg", "Bấm 'Kiểm Thử' phía trên để chạy."));
    tradesHost.appendChild(el("div", "empty-msg", "Chưa có lệnh kiểm thử."));
  } else {
    const m = currentRes.metrics;
    $("dir-bt-verdict").textContent = "Đã trừ đủ phí & trượt giá";
    $("dir-fee-badge").textContent = `PHÍ ${m.fee_drag_pct.toFixed(1)}%`;
    $("dir-trades-count").textContent = `${m.total_trades} lệnh · Thắng ${m.win_rate_pct.toFixed(0)}%`;

    const grid = el("div", "bt-metric-grid mono");
    [
      ["Lãi ròng", fmtSignedUsd(m.net_pnl_usd), m.net_pnl_usd >= 0 ? "pos" : "neg"],
      ["Thắng / PF", `${m.win_rate_pct.toFixed(0)}% · ${m.profit_factor.toFixed(2)}`, ""],
      ["Sụt giảm tối đa", `${m.max_drawdown_pct.toFixed(1)}%`, m.max_drawdown_pct > 10 ? "neg" : ""],
      ["Tổng phí", fmtUsd(m.total_fees_usd + m.total_slippage_usd), "warn"],
    ].forEach(([lbl, val, cls]) => {
      const c = el("div", "bt-m-card");
      c.appendChild(el("span", "", lbl));
      c.appendChild(el("strong", cls, val));
      grid.appendChild(c);
    });
    metricsHost.appendChild(grid);

    const cmp = el("div", "bt-compare-mini mono");
    report.results.forEach((r) => {
      const row = el("div", `bt-cmp-row${r.strategy_kind === meta.kind ? " current" : ""}`);
      row.appendChild(el("span", "", `${STRATEGY_VI[r.strategy_kind] || r.strategy_kind} (${r.timeframe})`));
      row.appendChild(el("strong", r.metrics.net_pnl_usd >= 0 ? "pos" : "neg", `${fmtSignedUsd(r.metrics.net_pnl_usd)} · ${r.metrics.total_trades}`));
      cmp.appendChild(row);
    });
    metricsHost.appendChild(cmp);

    const trades = (currentRes.trades || []).slice(-25).reverse();
    if (!trades.length) {
      tradesHost.appendChild(el("div", "empty-msg", "Không có lệnh nào đạt chuẩn."));
    } else {
      trades.forEach((tr) => {
        const row = el("div", "trade-row mono");
        const left = el("div");
        left.appendChild(el("div", "", `#${tr.trade_id} ${viSide(tr.side)} · ${_viExitReason(tr.exit_reason)}`));
        const tpsl = (tr.take_profit && tr.stop_loss)
          ? ` | TP ${fmtPx(tr.take_profit)} · SL ${fmtPx(tr.stop_loss)}`
          : "";
        left.appendChild(el("div", "pos-meta", `${fmtPx(tr.entry_price)} → ${fmtPx(tr.exit_price)}${tpsl} · Phí ${fmtUsd(tr.fee_usd)}`));
        row.appendChild(left);
        row.appendChild(el("strong", tr.net_pnl_usd >= 0 ? "pos" : "neg", fmtSignedUsd(tr.net_pnl_usd)));
        tradesHost.appendChild(row);
      });
    }
  }
}

// ============================================================================
// ISOLATED MANUAL M1-M5 SCALP SNIPER DECK (TAB 06 · ZERO AUTO-BOT COUPLING)
// ============================================================================
function viSniperCode(code) {
  if (String(code).startsWith("Algorithm · ")) return "Algorithm · " + viSniperCode(code.slice(12));
  const labels = {
    ADD_STALE:"Thiếu giao dịch mới để xét bồi", ADD_UNCLEAR:"Chưa đồng thuận lãi/lỗ sau phí",
    ADD_LOSS_SCORE:"Bồi khi lỗ cần ít nhất 85 điểm", ADD_PRICE:"Entry mới chưa tốt hơn hoặc đã vượt SL gốc",
    ADD_CANDLE:"Bồi khi lỗ cần nến xác nhận và volume đạt trung bình",
    ADD_BUSY:"Đang chờ Entry hoặc đã có phiếu bồi", ADD_CLOSED:"Phiếu gốc đã thay đổi",
    ADD_CONFIRMATION:"Chưa đủ xác nhận bồi", ADD_LIMIT:"Đã bồi một lần", ADD_NOT_PROFITABLE:"Chưa xác nhận lãi sau phí bằng giá mới",
    BTC_CONTEXT_UNAVAILABLE:"Chưa đủ dữ liệu BTC để xác nhận xu hướng",
    SIGNAL_EXPIRED:"Phiếu đã hết thời gian vào", SIGNAL_TOO_LATE:"Trễ hạn nến (bản cũ)", SCAN_TIMEOUT:"Lượt quét quá thời gian chờ", RISK_LOCK:"Tạm khóa rủi ro", BELOW_THRESHOLD:"Chưa đủ điểm", SUSPENDED:"Tạm dừng", RECOVERY:"Đang phục hồi",
    SYMBOL_BUSY:"Đã có lệnh cùng cặp", PORTFOLIO_LIMIT:"Hết ngân sách rủi ro", CLUSTER_LIMIT:"Đạt giới hạn nhóm cùng hướng",
    SETUP_CHANGED:"Tín hiệu không còn khi quét lại", INVALIDATED:"Setup đã mất hiệu lực",
    BID_SPOOF:"Nghi rút tường mua", ASK_SPOOF:"Nghi rút tường bán", BULL_TRAP:"Bẫy tăng", BEAR_TRAP:"Bẫy giảm",
    FAKE_VOLUME:"Khối lượng bất thường", EXHAUSTION_LONG:"Lực mua kiệt dần", EXHAUSTION_SHORT:"Lực bán kiệt dần",
    FOMO_LONG:"Rủi ro mua đuổi", FOMO_SHORT:"Rủi ro bán đuổi",
    SPOOF_SUSPECT:"Nghi ngờ lệnh treo bị rút", BTC_SHOCK:"BTC biến động đột ngột", CHASE_RISK:"Nguy cơ đuổi giá",
    COMPRESSION:"Nén giá", EXPANSION:"Mở rộng biên độ", RANGE:"Đi ngang", TREND_UP:"Xu hướng tăng", TREND_DOWN:"Xu hướng giảm",
    PULLBACK:"Điều chỉnh", TRANSITION:"Chuyển pha", EXHAUSTION:"Kiệt lực", EXTREME:"Biến động cực mạnh",
    TP1_WALL:"Có tường lệnh bền trước TP1", TP1_DATA:"Thiếu dữ liệu kiểm tra TP1",
    TP1_RANGE:"Chưa có khoảng nào đủ biên độ tới TP1",
    PRE_SEND_REJECTED:"Kiểm tra lại giá trước Telegram không đạt",
    HARD_BLOCK:"Cổng an toàn chặn", DIRECTION_CONFLICT:"Xung đột Long và Short", MISSING_WEB_FEE:"Thiếu phí MEXC Web/App",
    EXCHANGE_METADATA_UNAVAILABLE:"Thiếu thông số hợp đồng", MARKET_DATA_UNAVAILABLE:"Thiếu giá hoặc độ sâu sổ lệnh",
    INVALID_DEPTH:"Sổ lệnh không hợp lệ", DATA_GAP:"Dữ liệu gián đoạn", INSUFFICIENT_DATA:"Chưa đủ dữ liệu",
    MISSED_ENTRY:"Giá ngoài vùng vào", STALE_QUOTE:"Giá đã cũ", REJECTED_STOP_TOO_WIDE:"SL quá xa", REJECTED_STOP_TOO_TIGHT:"SL quá sát",
    RISK_LIMIT:"Vượt giới hạn rủi ro", VENUE_SPREAD_WIDE:"Chênh giá giữa sàn hoặc spread quá lớn", MIN_NOTIONAL:"Dưới mức giao dịch tối thiểu",
    NET_RR_LOW:"TP1 sau chi phí dưới ngưỡng của kèo", MAINTENANCE_LIMIT:"Vượt vốn tham chiếu tại SL",
    NET_RR_OR_MARGIN:"R sau phí hoặc ký quỹ không đạt", INVALID_TARGET:"Mốc thoát không hợp lệ", INSUFFICIENT_DEPTH_OR_BUDGET:"Thiếu thanh khoản hoặc ngân sách",
    SHADOW:"Chỉ quan sát", TIME_EXIT:"Hết thời gian", LIQ:"Thanh lý", DESCRIPTIVE_ONLY:"Chỉ mô tả", READY:"Đủ dữ liệu"
  };
  return Object.hasOwn(labels,code) ? labels[code] : String(code || "—");
}

function renderSniperPhase(ctx) {
  const host = $("sniper-v9-phase");
  if (!host) return;
  clear(host);
  host.hidden = !ctx?.phase;
  if (host.hidden) return;
  const previous = ctx.previous_phase && ctx.previous_phase !== ctx.phase ? viSniperCode(ctx.previous_phase) + " → " : "";
  host.appendChild(el("strong","",previous + viSniperCode(ctx.phase) + (ctx.phase_age ? " · " + ctx.phase_age + (ctx.phase_age >= 12 ? "+" : "") + " nến M1" : "")));
  for (const line of ctx.explanations || []) {
    const terms = {NONE:"chưa phá cấu trúc",BOS_UP:"phá đỉnh",BOS_DOWN:"phá đáy",CHOCH_UP:"đổi cấu trúc lên",CHOCH_DOWN:"đổi cấu trúc xuống",UP:"tăng",DOWN:"giảm",RANGE:"đi ngang",HH_HL:"đỉnh và đáy cao dần",LH_LL:"đỉnh và đáy thấp dần",MIXED:"đỉnh đáy chưa đồng thuận"};
    host.appendChild(el("div","",line.replace(/\b(UP|DOWN|RANGE|HH_HL|LH_LL|MIXED|NONE|BOS_UP|BOS_DOWN|CHOCH_UP|CHOCH_DOWN)\b/g, word => terms[word])));
  }
  if (ctx.traps?.length) host.appendChild(el("div","v9-warning","Cảnh báo · " + ctx.traps.map(viSniperCode).join(" · ")));
  if (ctx.shadow_setups?.length) host.appendChild(el("div","","Chỉ quan sát · " + ctx.shadow_setups.map(x => explainSniperSetup(x).name.replace("EMA9_RECLAIM_","Lấy lại EMA9 · ").replace("BREAK_RETEST_","Phá và kiểm tra lại · ").replace("RANGE_SWEEP_","Quét biên đi ngang · ")).join(" · ")));
}

function renderSniperAnalysis(analysis) {
  if (!analysis) return;
  const summary=$("sniper-forward");
  clear(summary);
  if (!analysis.forward?.length) summary.textContent="Đang chờ phiếu mới.";
  else {
    const table=el("table");
    table.style.cssText="width:100%;text-align:right;white-space:nowrap";
    const row=values=>{
      const tr=el("tr");
      for (const v of values) tr.append(el("td","",String(v)));
      tr.firstChild.style.textAlign="left";
      table.append(tr);
    };
    row(["Nhóm","Tổng","Vùng tick","Chạm","Lỡ","Thiếu/không rõ","Mẫu","TP","SL","Hết giờ","TP/mẫu","EV","EV gần đây"]);
    for (const r of analysis.forward) row([r.name,r.total,r.zone,r.touch,r.missed,r.missing,r.n,r.tp,r.sl,r.time,r.n?(100*r.tp/r.n).toFixed(1)+"%":"—",r.ev==null?"—":r.ev+"%",r.recent_ev==null?"—":r.recent_ev+"% ("+r.recent_n+")"]);
    summary.append(table);
  }
  const post=$("sniper-post-stop");
  clear(post);
  if (!analysis.post_sl?.length) post.textContent="Chưa có cửa sổ đủ thời gian sau SL.";
  else {
    const table=el("table");
    table.style.cssText="width:100%;text-align:right;white-space:nowrap";
    const add=values=>{
      const tr=el("tr");
      for (const v of values) tr.append(el("td","",String(v)));
      tr.firstChild.style.textAlign="left";
      table.append(tr);
    };
    add(["Chiến lược","Phút","Mẫu","Về Entry","Hòa sau phí","Chạm TP","Vượt SL tối đa","Thiếu"]);
    for(const r of analysis.post_sl){
      const pct=k=>r.n?(100*k/r.n).toFixed(1)+"%":"—";
      add([r.name,r.minutes,r.n,pct(r.entry),pct(r.flat),pct(r.tp),r.max_excess==null?"—":r.max_excess+"%",r.missing]);
    }
    post.append(table);
  }
  const rejects = analysis.rejected || [];
  $("v9-reject-count").textContent = "Nhật ký loại phiếu · " + rejects.length + " gần nhất";
  const log = $("v9-rejected");
  clear(log);
  if (!rejects.length) log.textContent = "Chưa có phiếu bị loại.";
  for (const r of rejects) {
    const row = el("article");
    const title = [fmtVnDateTime(r.at),r.symbol,r.side,r.timeframe,r.score != null ? r.score + "đ" : ""].filter(Boolean);
    row.appendChild(el("strong","",title.join(" · ")));
    if (r.setup) row.appendChild(el("div","",explainSniperSetup(r.setup).name));
    for (const reason of r.details || [r.reason]) row.appendChild(el("div","v9-warning",viSniperCode(reason)));

    log.appendChild(row);
  }
  const stats = analysis.diagnostics;
  const reasons = $("sniper-reason-stats");
  if (stats && reasons.dataset.at !== String(stats.at)) {
    reasons.dataset.at = String(stats.at);
    clear(reasons);
    for (const r of stats.reasons) {
      reasons.appendChild(el("article","",viSniperCode(r.reason) + " · " + [r.h1,r.h6,r.h24].join(" / ")));
    }
    if (!stats.reasons.length) reasons.textContent = "Chưa ghi nhận phiếu bị loại trong 24 giờ.";
    $("sniper-signal-count").textContent = String(stats.signals_24h);
  }
  $("sniper-latency").textContent = "P95 gửi phiếu · " + ["1m","3m","5m"].map(tf =>
    tf + " " + (analysis.latency?.[tf] ? (analysis.latency[tf].p95_ms / 1000).toFixed(1) + "s" : "—")).join("  ");
  const perf = analysis.scan_performance;
  if (perf?.recent?.length) {
    const times = perf.recent.map(r => r.finished_ms).sort((a,b) => a-b);
    const p95 = times[Math.ceil(.95*times.length)-1];
    $("sniper-latency").textContent += " · P95 quét " + times.length + " lượt gần nhất " +
      (p95/1000).toFixed(2) + "s · Quét quá giờ " + (perf.counts.SCAN_TIMEOUT || 0) +
      " · Thử lại entry " + (perf.counts.retry_MISSED_ENTRY || 0) +
      " · Tải lại sổ lệnh " + ((perf.counts.scan_depth_retry || 0) + (perf.counts.retry_STALE_QUOTE || 0));
  }
  const aiQueue = analysis.ai_queue;
  if (aiQueue?.cooling || aiQueue?.waiting) $("sniper-latency").textContent +=
    ` · AI chờ ${aiQueue.waiting} · Tạm nghỉ ${aiQueue.cooling} khóa` + (aiQueue.retry_seconds ? " · " + aiQueue.retry_seconds + "s" : "");
  if (perf?.trade_streams) {
    const ws=perf.trade_streams;
    $("sniper-latency").textContent += " · Luồng MEXC " + ws.connected.length + " cặp";
    if (ws.reconnecting.length) $("sniper-latency").textContent += " · Đang kết nối lại " + ws.reconnecting.join(", ");
  }
  if (perf?.counts?.tick_fetch_error) $("sniper-latency").textContent += " · REST dự phòng lỗi " + perf.counts.tick_fetch_error;
  for (const [name,start,end] of [["Dữ liệu","started_ms","inputs_ms"],["Phân tích","inputs_ms","detected_ms"]]) {
    const values = (perf?.recent || []).map(x=>x[end]-x[start]).filter(v=>Number.isFinite(v)&&v>=0).sort((a,b)=>a-b);
    if (values.length) $("sniper-latency").textContent += " · P95 " + name + " " + values[Math.ceil(.95*values.length)-1] + "ms";
  }
  if (perf?.counts?.entry_review) $("sniper-latency").textContent += " · Đã rà Entry " + perf.counts.entry_review + " lượt";
  if (perf?.counts?.review_data_gap) $("sniper-latency").textContent += " · Thiếu nến rà Entry " + perf.counts.review_data_gap + " lượt";
  if (perf?.counts?.DEPTH_TIMEOUT) $("sniper-latency").textContent += " · Sổ lệnh quá giờ " + perf.counts.DEPTH_TIMEOUT;
  if (perf?.paused?.length) $("sniper-latency").textContent += " · Tạm nghỉ " + perf.paused.map(
    p => p.symbol + " (" + (p.reason === "BadSymbol" ? "sàn không hỗ trợ" : "thiếu nến") + ", thử lại sau " + p.seconds + "s)"
  ).join(", ");
  $("sniper-btc-warning").textContent = analysis.btc_warning
    ? analysis.btc_warning + " · Tạm dừng phát tín hiệu đến khi có đủ nến BTC." : "";
  $("sniper-news-warning").textContent = analysis.news_fresh === false
    ? "Tin tức gián đoạn hoặc quá 15 phút · Đang dùng cảnh báo cho dữ liệu thiếu." : "";
  const th = document.querySelector(".sniper-context-threshold");
  if (th) th.textContent = "≥" + analysis.threshold + " · PHIẾU TAY";
}

function renderSniperAutonomousStatus(sn = state.sniper) {
  const summaryEl = $("sniper-abstention-summary");
  if (summaryEl && sn) {
    summaryEl.textContent = sn.cached ? "Đang xem bản lưu ngoại tuyến" : !sn.enabled ? "Đã tắt phát phiếu tự động" :
      !sn.analysis?.default_taker_bps && !sn.analysis?.fee_pairs?.length ? "Đang chờ biểu phí MEXC Web/App" :
      "Gửi phiếu hợp lệ từ " + sn.analysis.threshold + " điểm" +
      (sn.analysis.hourly_limit === 0 ? " · Không giới hạn số phiếu mỗi giờ" : "") +
      (sn.analysis.symbol_cooldown === 0 ? " · Chỉ lọc phiếu trùng" : "");
  }
}

function renderSniperDeck() {
  const sn = state.sniper;
  const enabled = Boolean(sn && sn.enabled);
  const allSignals = Array.isArray(sn?.signals) ? sn.signals : [];
  const groups = {waiting:[], tracking:[], history:[]};
  const now = Date.now();
  for (const sig of allSignals) groups[journalGroup(sig,now)].push(sig);
  for (const btn of document.querySelectorAll("[data-journal]")) {
    btn.setAttribute("aria-pressed", String(btn.dataset.journal === state.journalTab));
    btn.querySelector("b").textContent = groups[btn.dataset.journal].length;
  }
  const signals = groups[state.journalTab];
  const waiting = state.journalTab === "waiting";
  const emptyText = {waiting:"Chưa có phiếu còn hạn Entry.",tracking:"Chưa có phiếu đã chạm Entry đang chờ kết quả.",history:"Chưa có phiếu trong lịch sử."}[state.journalTab];
  const symbols = (sn && Array.isArray(sn.symbols)) ? sn.symbols : [];

  renderSniperAnalysis(sn?.analysis);
  const statusPill = $("sniper-status-pill");
  if (statusPill) {
    statusPill.textContent = sn?.cached ? "NGOẠI TUYẾN" : enabled ? "ĐANG BẬT" : "ĐANG TẮT";
    statusPill.className = `lux-pill mono ${enabled ? "pill-pass" : "pill-warn"}`;
  }
  if ($("sniper-list-sub")) {
    $("sniper-list-sub").textContent = allSignals.length + " phiếu · " +
      (groups.waiting.length + groups.tracking.length) + " đang hoạt động";
  }
  if ($("sniper-quota-pill")) {
    const sent1h = Number(sn ? sn.alerts_sent_last_hour : 0);
    $("sniper-quota-pill").textContent = `✈ ĐÃ BẮN ${sent1h} TIN/1H (theo ngưỡng)`;
  }
  if ($("sniper-last-scan")) {
    $("sniper-last-scan").textContent = sn && sn.last_scan ? `${fmtVnClock(sn.last_scan)} VN` : "Chưa quét";
  }
  renderSniperAutonomousStatus(sn);
  if (state.aiPulse) renderAIPulse(state.aiPulse);
  const toggleBtn = $("btn-sniper-toggle");
  if (toggleBtn) {
    toggleBtn.disabled = Boolean(sn?.cached);
    toggleBtn.textContent = enabled ? "⏹ Tắt Kênh Sniper Tự Động" : "⚡ Bật Kênh Sniper Tự Động";
  }

  // Render Top Symbols chips (highlight the pair currently being inspected live by the bot)
  const chipsHost = $("sniper-symbols-chips");
  if (chipsHost) {
    clear(chipsHost);
    symbols.forEach((sym) => {
      const isActiveInspect = state.inspector.currentSymbol === sym;
      const chip = el("button", `sniper-sym-chip${isActiveInspect ? " active" : ""}`, sym.replace("/USDT", ""));
      chip.type = "button";
      chip.addEventListener("click", async () => {
        pauseInspectorTemporarily(30000);
        state.selectedSniperId = "__scan__";
        state.selectedScanSymbol = sym;
        state.inspector.currentSymbol = sym;
        clearInspectorPriceLines();
        if ($("sniper-chart-symbol")) $("sniper-chart-symbol").value = sym;
        const tf = $("sniper-chart-tf")?.value || "5m";
        $("strat-focus-chip").textContent = `${sym} · Phí theo cấu hình · ${tf.toUpperCase()}`;
        await loadCandlesIntoMainChart("mexc", sym, tf, true);
        renderSniperDeck();
      });
      chipsHost.appendChild(chip);
    });
  }

  // Helper: Open any >=70pt signal directly in a separate standalone chart window (with local snapshot fallback!)
  const openSignalInSeparateWindow = (sig) => {
    if (!sig || !sig.signal_id) return;
    try {
      localStorage.setItem("tpm_popout_signal_snapshot", JSON.stringify(sig));
    } catch (_) { }
    const url = `/?signal=${encodeURIComponent(sig.signal_id)}&view=signal`;
    const popup = window.open(url, "_blank", "width=1380,height=840");
    if (!popup) {
      // Fallback if browser popup blocker blocked the new window
      openDedicatedSignalChart(sig, false);
    }
  };

  // Render Persistent >=70pt Signal Journal (NEVER erased across scan cycles or restarts!)
  const listHost = $("sniper-signal-list");
  clear(listHost);
  const scanLog = (state.sniperScanLog && state.sniperScanLog.length)
    ? state.sniperScanLog
    : ((sn && Array.isArray(sn.recent_scan_log)) ? sn.recent_scan_log : []);

  const selected = getSelectedSniperSignal();
  if (!signals.length) listHost.appendChild(el("div","empty-msg",emptyText));
  signals.forEach((sig) => {
    const score = (sig.entry_review?.score ?? Math.round(Number(sig.confluence_score || 0)));
    const gradeUp = entryCancelled(sig) || sig.delivery === "PRE_SEND_REJECTED" ? "REJECTED" : sig.entry_review ? "" : String(sig.grade || "").toUpperCase();
    const isRejected = gradeUp === "REJECTED";
    const isSTier = !isRejected && (gradeUp === "S" || score >= 90);
    const isAPlus = !isRejected && !isSTier && ((!sig.entry_review && sig.is_a_plus) || score >= 80);
    const isLong = String(sig.side || "").toLowerCase() === "long";
    const setupInfo = explainSniperSetup(sig.setup_name);
    const outcome = signalOutcome(sig);
    const timeLabel = sig.created_at ? fmtVnClock(sig.created_at) : "";

    const row = el("div", `ladder-row${selected && sig.signal_id === selected.signal_id ? " selected" : ""}`);
    const left = el("div");
    const icon = isSTier ? "💎" : isAPlus ? "🏆" : isRejected ? "🛑" : "🔥";
    const symLine = el("div", "lr-sym mono", `${icon} ${sig.symbol} · ${viSide(sig.side)}`);
    symLine.appendChild(
      el(
        "span",
        `lux-pill ${isRejected ? "pill-veto" : (isSTier || isAPlus) ? (isLong ? "pill-pass" : "pill-veto") : "pill-warn"}`,
        `${isSTier ? "S-TIER" : isAPlus ? "A+" : isRejected ? "BỊ CHẶN" : "đủ điểm"} · ${score}đ · ${String(sig.timeframe || "5m").toUpperCase()}`
      )
    );
    if (sig.parent_id) symLine.appendChild(el("span","lux-pill "+(sig.add_mode==="LOSS"?"pill-warn":"pill-pass"),addLabel(sig)));
    if (sig.opposite?.length) symLine.appendChild(el("span","lux-pill pill-warn","ĐỐI HƯỚNG"));
    if (outcome) {
      symLine.appendChild(entryPill(el("span"), outcome));
    }
    if (sig.telegram_sent) {
      symLine.appendChild(el("span", "lux-pill pill-pass", "✈ Tele"));
    }
    left.appendChild(symLine);
    left.appendChild(
      el(
        "div",
        "lr-meta mono",
        `${setupInfo.name} · Vào ${fmtPx(sig.entry_low)}–${fmtPx(sig.entry_high)} | TP1 ${fmtPx(sig.tp1)} | SL ${fmtPx(sig.stop_loss)}`
      )
    );

    const right = el("div", "lr-right mono");
    right.appendChild(el("div", "lr-apr q-accent", `${sig.suggested_leverage || 10}×`));
    right.appendChild(el("div", "lr-sub", timeLabel ? `${timeLabel} VN` : `${score}đ`));
    const rowChartBtn = el("button", "lux-btn-sm btn-accent lr-chart-btn", "📍 Biểu Đồ");
    rowChartBtn.type = "button";
    rowChartBtn.title = "Mở ngay biểu đồ nến & vị trí Vào / TP / SL";
    rowChartBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      state.selectedSniperId = sig.signal_id;
      state.selectedScanSymbol = sig.symbol;
      openDedicatedSignalChart(sig, false);
    });
    right.appendChild(rowChartBtn);

    row.appendChild(left);
    row.appendChild(right);
    row.addEventListener("click", () => {
      state.selectedSniperId = sig.signal_id;
      state.selectedScanSymbol = sig.symbol;
      renderSniperDeck();
    });
    row.addEventListener("dblclick", () => openDedicatedSignalChart(sig, false));
    listHost.appendChild(row);
  });

  // Top approaching pairs (50–69 pts or QUAN SÁT, max 3) — omit noisy 0-score abstentions!
  const approaching = scanLog
    .filter(
      (item) => {
        const score = Number(item.best_score || 0);
        return ((score >= 50 && score < (state.sniper?.analysis?.threshold ?? 70)) || item.decision_action === "QUAN SÁT") &&
        !signals.some((s) => s.symbol === item.symbol)
      }
    )
    .sort((a, b) => Number(b.best_score || 0) - Number(a.best_score || 0))
    .slice(0, 3);

  if (waiting && approaching.length) {
    const hdr = el("div", "lr-meta mono", `── ĐANG QUÉT · CHƯA PHÁT PHIẾU (${approaching.length} CẶP) ──`);
    hdr.style.padding = "6px 12px";
    hdr.style.opacity = "0.82";
    listHost.appendChild(hdr);

    approaching.forEach((item) => {
      const isPickedScan = !selected && state.selectedScanSymbol === item.symbol;
      const row = el("div", `ladder-row${isPickedScan ? " selected" : ""}`);
      const left = el("div");
      const score = Number(item.best_score || 0);
      const symLine = el("div", "lr-sym mono", `⚡ ${item.symbol}`);
      symLine.appendChild(el("span", "lux-pill pill-warn", `${score.toFixed(0)}/100đ`));
      left.appendChild(symLine);
      left.appendChild(
        el(
          "div",
          "lr-meta mono",
          `${item.short_reason_vi || item.best_setup || "Đang gom cấu trúc"} · ${formatTfBiasCompact(item.tf_bias)}`
        )
      );

      const right = el("div", "lr-right mono");
      right.appendChild(el("div", "lr-apr", `$${fmtPx(item.price)}`));
      right.appendChild(el("div", "lr-sub", String(item.best_tf || "M5").toUpperCase()));

      row.appendChild(left);
      row.appendChild(right);
      row.addEventListener("click", async () => {
        pauseInspectorTemporarily(30000);
        state.selectedSniperId = "__scan__";
        state.selectedScanSymbol = item.symbol;
        state.inspector.currentSymbol = item.symbol;
        clearInspectorPriceLines();
        renderSniperDeck();
        addCustomSymbolToDropdowns(item.symbol);
        if ($("sniper-chart-symbol")) $("sniper-chart-symbol").value = item.symbol;
        const tf = item.best_tf || $("sniper-chart-tf")?.value || "5m";
        if ($("sniper-chart-tf")) $("sniper-chart-tf").value = tf;
        $("strat-focus-chip").textContent = `${item.symbol} · Phí theo cấu hình · ${tf.toUpperCase()}`;
        await loadCandlesIntoMainChart("mexc", item.symbol, tf, true);
        pulsePanels("check", `SOI ${item.symbol}`);
      });
      listHost.appendChild(row);
    });
  }

  // Single compact live-inspecting card for the pair currently being scanned
  const curSym = state.selectedScanSymbol || state.inspector.currentSymbol || $("sniper-chart-symbol")?.value || "BTC/USDT";
  const curItem = scanLog.find((x) => x.symbol === curSym);
  renderSniperSignalContext(curItem || null, curSym, state.macro);
  const activeCard = el("div", `ladder-row${!selected ? " selected" : ""}`);
  const aLeft = el("div");
  const aSym = el("div", "lr-sym mono", `🔍 ĐANG SOI: ${curSym}`);
  aSym.appendChild(
    el("span", "lux-pill pill-pass", state.inspector.currentPhase || (state.inspector.enabled ? "TỰ CHỦ" : "GIỮ YÊN"))
  );
  aLeft.appendChild(aSym);
  const curBias = curItem ? formatTfBiasCompact(curItem.tf_bias) : "M15·M5·M3·M1";
  const curObi = curItem ? `OBI ${Number(curItem.obi || 0) >= 0 ? "+" : ""}${Number(curItem.obi || 0).toFixed(2)}` : "Đang lấy sổ lệnh";
  aLeft.appendChild(el("div", "lr-meta mono", `${curBias} · ${curObi}`));
  const aRight = el("div", "lr-right mono");
  aRight.appendChild(el("div", "lr-apr", curItem && curItem.price ? `$${fmtPx(curItem.price)}` : "TRỰC TIẾP"));
  aRight.appendChild(el("div", "lr-sub", `${scanLog.length}/${symbols.length || 28} cặp`));
  activeCard.appendChild(aLeft);
  activeCard.appendChild(aRight);
  activeCard.addEventListener("click", () => {
    state.selectedSniperId = "__scan__";
    state.selectedScanSymbol = curSym;
    clearInspectorPriceLines();
    renderSniperDeck();
  });
  if (waiting) listHost.appendChild(activeCard);

  // Render Explainable AI Decision Panel (Full Entry / TP / SL + Detailed WHY for >=70pt signals!)
  const detailHost = $("sniper-detail-body");
  clear(detailHost);
  const sel = getSelectedSniperSignal();
  const selScan = !sel && (waiting || state.selectedSniperId === "__scan__")
    ? (scanLog.find((x) => x.symbol === state.selectedScanSymbol)
      || scanLog.find((x) => x.decision_action === "QUAN SÁT")
      || scanLog[0]
      || null)
    : null;

  if (!sel && !selScan) {
    $("sn-detail-title").textContent = "HỒ SƠ GIẢI TRÌNH AI";
    $("sn-detail-sub").textContent = "Bấm vào kèo đủ điểm bên trái để xem Biểu đồ + Vị trí Vào/TP/SL + Lý do chi tiết";
    $("sn-detail-lev").textContent = "đủ điểm / A+";
    detailHost.appendChild(
      el("div", "empty-msg", emptyText)
    );
  } else if (sel) {
    const score = (sel.entry_review?.score ?? Math.round(Number(sel.confluence_score || 0)));
    const gradeUp = entryCancelled(sel) || sel.delivery === "PRE_SEND_REJECTED" ? "REJECTED" : sel.entry_review ? "" : String(sel.grade || "").toUpperCase();
    const isRejected = gradeUp === "REJECTED";
    const isSTier = !isRejected && (gradeUp === "S" || score >= 90);
    const isAPlus = !isRejected && !isSTier && ((!sel.entry_review && sel.is_a_plus) || score >= 80);
    const setupInfo = explainSniperSetup(sel.setup_name);
    const outcome = signalOutcome(sel);
    const createdClock = sel.created_at ? `${fmtVnClock(sel.created_at)} VN` : "";

    const badgePrefix = isSTier ? "💎 SIÊU KÈO S-TIER" : isAPlus ? "🏆 CHỐT A+" : isRejected ? "BỊ CHẶN" : "PHIẾU TAY";
    $("sn-detail-title").textContent = `${badgePrefix} · ${sel.symbol} ${viSide(sel.side)}`;
    $("sn-detail-sub").textContent =
      `${setupInfo.name} (${String(sel.timeframe || "5m").toUpperCase()}) · ${score}/100đ` +
      `${sel.regime_label ? ` · ${sel.regime_label}` : ""}` +
      `${createdClock ? ` · Lúc ${createdClock}` : ""}${outcome && !outcome.until ? ` · ${outcome.text}` : ""}`;
    if (outcome?.until) $("sn-detail-sub").append(entryPill(el("span"),outcome));
    $("sn-detail-lev").textContent = `${sel.suggested_leverage}× ${sel.margin_mode || "Isolated"}`;

    // Crisp 1-click Chart Detail button (instant in-page overlay, 0% popup blocker issue on Windows/Mac) + Popout button
    const barRow = el("div", "inline-group");
    barRow.style.marginBottom = "6px";
    barRow.style.flexWrap = "wrap";
    const plotBtn = el("button", "lux-btn-sm btn-accent", "📍 Hiện Biểu Đồ & Đường Vào / TP / SL");
    plotBtn.type = "button";
    plotBtn.title = "Mở ngay màn hình biểu đồ nến & đường Entry / TP / SL (không bị chặn popup)";
    plotBtn.addEventListener("click", () => openDedicatedSignalChart(sel, false));
    barRow.appendChild(plotBtn);
    const popoutBtn = el("button", "lux-btn-sm", "↗ Cửa Sổ Riêng");
    popoutBtn.type = "button";
    popoutBtn.title = "Mở thành cửa sổ độc lập để kéo sang màn hình phụ";
    popoutBtn.addEventListener("click", () => openSignalInSeparateWindow(sel));
    barRow.appendChild(popoutBtn);
    if (["8.8","9.0","10.0","10.1"].includes(sel.strategy_version)) {
      const replay = el("button","lux-btn-sm","Phát lại");
      replay.type = "button";
      replay.addEventListener("click", async () => {
        replay.disabled = true;
        try {
          const r = await apiFetch("/api/sniper/v8/replay?snapshot_id=" + encodeURIComponent(sel.signal_id), {auth:true});
          const p = r.decision.plan;
          showToast(sel.symbol + " · " + (r.matches ? "Khớp bản lưu" : "Sai lệch") + " · " + r.decision.status +
            (p ? " · SL " + fmtPx(p.stop) + " · " + p.net_rr.toFixed(2) + "R sau phí" : ""));
        } catch (err) { showToast("Không phát lại được · " + err.message); }
        finally { replay.disabled = false; }
      });
      barRow.appendChild(replay);
    }
    const tierNote = el(
      "span",
      `lux-pill mono ${(isSTier || isAPlus) ? "pill-pass" : isRejected ? "pill-veto" : "pill-warn"}`,
      isSTier
        ? `💎 S-Tier · ${Math.max(1, Number(sel.confluent_schools_count || 1))} trường phái`
        : isAPlus
          ? "Đạt ngưỡng A+"
          : isRejected
            ? "Cổng rủi ro chặn"
            : "Theo dõi"
    );
    barRow.appendChild(tierNote);
    detailHost.appendChild(barRow);
    detailHost.appendChild(el("div", "lr-meta mono", sniperEntryStatus(sel)));
    renderPaperFill(detailHost,sel);
    if (sel.target_check) {
      const t = sel.target_check;
      detailHost.appendChild(el("div","lr-meta mono",`Đủ biên độ tới TP1 trong ${t.hits}/${t.windows} khoảng trước đó · Mỗi khoảng ${sel.time_exit_minutes} phút`));
    }
    if (sel.fusion?.members?.length > 1) {
      const f = sel.fusion;
      const names = f.members.map(m => "M" + parseInt(m.timeframe,10) + " " + explainSniperSetup(m.setup).name);
      detailHost.appendChild(el("div","lr-meta mono pos",names.join(" + ")));
      detailHost.appendChild(el("div","lr-meta mono",`Điểm gốc ${f.base} · Thưởng tối đa +${f.bonus} · Trùng lịch sử ${(100*f.overlap).toFixed(1)}% · Điểm cuối ${f.score}`));
    } else if (Array.isArray(sel.confluent_setups) && sel.confluent_setups.length > 1) {
      const cfTxt = sel.confluent_setups.map((c) => explainSniperSetup(c).name).join(" + ");
      detailHost.appendChild(el("div", "lr-meta mono pos", `💎 Đồng thuận ${sel.confluent_setups.length} bài: ${cfTxt}`));
    }

    // 6-cell crystal-clear Entry / Max Chase / Hard SL / TP1 / TP2 / Time-Exit grid
    const kv = el("div", "sig-kv mono");
    const tp1Pct = Number(sel.tp1_close_pct || 70);
    const tp2Pct = Math.max(0, 100 - tp1Pct);
    const roe1 = Math.abs(sel.tp1 / sel.entry_price - 1) * sel.suggested_leverage * 100;
    const roe2 = Math.abs(sel.tp2 / sel.entry_price - 1) * sel.suggested_leverage * 100;
    const slDist = Number(sel.sl_distance_pct || 0);
    const tp1Dist = Number(sel.tp1_distance_pct || 0);
    const tp2Dist = Number(sel.tp2_distance_pct || 0);
    const entryMid = Number(sel.entry_price || 0) || ((Number(sel.entry_low || 0) + Number(sel.entry_high || 0)) / 2);

    [
      ["🎯 Vào Giá Nào (Entry Limit)", `${fmtPx(sel.entry_low)} – ${fmtPx(sel.entry_high)} (tâm ${fmtPx(entryMid)})`],
      ["🚫 Cấm Đuổi Quá (Max Chase)", `${fmtPx(sel.max_chase_price)} · Đòn bẩy ${sel.suggested_leverage}× ${sel.margin_mode || "Isolated"}${sel.entry_check?.cross_equity_cushion_ok === false ? " · Không đủ equity đệm tới SL" : ""}`],
      ["🛑 Cắt Lỗ Cứng (Hard SL)", `${fmtPx(sel.stop_loss)} (-${slDist.toFixed(2)}% · ~-${Number(slDist * sel.suggested_leverage).toFixed(0)}% ROE)`],
      [
        `✅ Chốt Lời 1 (TP1 · ${tp1Pct}%)`,
        `${fmtPx(sel.tp1)}${tp1Dist > 0 ? ` (+${tp1Dist.toFixed(2)}%)` : ""}${roe1 > 0 ? ` · +${roe1.toFixed(0)}% ROE` : ""}${tp1Pct === 100 ? " · Đóng hết vị thế" : " → Hòa vốn có phí"}`,
      ],
      ...(sel.show_tp2 === false ? [] : [[
        tp1Pct === 100 ? "TP2 · Chỉ tham khảo, không giữ lệnh" : `🏆 Chốt Lời 2 (TP2 · ${tp2Pct}%)`,
        `${fmtPx(sel.tp2)}${tp2Dist > 0 ? ` (+${tp2Dist.toFixed(2)}%)` : ""}${tp1Pct !== 100 && roe2 > 0 ? ` · +${roe2.toFixed(0)}% ROE` : ""}`,
      ]]),
      [
        "⏱ Hạn Thoát & Rủi Ro",
        `Time-Exit ${sel.time_exit_minutes || 12}p · ${sel.net_rr != null ? `TP1 ròng ${Number(sel.net_rr).toFixed(2)}R` : `RR ${Number(sel.rr_tp1 || 1.0).toFixed(1)}R / ${Number(sel.rr_tp2 || 1.8).toFixed(1)}R`}`,
      ],
    ].forEach(([k, v]) => {
      const cell = el("div");
      cell.appendChild(el("span", "", k));
      cell.appendChild(el("strong", "", v));
      kv.appendChild(cell);
    });
    detailHost.appendChild(kv);

    // Detailed Vietnamese Explanation: WHY ENTER + ORDERFLOW + PASSED GATES + MISSING/CAUTION
    detailHost.appendChild(el("div", "insp-sub mono", `🧠 GIẢI THÍCH CHI TIẾT TẠI SAO VÀO (${setupInfo.name.toUpperCase()}):`));
    detailHost.appendChild(el("div", "lr-meta mono", `• Nguyên lý bài đánh: ${setupInfo.why}`));

    const cvdUsd = Number(sel.cvd_60s_usd || 0);
    const cvdBuy = Math.round(Number(sel.cvd_buy_ratio_60s ?? 0.5) * 100);
    const obiVal = Number(sel.obi || 0);
    const liqVal = Number(sel.liquidation_burst_usd || 0);
    const oiTxt = sel.oi_delta_5m_pct != null ? ` · OI Δ5p ${Number(sel.oi_delta_5m_pct) >= 0 ? "+" : ""}${Number(sel.oi_delta_5m_pct).toFixed(2)}%` : "";
    detailHost.appendChild(
      el(
        "div",
        "lr-meta mono",
        `• Dòng tiền thật lúc nổ kèo: CVD 60s ${cvdUsd >= 0 ? "+" : "-"}$${Math.round(Math.abs(cvdUsd)).toLocaleString("en-US")} (Mua ${cvdBuy}%) · OBI ${obiVal >= 0 ? "+" : ""}${obiVal.toFixed(2)} · Cháy 60s $${Math.round(liqVal).toLocaleString("en-US")}${oiTxt}`
      )
    );

    const combinedWhy = [];
    const seenWhy = new Set();
    [...(Array.isArray(sel.reasons) ? sel.reasons : []), ...(Array.isArray(sel.passed_gates) ? sel.passed_gates : [])]
      .forEach((line) => {
        const clean = String(line || "").trim();
        if (clean && !seenWhy.has(clean)) {
          seenWhy.add(clean);
          combinedWhy.push(clean);
        }
      });
    if (combinedWhy.length) {
      detailHost.appendChild(el("div", "insp-sub mono", "✅ CÁC TIÊU CHÍ & CỬA ẢI ĐÃ ĐẠT:"));
      combinedWhy.forEach((g) => detailHost.appendChild(el("div", "lr-meta mono pos", `• ${g}`)));
    }

    if (Array.isArray(sel.failed_gates) && sel.failed_gates.length) {
      detailHost.appendChild(
        el(
          "div",
          "insp-sub mono",
          isAPlus ? "⚠️ LƯU Ý NHỎ KHI VÀO LỆNH:" : "⚠️ ĐIỂM CÒN THIẾU / CỬA KIỂM TRA:"
        )
      );
      sel.failed_gates.forEach((g) => detailHost.appendChild(el("div", "lr-meta mono warn", `• ${g}`)));
    }

    if (sel.news_status_vi) {
      detailHost.appendChild(el("div", "lr-meta mono", `📰 Tin tức: ${sel.news_status_vi}`));
    }
    if (sel.ai_verdict) {
      detailHost.appendChild(
        el(
          "div",
          `lr-meta mono ${sel.ai_verdict === "REJECT" ? "neg" : "q-accent"}`,
          `🤖 AI phản biện (${sel.ai_verdict}): ${sel.ai_note_vi || ""}`
        )
      );
    }
    if (sel.telegram_preview) {
      detailHost.appendChild(el("pre", "sniper-preview-pre mono", sel.telegram_preview));
    }
  } else if (selScan) {
    const act = String(selScan.decision_action || "KHÔNG ĐẶT");
    const score = Number(selScan.best_score || 0);
    $("sn-detail-title").textContent = `${selScan.symbol} · ${act}`;
    $("sn-detail-sub").textContent = score > 0
      ? `${selScan.best_setup || "—"} (${selScan.best_tf || "—"}) · ${selScan.preliminary ? "Điểm sơ bộ " : ""}${score.toFixed(1)}/100`
      : `Giá $${fmtPx(selScan.price)} · Soi các chiến lược`;
    $("sn-detail-lev").textContent = act.includes("CHỜ") ? "CHỜ ENTRY" : act.includes("ĐỦ CHUẨN A") ? "ENTRY ĐẠT" : act === "QUAN SÁT" ? "RÌNH VÀO" : "ĐỨNG NGOÀI";

    // If Sổ Kèo already has >=70pt signals while user is inspecting a live scan pair, keep 1-click access to the latest signal chart!
    if (signals.length) {
      const latestSig = signals[0];
      const jumpBar = el("div", "inline-group");
      jumpBar.style.marginBottom = "6px";
      const jumpBtn = el(
        "button",
        "lux-btn-sm btn-accent",
        `📍 Hiện Biểu Đồ Kèo Mới Nhất (${latestSig.symbol} · ${Math.round(Number(latestSig.confluence_score || 0))}đ)`
      );
      jumpBtn.type = "button";
      jumpBtn.addEventListener("click", () => {
        state.selectedSniperId = latestSig.signal_id;
        state.selectedScanSymbol = latestSig.symbol;
        renderSniperDeck();
        openDedicatedSignalChart(latestSig, false);
      });
      jumpBar.appendChild(jumpBtn);
      detailHost.appendChild(jumpBar);
    }

    const tfb = selScan.tf_bias || {};
    const cvdVal = Number(selScan.cvd_60s_usd || 0);
    const cvdBuyPct = Math.round(Number(selScan.cvd_buy_ratio_60s ?? 0.5) * 100);
    const kv = el("div", "sig-kv mono");
    [
      ["Sóng M15 / M5", `${tfb["15m"] || "—"} / ${tfb["5m"] || "—"}`],
      ["Sóng M3 / M1", `${tfb["3m"] || "—"} / ${tfb["1m"] || "—"}`],
      ["CVD Khớp Thật 60s", `${cvdVal >= 0 ? "+" : "-"}$${Math.round(Math.abs(cvdVal)).toLocaleString("en-US")} (Mua ${cvdBuyPct}%)`],
      ["OBI · Cháy 60s", `${Number(selScan.obi || 0) >= 0 ? "+" : ""}${Number(selScan.obi || 0).toFixed(2)} · $${Math.round(Number(selScan.liq_60s_usd || 0)).toLocaleString("en-US")}`],
    ].forEach(([k, v]) => {
      const cell = el("div");
      cell.appendChild(el("span", "", k));
      cell.appendChild(el("strong", "", v));
      kv.appendChild(cell);
    });
    detailHost.appendChild(kv);

    if (selScan.news_summary_vi) {
      detailHost.appendChild(el("div", "lr-meta mono", `📰 ${selScan.news_summary_vi}`));
    }
    const whys = Array.isArray(selScan.why_reasons) ? selScan.why_reasons : [];
    const miss = Array.isArray(selScan.missing_reasons) ? selScan.missing_reasons : [];
    if (whys.length) {
      detailHost.appendChild(el("div", "insp-sub mono", "✅ ĐIỂM ĐÃ ĐẠT (LÝ DO NÊN QUAN SÁT):"));
      whys.forEach((r) => detailHost.appendChild(el("div", "lr-meta mono pos", `• ${r}`)));
    }
    if (miss.length) {
      detailHost.appendChild(el("div", "insp-sub mono", "❌ TẠI SAO CHƯA / KHÔNG ĐẶT LỆNH:"));
      miss.forEach((r) => detailHost.appendChild(el("div", "lr-meta mono warn", `• ${viSniperCode(r)}`)));
    }
    if (selScan.ai_verdict) {
      detailHost.appendChild(
        el("div", "lr-meta mono neg", `🤖 AI Phản Biện (${selScan.ai_verdict}): ${selScan.ai_note_vi || ""}`)
      );
    }
  }
}

// ============================================================================
// QUANTUM BRAIN 3D BOTTOM HUD & 6-AGENT CHIPS
// ============================================================================
function updateKineticOverlay() {
  const pill = $("kinetic-pill");
  const big = $("kinetic-big");
  const cap = $("kinetic-cap");
  const strip = $("kinetic-agents");
  clear(strip);

  $("q-hud-regime").textContent = `Sóng: ${viRegime(getActiveRegime())}`;

  const weights = (state.learning && state.learning.agent_weights) || {};
  const deck = STRATEGIES[state.strategy].deck;

  if (deck === "sniper") {
    const sn = state.sniper;
    const sel = getSelectedSniperSignal();
    const enabled = Boolean(sn && sn.enabled);
    const scanLog = (state.sniperScanLog && state.sniperScanLog.length)
      ? state.sniperScanLog
      : (sn && Array.isArray(sn.recent_scan_log) ? sn.recent_scan_log : []);
    const curSym = state.inspector.currentSymbol || $("sniper-chart-symbol")?.value || "BTC/USDT";
    const curItem = scanLog.find((x) => x.symbol === curSym) || null;
    const curScore = Number(curItem?.best_score || 0);
    const curSetup = String(curItem?.best_setup || "").toUpperCase();
    const curObi = Number(curItem?.obi || 0);
    const shieldAllow = state.intel?.market_shield?.sniper_level === "CLEAR";

    big.textContent = sel ? `${sel.suggested_leverage}× ${sel.margin_mode || "Isolated"}` : (enabled ? "SNIPER ON" : "SNIPER OFF");
    cap.textContent = sel
      ? `${sel.symbol} · ${viSide(sel.side)} · ${sel.timeframe}`
      : `${curSym} · ${(state.inspector.currentTf || "5m").toUpperCase()} · các chiến lược`;
    pill.textContent = enabled ? "ĐANG CANH" : "CHỜ BẬT";
    pill.className = `lux-pill mono ${enabled ? "pill-pass" : "pill-warn"}`;
    [
      {
        agent_name: "SCAN",
        vote: curScore >= 50 && (curSetup.includes("SFP") || curSetup.includes("FLUSH")) ? "YES" : "CAUTION",
        reason: `${curSym}: Bài #1 SFP Quét Râu & #2 Micro Flush (${curScore.toFixed(0)}/100đ).`,
      },
      {
        agent_name: "MACRO",
        vote: curScore >= 50 && (curSetup.includes("SQUEEZE") || curSetup.includes("ORB")) ? "YES" : "CAUTION",
        reason: `${curSym}: Bài #5 Nén Squeeze & #6 Phá Biên Phiên Âu/Mỹ.`,
      },
      {
        agent_name: "BOOK",
        vote: Math.abs(curObi) >= 0.2 ? "YES" : "CAUTION",
        reason: `${curSym}: Bài #3 VWAP & OBI sổ lệnh ${curObi >= 0 ? "+" : ""}${curObi.toFixed(2)}.`,
      },
      {
        agent_name: "SKEPTIC",
        vote: shieldAllow ? "YES" : "CAUTION",
        reason: state.intel?.market_shield?.summary_line_vi || "Chưa có xác nhận tin tức.",
      },
      {
        agent_name: "SIZER",
        vote: ["LONG","SHORT"].includes(curItem?.decision_action) ? "YES" : "CAUTION",
        reason: "Kiểm tra độ sâu sổ lệnh và chi phí tham chiếu.",
      },
      {
        agent_name: "EXECUTOR",
        vote: curScore >= (state.sniper?.analysis?.threshold ?? 70) ? "YES" : "CAUTION",
        reason: "Kiểm tra giá MEXC và phí trước khi gửi. AI phản biện sau.",
      },
    ].forEach((v) => appendAgentChip(strip, v, weights));
    return;
  }

  if (deck === "arb") {
    const opp = getSelectedOpp();
    const dec = state.council && state.council.decision ? state.council.decision : null;
    if (opp) {
      big.textContent =
        state.strategy === "funding"
          ? `${opp.net_apr_pct >= 0 ? "+" : ""}${opp.net_apr_pct.toFixed(1)}%`
          : `${opp.net_spread_pct >= 0 ? "+" : ""}${opp.net_spread_pct.toFixed(2)}%`;
      cap.textContent =
        state.strategy === "funding"
          ? `LÃI NĂM · ${opp.payback_cycles.toFixed(1)} KỲ`
          : `LỆCH RÒNG · 5 SÀN`;
    } else {
      big.textContent = state.liveFeedOffline ? "OFFLINE" : "—";
      cap.textContent = state.liveFeedOffline ? "KHÓA GIẢ LẬP" : "ĐANG QUÉT";
    }

    if (dec) {
      pill.textContent = `${viVerdict(dec.verdict)} ${dec.confidence_pct}%`;
      pill.className = `lux-pill mono ${dec.verdict === "APPROVED" ? "pill-pass" : dec.verdict === "VETOED" ? "pill-veto" : "pill-warn"}`;
      (dec.votes || []).forEach((v) => appendAgentChip(strip, v, weights));
    }
    return;
  }

  const regimeObj = state.dirScan && state.dirScan.regime ? state.dirScan.regime : null;
  const btc = state.dirScan && state.dirScan.btc_context ? state.dirScan.btc_context : null;
  const kind = STRATEGIES[state.strategy].kind;
  const dc = state.dirScan && state.dirScan.directional_councils ? state.dirScan.directional_councils[kind] : null;
  const report = state.backtestReport;
  const res = report && report.results ? report.results.find((r) => r.strategy_kind === kind) : null;

  if (state.strategy === "trend") {
    big.textContent = regimeObj ? `ADX ${regimeObj.adx}` : "H1+M15";
    cap.textContent = regimeObj ? `${viBias(regimeObj.trend_bias)} · BTC z=${btc ? btc.btc_15m_zscore.toFixed(1) : "0"}` : "XU HƯỚNG";
  } else if (state.strategy === "scalp") {
    const atrRatio = regimeObj ? (regimeObj.atr_pct / 0.08).toFixed(1) : "—";
    big.textContent = `${atrRatio}× PHÍ`;
    cap.textContent = "TỐI THIỂU 5× PHÍ";
  } else {
    big.textContent = regimeObj ? `ADX ${regimeObj.adx}` : "NGANG";
    cap.textContent = regimeObj && regimeObj.adx <= 20 ? "ĐẠT ĐI NGANG" : "CHỜ ADX ≤ 20";
  }

  if (dc) {
    pill.textContent = `${viVerdict(dc.verdict)} ${dc.confidence_pct}%`;
    pill.className = `lux-pill mono ${dc.verdict === "APPROVED" ? "pill-pass" : dc.verdict === "VETOED" ? "pill-veto" : "pill-warn"}`;
    (dc.votes || []).forEach((v) => appendAgentChip(strip, v, weights));
  } else {
    pill.textContent = res ? `PF ${res.metrics.profit_factor.toFixed(2)}` : viRegime(regimeObj?.state);
    pill.className = `lux-pill mono ${res && res.metrics.net_pnl_usd >= 0 ? "pill-pass" : "pill-warn"}`;
    [
      { agent_name: "SCAN", vote: "CAUTION", reason: "Chờ nến đóng đạt chuẩn." },
      { agent_name: "MACRO", vote: btc && Math.abs(btc.btc_15m_zscore) >= 2.0 ? "CAUTION" : "YES", reason: `BTC z=${btc ? btc.btc_15m_zscore.toFixed(2) : "0"}` },
      { agent_name: "BOOK", vote: "YES", reason: "Sổ lệnh & phí đạt." },
      { agent_name: "SKEPTIC", vote: "YES", reason: "Không dính bẫy." },
      { agent_name: "SIZER", vote: "YES", reason: "Khóa 1% vốn + HWM." },
      { agent_name: "EXECUTOR", vote: "YES", reason: "Sẵn sàng." },
    ].forEach((v) => appendAgentChip(strip, v, weights));
  }
}

function appendAgentChip(strip, v, weights) {
  const cls = v.vote === "YES" ? "ag-yes" : v.vote === "VETO" ? "ag-veto" : "ag-caution";
  const w = Number(weights[v.agent_name] || 1.0);
  const chip = el("div", `ag-chip mono ${cls}`);
  chip.appendChild(el("div", "ag-chip-name", agentShort(v.agent_name)));
  chip.appendChild(el("div", "ag-chip-val", viVote(v.vote)));
  chip.appendChild(el("div", "ag-chip-wt", `${w.toFixed(2)}×`));
  chip.addEventListener("mouseenter", () => {
    state.focusedAgent = v.agent_name;
    const nodeId = v.agent_name === "FUND" || v.agent_name === "MACRO" ? "SPEC2" : v.agent_name;
    if (agentMeshEngine) {
      agentMeshEngine.selectedId = nodeId;
      agentMeshEngine.renderInspector(nodeId);
    }
  });
  chip.addEventListener("mouseleave", () => {
    state.focusedAgent = null;
  });
  strip.appendChild(chip);
}

function syncAgentMesh() {
  if (agentMeshEngine) {
    agentMeshEngine.syncInspectorAndHeader();
    if (!shouldAnimateEffects()) agentMeshEngine.drawOnce();
  }
  if (quantumEngine && !shouldAnimateEffects()) quantumEngine.drawOnce();
  if (chartAIOverlay && !shouldAnimateEffects()) chartAIOverlay.drawOnce(false);
}

// ============================================================================
// DATA FETCHING (V3.3 + PRODUCTION 2B)
// ============================================================================
async function refreshHealthAndReadiness() {
  try {
    const [health, readiness, learning, universe, macro, intel, rt] = await Promise.all([
      apiFetch("/api/health"),
      apiFetch("/api/system/readiness"),
      apiFetch("/api/learning/summary"),
      apiFetch("/api/universe"),
      apiFetch("/api/macro").catch(() => null),
      apiFetch("/api/intel/status").catch(() => null),
      apiFetch("/api/realtime/status").catch(() => null),
    ]);
    renderFeeMatrix(health);
    renderReadiness(readiness);
    renderLearningTelemetry(learning);
    renderUniverseTelemetry(universe);
    if (macro) renderMacroTelemetry(macro);
    if (intel && intel.market_shield && $("kpi-intel-shield")) {
      const ms = intel.market_shield;
      const elShield = $("kpi-intel-shield");
      elShield.textContent = ms.allow_trade ? (ms.risk_level === "CAUTION" ? "CHÚ Ý" : "SẠCH") : ms.risk_level;
      elShield.className = ms.allow_trade ? (ms.risk_level === "CAUTION" ? "warn" : "pos") : "neg";
      elShield.title = ms.summary_line_vi || "";
    }
    if (rt && $("kpi-liq-60s")) {
      $("kpi-liq-60s").textContent = fmtUsd(rt.global_60s_liq_usd || 0, 0);
    }
    syncAgentMesh();
    const modeVal = health.execution_mode === "live" ? "live" : "signal";
    $("select-mode").value = modeVal;
    updateOfflineBanner(
      Boolean(health.live_feed_offline || readiness.live_feed_offline),
      Boolean(health.radar_using_synthetic),
      (health.active_exchanges || []).length
    );
  } catch (err) {
    showToast(`Lỗi tải trạng thái: ${err.message}`);
  }
}

async function loadSettingsDrawerStatus() {
  try {
    const s = await apiFetch("/api/settings/secrets-status", { auth: true });
    if ($("set-tg-token")) {
      $("set-tg-token").value = "";
      $("set-tg-token").placeholder = s.telegram?.bot_token_masked ? `Đang lưu: ${s.telegram.bot_token_masked}` : "7123456789:AAH...";
    }
    if ($("set-tg-chat-id")) $("set-tg-chat-id").value = s.telegram?.chat_id || "";
    if ($("tg-prod-status")) {
      $("tg-prod-status").textContent = s.telegram?.configured
        ? `✅ Đang kết nối Production · Chat ID: ${s.telegram.chat_id} · Token: ${s.telegram.bot_token_masked}`
        : "Chưa kết nối — Dán Bot Token rồi bấm \"🔗 Kết Nối & Tự Lấy ID\".";
    }

    if ($("set-ai-enabled")) $("set-ai-enabled").checked = Boolean(s.ai?.enabled);
    if ($("set-ai-provider")) $("set-ai-provider").value = s.ai?.provider || "auto";
    if ($("set-ai-model")) $("set-ai-model").value = s.ai?.model || "gemini-2.5-flash";
    if ($("set-ai-keys")) $("set-ai-keys").value = "";
    const pool = s.ai?.key_pool || [];
    if ($("ai-prod-status")) {
      $("ai-prod-status").textContent = s.ai?.available
        ? `✅ AI ĐANG HOẠT ĐỘNG · ${String(s.ai.provider || "").toUpperCase()} (${s.ai.model || ""}) · ${pool.length} key đã lưu`
        : "Chưa bật AI — Dán API Key Groq (gsk_...) hoặc Gemini (AIza...) rồi bấm \"💾 Lưu & Bật AI\".";
    }
    renderAIKeyPoolBadges(pool);

    const ex = s.exchanges || {};
    const setMaskPh = (id, masked, fallback) => {
      const inp = $(id);
      if (!inp) return;
      inp.value = "";
      inp.placeholder = masked ? `Đã lưu: ${masked}` : fallback;
    };
    setMaskPh("set-mexc-key", ex.mexc?.api_key_masked, "MEXC API Key");
    setMaskPh("set-mexc-secret", ex.mexc?.api_secret_masked, "MEXC Secret");
    setMaskPh("set-bybit-key", ex.bybit?.api_key_masked, "Bybit API Key");
    setMaskPh("set-bybit-secret", ex.bybit?.api_secret_masked, "Bybit Secret");
    setMaskPh("set-binance-key", ex.binance?.api_key_masked, "Binance API Key");
    setMaskPh("set-binance-secret", ex.binance?.api_secret_masked, "Binance Secret");
    setMaskPh("set-okx-key", ex.okx?.api_key_masked, "OKX Key");
    setMaskPh("set-okx-secret", ex.okx?.api_secret_masked, "OKX Secret");
    setMaskPh("set-okx-pass", ex.okx?.passphrase_masked, "Passphrase");
  } catch (_) { }
}

function renderAIKeyPoolBadges(pool) {
  const host = $("ai-key-pool-badges");
  if (!host) return;
  clear(host);
  if (!pool || !pool.length) {
    host.appendChild(el("span", "kp-badge", "Chưa nạp API Key Groq / Gemini"));
    return;
  }
  pool.forEach((k) => {
    let cls = "kp-badge";
    let lbl = "SẴN SÀNG";
    if (k.status === "ACTIVE") { cls += " kp-active"; lbl = "ĐANG DÙNG"; }
    else if (k.status === "COOLDOWN") {
      cls += " kp-cooldown";
      const mins = Math.max(1, Math.ceil((k.cooldown_remaining_seconds || 0) / 60));
      lbl = `HẾT QUOTA · ${mins}p`;
    } else if (k.status === "ERROR") {
      cls += " kp-cooldown";
      lbl = k.last_error ? `LỖI TẠM: ${String(k.last_error).slice(0, 48)}` : "LỖI MẠNG/TIMEOUT";
    } else if (k.status === "INVALID") {
      cls += " kp-invalid";
      lbl = k.last_error ? `KEY LỖI: ${String(k.last_error).slice(0, 40)}` : "KEY LỖI";
    }
    const provTag = k.provider ? `[${String(k.provider).toUpperCase()}] ` : "";
    const badge = el("span", cls, `${provTag}#${k.index} ${k.masked} [${lbl}]`);
    if (k.last_error) badge.title = String(k.last_error);
    host.appendChild(badge);
  });
}

function updateLowGpuButtonUI() {
  const sleeping = state.lowGpuMode || state.effectsSleeping || document.hidden;
  document.documentElement.setAttribute("data-effects", sleeping ? "sleep" : "live");

  const btn = $("btn-low-gpu-mode");
  if (btn) {
    btn.textContent = state.lowGpuMode ? "❄ Khóa Nhẹ 2D" : "✨ 3D Tự Động";
    btn.classList.toggle("btn-accent", state.lowGpuMode);
  }
  const topBtn = $("btn-eco-topbar");
  if (topBtn) {
    if (state.lowGpuMode) {
      topBtn.textContent = "❄ Khóa Tắt 3D";
      topBtn.classList.add("lux-btn-eco-sleep");
    } else if (state.effectsSleeping) {
      topBtn.textContent = "❄ Ngủ 3D (0%)";
      topBtn.classList.add("lux-btn-eco-sleep");
    } else {
      topBtn.textContent = "✨ 3D Tự Động";
      topBtn.classList.remove("lux-btn-eco-sleep");
    }
  }
  if (quantumEngine) quantumEngine.syncRunState();
  if (chartAIOverlay) chartAIOverlay.syncRunState();
  if (agentMeshEngine) agentMeshEngine.syncRunState();
}

function setupAutoPresenceCooling() {
  const IDLE_SLEEP_MS = 45000;   // Không động chuột/phím 45s -> tự ngủ hiệu ứng 0 FPS
  const BLUR_SLEEP_MS = 15000;   // Sang cửa sổ app khác 15s -> tự ngủ hiệu ứng 0 FPS
  let sleepTimer = null;
  let lastWakeTrackMs = 0;

  const scheduleSleep = (delayMs) => {
    if (sleepTimer) clearTimeout(sleepTimer);
    if (state.lowGpuMode || document.hidden) return;
    sleepTimer = setTimeout(() => {
      if (!state.effectsSleeping) {
        state.effectsSleeping = true;
        updateLowGpuButtonUI();
      }
    }, delayMs);
  };

  const wakeNow = () => {
    const now = Date.now();
    if (now - lastWakeTrackMs < 400 && !state.effectsSleeping) return;
    lastWakeTrackMs = now;
    state.lastUserActivityAt = now;
    if (state.effectsSleeping) {
      state.effectsSleeping = false;
      updateLowGpuButtonUI();
    }
    scheduleSleep(state.windowFocused ? IDLE_SLEEP_MS : BLUR_SLEEP_MS);
  };

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (sleepTimer) clearTimeout(sleepTimer);
      state.effectsSleeping = true;
      updateLowGpuButtonUI();
    } else {
      state.windowFocused = true;
      wakeNow();
    }
  });

  window.addEventListener("blur", () => {
    state.windowFocused = false;
    scheduleSleep(BLUR_SLEEP_MS);
  });

  window.addEventListener("focus", () => {
    state.windowFocused = true;
    wakeNow();
  });

  ["pointermove", "mousedown", "keydown", "wheel", "touchstart"].forEach((evt) => {
    window.addEventListener(evt, wakeNow, { passive: true });
  });

  scheduleSleep(IDLE_SLEEP_MS);
}

function getCurrentFocusExchange() {
  const deck = STRATEGIES[state.strategy].deck;
  if (deck === "dir") return $("dir-exchange")?.value || "mexc";
  if (deck === "sniper") return "mexc";
  const opp = getSelectedOpp();
  return (opp && opp.short_leg && opp.short_leg.exchange) || "mexc";
}

function _tfToSeconds(tf) {
  const s = String(tf || "15m").toLowerCase();
  if (s === "1m") return 60;
  if (s === "3m") return 180;
  if (s === "5m") return 300;
  if (s === "15m") return 900;
  if (s === "30m") return 1800;
  if (s === "1h") return 3600;
  if (s === "4h") return 14400;
  return 900;
}

function applyLiveTickToChart(prices, sourceTag = "LIVE") {
  if (!prices || state.replay.active) return;
  const focusSym = getCurrentFocusSymbol();
  const livePx = Number(prices[focusSym] || 0);
  if (!(livePx > 0)) return;

  state.lastLiveTickAt = Date.now();
  state.lastTickPrice = livePx;

  if (!state.candlesData || !Array.isArray(state.candlesData.candles) || !state.candlesData.candles.length) return;
  if (STRATEGIES[state.strategy].deck === "arb" && state.arbChartMode === "payoff") return;
  if (STRATEGIES[state.strategy].deck === "dir" && state.dirChartMode === "equity") return;

  const arr = state.candlesData.candles;
  const tfSec = _tfToSeconds(state.candlesData.timeframe);
  const nowBucket = Math.floor(Date.now() / 1000 / tfSec) * tfSec;
  let bar = arr[arr.length - 1];

  // Auto-open a brand new live candle when wall-clock crosses into the next timeframe bar!
  if (nowBucket > Number(bar.time)) {
    bar = {
      time: nowBucket,
      open: Number(bar.close),
      high: Math.max(Number(bar.close), livePx),
      low: Math.min(Number(bar.close), livePx),
      close: livePx,
      volume: null,
    };
    arr.push(bar);
    if (arr.length > 400) arr.shift();
  } else {
    bar.close = livePx;
    if (livePx > Number(bar.high)) bar.high = livePx;
    if (livePx < Number(bar.low)) bar.low = livePx;
  }
  state.candlesData.last_price = livePx;

  if (state.tvCandleSeries && typeof state.tvCandleSeries.update === "function") {
    state.tvCandleSeries.update(bar);
  } else if (chartAIOverlay && $("fallback-candle-canvas")) {
    chartAIOverlay.drawFallbackCandles(arr);
  }
}

function startLiveCandleHeartbeat() {
  // 1. Sub-second Vietnam clock + 2-second direct exchange ticker fallback when WS hasn't ticked current pair
  setInterval(async () => {
    if ($("kpi-live-clock")) $("kpi-live-clock").textContent = fmtVnClock();
    if (document.hidden || state.replay.active || state.liveTickInFlight) return;
    if (Date.now() - state.lastLiveTickAt < 2200) return;

    const sym = getCurrentFocusSymbol();
    const ex = getCurrentFocusExchange();
    if (!sym) return;
    state.liveTickInFlight = true;
    try {
      const tick = await apiFetch(
        `/api/market/live-tick?exchange=${encodeURIComponent(ex)}&symbol=${encodeURIComponent(sym)}`
      );
      if (tick && Number(tick.price) > 0) {
        applyLiveTickToChart({ [sym]: Number(tick.price) }, ex.toUpperCase());
      }
      if (tick && tick.global_60s_liq_usd != null && $("kpi-liq-60s")) {
        $("kpi-liq-60s").textContent = fmtUsd(Number(tick.global_60s_liq_usd || 0), 0);
      }
    } catch (_) {
    } finally {
      state.liveTickInFlight = false;
    }
  }, 2000);

  // 2. Periodic 60-second full OHLCV sync so closed bar wicks/volumes stay 100% identical to exchange
  setInterval(() => {
    if (document.hidden || state.replay.active) return;
    if (STRATEGIES[state.strategy].deck === "arb" && state.arbChartMode === "payoff") return;
    if (STRATEGIES[state.strategy].deck === "dir" && state.dirChartMode === "equity") return;
    const sym = getCurrentFocusSymbol();
    const ex = getCurrentFocusExchange();
    const tf = (state.candlesData && state.candlesData.timeframe) || STRATEGIES[state.strategy].timeframe || "15m";
    loadCandlesIntoMainChart(ex, sym, tf, true);
  }, 60000);
}

async function refreshLearningSummary() {
  try {
    const lrn = await apiFetch("/api/learning/summary");
    renderLearningTelemetry(lrn);
    updateKineticOverlay();
    syncAgentMesh();
  } catch (_) { }
}

const SNIPER_JOURNAL_CACHE_KEY = "tpm_sniper_journal_5d_v88";

function loadCachedSniperJournal5d() {
  try {
    const raw = localStorage.getItem(SNIPER_JOURNAL_CACHE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    const cutoffMs = Date.now() - 5 * 24 * 3600 * 1000;
    return parsed.filter((s) => {
      if (!s || !s.signal_id || !["8.8","9.0","10.0","10.1"].includes(s.strategy_version)) return false;
      const t = s.created_at ? Date.parse(s.created_at) : Date.now();
      return !Number.isFinite(t) || t >= cutoffMs;
    });
  } catch (_) {
    return [];
  }
}

function saveCachedSniperJournal5d(signals) {
  try {
    if (!Array.isArray(signals)) return;
    const cutoffMs = Date.now() - 5 * 24 * 3600 * 1000;
    const cleaned = signals
      .filter((s) => {
        if (!s || !s.signal_id || !["8.8","9.0","10.0","10.1"].includes(s.strategy_version)) return false;
        const t = s.created_at ? Date.parse(s.created_at) : Date.now();
        return !Number.isFinite(t) || t >= cutoffMs;
      })
      .slice(0, 200);
    localStorage.setItem(SNIPER_JOURNAL_CACHE_KEY, JSON.stringify(cleaned));
  } catch (_) { }
}

async function refreshSniperStatus(retryAttempt = 0) {
  try {
    const sn = await apiFetch("/api/sniper/latest");
    if (sn && Array.isArray(sn.signals)) {
      if (sn.signals.length > 0) {
        saveCachedSniperJournal5d(sn.signals);
      } else {
        // If server restarted with empty DB (e.g. fresh install) keep empty; never silently erase if API failed
        saveCachedSniperJournal5d([]);
      }
      state.sniper = sn;
    } else if (sn) {
      state.sniper = sn;
    }
    renderSniperAutonomousStatus(state.sniper);
    if (state.strategy === "sniper") {
      renderSniperDeck();
      updateKineticOverlay();
    }
  } catch (_) {
    // Never wipe existing 5-day journal on transient reload/network error; auto-retry cleanly
    if (!state.sniper) {
      const cached = loadCachedSniperJournal5d();
      if (cached.length) {
        state.sniper = { enabled: false, cached: true, signals: cached, symbols: [], recent_scan_log: [] };
        if (state.strategy === "sniper") renderSniperDeck();
      }
    }
    if (retryAttempt < 2) {
      setTimeout(() => refreshSniperStatus(retryAttempt + 1), retryAttempt === 0 ? 1500 : 4000);
    }
  }
}

function renderAIPulse(pulse) {
  if (!pulse) return;
  state.aiPulse = pulse;
  const stanceEl = $("ai-pulse-stance");
  const timeEl = $("ai-pulse-time");
  const sumEl = $("ai-pulse-summary");
  const watchHost = $("ai-pulse-watch");

  const stance = String(pulse.stance || "ĐỨNG NGOÀI").toUpperCase();
  if (stanceEl) {
    stanceEl.textContent = stance;
    const cls =
      stance === "CANH MUA"
        ? "pill-pass"
        : stance === "CANH BÁN"
          ? "pill-veto"
          : stance === "PHÒNG THỦ"
            ? "pill-warn"
            : "";
    stanceEl.className = `lux-pill ${cls}`.trim();
  }
  if (timeEl) {
    const srcTag = pulse.source === "ai_llm" ? "AI" : "Quant";
    timeEl.textContent = pulse.checked_at ? `${srcTag} · ${fmtVnClock(pulse.checked_at)}` : `${srcTag} · chờ 10p`;
  }
  if (sumEl) {
    const riskTxt = pulse.risk_note_vi ? ` · ⚠ ${pulse.risk_note_vi}` : "";
    sumEl.textContent = `${pulse.summary_vi || "Đang quan sát thị trường."}${riskTxt}`;
  }
  if (watchHost) {
    clear(watchHost);
    const watches = Array.isArray(pulse.watch_symbols) ? pulse.watch_symbols : [];
    watches.slice(0, 3).forEach((w) => {
      const sym = String(w.symbol || "").toUpperCase();
      if (!sym) return;
      const chip = el("button", "sniper-sym-chip", `🎯 ${sym.replace("/USDT", "")} · ${w.bias || "SOI"}`);
      chip.type = "button";
      chip.title = w.trigger_vi || sym;
      chip.addEventListener("click", async () => {
        pauseInspectorTemporarily(30000);
        addCustomSymbolToDropdowns(sym);
        state.selectedSniperId = null;
        state.selectedScanSymbol = sym;
        state.inspector.currentSymbol = sym;
        if ($("sniper-chart-symbol")) $("sniper-chart-symbol").value = sym;
        const tf = $("sniper-chart-tf")?.value || "5m";
        $("strat-focus-chip").textContent = `${sym} · Phí theo cấu hình · ${tf.toUpperCase()}`;
        await loadCandlesIntoMainChart("mexc", sym, tf, true);
        renderSniperDeck();
      });
      watchHost.appendChild(chip);
    });
  }
}

async function refreshAIPulse() {
  try {
    const res = await apiFetch("/api/ai/pulse");
    if (res && res.pulse) renderAIPulse(res.pulse);
  } catch (_) { }
}

async function triggerAIPulseNow() {
  const btn = $("btn-ai-pulse-now");
  if (btn) {
    btn.disabled = true;
    btn.textContent = "Đang hỏi...";
  }
  try {
    const res = await apiFetch("/api/ai/pulse/run", { method: "POST", auth: true });
    if (res && res.pulse) {
      renderAIPulse(res.pulse);
      if (res.throttled) {
        showToast(res.message || "Chờ 15 giây giữa 2 lần gọi AI.");
      } else {
        showToast(
          res.pulse.source === "ai_llm"
            ? `🧠 AI vừa check xong: ${res.pulse.stance}`
            : `📊 Chưa bật/hết key AI — đã cập nhật nhận định Quant cục bộ (${res.pulse.stance}).`
        );
      }
    }
  } catch (err) {
    showToast(`Lỗi AI Check 10p: ${err.message}`);
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = "Check Ngay";
    }
  }
}

async function refreshPositionsAndRisk() {
  try {
    const [riskData, posData, ordData] = await Promise.all([
      apiFetch("/api/risk"),
      apiFetch("/api/paper/positions"),
      apiFetch("/api/paper/orders?open_only=true").catch(() => ({ orders: [] })),
    ]);
    renderRiskTelemetry(riskData.state, riskData.limits);
    state.positions = posData.positions || [];
    state.pendingOrders = ordData.orders || [];
    renderInlinePositions();
  } catch (_) { }
}

async function refreshRadar(forceRefresh = false) {
  try {
    const data = await apiFetch(
      `/api/radar?notional_usd=${state.selectedNotional}&prefer_live=true&refresh=${forceRefresh}`
    );
    state.opportunities = data.opportunities || [];
    updateOfflineBanner(Boolean(data.live_feed_offline), Boolean(data.is_synthetic), (state.health?.active_exchanges || []).length || 5);
    const sel = getSelectedOpp();
    if (sel) state.selectedOppId = sel.opportunity_id;
    if (STRATEGIES[state.strategy].deck === "arb") {
      renderArbDeck();
      await loadCouncilAndChartForSelectedOpp();
    }
  } catch (err) {
    showToast(`Lỗi quét sàn: ${err.message}`);
  }
}

async function loadCouncilAndChartForSelectedOpp() {
  const opp = getSelectedOpp();
  if (!opp) {
    updateKineticOverlay();
    return;
  }
  try {
    const c = await apiFetch(`/api/council?opportunity_id=${encodeURIComponent(opp.opportunity_id)}`);
    state.council = c;
    renderMiniOrderbook(c.orderbook_depth);
    updateKineticOverlay();
    syncAgentMesh();
  } catch (_) { }

  if (state.arbChartMode === "payoff") {
    $("main-tv-chart").classList.add("hidden");
    if ($("fallback-candle-canvas")) $("fallback-candle-canvas").classList.add("hidden");
    $("payoff-canvas").classList.remove("hidden");
    drawPayoffProjection(opp);
  } else {
    await loadCandlesIntoMainChart(opp.short_leg.exchange, opp.symbol, "15m", true);
  }
}

async function loadDirectionalView() {
  const sym = $("dir-symbol").value;
  const ex = $("dir-exchange").value;
  const preferLive = true;
  const meta = STRATEGIES[state.strategy];
  const chartTf = $("dir-tf")?.value || meta.timeframe;

  try {
    const [scan] = await Promise.all([
      apiFetch(`/api/signals/scan-directional?exchange=${encodeURIComponent(ex)}&symbol=${encodeURIComponent(sym)}&prefer_live=${preferLive}`),
      state.dirChartMode === "candles"
        ? loadCandlesIntoMainChart(ex, sym, chartTf, preferLive)
        : Promise.resolve(),
    ]);
    state.dirScan = scan;
    if (scan && scan.btc_context && state.learning) {
      state.learning.btc_context = scan.btc_context;
      renderLearningTelemetry(state.learning);
    }
    if (state.dirChartMode === "equity" && state.backtestReport) {
      const res = state.backtestReport.results.find((r) => r.strategy_kind === meta.kind);
      renderEquityCurveOnMainChart(res);
    }
    renderDirectionalDeck();
    updateKineticOverlay();
    syncAgentMesh();
  } catch (err) {
    showToast(`Lỗi quét ${sym}: ${err.message}`);
  }
}

async function runBacktestComparison() {
  const btn = $("btn-run-backtest");
  btn.disabled = true;
  btn.textContent = "Đang chạy...";
  try {
    const report = await apiFetch("/api/backtest/compare", {
      method: "POST",
      body: JSON.stringify({
        exchange: $("dir-exchange").value,
        symbol: $("dir-symbol").value,
        initial_capital_usd: 10000,
        prefer_live_data: true,
        include_ai_review: false,
      }),
    });
    state.backtestReport = report;
    renderDirectionalDeck();
    updateKineticOverlay();
    showToast("Kiểm thử hoàn tất.");
  } catch (err) {
    showToast(`Lỗi kiểm thử: ${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "Kiểm Thử";
  }
}

async function dispatchDirectional(strategyKind, executePaper) {
  try {
    const res = await apiFetch("/api/signals/dispatch-directional", {
      method: "POST",
      auth: true,
      body: JSON.stringify({
        exchange: $("dir-exchange").value,
        symbol: $("dir-symbol").value,
        strategy_kind: strategyKind,
        execute_paper: executePaper,
        broadcast_telegram: true,
        prefer_live_data: true,
      }),
    });
    if (agentMeshEngine) agentMeshEngine.triggerTracePulse();
    pulsePanels(
      executePaper ? "trade" : "telegram",
      executePaper ? `⚡ KHỚP ${$("dir-symbol").value}` : `✈ TELE ${$("dir-symbol").value}`
    );
    showToast(`Đã xử lý: ${res.status}`);
    await Promise.all([refreshPositionsAndRisk(), refreshLearningSummary()]);
  } catch (err) {
    showToast(`Lỗi: ${err.message}`);
  }
}

async function triggerSniperScanNow() {
  try {
    const shouldDispatch = state.sniper?.enabled !== false;
    const res = await apiFetch(`/api/sniper/scan?prefer_live=true&dispatch_telegram=${shouldDispatch}`, {
      method: "POST",
      auth: true,
    });
    await refreshSniperStatus();
    pulsePanels("scan", `⚡ SNIPER (${res.scanned_count || 0} KÈO)`);
    showToast(`Đã quét Sniper 10.1 M1–M5: tìm thấy ${res.scanned_count || 0} kèo đủ điểm.`);
  } catch (err) {
    showToast(`Lỗi quét Sniper: ${err.message}`);
  }
}

async function refreshDbStats() {
  try {
    const data = await apiFetch("/api/system/db-stats");
    const st = data && data.stats ? data.stats : null;
    const host = $("db-curation-stat");
    if (host && st) {
      host.textContent =
        `DB: ${st.db_size_kb} KB · Mẫu AI học: ${st.trade_telemetry_total} (Live: ${st.trade_telemetry_live}) · ` +
        `L2: ${st.l2_snapshots} · Log: ${st.audit_logs} · Tự dọn rác mỗi 6h (giữ 100% mẫu hay)`;
    }
  } catch (_) { }
}

async function refreshAuditLogs() {
  try {
    const data = await apiFetch("/api/audit?limit=30");
    const host = $("audit-feed");
    clear(host);
    (data.logs || []).forEach((log) => {
      const ts = log.timestamp ? fmtVnClock(log.timestamp) : "";
      host.appendChild(el("div", "audit-item", `[${ts}] ${log.message}`));
    });
  } catch (_) { }
}

// ============================================================================
// EVENTS & BOOTSTRAP
// ============================================================================
function setDrawerOpen(open) {
  $("drawer-backdrop").classList.toggle("hidden", !open);
  $("setup-drawer").classList.toggle("hidden", !open);
  if (open) {
    refreshHealthAndReadiness();
    loadSettingsDrawerStatus();
    refreshAuditLogs();
  }
}

function toggleTheme() {
  state.theme = state.theme === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", state.theme);
  $("btn-theme-toggle").textContent =
    state.theme === "dark" ? "☀ Nền Trắng" : "✦ Nền Tối 3D";
  applyChartTheme();
  if (quantumEngine) { quantumEngine.invalidatePalette(); quantumEngine.drawOnce(); }
  if (agentMeshEngine) { agentMeshEngine.invalidatePalette(); agentMeshEngine.drawOnce(); }
  if (chartAIOverlay) { chartAIOverlay.invalidatePalette(); chartAIOverlay.drawOnce(shouldAnimateEffects()); }
  if (state.candlesData && !window.LightweightCharts && chartAIOverlay) {
    chartAIOverlay.drawFallbackCandles(state.candlesData.candles || []);
  }
  if (STRATEGIES[state.strategy].deck === "arb" && state.arbChartMode === "payoff") {
    drawPayoffProjection(getSelectedOpp());
  }
  if (state.reportModal.open && state.reportModal.data) {
    drawReportEquityCurve(state.reportModal.data.equity_curve || []);
  }
}

function connectWebSocket() {
  try {
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/live`);
    state.ws = ws;
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.risk) renderRiskTelemetry(msg.risk);
        if (msg.type === "tick_batch") {
          if ($("kpi-live-clock")) $("kpi-live-clock").textContent = fmtVnClock(msg.timestamp);
          if ($("kpi-liq-60s") && msg.global_60s_liq_usd != null) {
            const liq = Number(msg.global_60s_liq_usd || 0);
            $("kpi-liq-60s").textContent = fmtUsd(liq, 0);
            $("kpi-liq-60s").className = liq >= 500000 ? "neg" : liq >= 100000 ? "warn" : "";
          }
          // Consistency guard: only apply Binance/Bybit WS ticks directly onto chart when exchange matches
          // (MEXC charts stay 100% pure MEXC via /api/market/live-tick, preventing cross-exchange price jitter!)
          const focusEx = getCurrentFocusExchange();
          if (msg.ticker_exchange && focusEx === String(msg.ticker_exchange).toLowerCase()) {
            applyLiveTickToChart(msg.prices, `${focusEx.toUpperCase()} WS`);
          }
          // Live-update Dedicated Signal Modal price/candle when MEXC REST hasn't ticked in the last 2.5s
          const sm = state.signalModal;
          if (sm.open && sm.sig && msg.prices && Number(msg.prices[sm.sig.symbol] || 0) > 0) {
            if (Date.now() - Number(sm.lastMexcTickAt || 0) > 2500) {
              applyLivePriceToDedicatedModal(Number(msg.prices[sm.sig.symbol]), `${String(msg.ticker_exchange || "WS").toUpperCase()} WS`);
            }
          }
          return;
        }
        if (msg.type === "sniper_scan_progress") {
          // Feed real scan result into the sequential Inspector queue (in-RAM only, 0 DB bloat, zero 1s chart flicker)
          state.sniperScanLog = [
            msg,
            ...(state.sniperScanLog || []).filter((x) => x.symbol !== msg.symbol),
          ].slice(0, 24);
          enqueueScanForInspector(msg);
          if ($("sniper-last-scan") && msg.timestamp) {
            $("sniper-last-scan").textContent = `${fmtVnClock(msg.timestamp)} VN`;
          }
          if (state.strategy === "sniper" && !state.inspector.busy) {
            renderSniperDeck();
          }
          return;
        }
        if (msg.type === "sniper_update") {
          if (msg.signal_id && msg.signal_id === state.signalModal.sig?.signal_id) refreshModalSignal();
          refreshSniperStatus();
          if (state.reportModal.open && Number(msg.reconciled_count || 0) > 0) {
            loadWinrateReport(state.reportModal.days);
          }
          if (!state.replay.active && msg.latest_signal) {
            // Immediate priority interrupt whenever a real A+ signal fires!
            interruptInspectorForAPlus(msg.latest_signal);
          }
          return;
        }
        if (msg.type === "ai_pulse_update" && msg.pulse) {
          renderAIPulse(msg.pulse);
          // Prioritize AI-flagged watch_symbols to front of the Autonomous Inspector queue
          const watches = Array.isArray(msg.pulse.watch_symbols) ? msg.pulse.watch_symbols : [];
          for (let i = watches.length - 1; i >= 0; i -= 1) {
            const sym = watches[i] && watches[i].symbol;
            if (!sym) continue;
            const cached = (state.sniperScanLog || []).find((x) => x.symbol === sym) || {
              symbol: sym,
              exchange: "mexc",
              best_score: 55,
              best_tf: "5m",
              obi: 0,
            };
            enqueueScanForInspector({ ...cached, best_score: Math.max(55, Number(cached.best_score || 0)) });
          }
          return;
        }
        if (msg.type === "radar_update") {
          updateOfflineBanner(Boolean(msg.live_feed_offline), Boolean(msg.is_synthetic), (state.health?.active_exchanges || []).length || 5);
          if (!state.replay.active && !state.inspector.busy) {
            const deck = STRATEGIES[state.strategy].deck;
            if (deck === "arb") refreshRadar(false);
            else if (deck === "dir") loadDirectionalView();
            else if (deck === "sniper") {
              refreshSniperStatus();
              const sym = $("sniper-chart-symbol")?.value || "BTC/USDT";
              const tf = $("sniper-chart-tf")?.value || "5m";
              loadCandlesIntoMainChart("mexc", sym, tf, true);
            }
          }
          refreshPositionsAndRisk();
          refreshLearningSummary();
        }
      } catch (_) { }
    };
    ws.onclose = () => setTimeout(connectWebSocket, 5000);
  } catch (_) { }
}

function bindEvents() {
  document.querySelectorAll(".deck-btn").forEach((btn) => {
    btn.addEventListener("click", () => switchStrategy(btn.dataset.strat));
  });

  $("btn-theme-toggle").addEventListener("click", toggleTheme);

  $("btn-eco-topbar")?.addEventListener("click", () => {
    state.lowGpuMode = !state.lowGpuMode;
    state.effectsSleeping = false;
    localStorage.setItem("tpm_low_gpu", state.lowGpuMode ? "1" : "0");
    updateLowGpuButtonUI();
    showToast(
      state.lowGpuMode
        ? "❄ Đã khóa tắt hoàn toàn hiệu ứng (0 FPS) — máy chạy mát tuyệt đối!"
        : "✨ Đã bật 3D Tự Động (đẹp khi xem · tự ngủ 0 FPS khi không xem)."
    );
  });

  $("btn-mesh-toggle").addEventListener("click", () => {
    const body = $("ai-mesh-body");
    const collapsed = body.classList.toggle("hidden");
    $("btn-mesh-toggle").textContent = collapsed ? "Mở rộng" : "Thu gọn";
    if (agentMeshEngine) {
      if (!collapsed) agentMeshEngine.resize();
      agentMeshEngine.syncRunState();
    }
  });

  $("btn-retry-live-feed").addEventListener("click", async () => {
    showToast("Đang kết nối lại 5 sàn thật...");
    await Promise.all([refreshRadar(true), refreshHealthAndReadiness()]);
  });

  $("btn-mesh-pulse").addEventListener("click", async () => {
    if (agentMeshEngine) agentMeshEngine.triggerTracePulse();
    pulsePanels("scan", "⚡ QUÉT 8 NÚT AI");
    if (STRATEGIES[state.strategy].deck === "arb") await refreshRadar(true);
    else if (STRATEGIES[state.strategy].deck === "dir") await loadDirectionalView();
    else await triggerSniperScanNow();
    syncAgentMesh();
  });

  $("btn-open-drawer").addEventListener("click", () => setDrawerOpen(true));
  $("btn-close-drawer").addEventListener("click", () => setDrawerOpen(false));
  $("drawer-backdrop").addEventListener("click", () => setDrawerOpen(false));
  document.querySelectorAll("[data-open-setup]").forEach((b) => {
    b.addEventListener("click", () => setDrawerOpen(true));
  });

  document.querySelectorAll(".cm-btn[data-cmode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".cm-btn[data-cmode]").forEach((b) => b.classList.toggle("active", b === btn));
      state.arbChartMode = btn.dataset.cmode;
      loadCouncilAndChartForSelectedOpp();
    });
  });
  $("btn-ai-overlay-toggle").addEventListener("click", () => {
    state.aiOverlayEnabled = !state.aiOverlayEnabled;
    $("btn-ai-overlay-toggle").classList.toggle("active", state.aiOverlayEnabled);
  });
  $("btn-replay-toggle").addEventListener("click", () => {
    if (state.replay.active) exitReplayMode();
    else runAutoBotHistoricalReplay();
  });
  $("btn-dir-replay-toggle").addEventListener("click", () => {
    if (state.replay.active) exitReplayMode();
    else runAutoBotHistoricalReplay();
  });
  $("btn-replay-auto").addEventListener("click", runAutoBotHistoricalReplay);
  $("replay-days")?.addEventListener("change", () => {
    if (state.replay.active && state.replay.autoBotMode) runAutoBotHistoricalReplay();
  });
  $("btn-replay-play").addEventListener("click", () => {
    if (!state.replay.active) { enterReplayMode(); return; }
    if (state.replay.playing) stopReplayTimer();
    else startReplayPlayback();
  });
  $("btn-replay-step").addEventListener("click", () => stepReplayForward(true));
  $("btn-replay-speed").addEventListener("click", () => {
    state.replay.paceMs = state.replay.paceMs === 900 ? 2000 : state.replay.paceMs === 2000 ? 350 : 900;
    $("btn-replay-speed").textContent = _replayPaceLabel(state.replay.paceMs);
    if (state.replay.playing) startReplayPlayback();
  });
  $("btn-replay-fee")?.addEventListener("click", () => {
    state.replay.zeroFeeWeb = !state.replay.zeroFeeWeb;
    $("btn-replay-fee").textContent = state.replay.zeroFeeWeb ? "Web 0%" : "Phí API";
    $("btn-replay-fee").classList.toggle("active", state.replay.zeroFeeWeb);
    if (state.replay.active && state.replay.autoBotMode) runAutoBotHistoricalReplay();
  });
  $("btn-replay-exit").addEventListener("click", exitReplayMode);

  // Positions Tabs & Search (100% Autonomous Monitoring — Zero Manual Trade Forms)
  $("btn-tab-pos").addEventListener("click", () => setPositionsTab("open"));
  $("btn-tab-lim").addEventListener("click", () => setPositionsTab("pending"));
  $("radar-search").addEventListener("input", () => renderArbDeck());

  $("btn-close-all-inline").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/paper/close-all", { method: "POST", auth: true });
      if (res.risk) renderRiskTelemetry(res.risk);
      showToast(`Đã đóng ${res.closed_count} lệnh.`);
      await Promise.all([refreshPositionsAndRisk(), refreshLearningSummary()]);
    } catch (err) {
      showToast(`Lỗi: ${err.message}`);
    }
  });

  document.querySelectorAll(".dm-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll(".dm-btn").forEach((b) => b.classList.toggle("active", b === btn));
      state.dirChartMode = btn.dataset.dmode;
      if (state.dirChartMode === "equity") {
        const res = state.backtestReport?.results?.find((r) => r.strategy_kind === STRATEGIES[state.strategy].kind);
        renderEquityCurveOnMainChart(res);
      } else {
        loadDirectionalView();
      }
    });
  });
  $("btn-show-equity-toggle").addEventListener("click", () => {
    const targetBtn = document.querySelector(`.dm-btn[data-dmode="${state.dirChartMode === "equity" ? "candles" : "equity"}"]`);
    if (targetBtn) targetBtn.click();
  });
  $("dir-exchange").addEventListener("change", () => {
    pauseInspectorTemporarily(30000);
    loadDirectionalView();
  });
  $("dir-symbol").addEventListener("change", () => {
    pauseInspectorTemporarily(30000);
    loadDirectionalView();
  });
  $("dir-tf")?.addEventListener("change", () => {
    pauseInspectorTemporarily(30000);
    loadDirectionalView();
  });
  $("btn-run-backtest").addEventListener("click", () => runBacktestComparison());

  // Autonomous Live Inspector & Real Chart Indicators Toggle (all 6 tabs — default ON)
  $("btn-indicators-toggle")?.addEventListener("click", () => {
    state.showIndicators = !state.showIndicators;
    localStorage.setItem("tpm_show_ind", state.showIndicators ? "1" : "0");
    $("btn-indicators-toggle").classList.toggle("active", state.showIndicators);
    const indData =
      state.candlesData?.indicators ||
      (state.showIndicators ? computeLocalIndicatorsFromCandles(state.candlesData?.candles || []) : null);
    applyChartIndicators(indData, state.showIndicators);
    showToast(
      state.showIndicators
        ? "Đã BẬT lớp chỉ báo thật (VWAP · EMA9 · EMA21 · Bollinger · PDH/PDL)."
        : "Đã TẮT đường chỉ báo — hiển thị nến trơn siêu nhẹ."
    );
  });
  if ($("btn-indicators-toggle")) {
    $("btn-indicators-toggle").classList.toggle("active", state.showIndicators);
  }
  $("btn-orderflow-toggle")?.addEventListener("click", () => {
    state.showOrderflow = !state.showOrderflow;
    localStorage.setItem("tpm_show_of", state.showOrderflow ? "1" : "0");
    syncOrderflowStripVisibility();
    showToast(state.showOrderflow ? "Đã bật bảng Dòng Lệnh Trực Tiếp (CVD · L2 · Cá Mập)" : "Đã thu gọn bảng Dòng Lệnh");
  });
  $("btn-of-tape-scope")?.addEventListener("click", () => {
    state.orderflowTapeScope = state.orderflowTapeScope === "symbol" ? "all" : "symbol";
    localStorage.setItem("tpm_of_scope", state.orderflowTapeScope);
    if (state.orderflowTapeHistory) refreshOrderflowHistory();
    else if (state.latestOrderflow) renderOrderflowStrip(state.latestOrderflow);
  });
  $("btn-of-tape-history")?.addEventListener("click", () => {
    state.orderflowTapeHistory = !state.orderflowTapeHistory;
    if (state.orderflowTapeHistory) {
      refreshOrderflowHistory();
      showToast("Đang mở lịch sử Sweep & thanh lý 24 giờ");
    } else if (state.latestOrderflow) {
      renderOrderflowStrip(state.latestOrderflow);
    }
  });
  $("btn-bot-inspector")?.addEventListener("click", () => {
    const ins = state.inspector;
    ins.enabled = !ins.enabled;
    ins.pauseUntil = 0;
    ins.runToken += 1;
    updateBotInspectorBtnUI();
    if (ins.enabled) {
      showToast("Đã BẬT: Bot tự chủ soi xong từng cặp (3 bước) mới chuyển cặp tiếp theo.");
      scheduleNextInspector(350);
    } else {
      showToast("Đã TẠM DỪNG tự chuyển cặp: giữ yên biểu đồ hiện tại.");
    }
    if (state.strategy === "sniper") renderSniperDeck();
  });

  // Tab 06 Autonomous M1-M5 Sniper Monitoring Controls
  $("sniper-chart-symbol").addEventListener("change", async () => {
    pauseInspectorTemporarily(30000);
    const sym = $("sniper-chart-symbol").value;
    state.selectedSniperId = null;
    state.selectedScanSymbol = sym;
    state.inspector.currentSymbol = sym;
    const tf = $("sniper-chart-tf").value;
    $("strat-focus-chip").textContent = `${sym} · Phí theo cấu hình · ${tf.toUpperCase()}`;
    await loadCandlesIntoMainChart("mexc", sym, tf, true);
    renderSniperDeck();
  });
  $("sniper-chart-tf").addEventListener("change", async () => {
    pauseInspectorTemporarily(30000);
    const sym = $("sniper-chart-symbol").value;
    const tf = $("sniper-chart-tf").value;
    $("strat-focus-chip").textContent = `${sym} · Phí theo cấu hình · ${tf.toUpperCase()}`;
    await loadCandlesIntoMainChart("mexc", sym, tf, true);
  });
  $("btn-ai-pulse-now")?.addEventListener("click", () => triggerAIPulseNow());
  $("v88-settings")?.addEventListener("toggle", async event => {
    if (!event.currentTarget.open) return;
    const button = $("v88-save");
    button.disabled = true;
    try {
      const { sniper } = await apiFetch("/api/settings/secrets-status", {auth:true});
      $("v9-default-taker").value = sniper.default_taker_bps;
      $("v88-fees").value = Object.entries(sniper.web_fees_bps).map(([k,v]) => k + " = " + v).join("\n");
      $("v88-risk").value = sniper.risk_usd;
      $("v88-threshold").value = sniper.telegram_min_score;
      button.disabled = false;
    } catch (err) { $("v88-config-note").textContent = err.message; }
  });
  $("v88-save")?.addEventListener("click", async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const fees = {};
      for (const line of $("v88-fees").value.split("\n")) {
        if (!line.trim()) continue;
        const pair = /^([A-Z0-9]+\/USDT)\s*=\s*(\d+(?:[.,]\d+)?)$/.exec(line.trim().toUpperCase());
        if (!pair || pair[1] in fees) throw new Error("Kiểm tra lại dòng " + line);
        fees[pair[1]] = Number(pair[2].replace(",","."));
      }
      const defaultFee = $("v9-default-taker").valueAsNumber;
      if (!(defaultFee > 0 && defaultFee < 100)) throw new Error("Phí mặc định phải lớn hơn 0 và dưới 100 bps.");
      const risk = $("v88-risk").valueAsNumber;
      const threshold = $("v88-threshold").valueAsNumber;
      if (!Number.isFinite(risk) || !Number.isFinite(threshold)) throw new Error("Điền đủ rủi ro và ngưỡng điểm.");
      await apiFetch("/api/settings/update", {auth:true,method:"POST",body:JSON.stringify({
        sniper_web_fees_bps:fees, sniper_default_taker_bps:defaultFee, sniper_risk_usd:risk, sniper_telegram_min_score:threshold
      })});
      $("v88-config-note").textContent = "Đã lưu. Áp dụng từ lần quét kế tiếp.";
      await refreshSniperStatus();
    } catch (err) { $("v88-config-note").textContent = err.message; }
    finally { button.disabled = false; }
  });
  let refreshingAnalysis = false;
  setInterval(async () => {
    if (document.hidden || state.strategy !== "sniper" || refreshingAnalysis || !state.sniper) return;
    refreshingAnalysis = true;
    try {
      const analysis = await apiFetch("/api/sniper/analysis");
      state.sniper.analysis = analysis;
      renderSniperAnalysis(analysis);
    } catch {
      $("sniper-news-warning").textContent = "Mất kết nối dữ liệu phân tích";
    } finally {
      refreshingAnalysis = false;
    }
  }, 5000);
  for (const button of document.querySelectorAll("[data-journal]")) {
    button.addEventListener("click", () => {
      state.journalTab = button.dataset.journal;
      state.selectedSniperId = null;
      state.selectedScanSymbol = null;
      clearInspectorPriceLines();
      renderSniperDeck();
      $("sniper-signal-list").scrollTop = 0;
      $("sniper-detail-body").scrollTop = 0;
      updateKineticOverlay();
    });
  }
  $("btn-sniper-toggle").addEventListener("click", async () => {
    const next = !(state.sniper && state.sniper.enabled);
    try {
      const res = await apiFetch("/api/sniper/toggle", {
        method: "POST",
        auth: true,
        body: JSON.stringify({ enabled: next }),
      });
      showToast(res.enabled ? "Đã BẬT kênh Sniper M1–M5 (cách ly Auto-Bot)." : "Đã TẮT kênh Sniper M1–M5.");
      await refreshSniperStatus();
    } catch (err) {
      showToast(`Lỗi Sniper: ${err.message}`);
    }
  });

  $("select-mode").addEventListener("change", async (e) => {
    try {
      await apiFetch("/api/system/mode", {
        method: "POST",
        auth: true,
        body: JSON.stringify({ mode: e.target.value }),
      });
      showToast("Đã đổi chế độ chạy.");
    } catch (err) {
      showToast(err.message);
      refreshHealthAndReadiness();
    }
  });

  $("btn-pause").addEventListener("click", async () => {
    const currentlyPaused = $("btn-pause").textContent === "Chạy tiếp";
    try {
      const res = await apiFetch("/api/risk/pause", {
        method: "POST",
        auth: true,
        body: JSON.stringify({ paused: !currentlyPaused, reason: "Dashboard toggle" }),
      });
      renderRiskTelemetry(res.risk);
      showToast(!currentlyPaused ? "Đã tạm dừng Auto-Bot." : "Đã chạy tiếp Auto-Bot.");
    } catch (err) {
      showToast(err.message);
    }
  });

  $("btn-kill-switch").addEventListener("click", async () => {
    if (!confirm("Dừng khẩn cấp và đóng toàn bộ lệnh đang mở (cả LIVE trên sàn nếu có)?")) return;
    try {
      const res = await apiFetch("/api/risk/kill-switch", {
        method: "POST",
        auth: true,
        body: JSON.stringify({ reason: "Emergency Kill Switch" }),
      });
      renderRiskTelemetry(res.risk);
      await Promise.all([refreshPositionsAndRisk(), refreshLearningSummary()]);
      showToast(`Đã cắt khẩn cấp ${res.closed_count} lệnh.`);
    } catch (err) {
      showToast(err.message);
    }
  });

  $("input-api-token").value = state.apiToken;
  $("btn-save-token").addEventListener("click", () => {
    state.apiToken = $("input-api-token").value.trim();
    localStorage.setItem("tpm_api_token", state.apiToken);
    showToast("Đã lưu khóa API.");
  });
  $("btn-learning-mode").addEventListener("click", async () => {
    const next = (state.learning && state.learning.mode === "active") ? "observe" : "active";
    try {
      const res = await apiFetch("/api/learning/mode", {
        method: "POST",
        auth: true,
        body: JSON.stringify({ mode: next }),
      });
      showToast(`Não AI: ${res.mode === "active" ? "TỰ ĐỘNG" : "QUAN SÁT"}.`);
      await refreshLearningSummary();
    } catch (err) {
      showToast(err.message);
    }
  });
  $("btn-refresh-universe").addEventListener("click", async () => {
    const btn = $("btn-refresh-universe");
    btn.disabled = true;
    btn.textContent = "Đang quét...";
    try {
      const uni = await apiFetch("/api/universe?refresh=true&prefer_live=true");
      renderUniverseTelemetry(uni);
      showToast(`Đã quét ${uni.total_symbols_scanned} cặp.`);
    } catch (err) {
      showToast(err.message);
    } finally {
      btn.disabled = false;
      btn.textContent = "Quét Sàn ↻";
    }
  });
  $("btn-tg-autoconnect")?.addEventListener("click", async () => {
    const btn = $("btn-tg-autoconnect");
    if (btn) { btn.disabled = true; btn.textContent = "Đang xác thực..."; }
    try {
      const res = await apiFetch("/api/settings/telegram-connect", {
        method: "POST",
        auth: true,
        body: JSON.stringify({
          bot_token: $("set-tg-token")?.value?.trim() || null,
          chat_id: $("set-tg-chat-id")?.value?.trim() || null,
        }),
      });
      if ($("tg-prod-status")) $("tg-prod-status").textContent = res.message || "";
      if (res.chat_id && $("set-tg-chat-id")) $("set-tg-chat-id").value = res.chat_id;
      showToast(res.message || (res.ok ? "Đã kết nối Telegram Production!" : "Cần bấm Start trên Bot."));
      if (res.ok) {
        if ($("set-tg-token")) $("set-tg-token").value = "";
        await Promise.all([loadSettingsDrawerStatus(), refreshHealthAndReadiness(), refreshSniperStatus()]);
      }
    } catch (err) {
      if ($("tg-prod-status")) $("tg-prod-status").textContent = `❌ ${err.message}`;
      showToast(`Lỗi Telegram: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🔗 Kết Nối & Tự Lấy ID"; }
    }
  });
  const RETIRED_GROQ_CLIENT_MODELS = new Set([
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "llama-3.1-70b-versatile",
    "llama3-70b-8192",
    "llama3-8b-8192",
    "mixtral-8x7b-32768",
    "gemma2-9b-it",
  ]);
  const saveAISettings = async (autoTestAfter = false) => {
    const rawKeys = ($("set-ai-keys")?.value || "").trim();
    let aiEnabled = Boolean($("set-ai-enabled")?.checked);
    let provider = $("set-ai-provider")?.value || "auto";
    let model = ($("set-ai-model")?.value || "").trim();

    // Smart auto-detection when user pastes new Groq / Gemini keys so they never get tripped up!
    if (rawKeys) {
      aiEnabled = true;
      if ($("set-ai-enabled")) $("set-ai-enabled").checked = true;
      const hasGroq = /\bgsk_[A-Za-z0-9_-]+/.test(rawKeys);
      const hasGemini = /\bAIza[A-Za-z0-9_-]+/.test(rawKeys);
      if (hasGroq && hasGemini) {
        provider = "auto";
      } else if (hasGroq) {
        provider = "groq";
        if (!model || model.startsWith("gemini") || RETIRED_GROQ_CLIENT_MODELS.has(model.toLowerCase())) {
          model = "openai/gpt-oss-120b";
        }
      } else if (hasGemini && provider === "groq") {
        provider = "gemini";
        if (!model || model.startsWith("llama") || model.startsWith("openai/")) model = "gemini-2.5-flash";
      }
      if ($("set-ai-provider")) $("set-ai-provider").value = provider;
      if ($("set-ai-model") && model) $("set-ai-model").value = model;
    }

    if ((provider === "groq" || provider === "auto") && RETIRED_GROQ_CLIENT_MODELS.has(model.toLowerCase())) {
      model = "openai/gpt-oss-120b";
      if ($("set-ai-model")) $("set-ai-model").value = model;
    }

    const res = await apiFetch("/api/settings/update", {
      method: "POST",
      auth: true,
      body: JSON.stringify({
        ai_enabled: aiEnabled,
        ai_provider: provider,
        ai_model: model || (provider === "groq" ? "openai/gpt-oss-120b" : "gemini-2.5-flash"),
        ai_api_keys: rawKeys || null,
      }),
    });
    await Promise.all([loadSettingsDrawerStatus(), refreshHealthAndReadiness(), refreshAIPulse()]);

    if (autoTestAfter && aiEnabled) {
      const testRes = await apiFetch("/api/settings/test-ai", { method: "POST", auth: true });
      renderAIKeyPoolBadges(testRes.key_pool || []);
      const usedModel = testRes.model || model || "";
      if (usedModel && $("set-ai-model")) $("set-ai-model").value = usedModel;
      if ($("ai-prod-status")) {
        $("ai-prod-status").textContent = testRes.ok
          ? `✅ Đã lưu & kết nối AI thành công (Key #${testRes.active_key_index} ${testRes.masked_key} · ${testRes.provider.toUpperCase()} · ${usedModel})!`
          : `⚠ Đã lưu vào .env nhưng Test AI báo: ${testRes.error}`;
      }
      showToast(
        testRes.ok
          ? `✅ Lưu & Kết nối AI OK (Key #${testRes.active_key_index} ${testRes.masked_key} · ${usedModel})!`
          : `Đã lưu .env · AI chưa sẵn sàng: ${testRes.error}`
      );
      return testRes;
    }
    if ($("ai-prod-status")) {
      $("ai-prod-status").textContent = aiEnabled
        ? "✅ Đã lưu cấu hình AI vào .env & áp dụng ngay."
        : "⏸ Đã tắt AI Cố Vấn (chạy 100% lõi định lượng cục bộ).";
    }
    showToast(`Đã lưu cấu hình AI (${(res.updated_fields || []).length} mục)!`);
    return res;
  };

  $("btn-save-ai")?.addEventListener("click", async () => {
    const btn = $("btn-save-ai");
    if (btn) { btn.disabled = true; btn.textContent = "Đang lưu..."; }
    try {
      await saveAISettings(true);
    } catch (err) {
      if ($("ai-prod-status")) $("ai-prod-status").textContent = `❌ Lỗi lưu AI: ${err.message}`;
      showToast(`Lỗi lưu AI: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "💾 Lưu & Bật AI"; }
    }
  });

  $("btn-test-ai")?.addEventListener("click", async () => {
    const btn = $("btn-test-ai");
    if (btn) { btn.disabled = true; btn.textContent = "Đang thử..."; }
    try {
      // If user pasted unsaved keys into textarea, save them first before testing!
      if (($("set-ai-keys")?.value || "").trim()) {
        await saveAISettings(true);
      } else {
        const res = await apiFetch("/api/settings/test-ai", { method: "POST", auth: true });
        renderAIKeyPoolBadges(res.key_pool || []);
        const usedModel = res.model || "";
        if (usedModel && $("set-ai-model")) $("set-ai-model").value = usedModel;
        if ($("ai-prod-status")) {
          $("ai-prod-status").textContent = res.ok
            ? `✅ AI OK (Key #${res.active_key_index} ${res.masked_key} · ${res.provider.toUpperCase()} · ${usedModel}): ${res.reply}`
            : `❌ AI chưa sẵn sàng: ${res.error}`;
        }
        showToast(res.ok ? `AI OK (Key #${res.active_key_index} ${res.masked_key} · ${usedModel}): ${res.reply}` : `AI chưa sẵn sàng: ${res.error}`);
      }
    } catch (err) {
      if ($("ai-prod-status")) $("ai-prod-status").textContent = `❌ Lỗi Test AI: ${err.message}`;
      showToast(`Lỗi Test AI: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🤖 Test AI"; }
    }
  });
  $("btn-low-gpu-mode")?.addEventListener("click", () => {
    state.lowGpuMode = !state.lowGpuMode;
    state.effectsSleeping = false;
    localStorage.setItem("tpm_low_gpu", state.lowGpuMode ? "1" : "0");
    updateLowGpuButtonUI();
    showToast(
      state.lowGpuMode
        ? "❄ Đã khóa tắt hoàn toàn hiệu ứng 3D (0 FPS) cho máy yếu / chạy 24/7."
        : "✨ Đã bật 3D Tự Động (đẹp khi xem · tự ngủ 0 FPS khi không xem)."
    );
  });
  $("set-ai-provider")?.addEventListener("change", () => {
    const prov = $("set-ai-provider").value;
    const modInp = $("set-ai-model");
    if (!modInp) return;
    if (prov === "groq" && (!modInp.value || modInp.value.startsWith("gemini") || RETIRED_GROQ_CLIENT_MODELS.has(modInp.value.toLowerCase()))) {
      modInp.value = "openai/gpt-oss-120b";
    } else if (prov === "gemini" && (!modInp.value || modInp.value.startsWith("llama") || modInp.value.startsWith("openai/"))) {
      modInp.value = "gemini-2.5-flash";
    }
  });
  $("btn-save-all-settings")?.addEventListener("click", async () => {
    const btn = $("btn-save-all-settings");
    if (btn) { btn.disabled = true; btn.textContent = "Đang lưu..."; }
    try {
      const payload = {
        telegram_bot_token: $("set-tg-token")?.value || null,
        telegram_chat_id: $("set-tg-chat-id")?.value ?? null,
        ai_enabled: Boolean($("set-ai-enabled")?.checked),
        ai_provider: $("set-ai-provider")?.value || "auto",
        ai_model: $("set-ai-model")?.value || "gemini-2.5-flash",
        ai_api_keys: $("set-ai-keys")?.value || null,
        mexc_api_key: $("set-mexc-key")?.value || null,
        mexc_api_secret: $("set-mexc-secret")?.value || null,
        bybit_api_key: $("set-bybit-key")?.value || null,
        bybit_api_secret: $("set-bybit-secret")?.value || null,
        binance_api_key: $("set-binance-key")?.value || null,
        binance_api_secret: $("set-binance-secret")?.value || null,
        okx_api_key: $("set-okx-key")?.value || null,
        okx_api_secret: $("set-okx-secret")?.value || null,
        okx_passphrase: $("set-okx-pass")?.value || null,
      };
      const res = await apiFetch("/api/settings/update", {
        method: "POST",
        auth: true,
        body: JSON.stringify(payload),
      });
      await Promise.all([loadSettingsDrawerStatus(), refreshHealthAndReadiness(), refreshSniperStatus()]);
      showToast(`Đã lưu .env & áp dụng ngay (${(res.updated_fields || []).length} mục)!`);
    } catch (err) {
      showToast(`Lỗi lưu cài đặt: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "💾 Lưu API 4 Sàn"; }
    }
  });
  $("btn-sync-fees").addEventListener("click", async () => {
    try {
      await apiFetch("/api/system/sync-fees", { method: "POST", auth: true });
      await refreshHealthAndReadiness();
      showToast("Đã cập nhật phí 5 sàn.");
    } catch (err) {
      showToast(err.message);
    }
  });
  $("btn-curate-db")?.addEventListener("click", async () => {
    const btn = $("btn-curate-db");
    if (btn) { btn.disabled = true; btn.textContent = "Đang dọn..."; }
    try {
      const res = await apiFetch("/api/system/curate-db", { method: "POST", auth: true });
      const rep = res.report || {};
      showToast(
        `Đã dọn ${rep.total_deleted || 0} dòng rác, giữ ${rep.kept_telemetry_total || 0} mẫu hay (${rep.size_before_kb}KB → ${rep.size_after_kb}KB).`
      );
      await Promise.all([refreshDbStats(), refreshAuditLogs()]);
    } catch (err) {
      showToast(`Lỗi dọn DB: ${err.message}`);
    } finally {
      if (btn) { btn.disabled = false; btn.textContent = "🧹 Dọn DB (Giữ Mẫu Hay)"; }
    }
  });
  $("btn-reconcile").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/system/reconcile", { method: "POST", auth: true });
      showToast(`Đối soát sàn: ${res.status || "ok"}`);
      await refreshHealthAndReadiness();
    } catch (err) {
      showToast(err.message);
    }
  });
  $("btn-dead-man").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/system/dead-man-switch", { method: "POST", auth: true });
      showToast(`Dead-Man's Switch: ${JSON.stringify(res.dead_man_switch || {})}`);
      await refreshHealthAndReadiness();
    } catch (err) {
      showToast(err.message);
    }
  });
  $("btn-reset-kill").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/risk/reset", { method: "POST", auth: true });
      renderRiskTelemetry(res.risk);
      showToast("Đã mở khóa cắt khẩn cấp.");
    } catch (err) {
      showToast(err.message);
    }
  });
  $("btn-reset-hwm").addEventListener("click", async () => {
    try {
      const res = await apiFetch("/api/risk/reset-hwm", {
        method: "POST",
        auth: true,
        body: JSON.stringify({ reason: "Audited HWM reset from Dashboard" }),
      });
      renderRiskTelemetry(res.risk);
      await refreshHealthAndReadiness();
      showToast("Đã mở khóa mạch HWM RED.");
    } catch (err) {
      showToast(err.message);
    }
  });
  $("btn-refresh-audit").addEventListener("click", refreshAuditLogs);

  // Permanent Win-Rate Report Screen controls (Overlay + Standalone Window)
  $("btn-open-report")?.addEventListener("click", () => openWinrateReportModal(false));
  $("btn-sniper-open-report")?.addEventListener("click", () => openWinrateReportModal(false));
  $("btn-rep-close")?.addEventListener("click", closeWinrateReportModal);
  $("report-modal-backdrop")?.addEventListener("click", closeWinrateReportModal);
  $("btn-rep-refresh")?.addEventListener("click", () => loadWinrateReport(state.reportModal.days));
  $("btn-rep-reset")?.addEventListener("click", async () => {
    const ok = window.confirm(
      "Xoá báo cáo và thẻ kèo v8.0? Các phiếu phân tích mới vẫn giữ nguyên.\n\n" +
      "• Không ảnh hưởng API Key, Cài đặt, Telegram hay Auto-Bot.\n" +
      "• Mẹo: Bấm 'Xuất CSV' trước nếu muốn giữ bản sao lưu.\n\n" +
      "Nhấn OK để xác nhận XOÁ."
    );
    if (!ok) return;
    const btn = $("btn-rep-reset");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "Đang xoá...";
    }
    try {
      const res = await apiFetch("/api/sniper/report/reset?clear_signals=true", {
        method: "POST",
        auth: true,
      });

      if (res && res.report) {
        state.reportModal.data = res.report;
        renderWinrateReport(res.report);
      } else {
        await loadWinrateReport(state.reportModal.days);
      }
      if (typeof renderSniperDeck === "function") renderSniperDeck();
      if (typeof refreshDbStats === "function") refreshDbStats();
      showToast(
        `Đã xoá sạch báo cáo (${res.deleted_ledger || 0} bản ghi Win-Rate, ${res.deleted_signals || 0} thẻ kèo). Sẵn sàng đo lại từ 0!`
      );
    } catch (err) {
      showToast(`Lỗi xoá báo cáo: ${err.message}`);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.textContent = "🗑 Xoá Báo Cáo";
      }
    }
  });
  $("btn-rep-popout")?.addEventListener("click", () => {
    const popup = window.open("/?view=report", "_blank", "width=1380,height=860");
    if (!popup) showToast("Trình duyệt đang chặn cửa sổ mới — hãy cho phép popup cho 127.0.0.1.");
  });
  document.querySelectorAll("#rep-period-bar [data-rep-days]").forEach((btn) => {
    btn.addEventListener("click", () => loadWinrateReport(Number(btn.dataset.repDays || 0)));
  });

  // Dedicated Signal Chart Screen controls (Overlay + Popout Standalone Window)
  $("btn-scm-close")?.addEventListener("click", closeDedicatedSignalChart);
  $("sniper-modal-backdrop")?.addEventListener("click", closeDedicatedSignalChart);
  $("btn-scm-refresh")?.addEventListener("click", () => loadDedicatedSignalChartCandles());
  $("btn-scm-popout")?.addEventListener("click", () => {
    const sig = state.signalModal.sig;
    if (!sig) return;
    try {
      localStorage.setItem("tpm_popout_signal_snapshot", JSON.stringify(sig));
    } catch (_) { }
    window.open(
      `/?signal=${encodeURIComponent(sig.signal_id)}&view=signal`,
      "_blank",
      "width=1380,height=840"
    );
  });
  document.querySelectorAll("#scm-tf-bar [data-scm-tf]").forEach((btn) => {
    btn.addEventListener("click", () => loadDedicatedSignalChartCandles(btn.dataset.scmTf));
  });
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      // Close topmost modal first (#sniper-chart-modal z-105 > #report-modal z-98)
      if (state.signalModal.open && !state.signalModal.standalone) {
        closeDedicatedSignalChart();
        return;
      }
      if (state.reportModal.open && !state.reportModal.standalone) {
        closeWinrateReportModal();
      }
    }
  });
  window.addEventListener("resize", () => {
    if (state.reportModal.open && state.reportModal.data) {
      drawReportEquityCurve(
        state.reportModal.data.equity_curve || [],
        Number(state.reportModal.data.equity_curve_start_r || 0)
      );
    }
  });
}

async function boot() {
  // Standalone popout window mode (`/?view=report` or `/?signal=<id>&view=signal`): 100% fullscreen, 0% 3D GPU overhead!
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get("view") === "report") {
    state.lowGpuMode = true;
    document.documentElement.setAttribute("data-effects", "sleep");
    bindEvents();
    await openWinrateReportModal(true);
    return;
  }
  if (urlParams.get("view") === "signal") {
    state.lowGpuMode = true;
    document.documentElement.setAttribute("data-effects", "sleep");
    bindEvents();
    connectWebSocket();
    const targetId = urlParams.get("signal") || "";
    try {
      const sn = await apiFetch("/api/sniper/latest").catch(() => null);
      if (sn) state.sniper = sn;
      const list = (sn && Array.isArray(sn.signals)) ? sn.signals : [];
      let found = list.find((s) => s.signal_id === targetId) || null;
      if (!found) {
        const cached5d = loadCachedSniperJournal5d();
        found = cached5d.find((s) => s.signal_id === targetId) || null;
      }
      if (!found) {
        try {
          const snap = JSON.parse(localStorage.getItem("tpm_popout_signal_snapshot") || "null");
          if (snap && (!targetId || snap.signal_id === targetId)) found = snap;
        } catch (_) { }
      }
      if (!found && targetId) found = await apiFetch("/api/sniper/signal?signal_id=" + encodeURIComponent(targetId)).catch(() => null);
      if (!found && !targetId && list.length) found = list[0];
      if (found) {
        await openDedicatedSignalChart(found, true);
      } else {
        document.body.classList.add("standalone-signal-mode");
        $("sniper-chart-modal")?.classList.remove("hidden");
        if ($("scm-ind-legend")) $("scm-ind-legend").textContent = "Không tìm thấy kèo này trong sổ lưu SQLite.";
      }
    } catch (err) {
      showToast(`Lỗi tải kèo: ${err.message}`);
    }
    return;
  }

  quantumEngine = new Quantum3DEngine($("kinetic-canvas"), $("quantum-stage"));
  agentMeshEngine = new AgentNeuralMeshEngine($("ai-mesh-canvas"), $("ai-mesh-stage"));
  chartAIOverlay = new ChartAITradingOverlay($("chart-ai-overlay"), $("fallback-candle-canvas"));
  restoreCustomSymbols();
  // Hydrate 5-day Sniper journal from local cache immediately (0ms on reload before API responds)
  const cachedSniper5d = loadCachedSniperJournal5d();
  if (cachedSniper5d.length && !state.sniper) {
    state.sniper = { enabled: false, cached: true, signals: cachedSniper5d, symbols: [], recent_scan_log: [] };
  }
  bindEvents();
  setupAutoPresenceCooling();
  updateLowGpuButtonUI();
  connectWebSocket();
  startLiveCandleHeartbeat();
  setInterval(() => {
    if (!document.hidden) refreshSniperStatus();
  }, 30000);
  await Promise.all([
    switchStrategy("sniper"),
    refreshPositionsAndRisk(),
    refreshHealthAndReadiness(),
    refreshDbStats(),
    refreshAIPulse(),
  ]);
  refreshRadar(false);
  updateKineticOverlay();
  syncAgentMesh();
  syncOrderflowStripVisibility();
  startAutonomousInspector();
}

boot();
