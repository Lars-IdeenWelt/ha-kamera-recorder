/* Kamera-Recorder: Dashboard-Karte. Wird von der App installiert und aktuell gehalten. */
(() => {
"use strict";
const SLUG = "__SLUG__", TAG = "kamera-recorder-card";
const BLANK = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw==";
const DEFAULTS = {title: "", cameras: [], layout: "rotate", interval: 8, columns: 2, show: "always", jump: true, live: false, refresh: 3, names: true, steer: true};
const OBJ = {person: "Person", vehicle: "Fahrzeug", animal: "Tier"};
const TRIGGER = {motion: "Bewegung", sensor: "Bewegungsmelder", manual: "Aufnahme", continuous: "", linked: "Mitaufnahme"};
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);

/* Eine Verbindung zur App für alle Karten auf der Seite */
const link = {
  base: "", session: "", checked: 0, pending: null,
  async call(hass, name, extra, old) {
    try { return await hass.callWS({type: "supervisor/ingress/" + name, ...extra}); }
    catch (e) { if (e?.code !== "unknown_command") throw e; return hass.callWS({type: "supervisor/api", ...old}); }
  },
  async connect(hass, renew) {
    if (this.base && !renew && Date.now() - this.checked < 60000) return this.base;
    return this.pending ||= this.open(hass, renew).finally(() => this.pending = null);
  },
  async open(hass, renew) {
    if (!this.base) {
      const info = await this.call(hass, "info", {slug: SLUG}, {endpoint: `/addons/${SLUG}/info`, method: "get"});
      if (!info?.ingress_url) throw new Error("Die App Kamera-Recorder läuft nicht");
      this.base = info.ingress_url.replace(/\/?$/, "/");
    }
    if (this.session && !renew) {
      try { await this.call(hass, "validate_session", {session: this.session}, {endpoint: "/ingress/validate_session", method: "post", data: {session: this.session}}); }
      catch { this.session = ""; }
    }
    if (!this.session || renew) {
      this.session = (await this.call(hass, "session", {slug: SLUG}, {endpoint: "/ingress/session", method: "post"})).session;
      document.cookie = `ingress_session=${this.session};path=/api/hassio_ingress/;SameSite=Strict${location.protocol === "https:" ? ";Secure" : ""}`;
    }
    this.checked = Date.now();
    return this.base;
  },
  async cameras(hass) {
    let r = await fetch(await this.connect(hass) + "api/card");
    if (r.status === 401) r = await fetch(await this.connect(hass, true) + "api/card");
    if (r.status === 403) throw new Error((await r.json().catch(() => ({}))).error || "Für dich sind hier keine Kameras freigegeben");
    if (!r.ok) { this.base = ""; throw new Error("Keine Verbindung zum Kamera-Recorder"); }
    return r.json();
  },
};

const STYLE = `
:host{display:block}:host([hidden]){display:none}
ha-card{overflow:hidden;height:100%;display:flex;flex-direction:column}
h2{margin:0;padding:12px 16px;font-size:var(--ha-card-header-font-size,20px);font-weight:400;color:var(--primary-text-color)}
.grid{display:grid;gap:4px}.stage{position:relative}
button{font:inherit;border:0;cursor:pointer}
.tile{position:relative;display:block;width:100%;aspect-ratio:16/9;padding:0;background:#0b0e10;overflow:hidden}
.tile img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.cell{position:relative;min-width:0}.layer{position:absolute;inset:0;z-index:2;pointer-events:none}
.stage .cell{position:absolute;inset:0;opacity:0;visibility:hidden;transition:opacity .4s,visibility .4s}.stage .tile{height:100%;aspect-ratio:auto}
.stage .cell.on{opacity:1;visibility:visible}
.cell:has(.layer[cross]) .name{max-width:calc(100% - 186px)}.cell:has(.layer[open]) .name{bottom:62px}.cell:has(.layer) .tag{max-width:calc(100% - 62px)}
.stage.steer .dots{right:auto;left:50%;transform:translateX(-50%)}.stage.steer.narrow .dots{bottom:auto;top:16px}.stage.open .dots,.stage.open .nav{display:none}.stage::before{content:"";display:block;padding-top:56.25%}
.name,.tag{position:absolute;left:8px;color:#fff;background:rgba(0,0,0,.65);border-radius:6px;padding:2px 8px;font-size:14px;max-width:calc(100% - 16px);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.name{bottom:8px}.tag{top:8px}.tag::before{content:"";display:inline-block;width:8px;height:8px;border-radius:50%;background:#ff4a41;margin-right:6px}
.none{position:absolute;inset:0;display:grid;place-items:center;color:#c3ccd1;font-size:14px;padding:12px}
.nav{position:absolute;top:50%;width:44px;height:44px;margin-top:-22px;border-radius:50%;background:rgba(0,0,0,.5);color:#fff;font-size:20px;z-index:1;opacity:0;transition:opacity .2s}
.nav.l{left:8px}.nav.r{right:8px}.stage:hover .nav,.nav:focus-visible{opacity:1}
.dots{position:absolute;right:10px;bottom:14px;display:flex;gap:6px;z-index:1;pointer-events:none}.dots i{width:7px;height:7px;border-radius:50%;background:rgba(255,255,255,.45)}.dots i.on{background:#fff}
.msg{padding:20px 16px;color:var(--secondary-text-color)}
:focus-visible{outline:2px solid var(--primary-color,#03a9f4);outline-offset:-2px}
[hidden]{display:none!important}
dialog{border:0;padding:0;background:#000;color:#fff;width:min(1200px,96vw);max-height:96dvh;border-radius:12px;overflow:auto}
dialog::backdrop{background:rgba(0,0,0,.8)}
.bar{display:flex;justify-content:space-between;align-items:center;padding:8px 8px 8px 16px}
.bar button{background:none;color:#fff;font-size:20px;width:44px;height:44px}
.big{position:relative;aspect-ratio:16/9;max-height:82dvh;width:100%}.big img{position:absolute;inset:0;width:100%;height:100%;object-fit:contain}.big.steer{max-height:62dvh}
@media (prefers-reduced-motion:reduce){.stage .cell{transition:none}}`;

class Card extends HTMLElement {
  static getStubConfig() { return {layout: "rotate", interval: 8}; }
  static getConfigElement() { return document.createElement(TAG + "-editor"); }

  constructor() {
    super();
    this.attachShadow({mode: "open"});
    this.data = null; this.key = ""; this.current = ""; this.since = 0; this.hold = 0; this.tiles = new Map();
  }
  get connectedWhileHidden() { return true; } // auch unsichtbar auf Bewegung warten
  setConfig(config) {
    const c = {...DEFAULTS, ...config};
    if (!Array.isArray(c.cameras)) throw new Error("„cameras“ muss eine Liste sein");
    if (!["rotate", "grid"].includes(c.layout)) throw new Error("„layout“ muss rotate oder grid sein");
    c.interval = Math.max(2, +c.interval || 8); c.refresh = Math.max(1, +c.refresh || 3); c.columns = Math.min(6, Math.max(1, +c.columns || 2));
    this.config = c; this.key = "";
    if (this.data) this.update();
  }
  set hass(h) { const first = !this._hass; this._hass = h; if (first && this.isConnected) this.start(); }
  set preview(v) { this._preview = v; if (this.data) this.update(); }
  set editMode(v) { this.preview = v; }
  getCardSize() { return 4; }
  getGridOptions() { return {columns: 12, min_columns: 4, rows: "auto"}; }
  connectedCallback() { if (this._hass) this.start(); }
  disconnectedCallback() {
    clearInterval(this.timer); clearTimeout(this.poller); this.timer = 0; this.run = (this.run || 0) + 1;
    this.use = null;
    for (const t of this.tiles.values()) { this.stopLive(t); this.unsteer(t); }
    this.shadowRoot.querySelector("dialog")?.close();
  }
  start() {
    if (this.timer) return;
    this.run = (this.run || 0) + 1;
    this.timer = setInterval(() => this.tick(), 500);
    this.poll(this.run);
  }
  async poll(run) {
    let wait = 2000;
    if (!document.hidden) {
      try { const data = await link.cameras(this._hass); if (run !== this.run) return; this.data = data; this.error = ""; }
      catch (e) { if (run !== this.run) return; this.error = e?.message || "Keine Verbindung zum Kamera-Recorder"; wait = 10000; }
      if (this.config) this.update();
    }
    this.poller = setTimeout(() => this.poll(run), wait);
  }

  visible() {
    const c = this.config, all = this.data || [];
    const list = c.cameras.length ? c.cameras.map(id => all.find(x => x.id === id)).filter(Boolean) : all;
    return c.show === "motion" ? list.filter(x => x.active || this.engaged(x.id)) : list;
  }
  update() {
    const c = this.config, list = this.visible(), root = this.shadowRoot;
    const problem = this.error || (!this.data ? "Kameras werden geladen …" : list.length ? "" : c.show === "motion" ? "Zurzeit keine Bewegung" : "Keine Kamera ausgewählt");
    this.show(!(c.show === "motion" && this.data && !this.error && !list.length && !this._preview));
    const key = JSON.stringify([c, problem, list.map(x => [x.id, x.name, x.steerable])]);
    // Während jemand steuert, bleibt die Karte stehen
    if (key !== this.key && (!this.key || problem || !this.engaged())) { this.key = key; this.build(list, problem); }
    for (const cam of list) {
      const t = this.tiles.get(cam.id); if (!t) continue;
      const label = cam.objects.map(o => OBJ[o]).join(", ") || TRIGGER[cam.trigger] || "";
      t.tag.hidden = !cam.recording; t.tag.textContent = label || "Aufnahme";
      t.el.setAttribute("aria-label", `${cam.name}${cam.recording ? ", nimmt auf" : ""}. Livebild öffnen`);
    }
    this.tick();
  }
  show(on) {
    if (this.hidden === !on) return;
    this.hidden = !on;
    this.dispatchEvent(new CustomEvent("card-visibility-changed", {detail: {value: on}, bubbles: true, composed: true}));
  }
  build(list, problem) {
    const c = this.config, root = this.shadowRoot, rotate = c.layout === "rotate";
    for (const t of this.tiles.values()) { this.stopLive(t); this.unsteer(t); }
    this.use = null;
    const old = this.tiles; this.tiles = new Map();
    let dlg = root.querySelector("dialog");
    if (!dlg) { root.innerHTML = `<style>${STYLE}</style><ha-card></ha-card><dialog></dialog>`; dlg = root.querySelector("dialog"); dlg.onclick = e => e.target === dlg && dlg.close(); dlg.onclose = () => { const i = dlg.querySelector(".live"); if (i) i.src = BLANK; dlg.innerHTML = ""; }; }
    const card = root.querySelector("ha-card");
    card.innerHTML = (c.title ? `<h2>${esc(c.title)}</h2>` : "") + (problem ? `<div class="msg">${esc(problem)}</div>` : `<div class="${rotate ? "stage" : "grid"}${c.steer && list.some(x => x.steerable) ? " steer" : ""}"></div>`);
    if (problem) return;
    const box = card.lastElementChild;
    if (!rotate) box.style.gridTemplateColumns = `repeat(${Math.min(c.columns, list.length)},minmax(0,1fr))`;
    for (const cam of list) {
      const el = document.createElement("button");
      el.type = "button"; el.className = "tile";
      el.innerHTML = `<span class="none">Bild wird geladen …</span><img class="snap" alt="" hidden><img class="live" alt="" hidden>${c.names ? `<span class="name">${esc(cam.name)}</span>` : ""}<span class="tag" hidden></span>`;
      const cell = document.createElement("div"); cell.className = "cell"; cell.append(el);
      const t = {el, cell, layer: null, over: null, retry: 0, id: cam.id, snap: el.querySelector(".snap"), live: el.querySelector(".live"), none: el.querySelector(".none"), tag: el.querySelector(".tag"), next: 0, busy: false, on: false};
      const before = old.get(cam.id); // vorhandenes Bild behalten, damit nichts flackert
      if (before && !before.snap.hidden) { t.snap.src = before.snap.src; t.snap.hidden = false; t.none.hidden = true; }
      t.live.onload = () => { if (t.on) t.live.hidden = false; };
      t.live.onerror = () => { t.live.hidden = true; };
      el.onclick = () => { if (!this.swiped) this.openLive(cam.id); };
      if (c.steer && cam.steerable) { t.layer = document.createElement("div"); t.layer.className = "layer"; cell.append(t.layer); }
      this.tiles.set(cam.id, t); box.append(cell);
    }
    if (rotate) {
      if (!this.tiles.has(this.current)) { this.current = list[0].id; this.since = Date.now(); }
      if (list.length > 1) {
        box.insertAdjacentHTML("beforeend", `<button type="button" class="nav l" aria-label="Vorherige Kamera">‹</button><button type="button" class="nav r" aria-label="Nächste Kamera">›</button><div class="dots">${list.map(() => "<i></i>").join("")}</div>`);
        box.querySelector(".l").onclick = () => this.step(-1, true); box.querySelector(".r").onclick = () => this.step(1, true);
        let x = null;
        box.onpointerdown = e => { if (e.target.closest(".layer")) return; x = e.clientX; this.swiped = false; };
        box.onpointerup = e => { const d = x === null ? 0 : e.clientX - x; x = null; if (Math.abs(d) > 40) { this.swiped = true; this.step(d < 0 ? 1 : -1, true); setTimeout(() => this.swiped = false, 50); } };
        box.style.touchAction = "pan-y";
      }
    }
  }
  step(dir, manual) {
    const ids = [...this.tiles.keys()], busy = this.visible().filter(x => x.active).map(x => x.id);
    let pool = !manual && this.config.jump && busy.length ? busy : ids;
    const i = pool.indexOf(this.current);
    if (manual) this.release();
    this.current = i < 0 ? pool[0] : pool[(i + dir + pool.length) % pool.length];
    this.since = Date.now();
    if (manual) this.hold = Date.now() + 15000; // nach dem Antippen kurz stehen bleiben
    this.tick();
  }
  tick() {
    if (document.hidden || !this.tiles.size || this.hidden) return;
    const c = this.config, now = Date.now(), rotate = c.layout === "rotate";
    if (this.use && !this.engaged()) this.release();
    if (rotate && now > this.hold && !this.engaged() && !this.shadowRoot.querySelector("dialog")?.open) {
      const busy = c.jump ? this.visible().filter(x => x.active).map(x => x.id) : [];
      if (busy.length && !busy.includes(this.current)) { this.step(1); return; }
      if (now - this.since >= c.interval * 1000 && this.tiles.size > 1) { this.step(1); return; }
    }
    const ids = [...this.tiles.keys()], at = ids.indexOf(this.current);
    const stage = this.shadowRoot.querySelector(".stage");
    if (stage) { stage.classList.toggle("open", !!this.use?.open); stage.classList.toggle("narrow", stage.clientWidth < 440); }
    if (rotate) this.shadowRoot.querySelectorAll(".dots i").forEach((d, i) => d.classList.toggle("on", i === at));
    for (const t of this.tiles.values()) {
      const shown = !rotate || t.id === this.current;
      t.cell.classList.toggle("on", shown);
      if (shown && t.layer && !t.over && now > t.retry) this.steerIn(t);
      // Das nächste Bild vorab laden, damit der Wechsel sofort sitzt
      const soon = rotate && t.id === ids[(at + 1) % ids.length] && now - this.since > (c.interval - 3) * 1000;
      const live = shown && (c.live || this.engaged(t.id)); // zum Steuern wären Einzelbilder zu träge
      if ((shown && t.live.hidden) || soon) this.loadSnap(t, now);
      if (live && !t.on) { t.on = true; t.live.src = `${link.base}api/cameras/${t.id}/live?t=${now}`; }
      if (!live && t.on) { this.stopLive(t); t.next = 0; }
    }
  }
  loadSnap(t, now) {
    if (t.busy || now < t.next) return;
    t.busy = true;
    const img = new Image();
    const done = ok => {
      t.busy = false; t.next = Date.now() + (ok ? this.config.refresh * 1000 : 5000);
      if (ok) { t.snap.src = img.src; t.snap.hidden = false; t.none.hidden = true; } else t.none.textContent = "Kein Bild verfügbar";
    };
    img.onload = () => done(true); img.onerror = () => done(false);
    img.src = `${link.base}api/cameras/${t.id}/snapshot?t=${now}`;
  }
  engaged(id) { return !!this.use && Date.now() < this.use.until && (!id || this.use.id === id); }
  release() { const t = this.tiles.get(this.use?.id); this.use = null; t?.over?.close?.(); }
  unsteer(t) { t.over?.end?.(); t.over = null; }
  async steerIn(t) {
    const mine = t.over = {}; // Platzhalter, solange geladen wird
    try {
      const url = new URL(link.base, location.href), {overlay} = await import(new URL("static/control.js", url));
      const over = await overlay(t.layer, new URL(`api/cameras/${encodeURIComponent(t.id)}/control`, url), open => {
        if (this.use && this.use.id !== t.id) this.release();
        // Offene Leiste nach einer Minute schließen, sonst nach 15 Sekunden zurück zum Normalbetrieb
        this.use = {id: t.id, open, until: Date.now() + (open ? 60000 : 15000)};
        this.tick();
      });
      if (t.over !== mine) over?.end(); else if (over) t.over = over;
    } catch { if (t.over === mine) { t.over = null; t.retry = Date.now() + 30000; } }
  }
  stopLive(t) { t.on = false; t.live.hidden = true; t.live.src = BLANK; }
  openLive(id) {
    const dlg = this.shadowRoot.querySelector("dialog"), cam = this.data.find(x => x.id === id), t = this.tiles.get(id);
    if (!cam) return;
    this.release();
    dlg.setAttribute("aria-label", `Livebild ${cam.name}`);
    dlg.innerHTML = `<div class="bar"><span>${esc(cam.name)}</span><button type="button" aria-label="Schließen">✕</button></div><div class="big${cam.steerable ? " steer" : ""}"><span class="none">Livebild wird geladen …</span><img alt="" ${t && !t.snap.hidden ? `src="${esc(t.snap.src)}"` : "hidden"}><img class="live" alt="Livebild ${esc(cam.name)}" src="${link.base}api/cameras/${esc(id)}/live?t=${Date.now()}"></div><div class="ctlbox"></div>`;
    if (cam.steerable) this.steer(dlg, id);
    dlg.querySelector("button").onclick = () => dlg.close();
    dlg.querySelector(".live").onerror = e => { e.target.hidden = true; };
    dlg.showModal();
  }
}

/* Das Bedienfeld kommt aus der App selbst, so passt es immer zu ihrer Version */
Card.prototype.steer = async function (dlg, id) {
  const box = dlg.querySelector(".ctlbox"), url = new URL(link.base, location.href);
  try {
    const {mount} = await import(new URL("static/control.js", url));
    if (!box.isConnected) return;
    const stop = await mount(box, new URL(`api/cameras/${encodeURIComponent(id)}/control`, url));
    if (box.isConnected) dlg.addEventListener("close", stop, {once: true}); else stop();
  } catch { box.textContent = "Die Steuerung konnte nicht geladen werden."; }
};

class Editor extends HTMLElement {
  setConfig(config) { this.config = {...config}; if (!this.drawn) this.draw(); else this.sync(); }
  set hass(h) { const first = !this._hass; this._hass = h; if (first) this.draw(); }
  async draw() {
    if (!this.config || !this._hass || this.drawn) return;
    this.drawn = true;
    let cams = [], error = "";
    try { cams = await link.cameras(this._hass); } catch (e) { error = e?.message || "Keine Verbindung zum Kamera-Recorder"; }
    const c = {...DEFAULTS, ...this.config};
    const rank = x => { const i = c.cameras.indexOf(x.id); return i < 0 ? 1e6 : i; }; // Gewählte zuerst, in ihrer Reihenfolge
    const box = (k, t, h = "") => `<label class="c"><input type="checkbox" data-k="${k}" ${c[k] ? "checked" : ""}><span>${t}${h && `<small>${h}</small>`}</span></label>`;
    const num = (k, t, min, max) => `<label>${t}<input type="number" data-k="${k}" min="${min}" max="${max}" value="${esc(c[k])}"></label>`;
    const sel = (k, t, o) => `<label>${t}<select data-k="${k}">${o.map(([v, n]) => `<option value="${v}" ${c[k] === v ? "selected" : ""}>${n}</option>`).join("")}</select></label>`;
    this.innerHTML = `<style>
      .kr label{display:block;margin:0 0 14px;color:var(--primary-text-color)}.kr small{display:block;color:var(--secondary-text-color)}
      .kr input:not([type=checkbox]),.kr select{display:block;box-sizing:border-box;width:100%;margin-top:4px;padding:10px;font:inherit;color:var(--primary-text-color);background:var(--card-background-color,#fff);border:1px solid var(--divider-color,#ccc);border-radius:8px}
      .kr .c{display:flex;gap:10px;align-items:flex-start}.kr .c input{width:18px;height:18px;margin:2px 0 0;accent-color:var(--primary-color)}
      .kr fieldset{border:1px solid var(--divider-color,#ccc);border-radius:8px;margin:0 0 14px;padding:12px 12px 0}.kr [hidden]{display:none!important}
      .kr .row{display:flex;align-items:center;gap:8px;margin:0 0 8px}.kr .row label{flex:1;margin:0;min-width:0}.kr .row i{font-style:normal;color:var(--secondary-text-color)}
      .kr .row button{width:44px;height:40px;font:inherit;color:var(--primary-text-color);background:none;border:1px solid var(--divider-color,#ccc);border-radius:8px;cursor:pointer}.kr .row button:disabled{opacity:.3;cursor:default}</style>
      <div class="kr"><fieldset><legend>Kameras</legend>${error ? `<p>${esc(error)}</p>` : `<div class="cams">${[...cams].sort((a, b) => rank(a) - rank(b)).map(x => `<div class="row"><label class="c"><input type="checkbox" class="cam" value="${esc(x.id)}" ${c.cameras.includes(x.id) ? "checked" : ""}><span>${esc(x.name)}</span></label><i></i><button type="button" data-d="-1" aria-label="${esc(x.name)} nach oben">▲</button><button type="button" data-d="1" aria-label="${esc(x.name)} nach unten">▼</button></div>`).join("")}</div>`}<small style="margin:0 0 12px">Mit den Pfeilen legst du die Reihenfolge fest. Ohne Auswahl werden alle gezeigt.</small></fieldset>
      ${sel("layout", "Darstellung", [["rotate", "Abwechselnd, eine Kamera zur Zeit"], ["grid", "Alle nebeneinander"]])}
      <div data-if="rotate">${num("interval", "Wechsel alle (Sekunden)", 2, 600)}${box("jump", "Bei Bewegung sofort zu dieser Kamera springen")}</div>
      <div data-if="grid">${num("columns", "Spalten", 1, 6)}</div>
      ${sel("show", "Kameras einblenden", [["always", "Immer"], ["motion", "Nur bei Bewegung oder Aufnahme"]])}
      ${box("live", "Livevideo statt Einzelbilder", "Braucht mehr Rechenleistung und Datenvolumen. Beim Antippen öffnet sich das Livebild immer.")}
      ${box("steer", "Steuerkreuz im Bild", "Kreuz, Zoom und Zahnrad bei steuerbaren Kameras. Sehr kleine Bilder zeigen nur das Zahnrad.")}
      ${num("refresh", "Einzelbild erneuern alle (Sekunden)", 1, 600)}${box("names", "Kameranamen anzeigen")}
      <label>Titel (optional)<input data-k="title" value="${esc(c.title)}"></label></div>`;
    this.onchange = e => {
      if (e.target.classList.contains("cam")) this.arrange(e.target.closest(".row"));
      this.save(!error);
    };
    this.querySelectorAll(".row button").forEach(b => b.onclick = () => this.move(b, !error));
    this.arrange();
    this.sync();
  }
  sync() { const l = this.querySelector('[data-k="layout"]')?.value; this.querySelectorAll("[data-if]").forEach(e => e.hidden = e.dataset.if !== l); }
  rows(on) { return [...this.querySelectorAll(".row")].filter(r => on === undefined || r.querySelector(".cam").checked === on); }
  /* Gewählte Kameras oben halten und nummerieren; eine neu gewählte kommt ans Ende der gewählten */
  arrange(changed) {
    if (changed) {
      const focus = document.activeElement, rest = this.rows(true).filter(r => r !== changed);
      if (rest.length) rest.at(-1).after(changed); else changed.parentNode.prepend(changed);
      if (changed.contains(focus)) focus.focus();
    }
    const on = this.rows(true), list = on.length ? on : this.rows();
    for (const r of this.rows()) {
      const at = list.indexOf(r), [up, down] = r.querySelectorAll("button");
      r.querySelector("i").textContent = on.length && at >= 0 ? `${at + 1}.` : "";
      up.disabled = at <= 0; down.disabled = at < 0 || at === list.length - 1;
    }
  }
  move(button, loaded) {
    // Ohne Auswahl werden alle gezeigt: eine eigene Reihenfolge braucht dann alle als Auswahl
    if (!this.rows(true).length) this.rows().forEach(r => r.querySelector(".cam").checked = true);
    const row = button.closest(".row"), list = this.rows(true), other = list[list.indexOf(row) + +button.dataset.d];
    if (!other) return;
    if (button.dataset.d === "1") other.after(row); else other.before(row);
    this.arrange();
    (button.disabled ? row.querySelector("button:not(:disabled)") : button)?.focus();
    this.save(loaded);
  }
  save(loaded) {
    const out = {...this.config};
    for (const e of this.querySelectorAll("[data-k]")) {
      const k = e.dataset.k, v = e.type === "checkbox" ? e.checked : e.type === "number" ? Math.min(+e.max, Math.max(+e.min, +e.value || DEFAULTS[k])) : e.value;
      if (v === DEFAULTS[k] && !["layout", "interval"].includes(k)) delete out[k]; else out[k] = v;
    }
    if (loaded) {
      const list = this.rows(true).map(r => r.querySelector(".cam").value);
      if (list.length) out.cameras = list; else delete out.cameras;
    }
    this.config = out; this.sync();
    this.dispatchEvent(new CustomEvent("config-changed", {detail: {config: out}, bubbles: true, composed: true}));
  }
}

if (!customElements.get(TAG)) {
  customElements.define(TAG, Card); customElements.define(TAG + "-editor", Editor);
  (window.customCards ||= []).push({type: TAG, name: "Kamera-Recorder", description: "Kameras abwechselnd, nebeneinander oder nur bei Bewegung zeigen", preview: false});
}
})();
