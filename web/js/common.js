// Shared helpers for all Hamseda pages.
import { tg } from "/static/js/telegram.js";

export { tg };

/** Inside the Telegram Mini App, every API call carries Telegram's signed
 *  initData; the server identifies the contributor by it. */
const authHeaders = () => (tg.active ? { "X-Telegram-Init-Data": tg.initData } : {});

const store = {
  get(key, fallback = null) {
    try {
      const v = localStorage.getItem(`hamseda:${key}`);
      return v === null ? fallback : JSON.parse(v);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(`hamseda:${key}`, JSON.stringify(value));
    } catch {
      /* private mode etc. — not critical */
    }
  },
};
export { store };

/** Like `store`, but forgotten when the tab (or the Mini App) is closed. */
export const session = {
  get(key, fallback = null) {
    try {
      const v = sessionStorage.getItem(`hamseda:${key}`);
      return v === null ? fallback : JSON.parse(v);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      sessionStorage.setItem(`hamseda:${key}`, JSON.stringify(value));
    } catch {
      /* private mode etc. — consent is then asked for every recording */
    }
  },
  remove(key) {
    try {
      sessionStorage.removeItem(`hamseda:${key}`);
    } catch {
      /* nothing to forget */
    }
  },
};

/** Anonymous random id for this browser. Used only so people can't validate
 *  their own recordings or vote twice. Not linked to any account. */
export function clientId() {
  let id = store.get("client_id");
  if (!id) {
    id = crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
    store.set("client_id", id);
  }
  return id;
}

/** Which announcement brought this visitor: links are shared as
 *  hammseda.ir/?ref=linkedin (inside Telegram: t.me/<bot>?startapp=linkedin).
 *  The first label a browser arrives with is kept and sent with its recordings,
 *  so we can tell which channels actually bring voices. It is a channel name,
 *  never anything about the person. Keep the pattern in sync with app/ref.py. */
const REF_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;
(function rememberRef() {
  const query = new URLSearchParams(location.search);
  const ref = (query.get("ref") || query.get("tgWebAppStartParam") || "").trim().toLowerCase();
  if (REF_RE.test(ref) && !store.get("ref")) store.set("ref", ref);
})();
export const refLabel = () => store.get("ref", "") || "";

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function parseError(res) {
  let msg = "خطایی رخ داد. دوباره امتحان کنید.";
  try {
    const body = await res.json();
    if (typeof body.detail === "string") msg = body.detail;
  } catch {
    /* ignore */
  }
  return new ApiError(msg, res.status);
}

export async function api(path, options = {}) {
  let res;
  try {
    res = await fetch(path, {
      ...options,
      headers: { Accept: "application/json", ...authHeaders(), ...(options.headers || {}) },
    });
  } catch {
    throw new ApiError("ارتباط با سرور برقرار نشد. اینترنت را بررسی کنید.", 0);
  }
  if (!res.ok) throw await parseError(res);
  return res.json();
}

/** Upload FormData with progress callback (fetch has no upload progress). */
export function upload(path, formData, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", path);
    for (const [k, v] of Object.entries(authHeaders())) xhr.setRequestHeader(k, v);
    xhr.responseType = "json";
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total);
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve(xhr.response);
      else {
        const d = xhr.response && xhr.response.detail;
        reject(new ApiError(typeof d === "string" ? d : "ارسال ناموفق بود.", xhr.status));
      }
    };
    xhr.onerror = () => reject(new ApiError("ارتباط با سرور قطع شد. دوباره امتحان کنید.", 0));
    xhr.send(formData);
  });
}

const faNum = new Intl.NumberFormat("fa-IR");
export const fa = (n) => faNum.format(n);

/** 83 -> "۱:۲۳" */
export function formatClock(totalSeconds) {
  const s = Math.max(0, Math.floor(totalSeconds));
  const m = Math.floor(s / 60);
  return `${fa(m)}:${fa(s % 60).padStart(2, "۰")}`;
}

/** 83 -> "حدود ۱ دقیقه و ۲۳ ثانیه" */
export function describeDuration(seconds) {
  if (seconds < 60) return `حدود ${fa(Math.max(5, Math.round(seconds / 5) * 5))} ثانیه`;
  const m = Math.round(seconds / 30) / 2; // nearest half minute
  return m % 1 ? `حدود ${fa(Math.floor(m))} و نیم دقیقه` : `حدود ${fa(m)} دقیقه`;
}

export const KIND_LABELS = { sentence: "جمله", paragraph: "پاراگراف", long: "متن بلند" };
export const REGISTER_LABELS = { formal: "رسمی", colloquial: "محاوره" };

/** Render prompt text (paragraphs separated by blank lines) safely. */
export function renderText(el, text) {
  el.replaceChildren(
    ...text.split(/\n\s*\n/).map((para) => {
      const p = document.createElement("p");
      p.textContent = para.trim();
      return p;
    }),
  );
}

let toastTimer;
export function toast(message, ms = 2600) {
  let el = document.querySelector(".toast");
  if (!el) {
    el = document.createElement("div");
    el.className = "toast";
    el.setAttribute("role", "status");
    el.setAttribute("aria-live", "polite");
    document.body.append(el);
  }
  el.textContent = message;
  requestAnimationFrame(() => el.classList.add("show"));
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), ms);
}

let configPromise;
export function getConfig() {
  configPromise ??= api("/api/config");
  return configPromise;
}

/** Fill [data-config="key"] elements (and links) from /api/config. */
export async function fillConfig() {
  const cfg = await getConfig();
  // The dataset repo doesn't exist until the first release; link the org page.
  if (cfg.hf_dataset) cfg.hf_org_url = `https://huggingface.co/${cfg.hf_dataset.split("/")[0]}`;
  document.querySelectorAll("[data-config]").forEach((el) => {
    const v = cfg[el.dataset.config];
    if (v !== undefined) el.textContent = v;
  });
  document.querySelectorAll("[data-config-href]").forEach((el) => {
    const v = cfg[el.dataset.configHref];
    if (v) el.href = v;
  });
  return cfg;
}
