const STORAGE_KEYS = {
  piUrl: "stampede_fire_pi_url",
  venue: "sentinel_venue_name",
  camLabel: "sentinel_cam_label",
};

const el = {
  navItems: document.querySelectorAll(".nav-item[data-tab]"),
  tabPanels: document.querySelectorAll(".tab-panel"),
  navAlertBadge: document.getElementById("navAlertBadge"),
  sidebarDot: document.getElementById("sidebarDot"),
  sidebarStatus: document.getElementById("sidebarStatus"),
  connPill: document.getElementById("connPill"),
  connLabel: document.getElementById("connLabel"),
  venueTitle: document.getElementById("venueTitle"),
  todayDate: document.getElementById("todayDate"),
  lastUpdated: document.getElementById("lastUpdated"),
  videoStage: document.getElementById("videoStage"),
  videoStream: document.getElementById("videoStream"),
  videoEmpty: document.getElementById("videoEmpty"),
  camLabelPill: document.getElementById("camLabelPill"),
  camTimePill: document.getElementById("camTimePill"),
  btnOriginal: document.getElementById("btnOriginal"),
  btnHeatmap: document.getElementById("btnHeatmap"),
  fpsLabel: document.getElementById("fpsLabel"),
  fullscreenBtn: document.getElementById("fullscreenBtn"),
  liveBadgeText: document.getElementById("liveBadgeText"),
  segRed: document.getElementById("segRed"),
  segAmber: document.getElementById("segAmber"),
  segGreen: document.getElementById("segGreen"),
  gaugeKnob: document.getElementById("gaugeKnob"),
  safetyScoreVal: document.getElementById("safetyScoreVal"),
  statusChip: document.getElementById("statusChip"),
  statusHeadline: document.getElementById("statusHeadline"),
  statusSummary: document.getElementById("statusSummary"),
  actionBox: document.getElementById("actionBox"),
  actionIcon: document.getElementById("actionIcon"),
  recommendedAction: document.getElementById("recommendedAction"),
  crowdCount: document.getElementById("crowdCount"),
  crowdNote: document.getElementById("crowdNote"),
  smokeStatus: document.getElementById("smokeStatus"),
  smokeNote: document.getElementById("smokeNote"),
  panicStatus: document.getElementById("panicStatus"),
  panicNote: document.getElementById("panicNote"),
  activityList: document.getElementById("activityList"),
  fullAlertsList: document.getElementById("fullAlertsList"),
  historyChart: document.getElementById("historyChart"),
  footerDot: document.getElementById("footerDot"),
  footerStatus: document.getElementById("footerStatus"),
  viewHistoryBtn: document.getElementById("viewHistoryBtn"),
  bellBtn: document.getElementById("bellBtn"),
  openHelpBtn: document.getElementById("openHelpBtn"),
  openEmergencyBtn: document.getElementById("openEmergencyBtn"),
  scoreInfoBtn: document.getElementById("scoreInfoBtn"),
  modalBackdrop: document.getElementById("modalBackdrop"),
  modalTitle: document.getElementById("modalTitle"),
  modalBody: document.getElementById("modalBody"),
  closeModalBtn: document.getElementById("closeModalBtn"),
  settingsForm: document.getElementById("settingsForm"),
  inputVenueName: document.getElementById("inputVenueName"),
  inputCamLabel: document.getElementById("inputCamLabel"),
  inputPiUrl: document.getElementById("inputPiUrl"),
};

let baseUrl = (localStorage.getItem(STORAGE_KEYS.piUrl) || "http://quantumhub:5000").replace(/\/+$/, "");
let venueName = localStorage.getItem(STORAGE_KEYS.venue) || "City Convention Centre";
let camLabel = localStorage.getItem(STORAGE_KEYS.camLabel) || "CAM 01 · Main entrance";
let streamMode = "raw";
let eventSource = null;
let pollTimer = null;
let lastUpdateTime = null;
let receiverMode = false;

el.venueTitle.textContent = venueName;
el.camLabelPill.textContent = camLabel;
el.inputVenueName.value = venueName;
el.inputCamLabel.value = camLabel;
el.inputPiUrl.value = baseUrl;

/* ---------------- SVG 3-Segment Gauge Geometry ---------------- */
function polarToCartesian(cx, cy, r, deg) {
  const rad = (deg * Math.PI) / 180;
  return {
    x: cx + r * Math.cos(rad),
    y: cy - r * Math.sin(rad),
  };
}

function describeArc(cx, cy, r, startDeg, endDeg) {
  const start = polarToCartesian(cx, cy, r, startDeg);
  const end = polarToCartesian(cx, cy, r, endDeg);
  const largeArc = Math.abs(startDeg - endDeg) > 180 ? 1 : 0;
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${r} ${r} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

function initGaugeArcs() {
  el.segRed.setAttribute("d", describeArc(130, 128, 96, 178, 122));
  el.segAmber.setAttribute("d", describeArc(130, 128, 96, 114, 66));
  el.segGreen.setAttribute("d", describeArc(130, 128, 96, 58, 2));
}
initGaugeArcs();

function updateGauge(score) {
  const clamped = Math.max(0, Math.min(100, Number(score) || 0));
  el.safetyScoreVal.textContent = Math.round(clamped);
  const angleDeg = 178 - (clamped / 100) * 176;
  const pt = polarToCartesian(130, 128, 96, angleDeg);
  el.gaugeKnob.setAttribute("cx", pt.x.toFixed(2));
  el.gaugeKnob.setAttribute("cy", pt.y.toFixed(2));

  let strokeColor = "#188c4b";
  if (clamped < 40) strokeColor = "#d93829";
  else if (clamped < 70) strokeColor = "#c77d13";
  el.gaugeKnob.setAttribute("stroke", strokeColor);
}

/* ---------------- Clock & Relative Time ---------------- */
function updateClock() {
  const now = new Date();
  el.todayDate.textContent = now.toLocaleDateString(undefined, {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
  });
  const dayStr = now.toLocaleDateString("en-GB", {
    day: "2-digit",
    month: "short",
    year: "numeric",
  }).toUpperCase();
  const timeStr = now.toLocaleTimeString("en-GB", { hour12: false });
  el.camTimePill.textContent = `${dayStr}  ${timeStr}`;

  if (lastUpdateTime) {
    const diffSec = Math.max(0, Math.round((Date.now() - lastUpdateTime) / 1000));
    el.lastUpdated.textContent = diffSec <= 3 ? "Last updated just now" : `Last updated ${diffSec}s ago`;
  }
}
setInterval(updateClock, 1000);
updateClock();

/* ---------------- Tabs & Modals ---------------- */
function switchTab(tabId) {
  el.navItems.forEach((b) => b.classList.toggle("active", b.dataset.tab === tabId));
  el.tabPanels.forEach((p) => p.classList.toggle("active", p.id === `tab-${tabId}`));
}

el.navItems.forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});
el.viewHistoryBtn.addEventListener("click", () => switchTab("history"));
el.bellBtn.addEventListener("click", () => switchTab("alerts"));

function openModal(title, html) {
  el.modalTitle.textContent = title;
  el.modalBody.innerHTML = html;
  el.modalBackdrop.classList.remove("hidden");
}

function closeModal() {
  el.modalBackdrop.classList.add("hidden");
}

el.closeModalBtn.addEventListener("click", closeModal);
el.modalBackdrop.addEventListener("click", (e) => {
  if (e.target === el.modalBackdrop) closeModal();
});

const EMERGENCY_HTML = `
  <p><strong>If you see fire, smoke, or crowd crushing:</strong></p>
  <ol>
    <li><strong>Open all emergency exits</strong> immediately and keep pathways clear.</li>
    <li><strong>Announce calm exit directions</strong> over the PA / megaphone so people move steadily without running.</li>
    <li><strong>Call Fire / Emergency Services</strong> right away if smoke, flames, or injuries are present.</li>
    <li><strong>Stop incoming entry</strong> at gates until crowd density returns to green (<strong>SAFE</strong>).</li>
  </ol>
`;

el.openEmergencyBtn.addEventListener("click", () => openModal("Emergency Action Steps", EMERGENCY_HTML));
el.openHelpBtn.addEventListener("click", () =>
  openModal(
    "Help & Support",
    `<p><strong>How to read this screen:</strong></p>
     <ul>
       <li><strong>Green (70–100 · SAFE):</strong> Venue is normal. Keep monitoring.</li>
       <li><strong>Amber (40–69 · WARNING):</strong> Crowd or noise is rising. Send staff to check entrances.</li>
       <li><strong>Red (0–39 · ALERT):</strong> Smoke or stampede danger detected. Follow emergency steps immediately.</li>
     </ul>` + EMERGENCY_HTML
  )
);
el.scoreInfoBtn.addEventListener("click", () =>
  openModal(
    "How Safety Score Works",
    `<p>The <strong>0–100 Safety Score</strong> combines live crowd size, crowd rush speed, panic noise, and smoke detection:</p>
     <ul>
       <li><strong>70–100:</strong> Safe venue conditions.</li>
       <li><strong>40–69:</strong> Warning — watch exits and manage crowd flow.</li>
       <li><strong>0–39:</strong> Critical alert — smoke/fire or stampede conditions active.</li>
     </ul>`
  )
);

/* ---------------- Video Controls ---------------- */
function updateVideoSource(frameTs) {
  if (receiverMode) {
    el.videoStream.src = `/latest_frame.jpg?t=${frameTs || Date.now()}`;
  } else {
    el.videoStream.src = `${baseUrl}/video_feed?mode=${streamMode}&t=${Date.now()}`;
  }
}

el.videoStream.addEventListener("load", () => {
  el.videoEmpty.style.display = "none";
});
el.videoStream.addEventListener("error", () => {
  el.videoEmpty.style.display = "block";
});

el.btnOriginal.addEventListener("click", () => {
  streamMode = "raw";
  el.btnOriginal.classList.add("active");
  el.btnHeatmap.classList.remove("active");
  el.fpsLabel.textContent = "24 FPS";
  updateVideoSource();
});

el.btnHeatmap.addEventListener("click", () => {
  streamMode = "heatmap";
  el.btnHeatmap.classList.add("active");
  el.btnOriginal.classList.remove("active");
  el.fpsLabel.textContent = "3s AI";
  updateVideoSource();
});

el.fullscreenBtn.addEventListener("click", () => {
  if (document.fullscreenElement) {
    document.exitFullscreen();
  } else if (el.videoStage.requestFullscreen) {
    el.videoStage.requestFullscreen();
  }
});

/* ---------------- Connection Status ---------------- */
function setConnection(online) {
  el.connPill.classList.toggle("offline", !online);
  el.connLabel.textContent = online ? "Connected" : "Reconnecting";
  el.sidebarDot.className = `dot ${online ? "dot-online" : "dot-offline"}`;
  el.sidebarStatus.textContent = online ? "System online" : "Reconnecting...";
  el.footerDot.className = `dot ${online ? "dot-online" : "dot-offline"}`;
  el.footerStatus.textContent = online
    ? "Monitoring active · Camera and both sensors connected"
    : "Trying to reach Raspberry Pi monitor...";
}

/* ---------------- Render Live Status ---------------- */
function renderStatus(data) {
  if (!data || data.waiting) return;
  lastUpdateTime = Date.now();
  setConnection(true);
  updateGauge(data.safety_score);

  // Status card messaging in plain language
  const st = data.status || "SAFE";
  if (st === "SAFE") {
    el.statusChip.className = "status-chip chip-safe";
    el.statusChip.textContent = "✓ SAFE";
    el.statusHeadline.textContent = "Your venue is safe";
    el.statusSummary.textContent = "Crowd flow is normal. No smoke or panic noise detected.";
    el.actionBox.className = "action-box box-safe";
    el.actionIcon.textContent = "✓";
    el.recommendedAction.textContent = "Keep monitoring as usual.";
  } else if (st === "WARNING") {
    el.statusChip.className = "status-chip chip-warn";
    el.statusChip.textContent = "! WARNING";
    el.statusHeadline.textContent = "Watch venue closely";
    el.statusSummary.textContent = "Crowd or noise activity is higher than normal.";
    el.actionBox.className = "action-box box-warn";
    el.actionIcon.textContent = "!";
    el.recommendedAction.textContent = data.recommended_action || "Send staff to check entrances.";
  } else {
    el.statusChip.className = "status-chip chip-crit";
    if (st === "FIRE_ALERT") {
      el.statusChip.textContent = "⚠ FIRE ALERT";
      el.statusHeadline.textContent = "Smoke or fire detected";
      el.statusSummary.textContent = "Gas sensor triggered. Check the area and prepare evacuation.";
    } else if (st === "STAMPEDE_DETECTED") {
      el.statusChip.textContent = "⚠ STAMPEDE RISK";
      el.statusHeadline.textContent = "Dangerous crowd pressure";
      el.statusSummary.textContent = "Open all exit gates and guide people calmly.";
    } else {
      el.statusChip.textContent = "⚠ EMERGENCY";
      el.statusHeadline.textContent = "Evacuate immediately";
      el.statusSummary.textContent = "Both crowd danger and smoke/fire alerts are active.";
    }
    el.actionBox.className = "action-box box-crit";
    el.actionIcon.textContent = "⚠";
    el.recommendedAction.textContent = data.recommended_action || "Open all exits and evacuate calmly.";
  }

  // Crowd card
  const crowd = data.crowd || {};
  const count = Math.round(Number(crowd.estimated_count || 0));
  el.crowdCount.textContent = count;
  if (data.stampede_detected) {
    el.crowdCount.className = "metric-big state-bad";
    el.crowdNote.textContent = "Dangerous crowd density · Open exits";
  } else if (data.crowd_surge_detected) {
    el.crowdCount.className = "metric-big state-warn";
    el.crowdNote.textContent = `Crowd rising quickly (+${Math.round(data.crowd_surge_delta || 0)})`;
  } else if (data.stampede_risk) {
    el.crowdCount.className = "metric-big state-warn";
    el.crowdNote.textContent = "Venue getting busy · Watch flow";
  } else {
    el.crowdCount.className = "metric-big";
    el.crowdNote.textContent = "Normal flow · No crowd surge";
  }

  // Smoke & gas card
  const s = data.sensors || {};
  if (data.fire_alert || s.mq135_confirmed) {
    el.smokeStatus.textContent = "SMOKE / GAS";
    el.smokeStatus.className = "metric-big state-bad";
    el.smokeNote.textContent = `Smoke detected for ${Math.round(s.mq135_active_duration_sec || 0)} sec`;
  } else if (data.smoke_suspected || s.mq135_triggered) {
    el.smokeStatus.textContent = "CHECKING";
    el.smokeStatus.className = "metric-big state-warn";
    el.smokeNote.textContent = "Smoke sensor triggered · Confirming";
  } else {
    el.smokeStatus.textContent = "CLEAR";
    el.smokeStatus.className = "metric-big state-good";
    el.smokeNote.textContent = "No smoke or gas trigger";
  }

  // Panic noise card
  const panic = s.hw484_panic_level || "CALM";
  const pulses = Number(s.hw484_pulses_in_window || 0);
  el.panicStatus.textContent = panic;
  if (panic === "PANIC") {
    el.panicStatus.className = "metric-big state-bad";
  } else if (panic === "ELEVATED") {
    el.panicStatus.className = "metric-big state-warn";
  } else {
    el.panicStatus.className = "metric-big state-good";
  }
  el.panicNote.textContent = `${pulses} panic burst${pulses === 1 ? "" : "s"} in the last 10 sec`;
}

function formatLocalTime(isoStr) {
  if (!isoStr) return "--:--";
  const d = new Date(isoStr);
  if (Number.isNaN(d.getTime())) return "--:--";
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false });
}

function renderActivity(alerts, currentData) {
  const items = [];
  if (currentData && currentData.status === "SAFE") {
    items.push({
      time: formatLocalTime(currentData.timestamp_utc),
      kind: "ok",
      msg: "All readings normal",
      pill: "Normal",
      pillClass: "pill-normal",
    });
  }

  (alerts || []).forEach((a) => {
    const isCrit = a.severity === "CRITICAL";
    let friendly = a.message || a.type;
    if (a.type === "FIRE_ALERT") friendly = "Smoke or hazardous gas detected";
    else if (a.type === "STAMPEDE_DETECTED") friendly = "High crowd pressure detected";
    else if (a.type === "PANIC_NOISE") friendly = "Loud panic noise bursts detected";
    else if (a.type === "STAMPEDE_RISK") friendly = "Crowd growing near entrance";

    items.push({
      time: formatLocalTime(a.timestamp_utc),
      kind: isCrit ? "crit" : "warn",
      msg: friendly,
      pill: isCrit ? "Alert" : "Warning",
      pillClass: isCrit ? "pill-crit" : "pill-warn",
    });
  });

  const renderRows = (list) =>
    list
      .map(
        (row) => `
      <li class="activity-row">
        <span class="act-time">${row.time}</span>
        <span class="act-icon ${row.kind}">${row.kind === "ok" ? "✓" : "!"}</span>
        <span class="act-msg">${row.msg}</span>
        <span class="act-pill ${row.pillClass}">${row.pill}</span>
      </li>`
      )
      .join("");

  el.activityList.innerHTML = renderRows(items.slice(0, 4));
  el.fullAlertsList.innerHTML = items.length
    ? renderRows(items)
    : `<li class="activity-row"><span class="act-time">--:--</span><span class="act-icon ok">✓</span><span class="act-msg">No alerts recorded. Venue is safe.</span><span class="act-pill pill-normal">Clear</span></li>`;

  const alertCount = (alerts || []).length;
  el.navAlertBadge.textContent = alertCount;
  el.navAlertBadge.classList.toggle("hidden", alertCount === 0);
}

function drawHistoryChart(history) {
  const canvas = el.historyChart;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  ctx.strokeStyle = "#e8ece8";
  ctx.lineWidth = 1;
  for (let i = 1; i < 4; i++) {
    const y = (h / 4) * i;
    ctx.beginPath();
    ctx.moveTo(0, y);
    ctx.lineTo(w, y);
    ctx.stroke();
  }

  if (!history || history.length < 2) {
    ctx.fillStyle = "#66736c";
    ctx.font = "14px sans-serif";
    ctx.fillText("Collecting venue history...", 20, h / 2);
    return;
  }

  const pad = 20;
  const plotW = w - pad * 2;
  const plotH = h - pad * 2;

  ctx.strokeStyle = "#188c4b";
  ctx.lineWidth = 2.8;
  ctx.beginPath();
  history.forEach((pt, idx) => {
    const x = pad + (idx / (history.length - 1)) * plotW;
    const y = pad + (1 - Math.max(0, Math.min(100, pt.safety_score)) / 100) * plotH;
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();

  ctx.strokeStyle = "#2563eb";
  ctx.lineWidth = 2;
  ctx.beginPath();
  history.forEach((pt, idx) => {
    const x = pad + (idx / (history.length - 1)) * plotW;
    const norm = Math.min(1, Number(pt.crowd_count || 0) / 100);
    const y = pad + (1 - norm) * plotH;
    if (idx === 0) ctx.moveTo(x, y);
    else ctx.lineTo(x, y);
  });
  ctx.stroke();
}

/* ---------------- Streaming & Polling ---------------- */
async function pollOnce() {
  try {
    const apiBase = receiverMode ? "" : baseUrl;
    const [statusRes, histRes, alertsRes] = await Promise.all([
      fetch(`${apiBase}/api/status`),
      fetch(`${apiBase}/api/history?limit=60`),
      fetch(`${apiBase}/api/alerts?limit=25`),
    ]);
    if (!statusRes.ok) throw new Error(`HTTP ${statusRes.status}`);
    const statusData = await statusRes.json();
    renderStatus(statusData);

    const alertsData = alertsRes.ok ? await alertsRes.json() : { alerts: [] };
    renderActivity(alertsData.alerts || [], statusData);

    if (histRes.ok) {
      const histData = await histRes.json();
      drawHistoryChart(histData.history || []);
    }
  } catch {
    setConnection(false);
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

  updateVideoSource();
  pollOnce();

  eventSource = new EventSource(`${baseUrl}/api/stream`);
  eventSource.onmessage = (evt) => {
    try {
      const bundle = JSON.parse(evt.data);
      if (bundle.status_data) {
        renderStatus(bundle.status_data);
      }
      if (Array.isArray(bundle.alerts)) {
        renderActivity(bundle.alerts, bundle.status_data);
      }
      if (Array.isArray(bundle.history)) {
        drawHistoryChart(bundle.history);
      }
    } catch {
      // ignore malformed SSE frame
    }
  };
  eventSource.onerror = () => {
    setConnection(false);
    if (!pollTimer) {
      pollTimer = setInterval(pollOnce, 2500);
    }
  };
  eventSource.onopen = () => {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  };
}

function startWebhookReceiverSse() {
  if (eventSource) eventSource.close();
  eventSource = new EventSource("/events");
  eventSource.onmessage = (evt) => {
    try {
      const msg = JSON.parse(evt.data);
      if (msg.status_data) renderStatus(msg.status_data);
      if (msg.has_frame) updateVideoSource(msg.frame_ts);
      pollOnce();
    } catch {
      // ignore
    }
  };
  eventSource.onerror = () => setConnection(false);
}

/* ---------------- Settings ---------------- */
el.settingsForm.addEventListener("submit", (e) => {
  e.preventDefault();
  venueName = el.inputVenueName.value.trim() || "City Convention Centre";
  camLabel = el.inputCamLabel.value.trim() || "CAM 01 · Main entrance";
  baseUrl = (el.inputPiUrl.value.trim() || "http://quantumhub:5000").replace(/\/+$/, "");

  localStorage.setItem(STORAGE_KEYS.venue, venueName);
  localStorage.setItem(STORAGE_KEYS.camLabel, camLabel);
  localStorage.setItem(STORAGE_KEYS.piUrl, baseUrl);

  el.venueTitle.textContent = venueName;
  el.camLabelPill.textContent = camLabel;
  if (!receiverMode) {
    startPiStream();
  }
  switchTab("overview");
});

async function init() {
  if (window.location.protocol.startsWith("http")) {
    try {
      const res = await fetch("/api/receiver_info");
      if (res.ok) {
        const info = await res.json();
        if (info.render_mode) {
          baseUrl = window.location.origin;
          el.inputPiUrl.value = baseUrl;
          startPiStream();
          return;
        }
        if (info.receiver_mode) {
          receiverMode = true;
          startWebhookReceiverSse();
          return;
        }
      }
    } catch {
      // Direct Pi connection
    }
  }
  startPiStream();
}

init();
