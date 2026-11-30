// Telegram Mini App support, without loading telegram.org/js/telegram-web-app.js.
// telegram.org is filtered in Iran: users on an MTProto proxy reach Telegram
// itself, but the webview can't load scripts from telegram.org. Everything we
// need is small: Telegram passes the signed initData in the URL hash, and the
// client listens for postEvent() calls (https://core.telegram.org/api/web-events).

const SESSION_KEY = "hamseda:tg";

function readLaunchParams() {
  const hash = new URLSearchParams(location.hash.slice(1));
  const data = hash.get("tgWebAppData");
  if (data) {
    const params = {
      initData: data,
      platform: hash.get("tgWebAppPlatform") || "",
      themeParams: hash.get("tgWebAppThemeParams") || "",
    };
    try {
      // Hash is gone after navigating to another page; keep it for this tab.
      sessionStorage.setItem(SESSION_KEY, JSON.stringify(params));
    } catch {
      /* ignore */
    }
    return params;
  }
  try {
    return JSON.parse(sessionStorage.getItem(SESSION_KEY)) || null;
  } catch {
    return null;
  }
}

const launch = readLaunchParams();

function parseUser(initData) {
  try {
    const u = JSON.parse(new URLSearchParams(initData).get("user"));
    return u && typeof u.id === "number" ? u : null;
  } catch {
    return null;
  }
}

function parseTheme(raw) {
  try {
    return JSON.parse(raw) || {};
  } catch {
    return {};
  }
}

export function postEvent(eventType, eventData = {}) {
  try {
    if (window.TelegramWebviewProxy?.postEvent) {
      window.TelegramWebviewProxy.postEvent(eventType, JSON.stringify(eventData));
    } else if (window.external && "notify" in window.external) {
      window.external.notify(JSON.stringify({ eventType, eventData }));
    } else if (window.parent !== window) {
      window.parent.postMessage(JSON.stringify({ eventType, eventData }), "https://web.telegram.org");
    }
  } catch {
    /* not inside Telegram, or an old client: nothing to do */
  }
}

export const tg = {
  /** True when the page runs inside the Telegram Mini App. */
  active: !!launch,
  initData: launch?.initData || "",
  user: launch ? parseUser(launch.initData) : null,
  platform: launch?.platform || "",
  /** Ask Telegram to confirm before closing (e.g. an unsent recording). */
  setClosingConfirmation(needed) {
    if (!this.active || this._closing === !!needed) return;
    this._closing = !!needed;
    postEvent("web_app_setup_closing_behavior", { need_confirmation: this._closing });
  },
  _closing: null,
};

if (tg.active) {
  const root = document.documentElement;
  root.classList.add("in-telegram");

  // Follow Telegram's light/dark theme rather than the OS setting.
  const bg = parseTheme(launch.themeParams).bg_color;
  const m = /^#?([0-9a-f]{2})([0-9a-f]{2})([0-9a-f]{2})$/i.exec(bg || "");
  if (m) {
    const [r, g, b] = m.slice(1).map((h) => parseInt(h, 16));
    root.dataset.theme = 0.299 * r + 0.587 * g + 0.114 * b < 128 ? "dark" : "light";
  }

  const syncColors = () => {
    const color = getComputedStyle(root).getPropertyValue("--bg").trim();
    if (!color) return;
    postEvent("web_app_set_header_color", { color });
    postEvent("web_app_set_background_color", { color });
    postEvent("web_app_set_bottom_bar_color", { color });
  };

  postEvent("web_app_ready");
  postEvent("web_app_expand");
  // Scrolling a long text must not swipe the Mini App closed.
  postEvent("web_app_setup_swipe_behavior", { allow_vertical_swipe: false });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", syncColors);
  else syncColors();

  // Links to other sites would otherwise open inside the Mini App's webview.
  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented) return;
    const url = new URL(a.href, location.href);
    if (url.origin === location.origin || !/^https?:$/.test(url.protocol)) return;
    e.preventDefault();
    if (url.hostname === "t.me") postEvent("web_app_open_tg_link", { path_full: url.pathname + url.search });
    else postEvent("web_app_open_link", { url: url.href });
  });
}
