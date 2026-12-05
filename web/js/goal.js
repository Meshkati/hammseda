// The goal bar: a thin progress bar under one short line, "هدف اول: ۲۴ دقیقه
// از ۱ ساعت". Any page with a [data-goal] element gets one. All recorded
// audio counts (not only approved), so a sent clip moves the bar at once.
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

/** One thin bar with one short line above it: "هدف اول: ۲۴ دقیقه از ۱ ساعت".
 *  Recorded audio counts (approved or waiting for votes, not rejected). */
function render(el, goal) {
  if (!goal) {
    el.hidden = true;
    return;
  }
  const target = goal.hours * 60;
  const percent = Math.min(100, (goal.recorded_minutes / target) * 100);
  const name = goal.of > 1 && ORDINALS[goal.number - 1] ? `هدف ${ORDINALS[goal.number - 1]}` : "هدف";
  const label = `${name}: ${describeMinutes(goal.recorded_minutes)} از ${fa(goal.hours)} ساعت`;

  const text = document.createElement("div");
  text.className = "goal-label";
  text.textContent = goal.reached ? `${label} 🎉` : label;

  const bar = document.createElement("div");
  bar.className = "goal-bar";
  bar.setAttribute("role", "progressbar");
  bar.setAttribute("aria-valuemin", "0");
  bar.setAttribute("aria-valuemax", "100");
  bar.setAttribute("aria-valuenow", String(Math.round(percent)));
  bar.setAttribute("aria-label", label);
  const fill = document.createElement("span");
  fill.style.width = `${percent}%`;
  bar.append(fill);

  el.replaceChildren(text, bar);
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
