"use strict";

const $ = id => document.getElementById(id);
const audio = document.querySelector("audio");
const votes = [...document.querySelectorAll("[data-vote]")];
const ctx = document.querySelector("canvas").getContext("2d");
const labels = { yes: "بله", no: "خیر", unsure: "شک دارم" };
const fa = number => number.toLocaleString("fa");
let task, previous, busy = false, heard = false, peaks = [];

async function request(path, body) {
  const options = body ? {
    method: "POST",
    headers: { "X-QC": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
  } : {};
  const response = await fetch("/qc/" + path, options);
  if (response.status === 401) location.replace("/qc");
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(typeof error.detail === "string" ? error.detail : "ارتباط با سرور برقرار نشد.");
  }
  return response;
}

function controls() {
  const enabled = !busy && heard && task && !task.feedback && !$("task").hidden;
  for (const button of votes) button.disabled = !enabled;
  $("continue").disabled = $("retry").disabled = $("undo").disabled = busy;
  $("play").disabled = $("restart").disabled = $("speed").disabled = busy;
  $("seek").disabled = busy || !heard;
  $("play").textContent = audio.paused ? "▶" : "Ⅱ";
  $("play").ariaLabel = audio.paused ? "پخش" : "مکث";
  $("hint").textContent = busy ? "در حال بارگذاری…" : heard ? "برای مرور روی موج بزن" :
    audio.paused ? "تا آخر گوش بده" : "در حال پخش…";
}

function clock(s) {
  return Math.floor(s / 60) + ":" + String(Math.floor(s % 60)).padStart(2, "0");
}

// WebM recorded by MediaRecorder can lack duration metadata.
function seconds() {
  return Number.isFinite(audio.duration) && audio.duration > 0
    ? audio.duration : (task?.duration_ms || 0) / 1000;
}

function draw() {
  const duration = seconds();
  const fraction = duration ? audio.currentTime / duration : 0;
  $("seek").value = fraction * 1000;
  $("time").textContent = clock(audio.currentTime) + " / " + clock(duration);
  ctx.clearRect(0, 0, 900, 100);
  for (let i = 0; i < 150; i++) {
    ctx.fillStyle = i < fraction * 150 ? "#086858" : "#93b3a9";
    const height = peaks[i] || 5;
    ctx.fillRect(6 * i, (100 - height) / 2, 4, height);
  }
}

async function waveform(blob, token) {
  // Decoding for visualization must never block playback (including silent clips).
  try {
    const decoder = new OfflineAudioContext(1, 1, 16000);
    const buffer = await decoder.decodeAudioData(await blob.arrayBuffer());
    if (task?.token !== token) return;
    task.duration_ms = buffer.duration * 1000;
    const data = buffer.getChannelData(0);
    const bins = Array(150).fill(0);
    for (let i = 0; i < data.length; i++) {
      const bin = Math.floor(i * bins.length / data.length);
      bins[bin] = Math.max(bins[bin], Math.abs(data[i]));
    }
    const max = Math.max(0.001, ...bins);
    peaks = bins.map(value => Math.max(5, 95 * value / max));
    draw();
  } catch {
    // The plain progress bar also works without Web Audio.
  }
}

function fail(message) {
  audio.pause();
  $("task").hidden = true;
  $("problem").hidden = false;
  $("error").textContent = message;
}

async function advance(path, body = {}) {
  if (busy) return;
  busy = true;
  audio.pause();
  controls();
  try {
    const next = await (await request(path, body)).json();
    if (task?.phase === "review" && body.answer) previous = task.token;
    if (path.endsWith("/undo")) previous = null;
    const sameClip = task?.token === next.token;
    task = next;
    $("problem").hidden = true;
    $("undo").hidden = !previous;
    $("done").hidden = task.phase !== "done";
    $("task").hidden = !$("done").hidden;
    if (!sameClip) {
      heard = false;
      peaks = [];
      if (audio.src) URL.revokeObjectURL(audio.src);
      audio.removeAttribute("src");
      audio.load();
    }
    if (task.phase === "done") return;
    const practice = task.phase === "practice";
    $("phase").textContent = practice ? "آموزش · صحت خوانش" : "داوری · صحت خوانش";
    $("counter").textContent = "صدای " + fa(task.number) + " از " + fa(task.total);
    $("progress").max = task.total;
    $("progress").value = task.number - (task.feedback ? 0 : 1);
    $("sentence").textContent = task.text;
    $("choices").hidden = Boolean(task.feedback);
    $("feedback").hidden = !task.feedback;
    $("note").textContent = practice ? "این تمرینه. بعد از پاسخ، جواب مرجع رو می‌بینی." :
      "«شک دارم» برای بررسی دوباره ثبت می‌شه و رأی منفی حساب نمی‌شه.";
    if (task.feedback) {
      const { answer, expected, reason } = task.feedback;
      $("answer").textContent = "پاسخ تو «" + labels[answer] + "» بود. پاسخ مرجع «" + labels[expected] + "» است.";
      $("reason").textContent = reason;
      $("continue").textContent = task.number === task.total ? "شروع داوری" : "تمرین بعدی";
      $("note").textContent = "";
    }
    if (!audio.getAttribute("src") || audio.error) {
      if (audio.src) URL.revokeObjectURL(audio.src);
      const blob = await (await request(task.token + "/audio")).blob();
      audio.src = URL.createObjectURL(blob);
      audio.playbackRate = 1;
      $("speed").textContent = "1×";
      draw();
      waveform(blob, task.token);
    }
    if (!task.feedback && path !== "next" && $("auto").checked) play();
  } catch (error) {
    fail(error.message);
  } finally {
    busy = false;
    controls();
  }
}

function play() {
  audio.play().catch(() => controls());
}

audio.onplay = audio.onpause = controls;
audio.ontimeupdate = audio.onloadedmetadata = draw;
audio.onerror = () => fail("پخش صدا ممکن نشد. دوباره امتحان کن یا مرورگر دیگری باز کن.");
audio.onended = () => {
  const ranges = audio.played;
  if (audio.ended && ranges.length && ranges.start(0) < 0.06 && ranges.end(0) >= audio.currentTime - 0.08) {
    heard = true;
  }
  controls();
};
$("play").onclick = () => audio.paused ? play() : audio.pause();
$("restart").onclick = () => { audio.currentTime = 0; play(); };
$("speed").onclick = () => {
  audio.playbackRate = audio.playbackRate === 1 ? 0.8 : 1;
  $("speed").textContent = audio.playbackRate + "×";
};
$("seek").oninput = () => {
  if (heard) audio.currentTime = seconds() * $("seek").value / 1000;
};
for (const button of votes) {
  button.onclick = () => advance(task.token + "/answer", { answer: button.dataset.vote });
}
$("undo").onclick = () => advance(previous + "/undo");
$("continue").onclick = () => advance(task.token + "/continue");
$("retry").onclick = () => advance("next");
$("logout").onclick = async () => {
  audio.pause();
  try {
    await request("logout", {});
    location.replace("/qc");
  } catch {
    fail("خروج انجام نشد. دوباره تلاش کن.");
  }
};
document.addEventListener("keydown", event => {
  if (busy || $("task").hidden || event.ctrlKey || event.altKey || event.metaKey) return;
  if (event.repeat) {
    if (event.code === "Space" || event.key === "Enter") event.preventDefault();
    return;
  }
  const digit = /^(?:Digit|Numpad)([123])$/.exec(event.code);
  if (digit) votes[Number(digit[1]) - 1].click();
  if (event.code === "KeyR") $("restart").click();
  if (event.code === "Space" && !event.target.matches("input,button:focus-visible")) {
    event.preventDefault();
    $("play").click();
  }
});
window.onpageshow = event => { if (event.persisted) location.reload(); };
advance("next");
