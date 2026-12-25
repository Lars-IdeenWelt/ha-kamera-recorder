"use strict";
const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const main = $("#main"), dlg = $("#dlg");
const DAYS = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"], GW = 32, GH = 18;
const TRIGGER = {motion: "Bewegung", sensor: "Bewegungsmelder", manual: "Von Hand", continuous: "Dauerhaft", linked: "Mitaufnahme", timelapse: "Zeitraffer", summary: "Tagesrückblick", "": "Aufnahme"};
const OBJ = {person: "Person", vehicle: "Fahrzeug", animal: "Tier"};
const what = r => { const o = Array.isArray(r.objects) ? r.objects : (r.objects || "").split(",").filter(Boolean); return o.length ? o.map(x => OBJ[x]).join(", ") : TRIGGER[r.trigger] ?? "Aufnahme"; };
const isoDay = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
let state = null, view = "", recs = [], filter = {camera: "", day: "", kind: ""};

async function api(path, method = "GET", body) {
  let r;
  try {
    r = await fetch("api/" + path, {method, headers: body ? {"Content-Type": "application/json"} : {}, body: body && JSON.stringify(body)});
  } catch { throw new Error("Keine Verbindung zur App"); }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `Fehler ${r.status}`);
  return data;
}
let toastTimer;
function toast(text) {
  $("#toast").textContent = text; $("#toast").classList.add("on");
  clearTimeout(toastTimer); toastTimer = setTimeout(() => $("#toast").classList.remove("on"), 4000);
}
const attempt = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message); } };
const gb = n => (n / 1e9).toLocaleString("de", {maximumFractionDigits: n < 1e11 ? 1 : 0}) + " GB";
const camName = id => state.cameras.find(c => c.id === id)?.name || (id === "tagesrueckblick" ? "Alle Kameras" : id);

/* --- Grundgerüst --- */
async function refresh() {
  state = await api("state");
  $("#master").checked = state.settings.enabled;
  const notes = [];
  if (!state.ha) notes.push("Keine Verbindung zu Home Assistant: Bewegungsmelder und HA-Kameras sind gerade nicht verfügbar.");
  if (!state.storage.ok) notes.push(state.storage.error + (state.settings.storage_path ? ". Neue Aufnahmen werden zwischengespeichert und später übertragen." : ". Wähle dein NAS unter „Einstellungen“ aus."));
  $("#banner").hidden = !notes.length; $("#banner").textContent = notes.join(" ");
}
function show(name) {
  stopLine();
  view = name;
  $$("nav button").forEach(b => b.classList.toggle("on", b.dataset.view === name));
  ({cams: renderCams, recs: renderRecs, line: renderLine, settings: renderSettings})[name]();
}
$$("nav button").forEach(b => b.onclick = () => show(b.dataset.view));
$("#master").onchange = attempt(async e => {
  const on = e.target.checked;
  await api("settings", "PUT", {enabled: on}); await refresh();
  toast(on ? "Automatische Aufnahmen sind an" : "Automatische Aufnahmen sind aus");
});
function open(html, wide) { dlg.className = wide ? "wide" : ""; dlg.innerHTML = html; dlg.showModal(); $$(".close", dlg).forEach(b => b.onclick = () => dlg.close()); }
dlg.addEventListener("close", () => { dlg.innerHTML = ""; });
const head = t => `<div class="head"><h2>${esc(t)}</h2><button type="button" class="close" aria-label="Schließen">✕</button></div>`;
function confirmBox(title, text, label, fn) {
  open(`${head(title)}<div class="pad"><p>${esc(text)}</p></div><div class="foot"><button class="close">Abbrechen</button><button class="danger" id="yes">${esc(label)}</button></div>`);
  $("#yes").onclick = attempt(async () => { await fn(); dlg.close(); });
}

/* --- Kameras --- */
function renderCams() {
  if (!state.cameras.length) {
    main.innerHTML = `<div class="empty"><h2>Noch keine Kamera</h2><p class="mute">Übernimm eine Kamera aus Home Assistant oder verbinde eine IP-Kamera direkt.</p><button class="pri" id="add">Kamera hinzufügen</button></div>`;
  } else {
    main.innerHTML = `<div class="bar"><button class="pri" id="add">Kamera hinzufügen</button></div><div class="grid">${state.cameras.map(c => `
      <article class="card" data-id="${esc(c.id)}"><button class="pic" aria-label="Livebild ${esc(c.name)}"><img alt="" hidden><span class="none">Bild wird geladen …</span><span class="tag" hidden></span></button>
      <div class="body"><div class="row"><span class="name">${esc(c.name)}</span><span class="mute st"></span></div>
      <div class="meter" hidden title="Bewegung im Bild; der Strich ist die Auslöseschwelle"><i></i></div><div class="err"></div>
      <div class="acts"><button class="recbtn"></button><button class="edit">Bearbeiten</button></div></div></article>`).join("")}</div>`;
    $$("article", main).forEach(el => {
      const cam = () => state.cameras.find(c => c.id === el.dataset.id);
      $(".pic", el).onclick = () => live(cam());
      $(".edit", el).onclick = attempt(() => editCam(cam()));
      $(".recbtn", el).onclick = attempt(async () => { await api(`cameras/${cam().id}/record`, "POST", {on: !cam().status.manual}); await tick(); });
      $("img", el).onload = e => { e.target.dataset.busy = ""; e.target.hidden = false; $(".none", el).textContent = ""; };
      $("img", el).onerror = e => { e.target.dataset.busy = ""; e.target.hidden = true; $(".none", el).textContent = "Kein Bild verfügbar"; };
    });
    updateCams(); loadPics();
  }
  $("#add").onclick = attempt(() => editCam(null));
}
function updateCams() {
  $$("article", main).forEach(el => {
    const c = state.cameras.find(x => x.id === el.dataset.id), s = c?.status;
    if (!c) return;
    $(".recbtn", el).disabled = !s; $(".recbtn", el).textContent = s?.manual ? "Aufnahme beenden" : "Jetzt aufnehmen";
    const tag = $(".tag", el);
    tag.hidden = !s?.recording; tag.className = "tag rec"; tag.textContent = s ? what(s) : "";
    $(".st", el).textContent = !s ? "Ausgeschaltet" : s.online ? (s.armed ? "Bereit" : "Pausiert") : c.on_demand && !s.error ? "Wartet auf Auslöser" : "Verbindet …";
    $(".err", el).textContent = s ? [s.online ? "" : s.error, s.record_error, s.object_error].filter(Boolean).join(" · ") : "";
    const m = $(".meter", el); m.hidden = s?.level == null || !s.online;
    if (!m.hidden) { const i = $("i", m); i.style.width = Math.max(1, s.level / 3 * 100) + "%"; i.classList.toggle("hot", s.level >= 1); }
    if (!s) $(".none", el).textContent = "Kamera ist ausgeschaltet";
  });
}
function loadPics() {
  if (view !== "cams" || document.hidden || dlg.open) return;
  $$("article", main).forEach(el => {
    if (state.cameras.find(c => c.id === el.dataset.id)?.status && !$("img", el).dataset.busy) { $("img", el).dataset.busy = "1"; $("img", el).src = `api/cameras/${el.dataset.id}/snapshot?t=${Date.now()}`; }
  });
}
function live(c) {
  if (!c.status) return;
  open(`${head(c.name)}<img class="live" alt="Livebild ${esc(c.name)}" src="api/cameras/${esc(c.id)}/live?t=${Date.now()}"><div class="pad"><p class="mute" id="livehint">Das Livebild wird geladen. Je nach Kamera dauert das einige Sekunden.</p></div><div id="ctl"></div>`, true);
  if (c.steerable) steer($("#ctl"), c.id);
  const img = $(".live"), hint = $("#livehint");
  img.onload = () => hint.hidden = true;
  img.onerror = () => { hint.hidden = false; hint.textContent = "Das Livebild ist nicht verfügbar."; };
  dlg.addEventListener("close", () => { img.src = ""; }, {once: true});
}

async function steer(box, id) {
  const {mount} = await import("./control.js");
  if (!box.isConnected) return;
  const stop = await mount(box, `api/cameras/${id}/control`);
  if (box.isConnected) dlg.addEventListener("close", stop, {once: true}); else stop();
}

/* --- Kamera bearbeiten --- */
const field = (label, input, hint = "") => `<label class="f">${label}${input}${hint && `<small>${hint}</small>`}</label>`;
const check = (name, on, label, hint = "") => `<label class="chk"><input type="checkbox" name="${name}" ${on ? "checked" : ""}><span>${label}${hint && `<small class="hint">${hint}</small>`}</span></label>`;
const opts = (list, cur) => list.map(([v, t]) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(t)}</option>`).join("");
const ents = (list, cur) => { const l = list.map(e => [e.id, `${e.name} (${e.id})`]); if (cur && !list.some(e => e.id === cur)) l.push([cur, cur + " (nicht gefunden)"]); return opts([["", "Bitte wählen"], ...l], cur); };

async function editCam(cam) {
  const o = await api("options");
  const c = cam || {name: "", type: o.cameras.length ? "ha" : "rtsp", entity_id: "", ha_mode: "auto", url: "", sub_url: "", control: "none", control_entity: "", onvif_port: 80, ha_control: true, enabled: true, on_demand: false, audio: true, continuous: false, motion: true, sensitivity: 5, mask: [], objects: [], linked: [], timelapse: false, sensors: [], pre: 5, post: 15, max_clip: 300, arm: "always", arm_entity: "", schedule: false, days: [0, 1, 2, 3, 4, 5, 6], from: "22:00", to: "06:00", notify: true};
  const likely = s => c.sensors.includes(s.id) ? 0 : ["motion", "occupancy", "presence", "moving"].includes(s.cls) ? 1 : ["door", "window", "opening", "sound", "doorbell"].includes(s.cls) ? 2 : 3;
  const sensors = [...o.sensors, ...c.sensors.filter(s => !o.sensors.some(x => x.id === s)).map(s => ({id: s, name: s + " (nicht gefunden)", cls: ""}))].sort((a, b) => likely(a) - likely(b));
  open(`${head(cam ? "Kamera bearbeiten" : "Kamera hinzufügen")}<form id="cf">
  <fieldset><legend>Verbindung</legend>
    ${field("Name", `<input name="name" value="${esc(c.name)}" placeholder="z. B. Einfahrt" maxlength="60">`)}
    ${field("Art der Kamera", `<select name="type">${opts([["ha", "Kamera aus Home Assistant"], ["rtsp", "IP-Kamera direkt (RTSP / ONVIF)"]], c.type)}</select>`)}
    <div data-if="type=ha">
      ${field("Kamera", `<select name="entity_id">${ents(o.cameras, c.entity_id)}</select>`)}
      ${field("Übertragung", `<select name="ha_mode">${opts([["auto", "Automatisch"], ["stream", "Immer Videostream"], ["snapshot", "Einzelbilder, etwa 1 Bild pro Sekunde"]], c.ha_mode)}</select>`, "Automatisch nimmt den Videostream und wechselt zu Einzelbildern, wenn die Kamera keinen anbietet.")}
      ${check("ha_control", c.ha_control, "Steuerung im Livebild zeigen", "Schwenken, Zoomen, Positionen, Licht und Sirene, soweit die Kamera es kann. Für Kameras der Integrationen Reolink und ONVIF.")}
    </div>
    <div data-if="type=rtsp">
      <details><summary>Adresse automatisch suchen (ONVIF)</summary>
        <div class="two">${field("IP-Adresse", `<input id="oh" placeholder="192.168.1.50">`)}${field("ONVIF-Port", `<input id="op" type="number" value="80">`, "Reolink: 8000, Tapo: 2020")}</div>
        <div class="two">${field("Benutzername", `<input id="ou" autocomplete="off">`)}${field("Passwort", `<input id="ow" type="password" autocomplete="new-password">`)}</div>
        <button type="button" id="of">Streams suchen</button> <span class="mute" id="os"></span></details>
      ${field("Stream-Adresse", `<input name="url" value="${esc(c.url)}" placeholder="rtsp://benutzer:passwort@192.168.1.50:554/stream1" autocomplete="off">`)}
      ${field("Nebenstream für die Bewegungserkennung (optional)", `<input name="sub_url" value="${esc(c.sub_url)}" autocomplete="off">`, "Kleinere Auflösung derselben Kamera. Spart viel Rechenleistung, vor allem auf dem Raspberry Pi.")}
      ${field("Kamera steuern", `<select name="control">${opts([["none", "Keine Steuerung"], ["onvif", "Direkt über ONVIF"], ["ha", "Über die Kamera in Home Assistant"]], c.control)}</select>`, "Bei Reolink bietet der Weg über Home Assistant zusätzlich Licht, Sirene und automatisches Verfolgen.")}
      <div data-if="control=onvif">${field("ONVIF-Port", `<input type="number" name="onvif_port" min="1" max="65535" value="${c.onvif_port}">`, "Reolink: 8000, Tapo: 2020. Benutzername und Passwort kommen aus der Stream-Adresse.")}</div>
      <div data-if="control=ha">${field("Kamera in Home Assistant", `<select name="control_entity">${ents(o.cameras, c.control_entity)}</select>`)}</div>
    </div>
    ${cam ? `<p><button type="button" id="ct">Steuerung prüfen</button></p><p class="hint" id="cr" role="status"></p><p><button type="button" id="cm" hidden>Testbewegung nach links</button></p>` : ""}
    ${check("on_demand", c.on_demand, "Nur bei Auslösung verbinden", "Für Akku- und Cloud-Kameras wie Ring oder Blink. Ohne Vorlauf und ohne Bewegungserkennung im Bild.")}
    ${check("audio", c.audio, "Ton aufnehmen")}
    ${check("enabled", c.enabled, "Kamera eingeschaltet")}
  </fieldset>
  <fieldset><legend>Wann aufnehmen?</legend>
    <div data-if="on_demand=false">
      ${check("continuous", c.continuous, "Durchgehend aufnehmen", "Braucht viel Platz auf dem NAS.")}
      ${check("motion", c.motion, "Bei Bewegung im Kamerabild")}
      <div data-if="motion=true">
        ${field(`Empfindlichkeit: <output id="so">${c.sensitivity}</output>`, `<input type="range" name="sensitivity" min="1" max="10" value="${c.sensitivity}">`, "Zu viele Fehlalarme: niedriger stellen. Der Balken unter dem Kamerabild zeigt, wie stark gerade ausgelöst wird.")}
        <p style="margin:14px 0 0;font-weight:500">Nur auslösen bei</p>
        <div class="days" style="margin:6px 0">${Object.entries(OBJ).map(([k, t]) => `<label><input type="checkbox" class="obj" value="${k}" ${c.objects.includes(k) ? "checked" : ""}> ${t}</label>`).join("")}</div>
        <p class="hint">Ohne Auswahl zählt jede Bewegung. Die Erkennung läuft lokal auf deinem Gerät und braucht zusätzliche Rechenleistung.</p>
        ${cam ? `<p class="hint">Bereiche ausblenden: Übermale Straßen, Bäume oder die eingeblendete Uhrzeit. Nochmals übermalen hebt es auf.</p><div class="mask"><canvas width="640" height="360" aria-label="Ausgeblendete Bildbereiche"></canvas></div><p><button type="button" id="mc">Alle Bereiche wieder einblenden</button></p>` : `<p class="hint">Bildbereiche kannst du nach dem Speichern unter „Bearbeiten“ ausblenden.</p>`}
      </div>
    </div>
    <p style="margin:14px 0 4px;font-weight:500">Bei Bewegungsmeldern aus Home Assistant</p>
    ${sensors.length ? `<input type="search" id="sq" placeholder="Sensor suchen" aria-label="Sensor suchen"><div class="list" style="margin-top:6px">${sensors.map(s => `<label class="chk"><input type="checkbox" class="sen" value="${esc(s.id)}" ${c.sensors.includes(s.id) ? "checked" : ""}><span>${esc(s.name)}<small class="hint">${esc(s.id)}</small></span></label>`).join("")}</div>` : `<p class="hint">Es wurden keine Sensoren gefunden.</p>`}
    ${state.cameras.some(x => x.id !== c.id) ? `<p style="margin:14px 0 4px;font-weight:500">Diese Kameras mit aufnehmen</p><div class="list">${state.cameras.filter(x => x.id !== c.id).map(x => `<label class="chk"><input type="checkbox" class="lnk" value="${esc(x.id)}" ${c.linked.includes(x.id) ? "checked" : ""}><span>${esc(x.name)}</span></label>`).join("")}</div><p class="hint">Löst diese Kamera aus, nehmen die gewählten mit auf, sofern sie selbst scharfgeschaltet sind.</p>` : ""}
    <div data-if="on_demand=false">${check("timelapse", c.timelapse, "Zeitraffer erstellen", "Ein Bild pro Minute, daraus entsteht nachts ein Video von etwa einer Minute.")}</div>
    <div class="two" style="margin-top:10px">
      <div data-if="on_demand=false" style="flex:1 1 150px">${field("Vorlauf (Sek.)", `<input type="number" name="pre" min="0" max="30" value="${c.pre}">`)}</div>
      ${field("Nachlauf (Sek.)", `<input type="number" name="post" min="3" max="300" value="${c.post}">`)}
      ${field("Neue Datei nach (Sek.)", `<input type="number" name="max_clip" min="30" max="1800" value="${c.max_clip}">`)}
    </div>
  </fieldset>
  <fieldset><legend>Scharfschalten</legend>
    ${field("Automatisch aufnehmen", `<select name="arm">${opts([["always", "Immer"], ["away", "Nur wenn niemand zu Hause ist"], ["alarm", "Nur wenn die Alarmanlage scharf ist"], ["entity", "Nur wenn ein Schalter an ist"]], c.arm)}</select>`)}
    <div data-if="arm=alarm">${field("Alarmanlage", `<select id="aa">${ents(o.alarms, c.arm === "alarm" ? c.arm_entity : "")}</select>`)}</div>
    <div data-if="arm=entity">${field("Schalter oder Helfer", `<select id="ae">${ents(o.switches, c.arm === "entity" ? c.arm_entity : "")}</select>`)}</div>
    ${check("schedule", c.schedule, "Nur zu bestimmten Zeiten")}
    <div data-if="schedule=true"><div class="days">${DAYS.map((d, i) => `<label><input type="checkbox" class="day" value="${i}" ${c.days.includes(i) ? "checked" : ""}> ${d}</label>`).join("")}</div>
      <div class="two">${field("Von", `<input type="time" name="from" value="${c.from}">`)}${field("Bis", `<input type="time" name="to" value="${c.to}">`, "Über Mitternacht ist möglich.")}</div></div>
    ${check("notify", c.notify, "Bei Bewegung aufs Handy melden")}
  </fieldset></form>
  <div class="foot"><span class="err" id="ce"></span>${cam ? `<button class="danger" id="cd">Entfernen</button>` : ""}<button class="close">Abbrechen</button><button class="pri" id="cs">Speichern</button></div>`);

  const f = $("#cf"), mask = new Set(c.mask);
  const val = n => { const e = f.elements[n]; return e.type === "checkbox" ? String(e.checked) : e.value; };
  const sync = () => { $$("[data-if]", f).forEach(el => { const [k, v] = el.dataset.if.split("="); el.hidden = val(k) !== v; }); $("#so").textContent = f.elements.sensitivity.value; };
  f.oninput = sync; f.onsubmit = e => e.preventDefault(); sync();
  f.elements.entity_id.onchange = e => { if (!f.elements.name.value) f.elements.name.value = o.cameras.find(x => x.id === e.target.value)?.name || ""; };
  if ($("#sq")) $("#sq").oninput = e => $$(".sen", f).map(x => x.closest(".chk")).forEach(l => l.hidden = !l.textContent.toLowerCase().includes(e.target.value.toLowerCase()));
  $("#of").onclick = async () => {
    $("#of").disabled = true; $("#os").textContent = "Suche …";
    try {
      const {streams: s, ptz} = await api("onvif", "POST", {host: $("#oh").value, port: $("#op").value, user: $("#ou").value, password: $("#ow").value});
      f.elements.url.value = s[0].url; f.elements.sub_url.value = s.length > 1 ? s.at(-1).url : "";
      f.elements.onvif_port.value = $("#op").value || 80;
      if (ptz && val("control") === "none") f.elements.control.value = "onvif";
      sync();
      $("#os").textContent = `Gefunden: ${s.map(x => `${x.width}×${x.height} ${x.codec}`).join(", ")}${ptz ? ", steuerbar" : ""}`;
    } catch (e) { $("#os").textContent = e.message; }
    $("#of").disabled = false;
  };
  if (cam) {
    maskEditor($(".mask", f), mask, cam);
    $("#ct").onclick = async () => {
      const out = $("#cr"), changed = ["type", "entity_id", "control", "control_entity", "onvif_port", "url", "ha_control"].some(k => val(k) !== String(cam[k]));
      if (changed) { out.textContent = "Du hast die Verbindung geändert. Bitte erst speichern, dann prüfen."; return; }
      $("#ct").disabled = true; $("#cm").hidden = true; out.textContent = "Prüfe …";
      try {
        const i = await api(`cameras/${cam.id}/control`);
        const can = [i.move && "Schwenken", i.zoom && "Zoom", i.presets.length && `${i.presets.length} ${i.presets.length === 1 ? "Position" : "Positionen"}`, ...i.switches.map(s => s.name)].filter(Boolean);
        $("#cm").hidden = !i.move;
        out.textContent = [can.length ? `Gefunden: ${can.join(", ")}.` : "Keine Steuerung gefunden.", i.hint, i.about].filter(Boolean).join(" ");
      } catch (e) { out.textContent = `Fehler: ${e.message}`; }
      $("#ct").disabled = false;
    };
    $("#cm").onclick = async () => {
      const out = $("#cr"), send = body => api(`cameras/${cam.id}/control`, "POST", body);
      $("#cm").disabled = true; out.textContent = "Die Kamera sollte sich jetzt etwa eine Sekunde bewegen …";
      try {
        try { await send({action: "move", value: "left"}); await new Promise(r => setTimeout(r, 1000)); } finally { await send({action: "stop"}); }
        out.textContent = "Der Befehl wurde ohne Fehler angenommen. Hat sich die Kamera nicht bewegt, probiere dieselbe Bewegung in Home Assistant oder in der App des Herstellers.";
      } catch (e) { out.textContent = `Fehler: ${e.message}`; }
      $("#cm").disabled = false;
    };
    $("#cd").onclick = () => { dlg.close(); confirmBox("Kamera entfernen?", `„${cam.name}“ wird entfernt. Vorhandene Aufnahmen bleiben auf dem NAS.`, "Kamera entfernen", async () => { await api(`cameras/${cam.id}`, "DELETE"); await refresh(); renderCams(); }); };
  }
  $("#cs").onclick = async () => {
    const d = {mask: [...mask], objects: $$(".obj:checked", f).map(x => x.value), linked: $$(".lnk:checked", f).map(x => x.value), sensors: $$(".sen:checked", f).map(x => x.value), days: $$(".day:checked", f).map(x => +x.value), arm_entity: val("arm") === "alarm" ? $("#aa").value : val("arm") === "entity" ? $("#ae").value : ""};
    for (const e of f.elements) if (e.name) d[e.name] = e.type === "checkbox" ? e.checked : ["number", "range"].includes(e.type) ? +e.value : e.value;
    $("#cs").disabled = true; $("#ce").textContent = "";
    try { await api(cam ? `cameras/${cam.id}` : "cameras", cam ? "PUT" : "POST", d); dlg.close(); await refresh(); renderCams(); toast("Kamera gespeichert"); }
    catch (e) { $("#ce").textContent = e.message; $("#cs").disabled = false; }
  };
}
function maskEditor(box, mask, cam) {
  const cv = $("canvas", box), g = cv.getContext("2d"), w = cv.width / GW, h = cv.height / GH;
  if (cam.status) box.style.backgroundImage = `url("api/cameras/${cam.id}/snapshot?t=${Date.now()}")`;
  const draw = () => {
    g.clearRect(0, 0, cv.width, cv.height);
    g.fillStyle = "rgba(220,50,45,.6)"; for (const c of mask) g.fillRect(c % GW * w, Math.floor(c / GW) * h, w, h);
    g.strokeStyle = "rgba(255,255,255,.18)"; g.beginPath();
    for (let x = 1; x < GW; x++) { g.moveTo(x * w, 0); g.lineTo(x * w, cv.height); }
    for (let y = 1; y < GH; y++) { g.moveTo(0, y * h); g.lineTo(cv.width, y * h); } g.stroke();
  };
  let adding = null;
  const paint = e => {
    const r = cv.getBoundingClientRect(), x = Math.floor((e.clientX - r.left) / r.width * GW), y = Math.floor((e.clientY - r.top) / r.height * GH);
    if (x < 0 || y < 0 || x >= GW || y >= GH) return;
    const c = y * GW + x; adding ??= !mask.has(c); adding ? mask.add(c) : mask.delete(c); draw();
  };
  cv.onpointerdown = e => { cv.setPointerCapture(e.pointerId); adding = null; paint(e); };
  cv.onpointermove = e => { if (adding !== null) paint(e); };
  cv.onpointerup = cv.onpointercancel = () => adding = null;
  $("#mc").onclick = () => { mask.clear(); draw(); };
  draw();
}

/* --- Aufnahmen --- */
async function renderRecs() {
  main.innerHTML = `<div class="bar"><label>Kamera<select id="fc">${opts([["", "Alle Kameras"], ...state.cameras.map(c => [c.id, c.name])], filter.camera)}</select></label><label>Tag<input type="date" id="fd" value="${filter.day}"></label><label>Art<select id="fk">${opts([["", "Alle"], ...Object.entries(OBJ), ...["motion", "sensor", "linked", "manual", "continuous", "timelapse", "summary"].map(k => [k, TRIGGER[k]])], filter.kind)}</select></label><button id="fr">Aktualisieren</button><button id="fs">Tagesrückblick erstellen</button></div><div class="grid" id="rl"></div><p style="text-align:center"><button id="more" hidden>Weitere laden</button></p>`;
  $("#fc").onchange = e => { filter.camera = e.target.value; load(true); };
  $("#fd").onchange = e => { filter.day = e.target.value; load(true); };
  $("#fk").onchange = e => { filter.kind = e.target.value; load(true); };
  $("#fs").onclick = attempt(async () => {
    const day = filter.day || isoDay(new Date());
    await api("summary", "POST", {day}); toast("Der Tagesrückblick wird erstellt. Das kann einige Minuten dauern.");
    const b = $("#fs"); b.disabled = true;
    const poll = setInterval(async () => {
      await refresh().catch(() => {});
      if (state.summary.busy) return;
      clearInterval(poll); b.disabled = false;
      toast(state.summary.error || "Der Tagesrückblick ist fertig"); if (view === "recs") load(true);
    }, 2000);
  });
  $("#fr").onclick = () => load(true); $("#more").onclick = () => load(false);
  await load(true);
}
const load = attempt(async fresh => {
  if (fresh) recs = [];
  const page = await api("recordings?" + new URLSearchParams({...filter, offset: recs.length}));
  if (view !== "recs") return;
  recs.push(...page.filter(p => !recs.some(r => r.id === p.id)));
  $("#more").hidden = page.length < 48;
  $("#rl").innerHTML = recs.map(r => {
    const daily = ["timelapse", "summary"].includes(r.trigger), start = new Date(r.start * 1000), len = r.end && !daily ? Math.max(1, Math.round(r.end - r.start)) : 0;
    const info = r.status === "recording" ? "läuft" : r.status === "error" ? "nicht lesbar" : [len ? `${Math.floor(len / 60)}:${String(len % 60).padStart(2, "0")} Min.` : "", (r.size / 1e6).toFixed(1).replace(".", ",") + " MB"].filter(Boolean).join(" · ");
    return `<article class="card" data-id="${r.id}"><button class="pic" aria-label="Aufnahme abspielen"><img loading="lazy" alt="" src="api/recordings/${r.id}/thumb"><span class="tag">${esc(what(r))}</span>${r.pending ? `<span class="tag r">Wartet auf NAS</span>` : ""}</button><div class="body"><div class="row"><span class="name">${esc(camName(r.camera))}</span><span class="mute">${info}</span></div><div class="mute">${start.toLocaleString("de", {weekday: "short", day: "2-digit", month: "2-digit", year: "numeric", ...(daily ? {} : {hour: "2-digit", minute: "2-digit", second: "2-digit"})})}</div><div class="acts"><button class="lock" aria-pressed="${!!r.locked}">${r.locked ? "Schutz aufheben" : "Schützen"}</button><button class="del danger" ${r.locked || r.status === "recording" ? "disabled" : ""}>Löschen</button></div></div></article>`;
  }).join("") || `<div class="empty" style="grid-column:1/-1"><h2>Keine Aufnahmen</h2><p class="mute">${filter.camera || filter.day || filter.kind ? "Für diese Auswahl gibt es nichts." : "Sobald eine Kamera auslöst, erscheint die Aufnahme hier."}</p></div>`;
  $$("#rl article").forEach(el => {
    const r = recs.find(x => x.id === +el.dataset.id);
    $("img", el).onerror = e => e.target.hidden = true;
    $(".pic", el).onclick = () => play(r);
    $(".lock", el).onclick = attempt(async () => { await api(`recordings/${r.id}/lock`, "POST", {on: !r.locked}); toast(r.locked ? "Schutz aufgehoben" : "Wird beim Aufräumen nicht gelöscht"); await load(true); });
    $(".del", el).onclick = () => confirmBox("Aufnahme löschen?", `${camName(r.camera)}, ${new Date(r.start * 1000).toLocaleString("de")}. Das lässt sich nicht rückgängig machen.`, "Löschen", async () => { await api(`recordings/${r.id}`, "DELETE"); await load(true); });
  });
});
function play(r) {
  if (r.status !== "done") return toast(r.status === "error" ? "Diese Aufnahme ist nicht lesbar" : "Die Aufnahme läuft noch");
  const url = `api/recordings/${r.id}/video`;
  open(`${head(camName(r.camera))}<video controls autoplay playsinline src="${url}"></video><div class="foot"><span class="err" id="ve"></span><a class="btn" href="${url}?download" download>Herunterladen</a></div>`, true);
  $("video", dlg).onerror = () => { $("#ve").textContent = "Dein Browser kann dieses Video nicht abspielen (oft bei H.265). Lade es herunter oder stelle die Kamera auf H.264."; };
}

/* --- Einstellungen --- */
const renderSettings = attempt(async () => {
  const o = await api("options"), s = state.settings, st = state.storage;
  if (view !== "settings") return;
  const list = o.storages.map(x => [x.path, `${x.path} ${x.mount ? "(Netzlaufwerk)" : "(lokaler Ordner)"}`]);
  if (s.storage_path && !list.some(x => x[0] === s.storage_path)) list.push([s.storage_path, s.storage_path + " (nicht verbunden)"]);
  const services = [...new Set([...o.notify, ...s.notify_services])];
  main.innerHTML = `<form id="sf">
  <section class="card section"><h2>Speicherort</h2>
    <p class="mute">${st.ok ? `Verbunden. ${gb(st.free)} von ${gb(st.total)} frei.` : esc(st.error)}${st.pending ? ` ${st.pending} Aufnahmen warten auf die Übertragung.` : ""}</p>
    ${field("NAS", `<select name="storage_path">${opts([["", "Bitte wählen"], ...list], s.storage_path)}</select>`, "Dein NAS fehlt? Binde es in Home Assistant ein: Einstellungen → System → Speicher → Netzwerkspeicher hinzufügen, Verwendung „Medien“ oder „Freigabe“.")}
    ${field("Ordner auf dem NAS", `<input name="folder" value="${esc(s.folder)}">`)}
    ${check("allow_local", s.allow_local, "Auch lokale Ordner erlauben", "Nur für USB-Festplatten oder zum Testen. Sonst füllt sich bei getrenntem NAS das Home-Assistant-Laufwerk.")}
    ${field("Zwischenspeicher bei NAS-Ausfall (GB)", `<input type="number" name="pending_gb" min="0" max="1000" value="${s.pending_gb}">`)}
  </section>
  <section class="card section"><h2>Automatisch aufräumen</h2><p class="mute">Die ältesten Aufnahmen werden zuerst gelöscht. Geschützte bleiben immer erhalten. 0 schaltet eine Regel aus.</p>
    <div class="two">${field("Löschen nach (Tagen)", `<input type="number" name="retention_days" min="0" max="3650" value="${s.retention_days}">`)}
    ${field("Höchstens belegen (GB)", `<input type="number" name="max_gb" min="0" max="100000" value="${s.max_gb}">`)}
    ${field("Immer frei halten (GB)", `<input type="number" name="min_free_gb" min="0" max="100000" value="${s.min_free_gb}">`)}</div>
  </section>
  <section class="card section"><h2>Handy-Benachrichtigung</h2>
    ${services.length ? services.map(n => `<label class="chk"><input type="checkbox" class="ns" value="${esc(n)}" ${s.notify_services.includes(n) ? "checked" : ""}><span>${esc(n.replace(/^mobile_app_/, "").replaceAll("_", " "))}</span></label>`).join("") : `<p class="mute">Kein Handy gefunden. Installiere die Home-Assistant-App auf dem Handy und melde dich dort an.</p>`}
    ${field("Mindestabstand je Kamera (Sek.)", `<input type="number" name="notify_cooldown" min="0" max="86400" value="${s.notify_cooldown}">`)}
    <button type="button" id="tn">Speichern und testen</button>
  </section>
  <section class="card section"><h2>Karte fürs Dashboard</h2>
    <p class="mute" id="ch">${o.card ? "Installiert. Im Dashboard: Bearbeiten → Karte hinzufügen → „Kamera-Recorder“." : "Zeigt Kameras auf deinem Dashboard: abwechselnd, nebeneinander oder nur bei Bewegung. Die Karte wird in Home Assistant unter www abgelegt."}</p>
    <button type="button" id="ci">${o.card ? "Neu installieren" : "Karte installieren"}</button>
  </section>
  <section class="card section"><h2>Freigabe für Familie und Tablet</h2>
    <p class="mute">Diese Benutzer sehen die gewählten Kameras in der Karte und unter „Kameras“ in der Seitenleiste. Sie können zusehen: keine Aufnahmen, keine Einstellungen, nichts löschen.</p>
    ${o.users.length ? `<p style="margin:12px 0 4px;font-weight:500">Wer darf zusehen?</p>${o.users.map(u => `<label class="chk"><input type="checkbox" class="vu" value="${esc(u.id)}" ${s.viewers.includes(u.id) ? "checked" : ""}><span>${esc(u.name)}</span></label>`).join("")}
    <p style="margin:12px 0 4px;font-weight:500">Welche Kameras?</p>${state.cameras.map(c => `<label class="chk"><input type="checkbox" class="vc" value="${esc(c.id)}" ${s.viewer_cameras.includes(c.id) ? "checked" : ""}><span>${esc(c.name)}</span></label>`).join("") || `<p class="mute">Noch keine Kamera vorhanden.</p>`}
    <label class="chk" style="margin-top:16px"><input type="checkbox" id="vs" ${s.viewer_control ? "checked" : ""}><span>Diese Kameras auch steuern lassen<small class="hint">Schwenken, Zoomen, Positionen und Licht. Die Sirene bleibt Administratoren vorbehalten.</small></span></label>`
    : `<p class="mute">Es gibt keine Benutzer ohne Adminrechte. Lege sie in Home Assistant an: Einstellungen → Personen, „Administrator“ dabei ausgeschaltet lassen.</p>`}
    ${s.storage_path.startsWith("/media") ? `<p class="hint">Achtung: Dein NAS ist als „Medien“ eingebunden. Darum können alle Benutzer die gespeicherten Aufnahmen in Home Assistant unter „Medien“ ansehen. Binde es als „Freigabe“ ein, wenn du das nicht möchtest.</p>` : ""}
  </section>
  <section class="card section"><h2>Weitere Funktionen</h2>
    ${check("summary", s.summary, "Jede Nacht einen Tagesrückblick erstellen", "Alle Ereignisse des Tages in vierfacher Geschwindigkeit, höchstens 5 Sekunden je Aufnahme.")}
    ${check("publish_sensors", s.publish_sensors, "Sensoren in Home Assistant anlegen", "Bewegung, Aufnahme und erkannte Objekte je Kamera, zum Beispiel binary_sensor.kamera_einfahrt_bewegung. Nutzbar in Automationen.")}
  </section>
  <div class="bar"><button class="pri">Speichern</button></div></form>`;
  const f = $("#sf");
  const save = async () => {
    const d = {viewer_control: $("#vs", f)?.checked ?? s.viewer_control, notify_services: $$(".ns:checked", f).map(x => x.value)};
    if (o.users.length) { d.viewers = $$(".vu:checked", f).map(x => x.value); d.viewer_cameras = $$(".vc:checked", f).map(x => x.value); }
    for (const e of f.elements) if (e.name) d[e.name] = e.type === "checkbox" ? e.checked : e.type === "number" ? +e.value : e.value;
    await api("settings", "PUT", d); await refresh();
  };
  f.onsubmit = attempt(async e => { e.preventDefault(); await save(); await renderSettings(); toast("Einstellungen gespeichert"); });
  $("#ci").onclick = attempt(async () => {
    const r = await api("card/install", "POST", {});
    $("#ch").textContent = [r.restart ? "Starte Home Assistant jetzt einmal neu." : "Lade das Dashboard neu.",
      r.manual ? `Trage unter Einstellungen → Dashboards → Ressourcen ein: ${r.manual} (JavaScript-Modul).` : "",
      "Danach im Dashboard: Bearbeiten → Karte hinzufügen → „Kamera-Recorder“."].filter(Boolean).join(" ");
    $("#ci").textContent = "Neu installieren"; toast("Karte installiert");
  });
  $("#tn").onclick = attempt(async () => { await save(); await api("test-notify", "POST", {}); toast("Test gesendet"); });
});

/* --- Zeitleiste --- */
const line = {day: "", zoom: 1, cur: null, items: []};
const clock = t => new Date(t * 1000).toLocaleTimeString("de");
function stopLine() { const v = $("#lv"); if (v) { v.ontimeupdate = v.onended = v.onerror = null; v.pause(); } }
async function renderLine() {
  stopLine();
  line.day ||= isoDay(new Date());
  main.innerHTML = `<div class="bar"><button id="lp" aria-label="Vorheriger Tag">◀</button><label>Tag<input type="date" id="ld" value="${line.day}"></label><button id="ln" aria-label="Nächster Tag">▶</button>
    <label>Zoom<select id="lz">${opts([["1", "Ganzer Tag"], ["4", "6 Stunden"], ["24", "1 Stunde"]], String(line.zoom))}</select></label></div>
    <section class="card"><div class="stage"><video id="lv" controls playsinline hidden></video><div class="none" id="lm">Tippe in der Zeitleiste auf eine Uhrzeit.</div></div>
    <div class="body row"><span id="li" class="name"></span><span class="acts" style="margin:0"><button id="lb" disabled>Vorherige</button><button id="lf" disabled>Nächste</button></span></div></section>
    <section class="card line"><div class="lnames"></div><div class="lscroll" tabindex="0" aria-label="Zeitleiste"><div class="lanes"></div></div></section>
    <p class="mute legend"><i class="ev"></i>Ereignis <i class="co"></i>Daueraufnahme</p>`;
  const move = n => { const d = new Date(line.day + "T12:00"); d.setDate(d.getDate() + n); line.day = isoDay(d); renderLine(); };
  $("#lp").onclick = () => move(-1); $("#ln").onclick = () => move(1);
  $("#ld").onchange = e => { if (e.target.value) { line.day = e.target.value; renderLine(); } };
  $("#lz").onchange = e => {
    const box = $(".lscroll"), mid = line.cur ? (line.cur.start + ($("#lv").currentTime || 0) - line.start) / (line.end - line.start) : (box.scrollLeft + box.clientWidth / 2) / box.scrollWidth;
    line.zoom = +e.target.value; drawLanes(); box.scrollLeft = mid * box.scrollWidth - box.clientWidth / 2;
  };
  const v = $("#lv");
  v.ontimeupdate = () => { if (line.cur) { const t = line.cur.start + v.currentTime; placeHead(t); $("#li").textContent = `${camName(line.cur.camera)}, ${clock(t)} · ${what(line.cur)}`; } };
  v.onended = () => step(1, true);
  v.onerror = () => { if (v.getAttribute("src")) { $("#lm").textContent = "Dein Browser kann dieses Video nicht abspielen (oft bei H.265)."; v.hidden = true; $("#lm").hidden = false; } };
  $("#lb").onclick = () => step(-1); $("#lf").onclick = () => step(1);
  line.cur = null;
  await attempt(async () => {
    const d = await api("timeline?day=" + line.day);
    if (view !== "line") return;
    Object.assign(line, d); drawLanes();
    const first = line.items[0], box = $(".lscroll");
    if (first) box.scrollLeft = (first.start - line.start) / (line.end - line.start) * box.scrollWidth - 40;
    else $("#lm").textContent = "An diesem Tag gibt es keine Aufnahmen.";
  })();
}
function drawLanes() {
  const span = line.end - line.start, pct = t => Math.min(100, Math.max(0, (t - line.start) / span * 100));
  const ids = [...new Set([...state.cameras.map(c => c.id), ...line.items.map(i => i.camera)])];
  $(".lnames").innerHTML = `<div></div>` + ids.map(id => `<div title="${esc(camName(id))}">${esc(camName(id))}</div>`).join("");
  const box = $(".lanes"), every = line.zoom === 1 ? (innerWidth < 700 ? 6 : 2) : line.zoom === 4 ? 1 : 1 / 6;
  box.style.width = line.zoom * 100 + "%";
  let ticks = "";
  for (let t = line.start; t < line.end - 1; t += every * 3600) ticks += `<span style="left:${pct(t)}%">${new Date(t * 1000).toLocaleTimeString("de", {hour: "2-digit", minute: "2-digit"})}</span>`;
  box.innerHTML = `<div class="ticks">${ticks}</div>` + ids.map(id => `<div class="lane" data-cam="${esc(id)}">${line.items.filter(i => i.camera === id).map(i => `<i class="${i.trigger === "continuous" ? "co" : "ev"}" data-id="${i.id}" title="${esc(clock(i.start) + " · " + what(i))}" style="left:${pct(i.start)}%;width:${pct(i.end || i.start) - pct(i.start)}%"></i>`).join("")}</div>`).join("") + `<div class="phead" hidden></div>`;
  $$(".lane", box).forEach(l => l.onclick = e => {
    const r = l.getBoundingClientRect(), t = line.start + (e.clientX - r.left) / r.width * span, own = line.items.filter(i => i.camera === l.dataset.cam);
    // Treffer, sonst die zeitlich nächste Aufnahme derselben Kamera
    const away = i => t < i.start ? i.start - t : Math.max(0, t - (i.end || i.start));
    const hit = own.find(i => String(i.id) === e.target.dataset.id) || own.sort((a, b) => away(a) - away(b))[0];
    if (hit) playAt(hit, Math.max(0, t - hit.start)); else toast("Diese Kamera hat an dem Tag nichts aufgenommen");
  });
  if (line.cur) placeHead(line.cur.start + ($("#lv").currentTime || 0));
}
function placeHead(t) { const h = $(".phead"); if (h) { h.hidden = false; h.style.left = (t - line.start) / (line.end - line.start) * 100 + "%"; } }
function playAt(item, offset) {
  const v = $("#lv"), len = item.end ? item.end - item.start : 0;
  line.cur = item; v.hidden = false; $("#lm").hidden = true;
  v.src = `api/recordings/${item.id}/video`;
  v.onloadedmetadata = () => { v.currentTime = offset < Math.min(len, v.duration) - 1 ? offset : 0; v.play().catch(() => {}); };
  $("#li").textContent = `${camName(item.camera)}, ${clock(item.start)} · ${what(item)}`;
  $$(".lane i").forEach(i => i.classList.toggle("sel", +i.dataset.id === item.id));
  $("#lb").disabled = !near(-1); $("#lf").disabled = !near(1);
}
function near(dir) { const own = line.items.filter(i => i.camera === line.cur?.camera).sort((a, b) => a.start - b.start); return own[own.findIndex(i => i.id === line.cur?.id) + dir]; }
function step(dir, quiet) { const n = near(dir); if (n) playAt(n, 0); else if (!quiet) toast("Keine weitere Aufnahme"); }

/* --- Start --- */
async function tick() { try { await refresh(); if (view === "cams") updateCams(); } catch (e) { $("#banner").hidden = false; $("#banner").textContent = e.message; } }
(async () => { while (!state) { await tick(); if (!state) await new Promise(r => setTimeout(r, 2000)); } show("cams"); setInterval(() => { if (!document.hidden) tick(); }, 1500); setInterval(loadPics, 4000); })();
