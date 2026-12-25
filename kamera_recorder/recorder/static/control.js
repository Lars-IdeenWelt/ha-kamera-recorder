/* Kamerasteuerung: Bedienfeld unter dem Livebild und Steuerkreuz im Bild der Dashboard-Karte. */
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
// \uFE0E: iPhones zeigen die Pfeile sonst als bunte Emojis
const PAD = [["up", "Nach oben", "▲"], ["left", "Nach links", "◀\uFE0E"], ["right", "Nach rechts", "▶\uFE0E"], ["down", "Nach unten", "▼"]];
const ZOOM = [["zoom_in", "Heranzoomen", "+"], ["zoom_out", "Herauszoomen", "−"]];
const moveButtons = list => list.map(([move, label, sign]) => `<button type="button" class="${move}" data-move="${move}" aria-label="${label}" title="${label}">${sign}</button>`).join("");
const presetButtons = i => i.presets.map(p => `<button type="button" data-preset="${esc(p.id)}">${esc(p.name)}</button>`).join("");
const switchButtons = i => i.switches.map(s => `<button type="button" data-switch="${esc(s.id)}" aria-pressed="${s.on}">${esc(s.name)}</button>`).join("");

/* Befehle an eine Kamera. say zeigt Meldungen, used meldet jede Bedienung. */
function remote(url, say, used = () => {}) {
  let held = "", queue = Promise.resolve(), beat = 0, began = 0;
  const moves = [];
  const call = async (body, keepalive) => {
    const r = await fetch(url, body ? {method: "POST", keepalive, headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)} : {});
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || "Die Steuerung ist nicht erreichbar");
    return data;
  };
  // Streng der Reihe nach, damit „Anhalten“ nie vor „Bewegen“ ankommt. Ein geglücktes
  // „Anhalten“ lässt die Meldung stehen, sonst sähe man den Fehler vom Bewegen nie.
  const send = (body, keepalive) => queue = queue.then(() => call(body, keepalive)).then(() => { if (body.action !== "stop") say(""); return true; }, e => { say(e.message); return false; });
  const release = () => {
    if (!held) return;
    held = ""; clearInterval(beat); used();
    moves.forEach(b => b.classList.remove("on"));
    // Kurzes Antippen soll die Kamera ein sichtbares Stück bewegen
    queue = queue.then(() => new Promise(r => setTimeout(r, Math.max(0, began + 600 - Date.now()))));
    send({action: "stop"}, true);
  };
  const press = b => {
    release(); held = b.dataset.move; b.classList.add("on"); used();
    const move = held;
    send({action: "move", value: move}); queue = queue.then(() => { began = Date.now(); });
    let busy = false; // Lebenszeichen, solange gedrückt wird
    beat = setInterval(() => { used(); if (busy) return; busy = true; send({action: "move", value: move}).finally(() => busy = false); }, 900);
  };
  const onHide = () => { if (document.hidden) release(); };
  addEventListener("blur", release); document.addEventListener("visibilitychange", onHide);
  return {
    release, info: () => call(),
    end() { used = () => {}; release(); removeEventListener("blur", release); document.removeEventListener("visibilitychange", onHide); },
    bind(root) {
      root.querySelectorAll("[data-move]").forEach(el => {
        moves.push(el);
        el.oncontextmenu = e => e.preventDefault();
        el.onpointerdown = e => { if (e.button) return; el.setPointerCapture(e.pointerId); press(el); };
        el.onpointerup = el.onpointercancel = el.onlostpointercapture = release;
        el.onkeydown = e => { if ([" ", "Enter"].includes(e.key)) { e.preventDefault(); if (!e.repeat) press(el); } };
        el.onkeyup = e => { if ([" ", "Enter"].includes(e.key)) release(); };
        // Nur die gehaltene Taste: beim Wechsel verliert die vorige den Fokus erst nach dem Drücken
        el.onblur = () => { if (el.classList.contains("on")) release(); };
      });
      root.querySelectorAll("[data-preset]").forEach(el => el.onclick = () => { used(); send({action: "preset", value: el.dataset.preset}); });
      root.querySelectorAll("[data-switch]").forEach(el => {
        const name = el.textContent;
        let timer = 0;
        el.onclick = () => {
          used();
          const on = el.getAttribute("aria-pressed") !== "true";
          if (el.dataset.switch === "siren" && on && !timer) { // nicht aus Versehen auslösen
            el.classList.add("arm"); el.textContent = "Nochmal tippen: Sirene an";
            timer = setTimeout(() => { timer = 0; el.classList.remove("arm"); el.textContent = name; }, 3000);
            return;
          }
          clearTimeout(timer); timer = 0; el.classList.remove("arm"); el.textContent = name;
          send({action: "switch", value: el.dataset.switch, on}).then(ok => { if (ok) el.setAttribute("aria-pressed", on); });
        };
      });
    },
  };
}

const PANEL = `<style>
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

/* Bedienfeld unter dem großen Livebild. Rückgabe räumt auf und hält die Kamera an. */
export async function mount(box, url) {
  let closed = false;
  box.innerHTML = `${PANEL}<div class="ctl"><p role="status">Steuerung wird geladen …</p></div>`;
  const ctl = box.querySelector(".ctl");
  const say = t => { const p = ctl.querySelector("p"); if (p) p.textContent = t; };
  const cam = remote(url, say);
  cam.info().then(i => {
    if (closed) return;
    const more = presetButtons(i) + switchButtons(i);
    ctl.innerHTML = (i.move ? `<div class="pad4">${moveButtons(PAD)}</div>` : "") + (i.zoom ? `<div class="zoom">${moveButtons(ZOOM)}</div>` : "")
      + (more ? `<div class="more">${more}</div>` : "") + `<p role="status"></p>`;
    say(i.hint);
    cam.bind(ctl);
  }, e => say(e.message));
  return () => { closed = true; cam.end(); };
}

const OVERLAY = `<style>
button{position:relative;flex:none;display:grid;place-items:center;box-sizing:border-box;min-width:38px;height:38px;padding:0;font:inherit;font-size:14px;color:#fff;background:rgba(0,0,0,.38);border:1px solid rgba(255,255,255,.45);border-radius:8px;cursor:pointer;pointer-events:auto;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;-webkit-tap-highlight-color:transparent}
button:hover{background:rgba(0,0,0,.55)}button.on,button[aria-pressed=true],button[aria-expanded=true]{background:#0b6e8f;border-color:#0b6e8f}button.arm{background:#b3261e;border-color:#b3261e}
button:focus-visible{outline:2px solid #fff;outline-offset:1px}
[data-move]{touch-action:none}[hidden]{display:none!important}
.gear{position:absolute;right:8px;top:8px}
.cross{position:absolute;right:8px;bottom:8px;display:flex;align-items:flex-end;gap:8px;transition:bottom .2s}
.pad4{display:grid;grid-template:repeat(3,38px)/repeat(3,38px)}.pad4 .up{grid-area:1/2}.pad4 .left{grid-area:2/1}.pad4 .right{grid-area:2/3}.pad4 .down{grid-area:3/2}
.zoom{display:grid;gap:6px}.zoom button{font-size:18px}
.bar{position:absolute;left:0;right:0;bottom:0;display:flex;gap:6px;padding:8px;background:rgba(0,0,0,.55);overflow-x:auto;scrollbar-width:none;pointer-events:auto}.bar::-webkit-scrollbar{display:none}
.bar button:not([data-move]){padding:0 11px;white-space:nowrap;touch-action:pan-x}
.open .cross{bottom:62px}
.small .cross,.layer:not(.small) .inline{display:none}.inline{display:flex;gap:6px}
p{position:absolute;left:8px;right:54px;top:8px;margin:0;width:fit-content;color:#fff;background:rgba(0,0,0,.75);border-radius:6px;padding:4px 8px;font-size:14px}p:empty{display:none}
.layer{position:absolute;inset:0;font-family:inherit}
@media (prefers-reduced-motion:reduce){.cross{transition:none}}</style>`;
const GEAR = `<svg viewBox="0 0 24 24" width="20" height="20" fill="currentColor" aria-hidden="true"><path d="M19.4 13a7.5 7.5 0 0 0 0-2l2.1-1.6-2-3.5-2.5 1a7.6 7.6 0 0 0-1.7-1L15 3.3h-4l-.4 2.6a7.6 7.6 0 0 0-1.7 1l-2.5-1-2 3.5L6.6 11a7.5 7.5 0 0 0 0 2l-2.100 1.600 2 3.500 2.500-1a7.600 7.600 0 0 0 1.700 1l.400 2.600h4l.400-2.600a7.600 7.600 0 0 0 1.700-1l2.500 1 2-3.500zM13 15.500a3.500 3.500 0 1 1 0-7 3.500 3.500 0 0 1 0 7z"/></svg>`;
const SMALL = 330; // schmalere Bilder zeigen nur das Zahnrad

/* Kreuz, Zoom und Zahnrad im Bild der Dashboard-Karte.
   used(offen) meldet jede Bedienung. Liefert null, wenn die Kamera nichts anbietet. */
export async function overlay(host, url, used) {
  const root = host.shadowRoot || host.attachShadow({mode: "open"});
  let open = false, note = 0;
  const say = t => { const p = root.querySelector("p"); if (!p) return; p.textContent = t; clearTimeout(note); if (t) note = setTimeout(() => p.textContent = "", 6000); };
  const cam = remote(url, say, () => used(open));
  let i;
  try { i = await cam.info(); } catch (e) { cam.end(); throw e; }
  const extras = i.presets.length + i.switches.length > 0;
  if (!i.move && !i.zoom && !extras) { cam.end(); return null; }
  root.innerHTML = `${OVERLAY}<div class="layer"><button type="button" class="gear" aria-label="Kamera einstellen" title="Positionen und Einstellungen" aria-expanded="false">${GEAR}</button>
    <div class="cross">${i.zoom ? `<div class="zoom">${moveButtons(ZOOM)}</div>` : ""}${i.move ? `<div class="pad4">${moveButtons(PAD)}</div>` : ""}</div>
    <div class="bar" hidden><div class="inline">${i.move ? moveButtons([PAD[1], PAD[0], PAD[3], PAD[2]]) : ""}${i.zoom ? moveButtons(ZOOM) : ""}</div>${presetButtons(i)}${switchButtons(i)}</div><p role="status"></p></div>`;
  const layer = root.querySelector(".layer"), gear = root.querySelector(".gear"), bar = root.querySelector(".bar");
  cam.bind(root);
  const toggle = on => {
    cam.release(); open = on; bar.hidden = !on; layer.classList.toggle("open", on); gear.setAttribute("aria-expanded", on);
    host.toggleAttribute("open", on);
    // Licht und Co. können inzwischen anderswo geschaltet worden sein
    if (on) cam.info().then(n => n.switches.forEach(s => root.querySelector(`[data-switch="${s.id}"]`)?.setAttribute("aria-pressed", s.on)), e => say(e.message));
  };
  gear.onclick = () => { toggle(!open); used(open); };
  const fit = () => {
    const small = host.clientWidth < SMALL;
    if (small !== layer.classList.contains("small")) cam.release();
    layer.classList.toggle("small", small); gear.hidden = !small && !extras;
    if (gear.hidden && open) toggle(false);
    host.toggleAttribute("cross", !small && (i.move || i.zoom));
  };
  const watch = new ResizeObserver(fit); watch.observe(host); fit();
  return {
    close() { if (open) toggle(false); },
    end() { watch.disconnect(); clearTimeout(note); cam.end(); root.innerHTML = ""; host.removeAttribute("open"); host.removeAttribute("cross"); },
  };
}
