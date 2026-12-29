/* Sentinel shared shell + design-system helpers (E1).
 *
 * - Applies the saved dark/light theme, falling back to prefers-color-scheme.
 * - Wires the visible theme toggle and the environment chips (demo mode,
 *   chain) in the shared top bar.
 * - Provides safe copy-to-clipboard helpers, truncated hash rendering and a
 *   small toast stack for all pages. No innerHTML anywhere: server data is
 *   untrusted text and enters only through textContent / DOM nodes.
 */

"use strict";

(function scopeSentinelUI() {
  const THEME_KEY = "sentinel-theme";
  const $ = (id) => document.getElementById(id);

  function storedTheme() {
    try {
      const value = window.localStorage.getItem(THEME_KEY);
      return value === "dark" || value === "light" ? value : null;
    } catch (_err) {
      return null;
    }
  }

  function systemTheme() {
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
      return "light";
    }
    return "dark";
  }

  function effectiveTheme() {
    const rootTheme = document.documentElement.getAttribute("data-theme");
    if (rootTheme === "dark" || rootTheme === "light") return rootTheme;
    return storedTheme() || systemTheme();
  }

  function applyStoredTheme() {
    const stored = storedTheme();
    if (stored) document.documentElement.setAttribute("data-theme", stored);
  }

  function updateThemeButtons() {
    const theme = effectiveTheme();
    const next = theme === "dark" ? "light" : "dark";
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.textContent = theme === "dark" ? "Theme: Dark" : "Theme: Light";
      button.setAttribute("aria-label", `Switch to ${next} theme`);
      button.setAttribute("aria-pressed", theme === "light" ? "true" : "false");
    });
  }

  function setTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    try {
      window.localStorage.setItem(THEME_KEY, theme);
    } catch (_err) {
      /* private mode: theme still applies for this page view */
    }
    updateThemeButtons();
  }

  function initTheme() {
    applyStoredTheme();
    updateThemeButtons();
    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      if (button.dataset.themeBound === "true") return;
      button.dataset.themeBound = "true";
      button.addEventListener("click", () => {
        setTheme(effectiveTheme() === "dark" ? "light" : "dark");
      });
    });
    if (window.matchMedia) {
      const media = window.matchMedia("(prefers-color-scheme: light)");
      const onChange = () => {
        if (!storedTheme()) updateThemeButtons();
      };
      if (typeof media.addEventListener === "function") media.addEventListener("change", onChange);
    }
  }

  /* ---------- safe DOM helpers ---------- */

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function truncateMiddle(value, head = 6, tail = 4) {
    const text = typeof value === "string" ? value : String(value ?? "");
    if (text.length <= head + tail + 1) return text;
    return `${text.slice(0, head)}…${text.slice(-tail)}`;
  }

  async function copyText(value) {
    const text = String(value ?? "");
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
    const area = document.createElement("textarea");
    area.value = text;
    area.setAttribute("readonly", "");
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    let copied = false;
    try {
      copied = document.execCommand("copy");
    } catch (_err) {
      copied = false;
    }
    area.remove();
    return copied;
  }

  function toast(message, tone = "ok") {
    let stack = document.querySelector(".toast-stack");
    if (!stack) {
      stack = el("div", "toast-stack");
      stack.setAttribute("role", "status");
      stack.setAttribute("aria-live", "polite");
      document.body.appendChild(stack);
    }
    const item = el("div", `toast${tone === "error" ? " toast-error" : ""}`, message);
    stack.appendChild(item);
    window.setTimeout(() => item.remove(), 4200);
    return item;
  }

  async function handleCopy(button) {
    const value = button.dataset.copy || "";
    try {
      const copied = await copyText(value);
      if (!copied) throw new Error("clipboard unavailable");
      const original = button.dataset.copyLabel || button.textContent || "Copy";
      button.dataset.copyLabel = original;
      button.textContent = "Copied";
      window.setTimeout(() => {
        button.textContent = original;
      }, 1400);
      toast("Copied to clipboard");
    } catch (_err) {
      toast("Could not copy automatically — select the text instead.", "error");
    }
  }

  function bindCopyButtons(root = document) {
    root.querySelectorAll("[data-copy]").forEach((button) => {
      if (button.dataset.copyBound === "true") return;
      button.dataset.copyBound = "true";
      button.addEventListener("click", () => handleCopy(button));
    });
  }

  function copyButton(value, label = "hash") {
    const text = String(value ?? "");
    const button = el("button", "copy-btn", "Copy");
    button.type = "button";
    button.dataset.copy = text;
    button.dataset.copyLabel = "Copy";
    button.setAttribute("aria-label", `Copy ${label}`);
    button.setAttribute("title", `Copy ${label}`);
    button.dataset.copyBound = "true";
    button.addEventListener("click", () => handleCopy(button));
    return button;
  }

  /* Return a compact hash/id with truncation and a copy button.
   * opts: {href, label, display, className, tag} */
  function copyWrap(value, opts = {}) {
    const text = String(value ?? "");
    const wrap = el("span", "copy-wrap");
    const display = opts.display || truncateMiddle(text);
    if (opts.href) {
      const link = el("a", `hash mono${opts.className ? ` ${opts.className}` : ""}`, display);
      link.href = opts.href;
      if (opts.internal !== true) {
        link.target = "_blank";
        link.rel = "noreferrer";
      }
      link.title = text;
      wrap.appendChild(link);
    } else {
      const span = el(
        opts.tag || "span",
        `hash mono${opts.className ? ` ${opts.className}` : ""}`,
        display,
      );
      span.title = text;
      wrap.appendChild(span);
    }
    wrap.appendChild(copyButton(text, opts.label || "value"));
    return wrap;
  }

  /* ---------- environment chips ---------- */

  function chainChipText(chain) {
    if (!chain || typeof chain !== "object") return "Chain: Sepolia";
    const id = Number(chain.chainId);
    const configured = Boolean(chain.registry && chain.rpcUrl);
    if (id === 11155111) return configured ? "Chain: Sepolia" : "Chain: Sepolia (read-only not configured)";
    if (Number.isFinite(id) && id > 0) return configured ? `Chain: ${id}` : `Chain: ${id} (not configured)`;
    return "Chain: not configured";
  }

  function setEnvChips(data) {
    const demo = Boolean(data && data.demo_mode);
    document.querySelectorAll("[data-env-demo]").forEach((chip) => {
      chip.textContent = `Demo mode: ${demo ? "on" : "off"}`;
      chip.title = demo ? "Synthetic demo scenarios are enabled" : "Set SENTINEL_DEMO_MODE=true to enable demo seeding";
      chip.classList.toggle("pill-on", demo);
    });
    document.querySelectorAll("[data-env-chain]").forEach((chip) => {
      chip.textContent = chainChipText(data && data.chain);
    });
  }

  async function refreshShell() {
    try {
      const response = await fetch("/api/config/demo");
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const data = await response.json();
      setEnvChips(data);
      return data;
    } catch (_err) {
      document.querySelectorAll("[data-env-demo]").forEach((chip) => {
        chip.textContent = "Demo mode: unknown";
      });
      return null;
    }
  }

  function initShell() {
    initTheme();
    bindCopyButtons(document);
    refreshShell();
    if (document.body && !document.querySelector(".site-footer")) {
      const footer = el("footer", "site-footer no-print");
      footer.appendChild(
        el("p", "", "Synthetic data, testnet only. Sentinel proves integrity and issuer, not skill or authorship."),
      );
      document.body.appendChild(footer);
    }
  }

  applyStoredTheme();

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initShell);
  } else {
    initShell();
  }

  /* Open collapsed detail blocks when printing a page (verifier-friendly). */
  window.addEventListener("beforeprint", () => {
    document.querySelectorAll("details").forEach((detail) => {
      if (!detail.dataset.printKeepClosed) detail.open = true;
    });
  });

  window.SentinelUI = {
    bindCopyButtons,
    copyButton,
    copyText,
    copyWrap,
    effectiveTheme,
    initShell,
    initTheme,
    refreshShell,
    setEnvChips,
    setTheme,
    toast,
    truncateMiddle,
  };
})();
