"use strict";
/* Ansicht für freigegebene Benutzer: nur zusehen */
const $ = (s, r = document) => r.querySelector(s), main = $("#main"), dlg = $("#dlg");
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
let key = "";
async function load() {
  if (document.hidden) return;
  let cams;
  try {
    const r = await fetch("api/card"), data = await r.json();
    if (!r.ok) throw new Error(data.error);
    cams = data;
  } catch (e) {
    key = ""; main.innerHTML = `<div class="empty"><h2>Keine Kameras</h2><p class="mute">${esc(e.message || "Keine Verbindung")}</p></div>`;
    return;
  }
  const now = JSON.stringify(cams.map(c => [c.id, c.name]));
  if (now !== key) {
    key = now;
    main.innerHTML = cams.length ? `<div class="grid">${cams.map(c => `<article class="card" data-id="${esc(c.id)}"><button class="pic" aria-label="Livebild ${esc(c.name)}"><img alt="" hidden><span class="none">Bild wird geladen …</span><span class="tag rec" hidden>Aufnahme</span></button><div class="body name">${esc(c.name)}</div></article>`).join("")}</div>` : `<div class="empty"><h2>Keine Kameras freigegeben</h2></div>`;
    for (const c of cams) {
      const el = $(`[data-id="${c.id}"]`), img = $("img", el);
      img.onload = () => { img.dataset.busy = ""; img.hidden = false; $(".none", el).textContent = ""; };
      img.onerror = () => { img.dataset.busy = ""; img.hidden = true; $(".none", el).textContent = "Kein Bild verfügbar"; };
      $(".pic", el).onclick = () => live(c);
    }
  }
  for (const c of cams) {
    const el = $(`[data-id="${c.id}"]`);
    $(".tag", el).hidden = !c.recording;
    const img = $("img", el);
    // Langsame Kameras fertig laden lassen, statt sie ständig abzubrechen
    if (!dlg.open && !img.dataset.busy) { img.dataset.busy = "1"; img.src = `api/cameras/${c.id}/snapshot?t=${Date.now()}`; }
  }
}
async function steer(box, id) {
  const {mount} = await import("./control.js");
  if (!box.isConnected) return;
  const stop = await mount(box, `api/cameras/${id}/control`, $(".livebox", dlg));
  if (box.isConnected) dlg.addEventListener("close", stop, {once: true}); else stop();
}
function live(c) {
  dlg.innerHTML = `<div class="head"><h2>${esc(c.name)}</h2><button aria-label="Schließen">✕</button></div><div class="livebox"><img class="live" alt="Livebild ${esc(c.name)}" src="api/cameras/${esc(c.id)}/live?t=${Date.now()}"></div><div id="ctl"></div>`;
  if (c.steerable) steer($("#ctl"), c.id);
  $("button", dlg).onclick = () => dlg.close();
  dlg.showModal();
}
dlg.onclose = () => { const i = $("img", dlg); if (i) i.src = ""; dlg.innerHTML = ""; };
load(); setInterval(load, 4000);
