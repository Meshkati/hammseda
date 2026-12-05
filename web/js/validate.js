import { api, ApiError, clientId, describeDuration, fa, KIND_LABELS, renderText, store, toast } from "/static/js/common.js";

const $ = (id) => document.getElementById(id);
const els = {
  card: $("clip-card"),
  meta: $("clip-meta"),
  text: $("clip-text"),
  audio: $("clip-audio"),
  hint: $("listen-hint"),
  yes: $("yes-btn"),
  no: $("no-btn"),
  skip: $("skip-btn"),
  error: $("vote-error"),
  empty: $("empty-card"),
  emptyText: $("empty-text"),
};

let clip = null;
let busy = false;

function setVoting(enabled) {
  els.yes.disabled = els.no.disabled = !enabled || busy;
}

function showError(msg) {
  els.error.textContent = msg;
  els.error.hidden = !msg;
}

async function loadClip() {
  showError("");
  setVoting(false);
  const params = new URLSearchParams({ client_id: clientId() });
  if (clip) params.set("exclude", clip.id);
  try {
    clip = await api(`/api/validate/next?${params}`);
  } catch (err) {
    clip = null;
    els.card.hidden = true;
    els.empty.hidden = false;
    if (!(err instanceof ApiError && err.status === 404)) els.emptyText.textContent = err.message;
    return;
  }
  els.empty.hidden = true;
  els.card.hidden = false;
  renderText(els.text, clip.text);
  els.meta.replaceChildren(
    ...[KIND_LABELS[clip.kind], describeDuration(clip.duration_ms / 1000)].map(
      (label) => Object.assign(document.createElement("span"), { className: "chip", textContent: label }),
    ),
  );
  els.hint.hidden = false;
  els.audio.src = clip.audio_url;
}

// Require listening to the end before voting.
els.audio.addEventListener("ended", () => {
  els.hint.hidden = true;
  setVoting(true);
});

async function vote(isValid) {
  if (!clip || busy) return;
  busy = true;
  setVoting(false);
  try {
    await api(`/api/recordings/${clip.id}/votes`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_id: clientId(), is_valid: isValid }),
    });
    const n = store.get("votes", 0) + 1;
    store.set("votes", n);
    toast(`ثبت شد. ${fa(n)} بررسی تا حالا؛ ممنون!`);
    document.dispatchEvent(new Event("hamseda:progress")); // moves the goal bar
  } catch (err) {
    // 409 = already decided / already voted: just move on.
    if (!(err instanceof ApiError && err.status === 409)) {
      busy = false;
      showError(err.message);
      setVoting(true);
      return;
    }
  }
  busy = false;
  els.audio.pause();
  await loadClip();
}

els.yes.addEventListener("click", () => vote(true));
els.no.addEventListener("click", () => vote(false));
els.skip.addEventListener("click", () => {
  els.audio.pause();
  loadClip();
});

loadClip();
