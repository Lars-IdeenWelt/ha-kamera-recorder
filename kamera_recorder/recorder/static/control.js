/* Bedienfeld für die Kamerasteuerung. Genutzt von App, Zuschauer-Ansicht und Dashboard-Karte. */
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const CSS = `<style>
.ctl{display:flex;flex-wrap:wrap;gap:16px 28px;align-items:center;padding:14px 16px}
:is(.ctl,.ctl-over) button{font:inherit;color:inherit;background:none;border:1px solid color-mix(in srgb,currentColor 35%,transparent);border-radius:8px;min-width:48px;min-height:44px;padding:6px 12px;cursor:pointer;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none}
:is(.ctl,.ctl-over) button.on,:is(.ctl,.ctl-over) button[aria-pressed=true]{background:#0b6e8f;border-color:#0b6e8f;color:#fff}
:is(.ctl,.ctl-over) button.arm{background:#b3261e;border-color:#b3261e;color:#fff}
:is(.ctl,.ctl-over) button:focus-visible{outline:2px solid #4db3d3;outline-offset:2px}
:is(.ctl,.ctl-over) .pad4{display:grid;grid-template:repeat(3,48px)/repeat(3,48px);padding:0}
:is(.ctl,.ctl-over) .pad4 button{padding:0;font-size:18px}:is(.ctl,.ctl-over) .up{grid-area:1/2}:is(.ctl,.ctl-over) .left{grid-area:2/1}:is(.ctl,.ctl-over) .right{grid-area:2/3}:is(.ctl,.ctl-over) .down{grid-area:3/2}
:is(.ctl,.ctl-over) .zoom{display:flex;flex-direction:column;gap:8px}:is(.ctl,.ctl-over) .zoom button{font-size:20px}
.ctl .more{display:flex;flex-wrap:wrap;gap:8px;flex:1 1 200px}.ctl .more button{touch-action:manipulation}
.ctl p{margin:0;flex:1 1 100%;font-size:14px}.ctl p:empty{display:none}
.ctl-over{position:absolute;inset:0;z-index:2;display:flex;justify-content:space-between;align-items:flex-end;padding:10px;pointer-events:none}
.ctl-over .pad4{margin-left:auto;order:2}
.ctl-over button{pointer-events:auto;color:#fff;background:rgba(0,0,0,.35);border-color:rgba(255,255,255,.45);opacity:.75;transition:opacity .15s}
.ctl-over button:hover,.ctl-over button:focus-visible,.ctl-over button.on{opacity:1}
</style>`;

const KEY = "kamera-recorder-kreuz"; // Wahl gilt je Gerät, für App und Karte
const stored = () => { try { return localStorage.getItem(KEY) === "bild"; } catch { return false; } };

/* box: Platz für das Bedienfeld, pic: Rahmen um das Livebild (position: relative) */
export async function mount(box, url, pic) {
  let closed = false, held = "", queue = Promise.resolve(), beat = 0, began = 0, moves = [], over = null;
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
    moves.forEach(b => b.classList.remove("on"));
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
  const cleanup = () => { closed = true; release(); over?.remove(); removeEventListener("blur", release); document.removeEventListener("visibilitychange", onHide); };
  (async () => {
    let i;
    try { i = await call(); } catch (e) { say(e.message); return; }
    if (closed) return;
    const b = (move, label, sign) => `<button type="button" class="${move}" data-move="${move}" aria-label="${label}" title="${label}">${sign}</button>`;
    const more = i.presets.map(p => `<button type="button" data-preset="${esc(p.id)}">${esc(p.name)}</button>`).join("")
      + i.switches.map(s => `<button type="button" data-switch="${esc(s.id)}" aria-pressed="${s.on}">${esc(s.name)}</button>`).join("")
      + (pic && (i.move || i.zoom) ? `<button type="button" class="where">Kreuz im Bild</button>` : "");
    ctl.innerHTML = (i.move ? `<div class="pad4">${b("up", "Nach oben", "▲")}${b("left", "Nach links", "◀")}${b("right", "Nach rechts", "▶")}${b("down", "Nach unten", "▼")}</div>` : "")
      + (i.zoom ? `<div class="zoom">${b("zoom_in", "Heranzoomen", "+")}${b("zoom_out", "Herauszoomen", "−")}</div>` : "")
      + (more ? `<div class="more">${more}</div>` : "") + `<p role="status"></p>`;
    say(i.hint);
    moves = [...ctl.querySelectorAll("[data-move]")];
    const where = ctl.querySelector(".where"), parts = [...ctl.querySelectorAll(".pad4,.zoom")];
    const place = inside => {
      release();
      where.setAttribute("aria-pressed", inside);
      if (inside) { over = document.createElement("div"); over.className = "ctl-over"; over.append(...parts); pic.append(over); }
      else { ctl.prepend(...parts); over?.remove(); over = null; }
    };
    if (where) {
      place(stored());
      where.onclick = () => {
        const inside = !over;
        place(inside);
        try { localStorage.setItem(KEY, inside ? "bild" : "unten"); } catch { /* dann gilt es nur bis zum Schließen */ }
      };
    }
    moves.forEach(el => {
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
