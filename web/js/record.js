import {
  api, clientId, describeDuration, fa, fillConfig, formatClock, getConfig,
  KIND_LABELS, REGISTER_LABELS, renderText, store, tg, toast, upload,
} from "/static/js/common.js";

const $ = (id) => document.getElementById(id);
const els = {
  kindFilter: $("kind-filter"),
  meta: $("prompt-meta"),
  text: $("prompt-text"),
  source: $("prompt-source"),
  skip: $("skip-btn"),
  micError: $("mic-error"),
  reviewCard: $("review-card"),
  playback: $("playback"),
  shortWarning: $("short-warning"),
  form: $("submit-form"),
  email: $("email"),
  name: $("display-name"),
  credit: $("credit"),
  consent: $("consent"),
  formError: $("form-error"),
  progress: $("upload-progress"),
  submit: $("submit-btn"),
  record: $("record-btn"),
  dockTitle: $("dock-title"),
  dockSub: $("dock-sub"),
  timer: $("timer"),
  meter: $("meter"),
  introSub: $("intro-sub"),
  formSub: $("form-sub"),
  emailOptional: $("email-optional"),
};

// Ordered by preference. Safari only supports audio/mp4.
const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm", "audio/mp4"];
const EXT = { "audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a" };

/** @type {"loading"|"idle"|"recording"|"review"|"uploading"} */
let state = "loading";
let prompt = null;
let kind = store.get("kind", "");
let maxDurationS = 420;

let stream = null;
let recorder = null;
let chunks = [];
let startedAt = 0;
let tickTimer = null;
let audioCtx = null;
let analyser = null;
let meterFrame = null;
let levels = [];
let take = null; // { blob, durationMs, url }

// ---------------------------------------------------------------- UI state

function setState(next) {
  state = next;
  const recording = state === "recording";
  els.record.classList.toggle("is-recording", recording);
  els.record.disabled = state === "loading" || state === "uploading" || !prompt;
  els.record.setAttribute(
    "aria-label",
    recording ? "پایان ضبط" : state === "review" ? "ضبط دوباره" : "شروع ضبط",
  );
  els.skip.disabled = recording || state === "uploading";
  els.kindFilter.querySelectorAll("button").forEach((b) => (b.disabled = recording || state === "uploading"));
  els.reviewCard.hidden = !(state === "review" || state === "uploading");
  els.form.hidden = els.reviewCard.hidden;
  els.submit.disabled = state === "uploading";
  els.progress.hidden = state !== "uploading";
  tg.setClosingConfirmation(state === "recording" || state === "review" || state === "uploading");

  if (state === "recording") {
    els.dockTitle.textContent = "در حال ضبط…";
    els.dockSub.textContent = "بعد از خواندن کل متن، دوباره دکمه را بزنید";
  } else if (state === "review") {
    els.dockTitle.textContent = "ضبط تمام شد";
    els.dockSub.textContent = "گوش بدهید و ارسال کنید، یا دوباره ضبط کنید";
    els.timer.textContent = formatClock(take.durationMs / 1000);
  } else if (state === "uploading") {
    els.dockTitle.textContent = "در حال ارسال…";
    els.dockSub.textContent = "چند لحظه صبر کنید";
  } else {
    els.dockTitle.textContent = "آماده‌ی ضبط";
    if (tg.active) els.dockSub.textContent = "دکمه را بزنید و متن را بخوانید";
    else els.dockSub.innerHTML = "دکمه را بزنید یا <kbd>Space</kbd>";
    els.timer.textContent = formatClock(0);
  }
}

function showError(el, msg) {
  el.textContent = msg;
  el.hidden = !msg;
}

// ------------------------------------------------------------------ prompts

async function loadPrompt() {
  discardTake();
  setState("loading");
  els.text.classList.add("is-loading");
  const params = new URLSearchParams();
  if (prompt) params.set("exclude", prompt.id);
  if (kind) params.set("kind", kind);
  try {
    prompt = await api(`/api/prompts/next?${params}`);
    renderText(els.text, prompt.text);
    els.text.classList.remove("is-loading");
    els.meta.replaceChildren(
      ...[KIND_LABELS[prompt.kind], REGISTER_LABELS[prompt.register], describeDuration(prompt.est_seconds)].map(
        (label) => Object.assign(document.createElement("span"), { className: "chip", textContent: label }),
      ),
    );
  } catch (err) {
    prompt = null;
    renderText(els.text, err.message);
    els.meta.replaceChildren();
  }
  renderSource(prompt);
  setState("idle");
}

/** "ایده از: <book, chapter>" under the text. It is a credit, not part of the reading. */
function renderSource(p) {
  els.source.hidden = !p?.source;
  if (!p?.source) return els.source.replaceChildren();
  const name = document.createElement(p.source_url ? "a" : "span");
  name.textContent = p.source;
  if (p.source_url) Object.assign(name, { href: p.source_url, target: "_blank", rel: "noopener" });
  els.source.replaceChildren("ایده از: ", name, " (این خط را نخوانید)");
}

function confirmDiscard() {
  return state !== "review" || confirm("صدای ضبط‌شده ارسال نشده است. آن را دور بریزیم؟");
}

els.skip.addEventListener("click", () => confirmDiscard() && loadPrompt());

function syncKindButtons() {
  els.kindFilter.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.kind === kind)));
}
els.kindFilter.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-kind]");
  if (!btn || btn.dataset.kind === kind || !confirmDiscard()) return;
  kind = btn.dataset.kind;
  store.set("kind", kind);
  syncKindButtons();
  loadPrompt();
});

// ---------------------------------------------------------------- recording

function micErrorMessage(err) {
  if (tg.active) return telegramMicErrorMessage(err);
  switch (err && err.name) {
    case "NotAllowedError":
    case "SecurityError":
      return "اجازه‌ی دسترسی به میکروفون داده نشد. از تنظیمات مرورگر، دسترسی میکروفون را برای این سایت فعال کنید.";
    case "NotFoundError":
      return "میکروفونی پیدا نشد. یک میکروفون وصل کنید و دوباره امتحان کنید.";
    case "NotReadableError":
      return "میکروفون در دسترس نیست؛ شاید برنامه‌ی دیگری از آن استفاده می‌کند.";
    default:
      return "شروع ضبط ممکن نشد. مرورگر را به‌روز کنید یا مرورگر دیگری امتحان کنید.";
  }
}

const SITE_FALLBACK = "اگر درست نشد، همین کار را در مرورگر و در سایت hammseda.ir انجام دهید.";

function telegramMicErrorMessage(err) {
  if (err?.name === "NotAllowedError" || err?.name === "SecurityError") {
    return "تلگرام اجازه‌ی دسترسی به میکروفون ندارد. در تنظیمات گوشی، دسترسی میکروفون را برای Telegram فعال کنید و مینی‌اپ را دوباره باز کنید. " + SITE_FALLBACK;
  }
  if (err?.name === "NotFoundError") return "میکروفونی پیدا نشد. " + SITE_FALLBACK;
  return "این نسخه‌ی تلگرام اجازه‌ی ضبط صدا نمی‌دهد. تلگرام را به‌روز کنید. " + SITE_FALLBACK;
}

async function startRecording() {
  showError(els.micError, "");
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
    showError(
      els.micError,
      tg.active
        ? telegramMicErrorMessage(null)
        : "این مرورگر از ضبط صدا پشتیبانی نمی‌کند. لطفاً از نسخه‌ی جدید Chrome، Firefox یا Safari استفاده کنید.",
    );
    return;
  }
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: false, noiseSuppression: false, autoGainControl: true },
    });
  } catch (err) {
    showError(els.micError, micErrorMessage(err));
    return;
  }
  discardTake();
  const mimeType = MIME_CANDIDATES.find((t) => MediaRecorder.isTypeSupported(t)) || "";
  recorder = new MediaRecorder(stream, { ...(mimeType && { mimeType }), audioBitsPerSecond: 64000 });
  chunks = [];
  recorder.ondataavailable = (e) => e.data.size && chunks.push(e.data);
  recorder.onstop = finishRecording;
  recorder.start(1000);
  startedAt = performance.now();
  startMeter();
  tickTimer = setInterval(tick, 200);
  setState("recording");
}

function tick() {
  const s = (performance.now() - startedAt) / 1000;
  els.timer.textContent = formatClock(s);
  if (s >= maxDurationS) {
    stopRecording();
    toast("به حداکثر زمان ضبط رسیدید.");
  }
}

function stopRecording() {
  if (!recorder || recorder.state === "inactive") return;
  take = { durationMs: Math.round(performance.now() - startedAt) };
  recorder.stop();
}

function finishRecording() {
  clearInterval(tickTimer);
  stopMeter();
  stream?.getTracks().forEach((t) => t.stop());
  stream = null;
  const type = (recorder.mimeType || chunks[0]?.type || "audio/webm").split(";")[0];
  take.blob = new Blob(chunks, { type });
  take.url = URL.createObjectURL(take.blob);
  recorder = null;
  chunks = [];
  els.playback.src = take.url;
  els.shortWarning.hidden = !(prompt && take.durationMs / 1000 < prompt.est_seconds * 0.4);
  showError(els.formError, "");
  setState("review");
  els.reviewCard.scrollIntoView({ behavior: "smooth", block: "start" });
}

function discardTake() {
  if (take?.url) URL.revokeObjectURL(take.url);
  take = null;
  els.playback.removeAttribute("src");
  els.playback.load();
}

els.record.addEventListener("click", () => {
  if (state === "recording") stopRecording();
  else if (state === "idle" || state === "review") startRecording();
});

document.addEventListener("keydown", (e) => {
  if (e.code !== "Space" || e.repeat) return;
  if (e.target.closest("input, textarea, button, a, audio, select, summary")) return;
  e.preventDefault();
  els.record.click();
});

window.addEventListener("beforeunload", (e) => {
  if (state === "recording" || state === "review" || state === "uploading") e.preventDefault();
});

// -------------------------------------------------------------------- meter

function startMeter() {
  try {
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    analyser = audioCtx.createAnalyser();
    analyser.fftSize = 1024;
    audioCtx.createMediaStreamSource(stream).connect(analyser);
  } catch {
    return; // meter is decorative
  }
  const canvas = els.meter;
  const dpr = window.devicePixelRatio || 1;
  canvas.width = canvas.clientWidth * dpr;
  canvas.height = canvas.clientHeight * dpr;
  const ctx = canvas.getContext("2d");
  const buf = new Float32Array(analyser.fftSize);
  const color = getComputedStyle(document.documentElement).getPropertyValue("--record").trim() || "#dc3d43";
  const barW = 3 * dpr;
  const gap = 2 * dpr;
  const maxBars = Math.floor(canvas.width / (barW + gap));
  levels = [];

  const draw = () => {
    analyser.getFloatTimeDomainData(buf);
    let sum = 0;
    for (const v of buf) sum += v * v;
    const rms = Math.sqrt(sum / buf.length);
    levels.push(Math.min(1, rms * 4));
    if (levels.length > maxBars) levels.shift();
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = color;
    // newest bar on the left side (reading direction is RTL)
    levels.forEach((lvl, i) => {
      const h = Math.max(2 * dpr, lvl * canvas.height);
      const x = (levels.length - 1 - i) * (barW + gap);
      ctx.fillRect(x, (canvas.height - h) / 2, barW, h);
    });
    meterFrame = requestAnimationFrame(draw);
  };
  draw();
}

function stopMeter() {
  cancelAnimationFrame(meterFrame);
  audioCtx?.close();
  audioCtx = null;
  analyser = null;
  const ctx = els.meter.getContext("2d");
  ctx.clearRect(0, 0, els.meter.width, els.meter.height);
}

// ------------------------------------------------------------------- submit

const EMAIL_RE = /^[^@\s]+@[^@\s]+\.[^@\s]{2,}$/;

function restoreContributor() {
  const saved = store.get("contributor", null);
  const tgName = tg.user ? [tg.user.first_name, tg.user.last_name].filter(Boolean).join(" ") : "";
  els.email.value = saved?.email || "";
  els.name.value = saved ? saved.name || "" : tgName;
  els.credit.checked = !!saved?.credit;
  els.consent.checked = false; // consent is given again for every recording
}

els.form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!take?.blob || state !== "review") return;

  const email = els.email.value.trim();
  const name = els.name.value.trim();
  // In Telegram the account identifies the contributor, so email is optional.
  if ((email || !tg.active) && !EMAIL_RE.test(email)) {
    showError(els.formError, "لطفاً یک ایمیل معتبر وارد کنید.");
    els.email.focus();
    return;
  }
  if (els.credit.checked && !name) {
    showError(els.formError, "برای آمدن نام در فهرست مشارکت‌کنندگان، نام را بنویسید یا تیک را بردارید.");
    els.name.focus();
    return;
  }
  if (!els.consent.checked) {
    showError(els.formError, "برای ارسال، باید با انتشار صدا موافقت کنید.");
    els.consent.focus();
    return;
  }
  showError(els.formError, "");

  const cfg = await getConfig();
  const fd = new FormData();
  fd.append("prompt_id", prompt.id);
  fd.append("email", email);
  fd.append("display_name", name);
  fd.append("credit_opt_in", String(els.credit.checked));
  fd.append("consent", "true");
  fd.append("consent_version", cfg.consent_version);
  fd.append("client_id", clientId());
  fd.append("duration_ms", String(take.durationMs));
  fd.append("audio", take.blob, `recording.${EXT[take.blob.type] || "webm"}`);

  setState("uploading");
  const bar = els.progress.firstElementChild;
  bar.style.width = "0";
  try {
    await upload("/api/recordings", fd, (p) => (bar.style.width = `${Math.round(p * 100)}%`));
  } catch (err) {
    setState("review");
    showError(els.formError, err.message);
    return;
  }

  store.set("contributor", { email, name, credit: els.credit.checked });
  const count = store.get("count", 0) + 1;
  store.set("count", count);
  updateCount(count);
  toast("ممنون! صدای شما ثبت شد.");
  restoreContributor();
  window.scrollTo({ top: 0, behavior: "smooth" });
  await loadPrompt();
});

function updateCount(count) {
  if (count > 0) {
    const where = tg.active ? "" : " از این مرورگر";
    els.introSub.textContent = `تا حالا ${fa(count)} متن${where} خوانده‌اید. ممنون که هم‌صدا هستید!`;
  }
}

// --------------------------------------------------------------------- init

function setupTelegramForm() {
  if (!tg.active) return;
  els.email.required = false;
  els.emailOptional.hidden = false;
  els.formSub.innerHTML =
    "ایمیل اختیاری است: با حساب تلگرامتان شناخته می‌شوید. شناسه‌ی تلگرام و ایمیل <strong>هیچ‌وقت منتشر نمی‌شوند</strong>.";
}

(async function init() {
  setupTelegramForm();
  syncKindButtons();
  restoreContributor();
  updateCount(store.get("count", 0));
  setState("loading");
  try {
    const cfg = await fillConfig();
    maxDurationS = cfg.max_duration_s;
  } catch {
    /* defaults are fine */
  }
  await loadPrompt();
})();
