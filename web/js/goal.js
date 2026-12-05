// The goal bar: "هدف اول: ۱ ساعت · تا الان ۱۸ دقیقه". Any page with a
// [data-goal] element gets one. Goals count approved audio; audio still
// waiting for a vote is drawn as a lighter stretch of the same bar.
import { api, fa } from "/static/js/common.js";

const ORDINALS = ["اول", "دوم", "سوم", "چهارم", "پنجم", "ششم", "هفتم", "هشتم", "نهم", "دهم"];

/** 18.4 -> "۱۸ دقیقه", 135 -> "۲ ساعت و ۱۵ دقیقه", 0.4 -> "کمتر از یک دقیقه" */
export function describeMinutes(minutes) {
  if (minutes <= 0) return "۰ دقیقه";
  if (minutes < 1) return "کمتر از یک دقیقه";
  const total = Math.round(minutes);
  const h = Math.floor(total / 60);
  const m = total % 60;
  if (!h) return `${fa(m)} دقیقه`;
  return m ? `${fa(h)} ساعت و ${fa(m)} دقیقه` : `${fa(h)} ساعت`;
}

const span = (className, text) => Object.assign(document.createElement("span"), { className, textContent: text });

function render(el, goal) {
  if (!goal) {
    el.hidden = true;
    return;
  }
  const target = goal.hours * 60;
  const approved = Math.min(100, (goal.approved_minutes / target) * 100);
  const pending = Math.min(100 - approved, (goal.pending_minutes / target) * 100);
  const name = goal.of > 1 && ORDINALS[goal.number - 1] ? `هدف ${ORDINALS[goal.number - 1]}` : "هدف";

  const head = document.createElement("div");
  head.className = "goal-head";
  head.append(
    span("goal-title", goal.reached ? `به ${name} رسیدیم: ${fa(goal.hours)} ساعت صدای تأییدشده 🎉` : `${name}: ${fa(goal.hours)} ساعت صدای تأییدشده`),
    span("goal-now", `تا الان ${describeMinutes(goal.approved_minutes)}`),
  );

  const bar = document.createElement("div");
  bar.className = "goal-bar";
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.setAttribute("aria-valuenow", String(Math.round(approved)));
  bar.setAttribute("aria-label", `${name}: ${describeMinutes(goal.approved_minutes)} از ${fa(goal.hours)} ساعت`);
  const done = span("goal-done", "");
  done.style.width = `${approved}%`;
  const waiting = span("goal-waiting", "");
  waiting.style.width = `${pending}%`;
  bar.append(done, waiting);

  const parts = [head, bar];
  if (goal.pending_minutes > 0) {
    const note = document.createElement("p");
    note.className = "goal-note";
    note.append(span("goal-swatch", ""), `${describeMinutes(goal.pending_minutes)} هم در انتظار بررسی است. `);
    if (location.pathname !== "/validate") {
      note.append(Object.assign(document.createElement("a"), { href: "/validate", textContent: "در بررسی کمک کنید" }));
    }
    parts.push(note);
  }
  el.replaceChildren(...parts);
  el.hidden = false;
}

const targets = document.querySelectorAll("[data-goal]");

export async function refreshGoal() {
  if (!targets.length) return;
  try {
    const stats = await api("/api/stats");
    targets.forEach((el) => render(el, stats.goal));
  } catch {
    /* the bar is extra; the page works without it */
  }
}

refreshGoal();
// The record and validate pages announce a sent clip or vote, so the bar moves at once.
document.addEventListener("hamseda:progress", refreshGoal);
