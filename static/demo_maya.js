let customersData = {};
let currentCallSid = null;
let pollTimer = null;
let isPolling = false;
let terminalHandledForSid = null;
let noAnswerSpeechTimer = null;
let durationTimer = null;
let callStartedAt = null;
let lastRenderedCount = 0;

const TERMINAL_STATUSES = new Set(["completed", "busy", "no-answer", "failed", "canceled"]);

const customerSelect = document.getElementById("customerSelect");
const custAvatar = document.getElementById("custAvatar");
const custName = document.getElementById("custName");
const custLoan = document.getElementById("custLoan");
const custAmount = document.getElementById("custAmount");
const custDueDate = document.getElementById("custDueDate");
const custPhone = document.getElementById("custPhone");
const custDob = document.getElementById("custDob");
const custRiskTag = document.getElementById("custRiskTag");
const startCallBtn = document.getElementById("startCallBtn");
const endCallBtn = document.getElementById("endCallBtn");
const callStatusText = document.getElementById("callStatusText");
const transcriptContainer = document.getElementById("transcriptContainer");
const activeCallSidEl = document.getElementById("activeCallSid");
const outcomeBadge = document.getElementById("outcomeBadge");
const outcomeDetails = document.getElementById("outcomeDetails");
const tunnelStatusBadge = document.getElementById("tunnelStatusBadge");
const kpiTotalCalls = document.getElementById("kpiTotalCalls");
const kpiTotalPtps = document.getElementById("kpiTotalPtps");
const kpiExposure = document.getElementById("kpiExposure");
const kpiCallTimer = document.getElementById("kpiCallTimer");
const kpiTimerSub = document.getElementById("kpiTimerSub");
const recentCallsList = document.getElementById("recentCallsList");
const stageSteps = Array.from(document.querySelectorAll("#stageStepper .step"));
const sendSmsBtn = document.getElementById("sendSmsBtn");
const smsLog = document.getElementById("smsLog");
const toastContainer = document.getElementById("toastContainer");
const themeToggleBtn = document.getElementById("themeToggleBtn");
const toggleAddCustomerBtn = document.getElementById("toggleAddCustomerBtn");
const addCustomerForm = document.getElementById("addCustomerForm");
const voiceWave = document.getElementById("voiceWave");

let audioCtx = null;
let ringInterval = null;
let ringSecondToneTimer = null;
let activeRingNodes = [];

function ensureAudioCtx() {
  if (!audioCtx) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    if (Ctx) audioCtx = new Ctx();
  }
  if (audioCtx && audioCtx.state === "suspended") {
    audioCtx.resume().catch(() => {});
  }
  return audioCtx;
}

function playTone(freqs, durationSec, gainVal = 0.08, trackRing = false) {
  const ctx = ensureAudioCtx();
  if (!ctx) return;
  const now = ctx.currentTime;
  const master = ctx.createGain();
  master.gain.setValueAtTime(0.001, now);
  master.gain.exponentialRampToValueAtTime(gainVal, now + 0.02);
  master.gain.setValueAtTime(gainVal, now + Math.max(0.03, durationSec - 0.03));
  master.gain.exponentialRampToValueAtTime(0.0001, now + durationSec);
  master.connect(ctx.destination);

  freqs.forEach((f) => {
    const osc = ctx.createOscillator();
    osc.type = "sine";
    osc.frequency.setValueAtTime(f, now);
    osc.connect(master);
    osc.start(now);
    osc.stop(now + durationSec + 0.01);
    if (trackRing) {
      activeRingNodes.push({ osc, master });
    }
  });
}

function playRingCycle() {
  if (!ringInterval) return;
  // Standard Indian/UK dual-tone ringback cadence: 400Hz + 450Hz (0.4s ON, 0.2s OFF, 0.4s ON)
  playTone([400, 450], 0.4, 0.07, true);
  if (ringSecondToneTimer) clearTimeout(ringSecondToneTimer);
  ringSecondToneTimer = setTimeout(() => {
    ringSecondToneTimer = null;
    if (ringInterval) playTone([400, 450], 0.4, 0.07, true);
  }, 600);
}

function startRingtone() {
  stopRingtone();
  ensureAudioCtx();
  ringInterval = setInterval(playRingCycle, 3000);
  playRingCycle();
}

function stopRingtone() {
  if (ringInterval) {
    clearInterval(ringInterval);
    ringInterval = null;
  }
  if (ringSecondToneTimer) {
    clearTimeout(ringSecondToneTimer);
    ringSecondToneTimer = null;
  }
  activeRingNodes.forEach(({ osc, master }) => {
    try { osc.stop(); } catch {}
    try { osc.disconnect(); } catch {}
    try { master.disconnect(); } catch {}
  });
  activeRingNodes = [];
}

function playCallCutSound() {
  stopRingtone();
  // Realistic 3-beep disconnect / call-cut tone
  [0, 260, 520].forEach((delay) => {
    setTimeout(() => playTone([480, 620], 0.18, 0.09), delay);
  });
}

function speakNoAnswerNotice() {
  try {
    if (noAnswerSpeechTimer) {
      clearTimeout(noAnswerSpeechTimer);
      noAnswerSpeechTimer = null;
    }
    if (!("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    noAnswerSpeechTimer = setTimeout(() => {
      noAnswerSpeechTimer = null;
      try {
        window.speechSynthesis.cancel();
        const utter = new SpeechSynthesisUtterance("Person not answer. Please try again later.");
        utter.lang = "en-IN";
        utter.rate = 0.98;
        window.speechSynthesis.speak(utter);
      } catch {
        // ignore speech synthesis errors
      }
    }, 820);
  } catch {
    // ignore speech synthesis errors
  }
}

function initVoiceWaveform() {
  if (!voiceWave) return;
  voiceWave.querySelectorAll("span").forEach((bar, idx) => {
    bar.style.setProperty("--bar-peak", `${14 + ((idx * 11) % 18)}px`);
    bar.style.setProperty("--bar-delay", `${(idx % 6) * 90}ms`);
  });
}

function setWaveActive(active) {
  if (voiceWave) voiceWave.classList.toggle("active", Boolean(active));
}

function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function initThemeToggle() {
  const saved = localStorage.getItem("maya_console_theme") || "light";
  if (saved === "dark") {
    document.documentElement.setAttribute("data-theme", "dark");
  }
  if (!themeToggleBtn) return;
  themeToggleBtn.addEventListener("click", () => {
    const isDark = document.documentElement.getAttribute("data-theme") === "dark";
    if (isDark) {
      document.documentElement.removeAttribute("data-theme");
      localStorage.setItem("maya_console_theme", "light");
    } else {
      document.documentElement.setAttribute("data-theme", "dark");
      localStorage.setItem("maya_console_theme", "dark");
    }
  });
}

function showToast(message, type = "info") {
  if (!toastContainer || !message) return;
  const toast = document.createElement("div");
  toast.className = `toast toast-${type}`;
  toast.textContent = message;
  toastContainer.appendChild(toast);
  setTimeout(() => {
    toast.classList.add("toast-out");
    setTimeout(() => toast.remove(), 240);
  }, 3200);
}

function getInitials(name) {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (!parts.length) return "--";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

function setCallStatus(text, stateClass = "status-idle") {
  if (!callStatusText) return;
  callStatusText.innerHTML = `<span class="status-indicator ${stateClass}"></span><span>${escapeHtml(text)}</span>`;
}

function setStepper(activeStep) {
  stageSteps.forEach((stepEl) => {
    const num = Number(stepEl.dataset.step);
    stepEl.classList.toggle("active", num === activeStep);
    stepEl.classList.toggle("completed", num < activeStep);
  });
}

function formatTimer(seconds) {
  const mins = String(Math.floor(seconds / 60)).padStart(2, "0");
  const secs = String(seconds % 60).padStart(2, "0");
  return `${mins}:${secs}`;
}

function startDurationTimer() {
  stopDurationTimer();
  callStartedAt = Date.now();
  if (kpiCallTimer) kpiCallTimer.textContent = "00:00";
  if (kpiTimerSub) kpiTimerSub.textContent = "Live";
  durationTimer = setInterval(() => {
    const elapsed = Math.floor((Date.now() - callStartedAt) / 1000);
    if (kpiCallTimer) kpiCallTimer.textContent = formatTimer(elapsed);
  }, 1000);
}

function stopDurationTimer(finalSeconds = null) {
  if (durationTimer) {
    clearInterval(durationTimer);
    durationTimer = null;
  }
  if (finalSeconds !== null && kpiCallTimer) {
    kpiCallTimer.textContent = formatTimer(Number(finalSeconds) || 0);
  }
  if (kpiTimerSub && !currentCallSid) {
    kpiTimerSub.textContent = "Idle";
  }
}

function renderSelectedCustomer() {
  const cid = customerSelect ? customerSelect.value : "";
  const c = customersData[cid];
  const hasCustomer = Boolean(c);

  if (startCallBtn) startCallBtn.disabled = !hasCustomer || Boolean(currentCallSid);
  if (sendSmsBtn) sendSmsBtn.disabled = !hasCustomer;

  if (!c) {
    if (custAvatar) custAvatar.textContent = "--";
    if (custName) custName.textContent = "No customer selected";
    if (custLoan) custLoan.textContent = "—";
    if (custAmount) custAmount.textContent = "—";
    if (custDueDate) custDueDate.textContent = "—";
    if (custPhone) custPhone.textContent = "—";
    if (custDob) custDob.textContent = "—";
    if (custRiskTag) custRiskTag.textContent = "—";
    if (kpiExposure) kpiExposure.textContent = "—";
    if (!currentCallSid) setCallStatus("Add or select a borrower", "status-idle");
    return;
  }

  const formattedAmount = `₹${Number(c.overdue_amount || 0).toLocaleString("en-IN")}`;
  if (custAvatar) custAvatar.textContent = getInitials(c.name);
  if (custName) custName.textContent = c.name || cid;
  if (custLoan) custLoan.textContent = c.loan_id || "—";
  if (custAmount) custAmount.textContent = formattedAmount;
  if (custDueDate) custDueDate.textContent = c.due_date || "—";
  if (custPhone) custPhone.textContent = c.phone_number || "—";
  if (custDob) custDob.textContent = c.date_of_birth || "—";
  if (custRiskTag) custRiskTag.textContent = "OVERDUE";
  if (kpiExposure) kpiExposure.textContent = formattedAmount;
  if (!currentCallSid) setCallStatus("Ready", "status-idle");
}

function renderTranscript(entries) {
  if (!transcriptContainer || !entries || entries.length === 0) return;
  if (entries.length === lastRenderedCount) return;

  if (lastRenderedCount === 0) {
    transcriptContainer.innerHTML = "";
  }
  for (let i = lastRenderedCount; i < entries.length; i++) {
    const item = entries[i];
    const isMaya = item.speaker === "Maya";
    const row = document.createElement("div");
    row.className = `msg-row ${isMaya ? "maya" : "customer"}`;
    row.innerHTML = `
      <div class="msg-meta">${escapeHtml(item.speaker)} · ${escapeHtml(item.timestamp || "")}</div>
      <div class="msg-bubble">${escapeHtml(item.text)}</div>
    `;
    transcriptContainer.appendChild(row);
  }
  lastRenderedCount = entries.length;
  transcriptContainer.scrollTop = transcriptContainer.scrollHeight;
}

async function pollTranscript() {
  if (!currentCallSid || isPolling) return;
  const sid = currentCallSid;
  isPolling = true;
  try {
    const res = await fetch(`/api/demo/transcript/${encodeURIComponent(sid)}`);
    if (!res.ok) return;
    const data = await res.json();
    const status = data.call_status || "unknown";

    renderTranscript(data.transcript || []);

    const turns = (data.transcript || []).length;
    if (TERMINAL_STATUSES.has(status)) {
      if (terminalHandledForSid === sid) return;
      terminalHandledForSid = sid;
      clearInterval(pollTimer);
      pollTimer = null;
      currentCallSid = null;

      stopRingtone();
      playCallCutSound();
      const isNoAnswer = status === "no-answer" || status === "busy";
      if (isNoAnswer) {
        if (outcomeBadge) outcomeBadge.textContent = "Not Answered";
        if (outcomeDetails) outcomeDetails.textContent = "Person not answer";
        showToast("Person not answer", "info");
        speakNoAnswerNotice();
      } else {
        showToast(`Call ${status}`, "info");
      }

      // Immediately restore normal ready state when call ends
      stopDurationTimer(0);
      if (kpiTimerSub) kpiTimerSub.textContent = "Idle";
      if (activeCallSidEl) activeCallSidEl.textContent = "Ready";
      setCallStatus(customerSelect?.value ? "Ready" : "Add or select a borrower", "status-idle");
      setStepper(0);
      if (endCallBtn) endCallBtn.classList.add("hidden");
      setWaveActive(false);
      if (startCallBtn) startCallBtn.disabled = !customerSelect?.value;
      loadStats();
      loadSmsLogs();
    } else if (status === "in-progress") {
      stopRingtone();
      setCallStatus("Call in progress", "status-live");
      setWaveActive(true);
      setStepper(turns >= 5 ? 3 : turns >= 3 ? 2 : 1);
    } else if (status === "ringing") {
      if (!ringInterval) startRingtone();
      setCallStatus("Ringing...", "status-ringing");
      setWaveActive(true);
    } else {
      stopRingtone();
      setCallStatus(`Connecting (${status})...`, "status-ringing");
      setWaveActive(true);
    }

    if (data.ptp) {
      if (outcomeBadge) outcomeBadge.textContent = "PTP Recorded";
      if (outcomeDetails) {
        outcomeDetails.textContent = `Promised ₹${Number(data.ptp.amount).toLocaleString("en-IN")} on ${data.ptp.promise_date}`;
      }
    } else if (data.disposition) {
      if (data.disposition.code === "NO_ANSWER") {
        if (outcomeBadge) outcomeBadge.textContent = "Not Answered";
        if (outcomeDetails) outcomeDetails.textContent = "Person not answer";
      } else {
        if (outcomeBadge) outcomeBadge.textContent = data.disposition.code;
        if (outcomeDetails) outcomeDetails.textContent = data.disposition.reason || data.disposition.code;
      }
    }
  } catch (err) {
    console.error("Transcript poll error:", err);
  } finally {
    isPolling = false;
  }
}

async function startCall() {
  const cid = customerSelect ? customerSelect.value : "";
  if (!cid) return;

  if (startCallBtn) startCallBtn.disabled = true;
  setCallStatus("Connecting...", "status-ringing");
  ensureAudioCtx();
  stopRingtone();
  terminalHandledForSid = null;
  if (noAnswerSpeechTimer) {
    clearTimeout(noAnswerSpeechTimer);
    noAnswerSpeechTimer = null;
  }
  if ("speechSynthesis" in window) {
    try { window.speechSynthesis.cancel(); } catch {}
  }
  lastRenderedCount = 0;
  if (transcriptContainer) {
    transcriptContainer.innerHTML = `<div class="empty-state"><div class="empty-title">Dialing...</div></div>`;
  }

  try {
    const res = await fetch("/api/demo/call", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ customer_id: cid }),
    });
    const data = await res.json();
    if (!res.ok || !data.success) {
      stopRingtone();
      showToast(data.error || "Failed to start call", "error");
      setCallStatus("Ready", "status-idle");
      if (startCallBtn) startCallBtn.disabled = false;
      return;
    }

    currentCallSid = data.call_sid;
    if (activeCallSidEl) activeCallSidEl.textContent = currentCallSid;
    if (endCallBtn) endCallBtn.classList.remove("hidden");
    setWaveActive(true);
    setStepper(1);
    startDurationTimer();
    if (pollTimer) clearInterval(pollTimer);
    pollTimer = setInterval(pollTranscript, 500);
    showToast("Call initiated", "success");
    loadStats();
  } catch {
    stopRingtone();
    showToast("Network error starting call", "error");
    setCallStatus("Ready", "status-idle");
    if (startCallBtn) startCallBtn.disabled = false;
  }
}

async function hangupCall() {
  if (!currentCallSid) return;
  stopRingtone();
  try {
    await fetch(`/api/demo/call/${encodeURIComponent(currentCallSid)}/hangup`, { method: "POST" });
    showToast("Call disconnected", "info");
    isPolling = false;
    await pollTranscript();
  } catch {
    showToast("Failed to hang up call", "error");
  }
}

async function loadCustomers() {
  try {
    const res = await fetch("/api/demo/customers");
    if (!res.ok) return;
    const list = await res.json();
    customersData = {};
    if (!customerSelect) return;
    customerSelect.innerHTML = "";
    if (!Array.isArray(list) || list.length === 0) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "No customers available";
      customerSelect.appendChild(opt);
    } else {
      list.forEach((c) => {
        customersData[c.customer_id] = c;
        const opt = document.createElement("option");
        opt.value = c.customer_id;
        opt.textContent = (c.name || c.customer_id).trim();
        customerSelect.appendChild(opt);
      });
    }
    renderSelectedCustomer();
    loadSmsLogs();
  } catch (err) {
    console.error("Failed to load customers:", err);
  }
}

async function loadStats() {
  try {
    const res = await fetch("/api/demo/stats");
    if (!res.ok) return;
    const data = await res.json();
    if (kpiTotalCalls) kpiTotalCalls.textContent = String(data.total_calls ?? 0);
    if (kpiTotalPtps) kpiTotalPtps.textContent = String(data.total_ptps ?? 0);
    if (tunnelStatusBadge) {
      if (data.tunnel_active && data.twilio_configured) {
        tunnelStatusBadge.className = "status-pill pill-live";
        tunnelStatusBadge.innerHTML = `<span class="pulse-dot"></span><span>Ngrok + Twilio Live</span>`;
      } else if (data.tunnel_active) {
        tunnelStatusBadge.className = "status-pill pill-neutral";
        tunnelStatusBadge.innerHTML = `<span class="status-dot-static"></span><span>Ngrok Active</span>`;
      } else {
        tunnelStatusBadge.className = "status-pill pill-neutral";
        tunnelStatusBadge.innerHTML = `<span class="status-dot-static"></span><span>Local Mode</span>`;
      }
    }
    if (recentCallsList) {
      const calls = data.latest_calls || [];
      recentCallsList.innerHTML = calls.length
        ? calls
            .map((c) => {
              const label = c.status === "no-answer" || c.status === "busy" ? "Person not answer" : c.status;
              return `<div class="recent-call-item"><span><strong>${escapeHtml(c.customer_name)}</strong> · ${escapeHtml(label)}</span><span class="mono-chip">${c.duration}s</span></div>`;
            })
            .join("")
        : `<div class="recent-empty">No calls yet</div>`;
    }
  } catch (err) {
    console.error("Failed to load stats:", err);
  }
}

async function loadSmsLogs() {
  if (!smsLog) return;
  const cid = customerSelect ? customerSelect.value : "";
  if (!cid) {
    smsLog.textContent = "";
    return;
  }
  try {
    const res = await fetch(`/api/demo/whatsapp/logs?customer_id=${encodeURIComponent(cid)}&limit=3`);
    if (!res.ok) return;
    const logs = await res.json();
    smsLog.innerHTML = logs.length
      ? logs.map((l) => `<div class="sms-log-item">SMS · ${escapeHtml(l.status)} · ${escapeHtml(l.created_at || "")}</div>`).join("")
      : "";
  } catch {
    // ignore
  }
}

async function sendSmsLink() {
  const cid = customerSelect ? customerSelect.value : "";
  if (!cid) {
    showToast("Select a borrower first", "error");
    return;
  }
  try {
    const res = await fetch("/api/demo/sms/send", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ customer_id: cid }),
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast("SMS payment link sent", "success");
      loadSmsLogs();
    } else {
      showToast(data.error || "Failed to send SMS", "error");
    }
  } catch {
    showToast("Error sending SMS", "error");
  }
}

if (toggleAddCustomerBtn && addCustomerForm) {
  toggleAddCustomerBtn.addEventListener("click", () => {
    addCustomerForm.classList.toggle("hidden");
  });
  addCustomerForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const payload = {
      customer_id: document.getElementById("newCustId").value,
      name: document.getElementById("newCustName").value,
      phone_number: document.getElementById("newCustPhone").value,
      date_of_birth: document.getElementById("newCustDob").value,
      overdue_amount: document.getElementById("newCustAmount").value,
      due_date: document.getElementById("newCustDue").value,
      loan_id: document.getElementById("newCustLoan").value,
    };
    const res = await fetch("/api/demo/customers", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (res.ok && data.success) {
      showToast(`Customer ${data.customer_id} added`, "success");
      addCustomerForm.reset();
      addCustomerForm.classList.add("hidden");
      await loadCustomers();
      customerSelect.value = data.customer_id;
      renderSelectedCustomer();
    } else {
      showToast(data.error || "Failed to add customer", "error");
    }
  });
}

if (customerSelect) {
  customerSelect.addEventListener("change", () => {
    renderSelectedCustomer();
    loadSmsLogs();
  });
}
if (startCallBtn) startCallBtn.addEventListener("click", startCall);
if (endCallBtn) endCallBtn.addEventListener("click", hangupCall);
if (sendSmsBtn) sendSmsBtn.addEventListener("click", sendSmsLink);

initThemeToggle();
initVoiceWaveform();
loadCustomers();
loadStats();
