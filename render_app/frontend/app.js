const STORAGE_KEY = "stampede_fire_pi_url";

const el = {
  connForm: document.getElementById("connForm"),
  transportTag: document.getElementById("transportTag"),
  piUrl: document.getElementById("piUrl"),
  connDot: document.getElementById("connDot"),
  connStatus: document.getElementById("connStatus"),
  statusBanner: document.getElementById("statusBanner"),
  statusText: document.getElementById("statusText"),
  recommendedAction: document.getElementById("recommendedAction"),
  flagStampede: document.getElementById("flagStampede"),
  flagFire: document.getElementById("flagFire"),
  flagSound: document.getElementById("flagSound"),
  mockBar: document.getElementById("mockBar"),
  riskLevelTag: document.getElementById("riskLevelTag"),
  gaugeArc: document.getElementById("gaugeArc"),
  safetyScoreVal: document.getElementById("safetyScoreVal"),
  penCrowd: document.getElementById("penCrowd"),
  penDensity: document.getElementById("penDensity"),
  penSound: document.getElementById("penSound"),
  penFire: document.getElementById("penFire"),
  videoStream: document.getElementById("videoStream"),
  videoPlaceholder: document.getElementById("videoPlaceholder"),
  btnHeatmap: document.getElementById("btnHeatmap"),
  btnRaw: document.getElementById("btnRaw"),
  metaCamBackend: document.getElementById("metaCamBackend"),
  metaInference: document.getElementById("metaInference"),
  metaRuntime: document.getElementById("metaRuntime"),
  crowdCount: document.getElementById("crowdCount"),
  peakDensity: document.getElementById("peakDensity"),
  surgeDelta: document.getElementById("surgeDelta"),
  inputRes: document.getElementById("inputRes"),
  mqPinTag: document.getElementById("mqPinTag"),
  mqStateText: document.getElementById("mqStateText"),
  mqRawLogic: document.getElementById("mqRawLogic"),
  mqConfirmed: document.getElementById("mqConfirmed"),
  mqDuration: document.getElementById("mqDuration"),
  hwPinTag: document.getElementById("hwPinTag"),
  hwPanicLevel: document.getElementById("hwPanicLevel"),
  hwRawLogic: document.getElementById("hwRawLogic"),
  hwPulses: document.getElementById("hwPulses"),
  gpioBackend: document.getElementById("gpioBackend"),
  trendChart: document.getElementById("trendChart"),
  alertList: document.getElementById("alertList"),
  alertCountTag: document.getElementById("alertCountTag"),
  jsonInspector: document.getElementById("jsonInspector"),
  copyJsonBtn: document.getElementById("copyJsonBtn"),
};

let baseUrl = localStorage.getItem(STORAGE_KEY) || "http://quantumhub:5000";
el.piUrl.value = baseUrl;

let streamMode = "raw";
let pollTimer = null;
let eventSource = null;
let receiverMode = false;
let receiverWebhookUrl = "";
let lastJsonText = "";

function normalizeUrl(url) {
  return url.trim().replace(/\/+$/, "");
}

function setConnected(connected, label) {
  el.connDot.classList.toggle("online", connected);
  el.connStatus.classList.toggle("connected", connected);
  el.connStatus.textContent = label || (connected ? "CONNECTED" : "DISCONNECTED");
}

function updateVideoSource(frameTs) {
  if (receiverMode) {
    el.videoStream.src = `/latest_frame.jpg?t=${frameTs || Date.now()}`;
  } else {
    el.videoStream.src = `${baseUrl}/video_feed?mode=${streamMode}&t=${Date.now()}`;
  }
}

el.videoStream.addEventListener("load", () => {
  el.videoPlaceholder.style.display = "none";
});

el.videoStream.addEventListener("error", () => {
  el.videoPlaceholder.style.display = "block";
});

el.btnHeatmap.addEventListener("click", () => {
  streamMode = "heatmap";
  el.btnHeatmap.classList.add("active");
  el.btnRaw.classList.remove("active");
  updateVideoSource();
});

el.btnRaw.addEventListener("click", () => {
  streamMode = "raw";
  el.btnRaw.classList.add("active");
  el.btnHeatmap.classList.remove("active");
  updateVideoSource();
});

function scoreColor(score) {
  if (score >= 70) return "#22c55e";
  if (score >= 40) return "#f59e0b";
  return "#ef4444";
}

function updateGauge(score) {
  const clamped = Math.max(0, Math.min(100, Number(score) || 0));
  const circumference = 2 * Math.PI * 74; // ~465
  const offset = circumference * (1 - clamped / 100);
  el.gaugeArc.style.strokeDasharray = `${circumference}`;
  el.gaugeArc.style.strokeDashoffset = `${offset}`;
  el.gaugeArc.style.stroke = scoreColor(clamped);
  el.safetyScoreVal.textContent = clamped.toFixed(0);
}

function renderStatus(data) {
  setConnected(true);
  lastJsonText = JSON.stringify(data, null, 2);
  el.jsonInspector.textContent = lastJsonText;

  // Banner
  el.statusBanner.classList.remove("status-safe", "status-warning", "status-critical");
  if (data.status === "SAFE") {
    el.statusBanner.classList.add("status-safe");
  } else if (data.status === "WARNING") {
    el.statusBanner.classList.add("status-warning");
  } else {
    el.statusBanner.classList.add("status-critical");
  }
  el.statusText.textContent = data.status;
  el.recommendedAction.textContent = data.recommended_action;

  el.flagStampede.textContent = data.stampede_detected
    ? "STAMPEDE: DETECTED"
    : data.stampede_risk
      ? "STAMPEDE: RISK"
      : "STAMPEDE: OFF";
  el.flagStampede.className = "flag-chip" + (data.stampede_detected ? " alert-on" : data.stampede_risk ? " warn-on" : "");

  el.flagFire.textContent = data.fire_alert
    ? "FIRE ALERT: ACTIVE"
    : data.smoke_suspected
      ? "SMOKE: SUSPECTED"
      : "FIRE ALERT: OFF";
  el.flagFire.className = "flag-chip" + (data.fire_alert ? " alert-on" : data.smoke_suspected ? " warn-on" : "");

  const panicLvl = data.sensors?.hw484_panic_level || "CALM";
  el.flagSound.textContent = `SOUND: ${panicLvl}`;
  el.flagSound.className = "flag-chip" + (panicLvl === "PANIC" ? " alert-on" : panicLvl === "ELEVATED" ? " warn-on" : "");

  // Mock controls visibility
  el.mockBar.classList.toggle("hidden", !data.system?.mock_mode);

  // Gauge & Breakdown
  el.riskLevelTag.textContent = `RISK: ${data.risk_level}`;
  updateGauge(data.safety_score);
  const bd = data.score_breakdown || {};
  el.penCrowd.textContent = `-${Number(bd.crowd_penalty || 0).toFixed(1)}`;
  el.penDensity.textContent = `-${Number(bd.density_surge_penalty || 0).toFixed(1)}`;
  el.penSound.textContent = `-${Number(bd.sound_panic_penalty || 0).toFixed(1)}`;
  el.penFire.textContent = `-${Number(bd.fire_gas_penalty || 0).toFixed(1)}`;

  // Crowd
  const crowd = data.crowd || {};
  el.crowdCount.textContent = Number(crowd.estimated_count || 0).toFixed(1);
  el.peakDensity.textContent = Number(crowd.peak_density || 0).toFixed(4);
  el.surgeDelta.textContent = `${Number(data.crowd_surge_delta || 0) >= 0 ? "+" : ""}${Number(data.crowd_surge_delta || 0).toFixed(1)}`;
  el.inputRes.textContent = Array.isArray(crowd.input_resolution) ? crowd.input_resolution.join("x") : "--";

  // Sensors
  const s = data.sensors || {};
  el.mqPinTag.textContent = `GPIO ${s.mq135_pin ?? "--"}`;
  el.mqStateText.textContent = s.mq135_confirmed ? "SMOKE / GAS" : s.mq135_triggered ? "DETECTING..." : "CLEAR";
  el.mqStateText.style.color = s.mq135_confirmed ? "#ef4444" : s.mq135_triggered ? "#f59e0b" : "#22c55e";
  el.mqRawLogic.textContent = `${s.mq135_raw_level ?? "--"}`;
  el.mqConfirmed.textContent = s.mq135_confirmed ? "YES" : "NO";
  el.mqDuration.textContent = `${Number(s.mq135_active_duration_sec || 0).toFixed(1)}s`;

  el.hwPinTag.textContent = `GPIO ${s.hw484_pin ?? "--"}`;
  el.hwPanicLevel.textContent = s.hw484_panic_level || "CALM";
  el.hwPanicLevel.style.color =
    s.hw484_panic_level === "PANIC" ? "#ef4444" : s.hw484_panic_level === "ELEVATED" ? "#f59e0b" : "#22c55e";
  el.hwRawLogic.textContent = `${s.hw484_raw_level ?? "--"}`;
  el.hwPulses.textContent = `${s.hw484_pulses_in_window ?? 0} / ${s.hw484_window_sec ?? 10}s`;
  el.gpioBackend.textContent = s.gpio_backend || "--";

  // Meta
  const sys = data.system || {};
  el.metaCamBackend.textContent = `Camera: ${sys.camera_backend || "--"}`;
  el.metaInference.textContent = `CSRNet: ${crowd.inference_ms ?? "--"} ms`;
  el.metaRuntime.textContent = `TFLite: ${sys.tflite_runtime || "--"}`;
}

function drawTrendChart(history) {
  const canvas = el.trendChart;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  // Grid
  ctx.strokeStyle = "#1e293b";
  ctx.lineWidth = 1;
  for (let i = 1; i < 4; i++) {
    const y = (h / 4) * i;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
    ctx.stroke();
  }

  if (!history || history.length < 2) {
    ctx.fillStyle = "#93a4bf";
    ctx.font = "13px sans-serif";
    ctx.fillText("Collecting safety score history...", 16, h / 2);
    return;
  }

  const pad = 16;
  const plotW = w - pad * 2;
  const plotH = h - pad * 2;

  // Safety score line (0-100)
  ctx.strokeStyle = "#22c55e";
  ctx.lineWidth = 2.5;
  ctx.beginPath();
  history.forEach((pt, idx) => {
    const x = pad + (idx / (history.length - 1)) * plotW;
    const y = pad + (1 - Math.max(0, Math.min(100, pt.safety_score)) / 100) * plotH;
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  // Crowd count line (scaled against 60)
  ctx.strokeStyle = "#3b82f6";
  ctx.lineWidth = 1.8;
  ctx.beginPath();
  history.forEach((pt, idx) => {
    const x = pad + (idx / (history.length - 1)) * plotW;
    const normCrowd = Math.min(1, Number(pt.crowd_count || 0) / 60);
    const y = pad + (1 - normCrowd) * plotH;
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  ctx.fillStyle = "#86efac";
  ctx.font = "12px sans-serif";
  ctx.fillText("Green: Safety Score (0-100)", pad, 16);
  ctx.fillStyle = "#93c5fd";
  ctx.fillText("Blue: Crowd Count (0-60)", pad + 190, 16);
}

function renderAlerts(alerts) {
  el.alertCountTag.textContent = `${alerts.length} events`;
  if (!alerts.length) {
    el.alertList.innerHTML = '<li class="empty">No alerts recorded yet.</li>';
    return;
  }
  el.alertList.innerHTML = alerts
    .slice(0, 20)
    .map((a) => {
      const cls = a.severity === "CRITICAL" ? "crit" : "";
      const timeStr = (a.timestamp_utc || "").replace("T", " ").slice(0, 19);
      return `<li class="${cls}"><strong>[${a.type}]</strong> ${a.message}<br><small>${timeStr} UTC • Score ${a.safety_score}</small></li>`;
    })
    .join("");
}

async function pollOnce() {
  try {
    const [statusRes, histRes, alertsRes] = await Promise.all([
      fetch(`${baseUrl}/api/status`),
      fetch(`${baseUrl}/api/history?limit=60`),
      fetch(`${baseUrl}/api/alerts?limit=25`),
    ]);
    if (!statusRes.ok) throw new Error(`HTTP ${statusRes.status}`);
    const statusData = await statusRes.json();
    renderStatus(statusData);

    if (histRes.ok) {
      const histData = await histRes.json();
      drawTrendChart(histData.history || []);
    }
    if (alertsRes.ok) {
      const alertsData = await alertsRes.json();
      renderAlerts(alertsData.alerts || []);
    }
  } catch (err) {
    setConnected(false);
    el.jsonInspector.textContent = JSON.stringify(
      { error: `Unable to reach Raspberry Pi backend at ${baseUrl}`, detail: String(err) },
      null,
      2
    );
  }
}

function startPiStream() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  if (eventSource) {
    eventSource.close();
  }
  el.transportTag.textContent = "MODE: PI STREAM (SSE)";
  updateVideoSource();

  // Do one immediate REST fetch so UI populates right away, then stream via SSE
  pollOnce();

  eventSource = new EventSource(`${baseUrl}/api/stream`);
  eventSource.onmessage = (evt) => {
    try {
      const bundle = JSON.parse(evt.data);
      if (bundle.status_data) {
        renderStatus(bundle.status_data);
        setConnected(true, "PI STREAM");
      }
      if (Array.isArray(bundle.history)) {
        drawTrendChart(bundle.history);
      }
      if (Array.isArray(bundle.alerts)) {
        renderAlerts(bundle.alerts);
      }
    } catch {
      // ignore malformed SSE event
    }
  };
  eventSource.onerror = () => {
    setConnected(false, "RECONNECTING");
    if (!pollTimer) {
      pollTimer = setInterval(pollOnce, 2000);
    }
  };
  eventSource.onopen = () => {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  };
}

function startPolling() {
  if (pollTimer) clearInterval(pollTimer);
  el.transportTag.textContent = "MODE: DIRECT POLL";
  updateVideoSource();
  pollOnce();
  pollTimer = setInterval(pollOnce, 1200);
}

async function refreshReceiverHistoryAndAlerts() {
  try {
    const [histRes, alertsRes] = await Promise.all([
      fetch("/api/history?limit=60"),
      fetch("/api/alerts?limit=25"),
    ]);
    if (histRes.ok) {
      const histData = await histRes.json();
      drawTrendChart(histData.history || []);
    }
    if (alertsRes.ok) {
      const alertsData = await alertsRes.json();
      renderAlerts(alertsData.alerts || []);
    }
  } catch {
    // ignore transient local read errors
  }
}

function startWebhookSse() {
  if (pollTimer) {
    clearInterval(pollTimer);
    pollTimer = null;
  }
  if (eventSource) {
    eventSource.close();
  }
  el.transportTag.textContent = "MODE: WEBHOOK PUSH";
  el.recommendedAction.textContent = `Listening for Raspberry Pi webhooks at ${receiverWebhookUrl}`;

  eventSource = new EventSource("/events");
  eventSource.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.status_data) {
        renderStatus(msg.status_data);
        setConnected(true, `WEBHOOK (${msg.received_count || 0})`);
      }
      if (msg.has_frame) {
        updateVideoSource(msg.frame_ts);
      }
      refreshReceiverHistoryAndAlerts();
    } catch {
      // ignore malformed SSE event
    }
  };
  eventSource.onerror = () => {
    setConnected(false, "SSE RECONNECTING");
  };
}

async function registerWebhookOnPi(piBaseUrl) {
  if (!receiverMode || !receiverWebhookUrl || !piBaseUrl) return;
  try {
    const res = await fetch(`${piBaseUrl}/api/webhooks`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: receiverWebhookUrl }),
    });
    if (res.ok) {
      el.recommendedAction.textContent = `Linked Pi (${piBaseUrl}) -> pushing webhooks to ${receiverWebhookUrl}`;
    }
  } catch {
    // Pi may not be reachable yet; user can still pass --webhook on Pi CLI
  }
}

el.connForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  baseUrl = normalizeUrl(el.piUrl.value);
  localStorage.setItem(STORAGE_KEY, baseUrl);
  if (receiverMode) {
    await registerWebhookOnPi(baseUrl);
  } else {
    startPiStream();
  }
});

el.copyJsonBtn.addEventListener("click", async () => {
  if (!lastJsonText) return;
  try {
    await navigator.clipboard.writeText(lastJsonText);
    el.copyJsonBtn.textContent = "Copied!";
    setTimeout(() => (el.copyJsonBtn.textContent = "Copy JSON"), 1200);
  } catch {
    el.copyJsonBtn.textContent = "Copy failed";
  }
});

document.querySelectorAll("[data-preset]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const preset = btn.getAttribute("data-preset");
    const presets = {
      normal: { crowd_count: 8, mq135_triggered: false, hw484_pulses: 0 },
      warning: { crowd_count: 30, mq135_triggered: false, hw484_pulses: 3 },
      stampede: { crowd_count: 55, mq135_triggered: false, hw484_pulses: 8 },
      fire: { crowd_count: 14, mq135_triggered: true, hw484_pulses: 2 },
      critical: { crowd_count: 58, mq135_triggered: true, hw484_pulses: 9 },
    };
    await fetch(`${baseUrl}/api/mock`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(presets[preset]),
    });
    if (!receiverMode) {
      pollOnce();
    }
  });
});

async function initApp() {
  if (window.location.protocol.startsWith("http")) {
    try {
      const res = await fetch("/api/receiver_info");
      if (res.ok) {
        const info = await res.json();
        if (info.render_mode) {
          baseUrl = window.location.origin;
          el.piUrl.value = baseUrl;
          startPiStream();
          return;
        }
        if (info.receiver_mode) {
          receiverMode = true;
          receiverWebhookUrl = info.webhook_url;
          startWebhookSse();
          return;
        }
      }
    } catch {
      // Not running behind pc_server.py; fall back to direct Pi polling
    }
  }
  startPiStream();
}

initApp();
