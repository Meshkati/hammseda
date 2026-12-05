import {
  api, clientId, describeDuration, fa, fillConfig, formatClock, getConfig,
  refLabel, REGISTER_LABELS, renderText, session, store, tg, toast, upload,
} from "/static/js/common.js";

const $ = (id) => document.getElementById(id);
const els = {
  trackFilter: $("track-filter"),
  promptCard: $("prompt-card"),
  batch: $("batch"),
  batchLabel: $("batch-label"),
  batchPips: $("batch-pips"),
  batchCard: $("batch-card"),
  batchText: $("batch-text"),
  batchMore: $("batch-more"),
  dockSend: $("dock-send"),
  meta: $("prompt-meta"),
  text: $("prompt-text"),
  skip: $("skip-btn"),
  micError: $("mic-error"),
  reviewCard: $("review-card"),
  playback: $("playback"),
  shortWarning: $("short-warning"),
  form: $("submit-form"),
  summary: $("session-summary"),
  summaryText: $("session-summary-text"),
  edit: $("session-edit"),
  fields: $("contributor-fields"),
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
};

// Ordered by preference. Safari only supports audio/mp4.
const MIME_CANDIDATES = ["audio/webm;codecs=opus", "audio/ogg;codecs=opus", "audio/webm", "audio/mp4"];
const EXT = { "audio/webm": "webm", "audio/ogg": "ogg", "audio/mp4": "m4a" };

// Sentences come one after another, in batches with a visible end: ten
// sentences is about two minutes, and a finished batch invites the next one.
const BATCH_SIZE = 10;

/** @type {"loading"|"idle"|"recording"|"review"|"uploading"|"batch-done"} */
let state = "loading";
let prompt = null;
// Sentences sent in the current batch; kept until the tab closes.
let batchCount = Math.min(Math.max(0, Number(session.get("batch", 0)) || 0), BATCH_SIZE - 1);
// "general" (office and business talk) is the default so that non-engineers
// are not greeted by Kubernetes; engineers switch to "tech" once.
let track = store.get("track", "general") === "tech" ? "tech" : "general";
let maxDurationS = 420;
// The consent text this page shows; null until /api/config has answered.
let consentVersion = null;
// Whether the name and consent fields are shown although consent was already given.
let fieldsOpen = false;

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
  els.record.disabled = state === "loading" || state === "uploading" || state === "batch-done" || !prompt;
  els.record.setAttribute(
    "aria-label",
    recording ? "پایان ضبط" : state === "review" ? "ضبط دوباره" : "شروع ضبط",
  );
  els.skip.disabled = recording || state === "uploading";
  document.querySelectorAll(".filters button").forEach((b) => (b.disabled = recording || state === "uploading"));
  els.reviewCard.hidden = !(state === "review" || state === "uploading");
  els.form.hidden = els.reviewCard.hidden;
  els.submit.disabled = state === "uploading";
  els.progress.hidden = state !== "uploading";
  // While a take waits to be sent, the dock offers "send" where the meter was,
  // so that record, stop and send are all under the same thumb.
  els.dockSend.hidden = els.reviewCard.hidden;
  els.dockSend.disabled = state === "uploading";
  els.meter.hidden = !els.dockSend.hidden;
  els.promptCard.hidden = state === "batch-done";
  els.batchCard.hidden = state !== "batch-done";
  tg.setClosingConfirmation(state === "recording" || state === "review" || state === "uploading");

  if (state === "recording") {
    els.dockTitle.textContent = "در حال ضبط…";
    els.dockSub.textContent = "بعد از خواندن جمله، دوباره دکمه را بزنید";
  } else if (state === "review") {
    els.dockTitle.textContent = "ضبط تمام شد";
    els.dockSub.textContent = "ارسال کنید، یا دوباره ضبط کنید";
    els.timer.textContent = formatClock(take.durationMs / 1000);
  } else if (state === "batch-done") {
    els.dockTitle.textContent = "یک دسته تمام شد";
    els.dockSub.textContent = "هر وقت خواستید ادامه بدهید";
    els.timer.textContent = formatClock(0);
  } else if (state === "uploading") {
    els.dockTitle.textContent = "در حال ارسال…";
    els.dockSub.textContent = "چند لحظه صبر کنید";
  } else {
    els.dockTitle.textContent = "آماده‌ی ضبط";
    if (tg.active) els.dockSub.textContent = "دکمه را بزنید و جمله را بخوانید";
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
  params.set("kind", "sentence"); // every recording stays well under thirty seconds
  params.set("track", track);
  try {
    prompt = await api(`/api/prompts/next?${params}`);
    renderText(els.text, prompt.text);
    els.text.classList.remove("is-loading");
    els.meta.replaceChildren(
      ...[REGISTER_LABELS[prompt.register], describeDuration(prompt.est_seconds)].map(
        (label) => Object.assign(document.createElement("span"), { className: "chip", textContent: label }),
      ),
    );
  } catch (err) {
    prompt = null;
    renderText(els.text, err.message);
    els.meta.replaceChildren();
  }
  renderBatch();
  setState("idle");
}

function renderBatch() {
  const current = batchCount + 1;
  els.batchLabel.textContent = `جمله‌ی ${fa(current)} از ${fa(BATCH_SIZE)}`;
  els.batch.setAttribute("aria-label", els.batchLabel.textContent);
  els.batchPips.replaceChildren(
    ...Array.from({ length: BATCH_SIZE }, (_, i) =>
      Object.assign(document.createElement("span"), {
        className: i < batchCount ? "pip is-done" : i === batchCount ? "pip is-current" : "pip",
      }),
    ),
  );
}

function finishBatch(total) {
  batchCount = 0;
  session.set("batch", 0);
  els.batchText.textContent =
    total > BATCH_SIZE
      ? `ده جمله‌ی دیگر خواندید؛ تا حالا ${fa(total)} جمله. ممنون که هم‌صدا هستید!`
      : "ده جمله خواندید. ممنون که هم‌صدا هستید! اگر حوصله دارید، ده جمله‌ی دیگر هم بخوانید.";
  setState("batch-done");
  els.batchMore.focus();
}

els.batchMore.addEventListener("click", () => loadPrompt());

function confirmDiscard() {
  return state !== "review" || confirm("صدای ضبط‌شده ارسال نشده است. آن را دور بریزیم؟");
}

els.skip.addEventListener("click", () => confirmDiscard() && loadPrompt());

function syncTrackButtons() {
  els.trackFilter.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.track === track)));
}
els.trackFilter.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-track]");
  if (!btn || btn.dataset.track === track || !confirmDiscard()) return;
  track = btn.dataset.track;
  store.set("track", track);
  syncTrackButtons();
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
  setState("recording"); // first: it puts the meter back where "send" was
  startMeter();
  tickTimer = setInterval(tick, 200);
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

els.dockSend.addEventListener("click", () => els.form.requestSubmit());

// Space records and stops; Enter sends the take. With both, a batch can be
// read without touching the mouse.
document.addEventListener("keydown", (e) => {
  if (e.repeat || e.target.closest("input, textarea, button, a, audio, select, summary")) return;
  if (e.code === "Space") {
    e.preventDefault();
    els.record.click();
  } else if (e.key === "Enter" && state === "review") {
    e.preventDefault();
    els.form.requestSubmit();
  }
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

function restoreContributor() {
  let saved = store.get("contributor", null);
  if (saved?.email) {
    // Emails are no longer collected; drop the one remembered by older versions.
    saved = { name: saved.name, credit: saved.credit };
    store.set("contributor", saved);
  }
  const tgName = tg.user ? [tg.user.first_name, tg.user.last_name].filter(Boolean).join(" ") : "";
  els.name.value = saved ? saved.name || "" : tgName;
  els.credit.checked = !!saved?.credit;
  els.consent.checked = hasSessionConsent();
  fieldsOpen = false;
  syncContributorForm();
}

/** Consent is asked once per session: it is remembered until the tab closes,
 *  and only for the consent text it was given to. Every upload still carries
 *  (and the server still stores) its own consent and consent version. */
function hasSessionConsent() {
  return consentVersion !== null && session.get("consent") === consentVersion;
}

/** After the first upload of a session the fields fold into one summary line;
 *  "تغییر" opens them again to change the name or take the consent back. */
function syncContributorForm() {
  const agreed = hasSessionConsent();
  els.summary.hidden = !agreed;
  els.formSub.hidden = agreed;
  els.fields.hidden = agreed && !fieldsOpen;
  els.edit.setAttribute("aria-expanded", String(!els.fields.hidden));
  els.edit.textContent = els.fields.hidden ? "تغییر" : "بستن";
  if (!agreed) return;
  const name = els.name.value.trim();
  const who = !name ? "بدون نام" : els.credit.checked ? `نام «${name}» در فهرست مشارکت‌کنندگان می‌آید` : `نام: ${name}`;
  els.summaryText.textContent = `با انتشار صداهایتان موافقت کرده‌اید · ${who}`;
}

function openFields() {
  fieldsOpen = true;
  syncContributorForm();
}

els.edit.addEventListener("click", () => {
  fieldsOpen = !fieldsOpen;
  syncContributorForm();
});
els.name.addEventListener("input", syncContributorForm);
els.credit.addEventListener("change", syncContributorForm);
els.consent.addEventListener("change", () => {
  // Taking the tick off takes the consent back for the rest of the session.
  if (!els.consent.checked) session.remove("consent");
  syncContributorForm();
});

els.form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!take?.blob || state !== "review") return;

  const name = els.name.value.trim();
  if (els.credit.checked && !name) {
    showError(els.formError, "برای آمدن نام در فهرست مشارکت‌کنندگان، نام را بنویسید یا تیک را بردارید.");
    openFields();
    els.name.focus();
    return;
  }
  if (!els.consent.checked) {
    showError(els.formError, "برای ارسال، باید با انتشار صدا موافقت کنید.");
    openFields();
    els.consent.focus();
    return;
  }
  showError(els.formError, "");

  const cfg = await getConfig();
  const fd = new FormData();
  fd.append("prompt_id", prompt.id);
  fd.append("display_name", name);
  fd.append("credit_opt_in", String(els.credit.checked));
  fd.append("consent", "true");
  fd.append("consent_version", cfg.consent_version);
  fd.append("client_id", clientId());
  fd.append("duration_ms", String(take.durationMs));
  fd.append("ref", refLabel());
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

  store.set("contributor", { name, credit: els.credit.checked });
  consentVersion = cfg.consent_version;
  session.set("consent", consentVersion);
  const count = store.get("count", 0) + 1;
  store.set("count", count);
  updateCount(count);
  document.dispatchEvent(new Event("hamseda:progress")); // moves the goal bar
  restoreContributor();
  window.scrollTo({ top: 0, behavior: "smooth" });
  batchCount += 1;
  if (batchCount >= BATCH_SIZE) {
    discardTake();
    finishBatch(count);
    return;
  }
  session.set("batch", batchCount);
  toast("ثبت شد. جمله‌ی بعد:");
  await loadPrompt();
});

function updateCount(count) {
  if (count > 0) {
    const where = tg.active ? "" : " از این مرورگر";
    els.introSub.textContent = `تا حالا ${fa(count)} جمله${where} خوانده‌اید. ممنون که هم‌صدا هستید!`;
  }
}

// --------------------------------------------------------------------- init

function setupTelegramForm() {
  if (!tg.active) return;
  els.formSub.textContent =
    "با حساب تلگرامتان شناخته می‌شوید، ولی شناسه‌ی تلگرامتان ذخیره نمی‌شود. نام اختیاری است.";
}

(async function init() {
  setupTelegramForm();
  syncTrackButtons();
  updateCount(store.get("count", 0));
  setState("loading");
  // The sentence doesn't depend on the config: ask for both at once, so the
  // page waits for one round trip to the server instead of two.
  const config = fillConfig().then(
    (cfg) => {
      maxDurationS = cfg.max_duration_s;
      consentVersion = cfg.consent_version;
    },
    () => {
      /* defaults are fine; without the consent version, consent is asked again */
    },
  );
  await Promise.all([config.then(restoreContributor), loadPrompt()]);
})();
