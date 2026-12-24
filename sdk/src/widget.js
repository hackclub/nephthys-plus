// Drop-in help widget. Either
//   <script type="module" src=".../widget.js" data-endpoint="/api/support"></script>
// or
//   import { mountHelp } from "nephthys-sdk/widget"; mountHelp({ endpoint: "/api/support" });
// The endpoint is wherever you mounted createHandler.

const STORE = "nephthys-tickets";
const POLL_MS = 15000;
const STATUS = { OPEN: "Waiting for a helper", IN_PROGRESS: "A helper is on it", CLOSED: "Resolved" };

const css = `
  :host { all: initial; font: 15px/1.45 system-ui, sans-serif; color: #1f2d3d; }
  button { font: inherit; cursor: pointer; border: 0; border-radius: 8px; padding: 8px 14px; background: #ec3750; color: #fff; }
  button:focus-visible, textarea:focus-visible, input:focus-visible { outline: 3px solid #338eda; outline-offset: 2px; }
  .ghost { background: none; color: inherit; padding: 4px 8px; }
  .launch { position: fixed; right: 20px; bottom: 20px; box-shadow: 0 4px 16px #0003; }
  .panel { position: fixed; right: 20px; bottom: 72px; width: min(380px, calc(100vw - 40px)); max-height: min(560px, calc(100vh - 100px));
    display: flex; flex-direction: column; background: #fff; border-radius: 12px; box-shadow: 0 8px 32px #0004; overflow: hidden; }
  header { display: flex; align-items: center; gap: 8px; padding: 12px 14px; border-bottom: 1px solid #e0e6ed; font-weight: 600; }
  header span { flex: 1; }
  .body { padding: 14px; overflow-y: auto; display: grid; gap: 10px; }
  textarea, input { font: inherit; width: 100%; box-sizing: border-box; padding: 8px; border: 1px solid #c0ccda; border-radius: 8px; }
  textarea { min-height: 90px; resize: vertical; }
  .ticket { text-align: left; background: #f9fafc; color: inherit; border: 1px solid #e0e6ed; }
  .msg { padding: 8px 10px; border-radius: 10px; background: #f1f4f8; white-space: pre-wrap; overflow-wrap: anywhere; }
  .msg.me { background: #fde8eb; justify-self: end; }
  .who, .muted { font-size: 12px; color: #6c7a89; }
  .error { color: #c42339; }
  @media (prefers-color-scheme: dark) {
    :host { color: #e0e6ed; }
    .panel { background: #17171d; }
    header { border-color: #3c4858; }
    textarea, input { background: #252429; color: inherit; border-color: #3c4858; }
    .ticket { background: #252429; border-color: #3c4858; }
    .msg { background: #252429; } .msg.me { background: #4a1c25; }
  }
`;

// Slack stores &, < and > escaped, and links as <url|label>
const unslack = (text) =>
  text
    .replace(/<([^|>]+)\|([^>]+)>/g, "$2")
    .replace(/<@[A-Z0-9]+>/g, "@someone")
    .replace(/<([^>]+)>/g, "$1")
    .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");

function el(tag, props = {}, ...kids) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...kids.filter((k) => k != null));
  return node;
}

export function mountHelp({ endpoint, title = "Need help?" }) {
  const base = endpoint.replace(/\/+$/, "");
  const host = el("div");
  const root = host.attachShadow({ mode: "open" });
  document.body.append(host);

  const saved = () => JSON.parse(localStorage.getItem(STORE) || "[]");
  const stash = (token, text) => localStorage.setItem(STORE, JSON.stringify([{ token, text, at: Date.now() }, ...saved()]));

  async function api(path, body) {
    const res = await fetch(base + path, body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {});
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
    return data;
  }

  const panelBody = el("div", { className: "body" });
  const heading = el("span", { textContent: title });
  const back = el("button", { className: "ghost", textContent: "←", ariaLabel: "Back to your questions", hidden: true });
  const close = el("button", { className: "ghost", textContent: "✕", ariaLabel: "Close help" });
  const panel = el("div", { className: "panel", role: "dialog", ariaLabel: title, hidden: true }, el("header", {}, back, heading, close), panelBody);
  const launch = el("button", { className: "launch", textContent: title, ariaExpanded: "false" });
  root.append(el("style", { textContent: css }), panel, launch);

  let poll;
  const show = (...kids) => {
    clearInterval(poll);
    panelBody.replaceChildren(...kids);
  };

  function toggle(wantOpen = panel.hidden) {
    panel.hidden = !wantOpen;
    launch.ariaExpanded = String(wantOpen);
    if (wantOpen) home();
    else clearInterval(poll);
  }
  launch.onclick = () => toggle();
  close.onclick = () => toggle(false);
  back.onclick = () => home();
  root.addEventListener("keydown", (e) => e.key === "Escape" && toggle(false));

  function home() {
    back.hidden = true;
    heading.textContent = title;
    const name = el("input", { placeholder: "Your name (optional)", ariaLabel: "Your name", value: localStorage.getItem(STORE + "-name") || "" });
    const text = el("textarea", { placeholder: "What do you need help with?", ariaLabel: "Your question", required: true });
    const err = el("p", { className: "error", role: "alert" });
    const send = el("button", { type: "submit", textContent: "Ask" });
    const form = el("form", { className: "body", style: "padding:0" }, name, text, send, err);
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (!text.value.trim()) return;
      send.disabled = true;
      try {
        localStorage.setItem(STORE + "-name", name.value);
        const { token } = await api("/tickets", { text: text.value, name: name.value });
        stash(token, text.value);
        open(token);
      } catch (e2) {
        err.textContent = `Couldn't send that: ${e2.message}`;
        send.disabled = false;
      }
    };
    const past = saved().map((t) => el("button", { className: "ticket", onclick: () => open(t.token) }, t.text.slice(0, 80)));
    show(form, past.length ? el("div", { className: "muted", textContent: "Your questions" }) : null, ...past);
    text.focus();
  }

  async function open(token) {
    back.hidden = false;
    heading.textContent = "Your question";
    const status = el("p", { className: "muted", role: "status", textContent: "Loading…" });
    const thread = el("div", { className: "body", style: "padding:0" });
    const text = el("textarea", { placeholder: "Reply…", ariaLabel: "Your reply" });
    const send = el("button", { type: "submit", textContent: "Reply" });
    const form = el("form", { className: "body", style: "padding:0" }, text, send);
    const path = `/tickets/${encodeURIComponent(token)}`;

    async function refresh() {
      try {
        const { ticket, messages } = await api(path);
        status.textContent = ticket ? STATUS[ticket.status] : "Sending to the helpers…";
        thread.replaceChildren(
          ...messages.map((m) =>
            el("div", { className: m.from_author ? "msg me" : "msg" }, el("div", { className: "who", textContent: m.from_author ? "You" : m.bot ? "Nephthys" : "Helper" }), unslack(m.text)),
          ),
        );
      } catch (e) {
        status.textContent = `Couldn't load replies: ${e.message}`;
      }
    }
    form.onsubmit = async (e) => {
      e.preventDefault();
      if (!text.value.trim()) return;
      send.disabled = true;
      try {
        await api(`${path}/messages`, { text: text.value, name: localStorage.getItem(STORE + "-name") || undefined });
        text.value = "";
        await refresh();
      } catch (e2) {
        status.textContent = `Couldn't send that: ${e2.message}`;
      }
      send.disabled = false;
    };

    show(status, thread, form);
    await refresh();
    // they may have hit back while the first load was in flight
    if (panelBody.contains(thread)) poll = setInterval(refresh, POLL_MS);
  }

  return { open: () => toggle(true), close: () => toggle(false), destroy: () => (clearInterval(poll), host.remove()) };
}

const me = typeof document !== "undefined" && document.querySelector("script[data-endpoint][src*='widget']");
if (me) mountHelp({ endpoint: me.dataset.endpoint, title: me.dataset.title });
