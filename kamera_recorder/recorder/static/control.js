/* Bedienfeld für die Kamerasteuerung. Genutzt von App, Zuschauer-Ansicht und Dashboard-Karte. */
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const CSS = `<style>
.ctl{display:flex;flex-wrap:wrap;gap:16px 28px;align-items:center;padding:14px 16px}
.ctl button{font:inherit;color:inherit;background:none;border:1px solid color-mix(in srgb,currentColor 35%,transparent);border-radius:8px;min-width:48px;min-height:44px;padding:6px 12px;cursor:pointer;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
.ctl button.on,.ctl button[aria-pressed=true]{background:#0b6e8f;border-color:#0b6e8f;color:#fff}
.ctl button.arm{background:#b3261e;border-color:#b3261e;color:#fff}
.ctl button:focus-visible{outline:2px solid #4db3d3;outline-offset:2px}
.ctl .pad4{display:grid;grid-template:repeat(3,48px)/repeat(3,48px);padding:0}
.ctl .pad4 button{padding:0;font-size:18px}.ctl .up{grid-area:1/2}.ctl .left{grid-area:2/1}.ctl .right{grid-area:2/3}.ctl .down{grid-area:3/2}
.ctl .zoom{display:flex;flex-direction:column;gap:8px}.ctl .zoom button{font-size:20px}
.ctl .more{display:flex;flex-wrap:wrap;gap:8px;flex:1 1 200px}.ctl .more button{touch-action:manipulation}
.ctl p{margin:0;flex:1 1 100%;font-size:14px}.ctl p:empty{display:none}</style>`;

export async function mount(box, url) {
  let closed = false, held = "", queue = Promise.resolve(), beat = 0, began = 0;
  const call = async (body, keepalive) => {
    const r = await fetch(url, body ? {method: "POST", keepalive, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {});
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || "Die Steuerung ist nicht erreichbar");
    return data;
  };
  box.innerHTML = `${CSS}<div class="ctl"><p role="status">Steuerung wird geladen …</p></div>`;
  const ctl = box.querySelector(".ctl");
  const say = t => { const p = ctl.querySelector("p"); if (p) p.textContent = t; };
  // Streng der Reihe nach, damit „Anhalten“ nie vor „Bewegen“ ankommt
  const send = (body, keepalive) => queue = queue.then(() => call(body, keepalive)).then(() => say(""), e => say(e.message));
  const release = () => {
    if (!held) return;
    held = ""; clearInterval(beat);
    ctl.querySelectorAll("[data-move].on").forEach(b => b.classList.remove("on"));
    // Kurzes Antippen soll die Kamera ein sichtbares Stück bewegen
    queue = queue.then(() => new Promise(r => setTimeout(r, Math.max(0, began + 350 - Date.now()))));
    send({action: "stop"}, true);
  };
  const press = b => {
    release(); held = b.dataset.move; b.classList.add("on");
    const move = held;
    send({action: "move", value: move}); queue = queue.then(() => { began = Date.now(); });
    let busy = false; // Lebenszeichen, solange gedrückt wird
    beat = setInterval(() => { if (busy) return; busy = true; send({action: "move", value: move}).finally(() => busy = false); }, 900);
  };
  const onHide = () => { if (document.hidden) release(); };
  addEventListener("blur", release); document.addEventListener("visibilitychange", onHide);
  const cleanup = () => { closed = true; release(); removeEventListener("blur", release); document.removeEventListener("visibilitychange", onHide); };
  (async () => {
    let i;
    try { i = await call(); } catch (e) { say(e.message); return; }
    if (closed) return;
    const b = (move, label, sign) => `<button type="button" class="${move}" data-move="${move}" aria-label="${label}" title="${label}">${sign}</button>`;
    const more = i.presets.map(p => `<button type="button" data-preset="${esc(p.id)}">${esc(p.name)}</button>`).join("")
      + i.switches.map(s => `<button type="button" data-switch="${esc(s.id)}" aria-pressed="${s.on}">${esc(s.name)}</button>`).join("");
    ctl.innerHTML = (i.move ? `<div class="pad4">${b("up", "Nach oben", "▲")}${b("left", "Nach links", "◀")}${b("right", "Nach rechts", "▶")}${b("down", "Nach unten", "▼")}</div>` : "")
      + (i.zoom ? `<div class="zoom">${b("zoom_in", "Heranzoomen", "+")}${b("zoom_out", "Herauszoomen", "−")}</div>` : "")
      + (more ? `<div class="more">${more}</div>` : "") + `<p role="status"></p>`;
    say(i.hint);
    ctl.querySelectorAll("[data-move]").forEach(el => {
      el.oncontextmenu = e => e.preventDefault();
      el.onpointerdown = e => { if (e.button) return; el.setPointerCapture(e.pointerId); press(el); };
      el.onpointerup = el.onpointercancel = el.onlostpointercapture = release;
      el.onkeydown = e => { if ([" ", "Enter"].includes(e.key)) { e.preventDefault(); if (!e.repeat) press(el); } };
      el.onkeyup = e => { if ([" ", "Enter"].includes(e.key)) release(); };
      el.onblur = release;
    });
    ctl.querySelectorAll("[data-preset]").forEach(el => el.onclick = () => send({action: "preset", value: el.dataset.preset}));
    ctl.querySelectorAll("[data-switch]").forEach(el => {
      const name = el.textContent;
      let timer = 0;
      el.onclick = () => {
        const on = el.getAttribute("aria-pressed") !== "true";
        if (el.dataset.switch === "siren" && on && !timer) { // nicht aus Versehen auslösen
          el.classList.add("arm"); el.textContent = "Nochmal tippen: Sirene an";
          timer = setTimeout(() => { timer = 0; el.classList.remove("arm"); el.textContent = name; }, 3000);
          return;
        }
        clearTimeout(timer); timer = 0; el.classList.remove("arm"); el.textContent = name;
        queue = queue.then(() => call({action: "switch", value: el.dataset.switch, on})).then(() => { say(""); el.setAttribute("aria-pressed", on); }, e => say(e.message));
      };
    });
  })();
  return cleanup;
}
