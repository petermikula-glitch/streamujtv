// Promítárna pro Windows – okno aplikace.
//
// Obrazovky vykresluje stejně jako aplikace pro Android TV: logika (app_api) vrací, co na nich je
// (řady karet, tlačítka, cíle karet), okno to jen ukáže. Cíle karet (`target.type`) mají stejný
// význam jako v Navigator.kt na televizi. Ovládání: myš, nebo klávesnice – šipky, Enter, Esc
// (zpět), podržený Esc (hlavní nabídka), klávesa Menu nebo pravé tlačítko (nabídka karty), / (hledat).
"use strict";

const $ = (selector, root) => (root || document).querySelector(selector);
const el = (tag, cls, text) => {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text != null) node.textContent = text;
  return node;
};

// --- spojení s logikou ---------------------------------------------------------------------------

async function post(path, params) {
  try {
    const response = await fetch(path, {
      method: "POST", headers: {"Content-Type": "application/json", "X-Token": window.TOKEN},
      body: JSON.stringify(params || {}),
    });
    return await response.json();
  } catch (error) {
    return {ok: false, error: "Aplikace neodpovídá (" + error + ")."};
  }
}
const api = (action, params) => post("/api/" + action, params);
const local = (action, params) => post("/local/" + action, params);

let assets = {icons: [], art: []};
fetch("ui/assets/manifest.json").then((r) => r.json()).then((data) => { assets = data; }).catch(() => {});
const hasArt = (name) => assets.art.includes(name + ".webp");
const hasIcon = (name) => assets.icons.includes(name);
const image = (value) => (value || "").startsWith("res:") ? "ui/assets/" + value.slice(4) + ".webp" : value || "";

// --- drobnosti: hláška, okna ---------------------------------------------------------------------

let toastTimer = 0;
function toast(text) {
  if (!text) return;
  const node = $("#toast");
  node.textContent = text;
  node.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { node.hidden = true; }, 4500);
}

const dialogs = [];
// Okno: {title, message, items: [{label, note, current, action}], buttons: [{label, action, primary}], input, pre}
function dialog(spec) {
  const overlay = $("#overlay");
  const box = el("div", "dialog");
  box.setAttribute("role", "dialog");
  if (spec.title) box.append(el("h3", "", spec.title));
  if (spec.message) box.append(el("div", "message", spec.message));
  if (spec.pre) box.append(el("pre", "", spec.pre));
  let input = null;
  if (spec.input) {
    input = el("input", "f");
    input.type = spec.input.password ? "password" : "text";
    input.value = spec.input.value || "";
    input.placeholder = spec.input.hint || "";
    box.append(input);
  }
  const previous = document.activeElement;
  const close = () => {
    const index = dialogs.indexOf(box);
    if (index >= 0) dialogs.splice(index, 1);
    box.remove();
    overlay.hidden = !dialogs.length;
    if (!dialogs.length && previous && document.contains(previous)) previous.focus();
  };
  box.close = close;
  if (spec.items && spec.items.length) {
    const list = el("div", "items");
    for (const item of spec.items) {
      const button = el("button", "f" + (item.current ? " current" : ""), item.label);
      if (item.note) button.append(el("span", "note", item.note));
      button.onclick = () => { close(); item.action && item.action(); };
      list.append(button);
    }
    box.append(list);
  }
  const buttons = el("div", "buttons");
  for (const spec2 of spec.buttons || [{label: "OK"}]) {
    const button = el("button", "f btn" + (spec2.primary ? " primary" : ""), spec2.label);
    button.onclick = () => { close(); spec2.action && spec2.action(input ? input.value : undefined); };
    buttons.append(button);
  }
  box.append(buttons);
  if (input) input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") { event.preventDefault(); buttons.querySelector(".primary, button").click(); }
  });
  overlay.innerHTML = "";
  dialogs.length = 0;                  // starší okno právě zmizelo: nesmí zůstat v seznamu otevřených
  overlay.append(box);
  overlay.hidden = false;
  dialogs.push(box);
  const first = input || box.querySelector(".items .current") || box.querySelector(".items button, .buttons button");
  if (first) first.focus();
  return box;
}
const info = (title, text) => dialog({title, message: text});

// --- aktualizace programu ------------------------------------------------------------------------
// Program si sám zjistí, že vyšla nová verze (updater.py), nabídne ji, stáhne, ověří a nainstaluje;
// pak se sám spustí znovu. Ze zdrojů (bez sestaveného programu) jen odkáže na stránku vydání.

const megabytes = (bytes) => Math.round((bytes || 0) / 1048576) + " MB";
let updateTimer = 0;

function offerUpdate(status) {
  const later = {label: "Později"};
  if (!status.auto) {
    dialog({title: "Nová verze " + status.version,
            message: (status.notes ? status.notes + "\n\n" : "") + "Stáhněte zip ze stránky vydání a rozbalte ho přes složku programu.",
            buttons: [{label: "Otevřít stránku vydání", primary: true, action: () => local("open", {url: status.page})}, later]});
    return;
  }
  dialog({title: "Nová verze " + status.version,
          message: (status.notes ? status.notes + "\n\n" : "") + "Aktualizace se stáhne (" + megabytes(status.size) +
            "), nainstaluje a program se sám spustí znovu. Nastavení, katalog i stažená videa zůstanou.",
          buttons: [{label: "Aktualizovat", primary: true, action: startUpdate}, later]});
}

async function startUpdate() {
  const started = await local("update_start");
  if (!started.ok) { toast(started.error); return; }
  const box = dialog({title: "Stahuji novou verzi…", message: "0 %", buttons: [{label: "Nechat běžet na pozadí"}]});
  clearInterval(updateTimer);
  updateTimer = setInterval(async () => {
    const answer = await local("update_status");
    const status = answer.ok ? answer.data : {state: "failed", error: answer.error};
    if (status.state === "downloading") {
      const message = box.querySelector(".message");
      if (message) message.textContent = (status.size ? Math.floor(100 * status.done / status.size) : 0) + " % z " + megabytes(status.size);
      return;
    }
    clearInterval(updateTimer);
    if (dialogs.includes(box)) box.close();
    if (status.state === "ready") {
      dialog({title: "Nová verze je připravená",
              message: "Program se teď zavře, nainstaluje verzi " + status.version + " a sám se znovu spustí. Trvá to pár vteřin.",
              buttons: [{label: "Nainstalovat", primary: true, action: applyUpdate}, {label: "Až příště"}]});
    } else {
      dialog({title: "Aktualizace se nepovedla",
              message: (status.error || "Zkuste to později.") + "\n\nNovou verzi jde stáhnout i ručně ze stránky vydání.",
              buttons: [{label: "Otevřít stránku vydání", action: () => local("open", {url: status.page})},
                        {label: "Zavřít", primary: true}]});
    }
  }, 1000);
}

async function applyUpdate() {
  const answer = await local("update_apply");
  if (answer.ok && answer.data.applied) {
    dialog({title: "Instaluji novou verzi", message: "Program se zavře a za chvíli se sám spustí znovu.", buttons: []});
    setTimeout(() => { try { window.close(); } catch (error) { /* okno zavře program sám */ } }, 1200);
  } else {
    toast((answer.data && answer.data.error) || answer.error || "Instalaci se nepodařilo spustit.");
  }
}

// ``force``: uživatel se ptá sám (Nastavení) – dozví se i to, že nic nového není
async function checkUpdate(force) {
  const answer = await local("update_check", {force: !!force});
  if (!answer.ok) { if (force) toast(answer.error); return; }
  const status = answer.data;
  if (status.state === "available") offerUpdate(status);
  else if (force) toast(status.state === "failed" ? status.error : "Máte nejnovější verzi (" + status.current + ").");
}

// --- karty a řady ------------------------------------------------------------------------------

function cardNode(card, onOpen) {
  const node = el("div", "card f" + (card.wide ? " wide" : ""));
  node.tabIndex = 0;
  const art = el("div", "art");
  const picture = image(card.image);
  if (picture) {
    art.style.backgroundImage = "url(\"" + picture.replace(/"/g, "%22") + "\")";
  } else {
    // dlaždice bez obrázku: malba tuší (tile_<ikona>), jinak obrysová ikona – jako na televizi
    const name = (card.icon || "folder").split(":")[0] || "folder";
    const tile = el("div", "tile", card.title);
    if (hasArt("tile_" + name)) tile.style.backgroundImage = "url(\"ui/assets/tile_" + name + ".webp\")";
    else {
      const glyph = el("img", "glyph");
      glyph.src = "ui/assets/" + (hasIcon("ic_tile_" + name) ? "ic_tile_" + name : "ic_tile_folder") + ".svg";
      tile.append(glyph);
    }
    art.append(tile);
  }
  if (card.badges && card.badges.filter(Boolean).length) {
    const badges = el("div", "badges");
    for (const badge of card.badges) if (badge) badges.append(el("span", "", badge));
    art.append(badges);
  }
  if (card.watched) art.append(el("div", "watched", "✓"));
  if (card.progress) {
    const bar = el("div", "progress");
    const fill = el("i");
    fill.style.width = Math.max(2, Math.min(100, card.progress)) + "%";
    bar.append(fill);
    art.append(bar);
  }
  node.append(art);
  if (picture || card.subtitle) {
    const infoBox = el("div", "info");
    if (picture) infoBox.append(el("div", "title", card.title));
    if (card.subtitle) infoBox.append(el("div", "subtitle", card.subtitle));
    node.append(infoBox);
  }
  node.card = card;
  node.onclick = () => onOpen(card);
  node.oncontextmenu = (event) => { event.preventDefault(); cardMenu(card, onOpen.changed); };
  return node;
}

// řada jen z dlaždic bez plakátu (kategorie, nástroje): na šířku přes celé okno
// (vlastní malby „res:“ jako avatar profilu se počítají k dlaždicím, plakát filmu ne)
const onlyTiles = (cards) => cards.length > 0 && cards.every((card) => !card.image || card.image.startsWith("res:"));

// Řada, kterou si okno donačte samo, až je vidět (`call` v datech řady: právě populární, nově přidané,
// doporučení, živé vysílání a kategorie iVysílání) – hlavní obrazovka tak nečeká na síť. Naposledy
// načtené karty se ukážou hned; řada, která hlásí `hide` (nebo se nenačte a žádné karty nemá), chybí.
// Dokud se její tituly ověřují (`refresh`), ptá se znovu.
const LAZY_FRESH = 30000;      // ms: čerstvě načtená řada se při překreslení neptá znovu
const lazyCards = new Map();   // klíč řady → naposledy načtené karty
const lazyAt = new Map();      // klíč řady → kdy se načetla
const lazyBusy = new Set();    // řady, na jejichž odpověď se čeká
const lazyShown = new Map();   // klíč řady → její právě vykreslená podoba (obrazovka se překresluje častěji, než řada načítá)

function lazyRow(row, onOpen) {
  const wrap = el("div", "lazy-row");
  const key = row.call + "|" + JSON.stringify(row.params || {});
  const fill = (items) => {
    const inside = wrap.contains(document.activeElement);
    const index = inside ? [...wrap.querySelectorAll(".card")].indexOf(document.activeElement) : -1;
    wrap.innerHTML = "";
    if (!items || !items.length) return;
    wrap.append(el("h2", "row", row.title || ""));
    const list = el("div", onlyTiles(items) ? "tiles" : "row-items");
    for (const card of items) list.append(cardNode(card, onOpen));
    wrap.append(list);
    if (index >= 0) (list.children[Math.min(index, list.children.length - 1)] || list).focus();
  };
  fill(lazyCards.get(key));
  lazyShown.set(key, {wrap, fill});
  if (Date.now() - (lazyAt.get(key) || 0) > LAZY_FRESH) lazyLoad(key, row);
  return wrap;
}

async function lazyLoad(key, row) {
  if (lazyBusy.has(key)) return;                  // odpověď, na kterou se čeká, doplní i nově vykreslenou řadu
  lazyBusy.add(key);
  let answer;
  try { answer = await api(row.call, row.params || {}); } finally { lazyBusy.delete(key); }
  if (!answer.ok) return;                         // bez připojení zůstane, co bylo (nebo nic)
  const data = answer.data || {};
  const items = data.hide ? [] : data.items || [];
  const changed = JSON.stringify(items) !== JSON.stringify(lazyCards.get(key) || []);
  lazyCards.set(key, items);
  lazyAt.set(key, Date.now());
  const shown = lazyShown.get(key);
  if (!shown || !document.contains(shown.wrap)) return;   // řada už není vidět: příště se ukáže z paměti
  if (changed || !shown.wrap.firstChild) shown.fill(items);
  if (data.refresh) {
    setTimeout(() => {
      const now = lazyShown.get(key);
      if (now && document.contains(now.wrap)) lazyLoad(key, row);
    }, Math.max(2, data.refresh) * 1000);
  }
}

function rowsNode(rows, onOpen) {
  const box = el("div", "rows");
  for (const row of rows || []) {
    if (row.call) { box.append(lazyRow(row, onOpen)); continue; }
    if (!row.items || !row.items.length) continue;
    box.append(el("h2", "row", row.title || ""));
    const items = el("div", onlyTiles(row.items) ? "tiles" : "row-items");
    for (const card of row.items) items.append(cardNode(card, onOpen));
    box.append(items);
  }
  return box;
}

function cardMenu(card, changed) {
  if (!card.menu || !card.menu.length) return;
  dialog({title: card.title, items: card.menu.map((item) => ({label: item.title,
    action: () => openTarget(item.target, card.title, changed)})), buttons: [{label: "Zpět"}]});
}

// --- obrazovky ---------------------------------------------------------------------------------

const stack = [];          // obrazovky nad hlavní: {kind, call, params, title}
let home = null;           // data hlavní obrazovky
let section = 0;

let homeStale = false;      // na hlubší obrazovce se mohlo něco změnit (oblíbené, zhlédnuté, stažené…)

function setCrumbs() {
  const top = stack.length ? stack[stack.length - 1] : null;
  // počet titulů ve výpisu (Objevuj, Vše a Nově na Přehraj.to) za nadpisem: „Seriály · 142 titulů“
  $("#crumbs").textContent = top ? [top.title, top.count].filter(Boolean).join(" · ") : "";
  $("#back").hidden = !stack.length;      // tlačítko Zpět jen tam, kam se dá vrátit
  if (!stack.length && homeStale) {
    // zpátky na hlavní obrazovce: data se načtou znovu (jako na televizi po návratu), jinak by
    // třeba právě přidaný titul v Oblíbených chyběl až do dalšího spuštění
    homeStale = false;
    loadHome();
  }
}

// Je obrazovka pořád ta, na kterou se uživatel dívá? Po čekání na odpověď se mohl vrátit zpět nebo
// otevřít něco jiného – pozdní odpověď pak nesmí překreslit ani zavřít cizí obrazovku.
const onTop = (screen) => stack[stack.length - 1] === screen;

// Zavře obrazovku, ať je v zásobníku kdekoli (jen ji, ne tu nad ní).
function drop(screen) {
  const index = stack.lastIndexOf(screen);
  if (index >= 0) stack.splice(index, 1);
  return index >= 0;
}

function show(screen) {
  homeStale = true;
  stack.push(screen);
  setCrumbs();
  render();
}

function back() {
  if (dialogs.length) { dialogs[dialogs.length - 1].close(); return; }
  if (!stack.length) { $("#side .current") && $("#side .current").focus(); return; }
  stack.pop();
  setCrumbs();
  render(true);
}

function toMenu() {
  while (dialogs.length) dialogs[dialogs.length - 1].close();
  stack.length = 0;
  setCrumbs();
  render(true);
  const current = $("#side .current");
  if (current) current.focus();
}

function busy() {
  const screen = $("#screen");
  screen.innerHTML = "";
  screen.append(el("div", "spinner"));
}

async function render(keepFocus) {
  const screen = stack[stack.length - 1];
  if (!screen) return renderHome(keepFocus);
  if (screen.kind === "list") return renderList(screen);
  if (screen.kind === "page") return renderPage(screen);
  if (screen.kind === "title") return renderTitle(screen);
  if (screen.kind === "search") return renderSearch(screen);
  if (screen.kind === "settings") return renderSettings(screen);
  if (screen.kind === "diagnostics") return renderDiagnostics(screen);
  if (screen.kind === "playing") return renderPlaying(screen);
}

function opener(changed) {
  const open = (card) => openTarget(card.target, card.title, changed);
  open.changed = changed;
  return open;
}

async function loadHome() {
  const answer = await api("home");
  if (!answer.ok) { toast(answer.error); return; }
  const first = home === null;
  home = answer.data;
  if (first) section = home.start || 0;
  const profile = home.profile || {};
  $("#who").textContent = profile.name || "";
  $("#avatar").src = "ui/assets/avatar_" + (profile.avatar || "clapper") + ".webp";
  if (!stack.length) renderHome(!first);
}

const DROP_ROW = 10;        // tolik položek jedné řady nejvýš v podnabídce
const SUB_ITEMS = 12;       // tolik položek výpisu nejvýš v podnabídce další úrovně (pak „Zobrazit vše“)
const DROP_DEPTH = 3;       // úrovně podnabídek (Filmy → Žánry → Komedie); jednotlivé filmy se nerozbalují
const SUB_TTL = 5 * 60 * 1000;
// Klidné ovládání myší: podnabídka se otevře, až se nad položkou chvíli zůstane; přepnutí na jinou, když už
// nějaká otevřená je, čeká déle (šikmý pohyb myši do otevřené podnabídky ji nezavře); nabídka se zavře až
// chvíli po odjetí myši.
const OPEN_DELAY = 180, SWITCH_DELAY = 450, NAV_OPEN_DELAY = 120, CLOSE_DELAY = 450;
const subCache = new Map();
let hoverTimer = 0;

function closeDrops(except) {
  for (const item of document.querySelectorAll(".navitem.open")) if (item !== except) item.classList.remove("open");
}

const panelItems = (panel) => [...panel.querySelectorAll(":scope > .drop-item")];
// rozbalit jde stránka (Filmy, Seriály…) a výpis kategorií (roky, žánry); výpisy filmů a pořadů ne
const CATEGORY_LISTS = ["discover_years", "discover_genres"];
const expandable = (target) => !!target && !target.confirm &&
  (target.type === "page" || (target.type === "list" && CATEGORY_LISTS.includes(target.call)));
// do podnabídek patří jen kategorie (stránky a výpisy), ne jednotlivé filmy, díly ani přehrání
const navigation = (card) => !!card.target && !["title", "play", "filter"].includes(card.target.type);

// Položky podnabídky: {head}, {card} nebo {all} (celý výpis) a {note}.
function fillPanel(panel, entries, index, depth) {
  const changed = () => loadHome();
  for (const entry of entries) {
    if (entry.head) { panel.append(el("div", "drop-head", entry.head)); continue; }
    if (entry.note) { panel.append(el("div", "drop-empty", entry.note)); continue; }
    const card = entry.card || {title: "Zobrazit vše", target: entry.all};
    const button = el("button", "f drop-item" + (entry.all ? " all" : ""), card.title);
    if (card.subtitle) button.title = card.subtitle;
    if (!entry.all && depth < DROP_DEPTH && expandable(card.target)) {
      button.classList.add("more");
      button.sub = card.target;
    }
    button.onclick = () => openFromDrop(index, card.target, card.title, changed);
    button.onmouseenter = () => {
      clearTimeout(hoverTimer);
      if (button.classList.contains("opened")) return;
      const switching = !!panel.querySelector(":scope > .drop.sub");
      if (!switching && !button.sub) return;      // nic otevřeného ani k otevření: není co dělat
      hoverTimer = setTimeout(() => {
        closeSubs(panel);
        if (button.sub) openSub(button, panel, index, depth);
      }, switching ? SWITCH_DELAY : OPEN_DELAY);
    };
    button.onmouseleave = () => clearTimeout(hoverTimer);   // jen přejetí přes položku nic neotevře
    panel.append(button);
  }
  if (!panel.querySelector(".drop-item, .drop-empty")) panel.append(el("div", "drop-empty", "Nic tu zatím není"));
}

function closeSubs(panel) {
  for (const sub of panel.querySelectorAll(":scope > .drop.sub")) sub.remove();
  for (const item of panelItems(panel)) item.classList.remove("opened");
}

// Obsah další úrovně: stránka = její řady, výpis = prvních pár položek a „Zobrazit vše“.
async function subEntries(target) {
  const key = target.call + "|" + JSON.stringify(target.params || {});
  const cached = subCache.get(key);
  if (cached && Date.now() - cached.at < SUB_TTL) return cached.entries;
  const answer = await api(target.call, target.params || {});
  if (!answer.ok) return [{note: answer.error}];
  const entries = [];
  if (target.type === "page") {
    for (const row of answer.data.rows || []) {
      const items = (row.items || []).filter(navigation).slice(0, DROP_ROW);
      if (!items.length) continue;
      if (row.title) entries.push({head: row.title});
      for (const card of items) entries.push({card});
    }
  } else {
    // výpis rozbalit jen tehdy, když jsou v něm další kategorie (žánry, roky), ne filmy
    const all = (answer.data.items || []).filter((card) => card.target && card.target.type !== "filter");
    const items = all.filter(navigation);
    if (items.length && items.length === all.length) {
      for (const card of items.slice(0, SUB_ITEMS)) entries.push({card});
      if (items.length > SUB_ITEMS || answer.data.next) entries.push({all: target});
    }
  }
  if (!answer.data.refresh) subCache.set(key, {at: Date.now(), entries});   // plnící se výpis se načte příště znovu
  return entries;
}

// Podnabídka další úrovně vedle položky (vpravo, u kraje okna vlevo).
async function openSub(button, panel, index, depth) {
  closeSubs(panel);
  const sub = el("div", "drop sub");
  const rect = button.getBoundingClientRect();
  const width = 340;
  const left = rect.right + width > window.innerWidth ? panel.getBoundingClientRect().left - width : rect.right - 2;
  sub.style.left = Math.max(4, left) + "px";
  sub.style.top = Math.max(8, Math.min(rect.top - 8, window.innerHeight - 160)) + "px";
  sub.append(el("div", "drop-empty", "Načítám…"));
  panel.append(sub);
  button.classList.add("opened");
  sub.onmouseenter = () => clearTimeout(hoverTimer);   // myš dojela do podnabídky: nic se nepřepíná
  const entries = await subEntries(button.sub);
  if (!sub.isConnected) return null;          // mezitím se ukázalo jinam
  if (!entries.length) {
    // nejsou tu další kategorie (jen filmy): položka se už nerozbaluje, klepnutím se otevře
    sub.remove();
    button.classList.remove("opened", "more");
    button.sub = null;
    return null;
  }
  sub.innerHTML = "";
  fillPanel(sub, entries, index, depth + 1);
  const bottom = sub.getBoundingClientRect().bottom;
  if (bottom > window.innerHeight - 8) {
    sub.style.top = Math.max(8, parseFloat(sub.style.top) - (bottom - window.innerHeight + 8)) + "px";
  }
  return sub;
}

// Podnabídka hesla: řady sekce (nadpis řady a pod ním její položky), jako na hlavní obrazovce sekce.
function openDrop(navitem, index) {
  const drop = navitem.querySelector(".drop");
  const data = home && home.sections[index];
  if (!data) return null;
  drop.innerHTML = "";
  const entries = [];
  for (const row of data.rows || []) {
    // řada, která se donačítá sama (kategorie iVysílání), se bere z toho, co se načetlo naposledy
    const cards = row.call ? lazyCards.get(row.call + "|" + JSON.stringify(row.params || {})) || [] : row.items || [];
    const items = cards.filter(navigation).slice(0, DROP_ROW);
    if (!items.length) continue;
    if (row.title) entries.push({head: row.title});
    for (const card of items) entries.push({card});
  }
  // sekce jen s filmy (Oblíbené, Rozkoukané): nic se nerozbaluje, heslo otevře sekci
  if (!entries.length) { closeDrops(); return null; }
  fillPanel(drop, entries, index, 1);
  const rect = navitem.querySelector("button").getBoundingClientRect();
  drop.style.left = Math.max(8, Math.min(rect.left, window.innerWidth - 390)) + "px";
  drop.style.top = rect.bottom + "px";
  closeDrops(navitem);
  navitem.classList.add("open");
  return drop;
}

function openFromDrop(index, target, title, changed) {
  clearTimeout(hoverTimer);
  closeDrops();
  section = index;
  stack.length = 0;
  setCrumbs();
  renderHome();
  openTarget(target, title, changed);
}

function renderSide() {
  // Horní nabídka se staví jednou: při pohybu šipkami se mění jen obsah sekce (překreslení
  // nabídky by výběr ztratilo). Každé heslo má podnabídku (``openDrop``).
  const side = $("#side");
  const titles = home.sections.map((item) => item.title).join("|");
  if (side.dataset.titles !== titles) {
    side.innerHTML = "";
    side.dataset.titles = titles;
    home.sections.forEach((item, index) => {
      const navitem = el("div", "navitem");
      const button = el("button", "f");
      const icon = el("img");
      icon.src = "ui/assets/ic_" + item.icon + ".svg";
      button.append(icon, el("span", "", item.title));
      button.index = index;
      navitem.append(button, el("div", "drop"));
      // nabídka se otevře po krátkém zastavení nad heslem a zavře se až chvíli po odjetí myši
      navitem.onmouseenter = () => {
        clearTimeout(navitem.closeTimer);
        if (dialogs.length || navitem.classList.contains("open")) return;
        clearTimeout(navitem.openTimer);
        navitem.openTimer = setTimeout(() => openDrop(navitem, index), NAV_OPEN_DELAY);
      };
      navitem.onmouseleave = () => {
        clearTimeout(navitem.openTimer);
        clearTimeout(navitem.closeTimer);
        navitem.closeTimer = setTimeout(() => navitem.classList.remove("open"), CLOSE_DELAY);
      };
      navitem.addEventListener("focusout", (event) => {
        if (!navitem.contains(event.relatedTarget)) navitem.classList.remove("open");
      });
      // nabídka je vidět stále: z hlubší obrazovky klepnutí vede rovnou na sekci
      button.onclick = () => {
        section = index;
        if (stack.length) { stack.length = 0; setCrumbs(); }
        renderHome();
        const first = $("#screen .f");
        if (first) first.focus();
      };
      button.onfocus = () => { if (!stack.length && section !== index) { section = index; renderHome(true); } };
      side.append(navitem);
    });
  }
  [...side.querySelectorAll(".navitem > button")].forEach((button, index) => button.classList.toggle("current", index === section));
}

function renderHome(keepFocus) {
  const screen = $("#screen");
  if (!home) { busy(); return; }
  renderSide();
  const current = home.sections[section];
  const focused = document.activeElement && document.activeElement.card && document.activeElement.card.title;
  screen.innerHTML = "";
  const changed = () => loadHome();
  if (current.hero) {
    const hero = el("div", "hero f");
    hero.tabIndex = 0;
    hero.style.backgroundImage = "url(\"" + (image(current.hero.image) || "ui/assets/hero_default.webp") + "\")";
    hero.append(el("div", "label", "Pokračovat ve sledování"), el("div", "name", current.hero.title),
      el("div", "sub", current.hero.subtitle || ""));
    const bar = el("div", "bar");
    const fill = el("i");
    fill.style.width = (current.hero.progress || 0) + "%";
    bar.append(fill);
    hero.append(bar, el("div", "btn primary", "▶  " + (current.hero.label || "Pokračovat")));
    hero.onclick = () => openTarget(current.hero.target, current.hero.title, changed);
    screen.append(hero);
  }
  screen.append(rowsNode(current.rows, opener(changed)));
  if (keepFocus && focused) {
    const again = [...screen.querySelectorAll(".card")].find((node) => node.card.title === focused);
    if (again) again.focus();
  }
}

async function renderList(screen) {
  busy();
  const answer = await api(screen.call, screen.params);
  if (!onTop(screen)) return;                 // mezitím je vidět jiná obrazovka
  const box = $("#screen");
  box.innerHTML = "";
  if (!answer.ok) { box.append(el("div", "empty", answer.error)); return; }
  const data = answer.data;
  if (data.title && !screen.title) screen.title = data.title;
  screen.count = data.count || "";
  setCrumbs();
  const changed = () => render(true);
  const open = (card) => {
    if (card.target.type === "filter") return showFilters(card.target, screen);
    openTarget(card.target, card.title, changed);
  };
  open.changed = changed;
  const items = data.items || [];
  if (data.status) box.append(el("div", "status", data.status));
  if (!items.length) { box.append(el("div", "empty", data.empty || "Nic tu není.")); }
  const grid = el("div", onlyTiles(items) ? "tiles" : "grid" + (items.some((card) => card.wide) && items.every((card) => card.wide || !card.image) ? " wide" : ""));
  for (const card of items) grid.append(cardNode(card, open));
  box.append(grid);
  let next = data.next;
  const more = async () => {
    if (!next || stack[stack.length - 1] !== screen) return;
    const params = next.params || next;
    next = null;
    const page = await api(screen.call, params);
    if (page.ok) {
      for (const card of page.data.items || []) grid.append(cardNode(card, open));
      next = page.data.next;
    }
  };
  box.onscroll = () => { if (box.scrollTop + box.clientHeight > box.scrollHeight - 600) more(); };
  const first = grid.querySelector(".card:not(:first-child)") || grid.querySelector(".card");
  if (first && !box.contains(document.activeElement)) first.focus();
  if (data.refresh) {
    // výpis se plní (ověřování na pozadí): za chvíli znovu
    clearTimeout(screen.timer);
    screen.timer = setTimeout(() => { if (stack[stack.length - 1] === screen && !dialogs.length) renderList(screen); },
      Math.max(2, data.refresh) * 1000);
  }
}

async function showFilters(target, screen) {
  const answer = await api(target.call, target.params);
  if (!answer.ok) { toast(answer.error || "Filtr se nepodařilo načíst."); return; }
  const data = answer.data;
  const apply = (params) => { screen.params = params; render(); };
  const choose = (group) => dialog({
    title: group.title, buttons: [{label: "Zpět"}],
    items: (group.options || []).map((option) => ({label: option.title, current: option.current, action: () => apply(option.params)})),
  });
  const groups = data.filters || [];
  if (groups.length === 1 && !data.reset) return choose(groups[0]);     // jediná volba (Seřadit): rovnou možnosti
  const items = groups.map((group) => ({label: group.title + ": " + group.value, action: () => choose(group)}));
  if (data.reset) items.push({label: "Zrušit filtry", action: () => apply(data.reset)});
  dialog({title: data.title || "Filtr", items, buttons: [{label: "Zpět"}]});
}

async function renderPage(screen) {
  busy();
  const answer = await api(screen.call, screen.params);
  if (!onTop(screen)) return;
  const box = $("#screen");
  box.innerHTML = "";
  if (!answer.ok) { box.append(el("div", "empty", answer.error)); return; }
  box.append(rowsNode(answer.data.rows, opener(() => render(true))));
  const first = box.querySelector(".card");
  if (first) first.focus();
}

async function renderTitle(screen) {
  if (!screen.loaded) busy();
  const answer = await api(screen.call, screen.params);
  if (!onTop(screen)) return;
  const box = $("#screen");
  box.innerHTML = "";
  if (!answer.ok) { box.append(el("div", "empty", answer.error)); return; }
  screen.loaded = true;
  const data = answer.data;
  const detail = data.detail || {};
  const page = el("div", "title-page");
  const backdrop = el("div", "backdrop");
  if (detail.backdrop) backdrop.style.backgroundImage = "url(\"" + detail.backdrop + "\")";
  const head = el("div", "title-head");
  const poster = el("div", "poster");
  if (detail.poster) poster.style.backgroundImage = "url(\"" + detail.poster + "\")";
  const text = el("div");
  text.append(el("h1", "", detail.title || screen.title || ""), el("div", "meta", detail.meta || ""),
    el("div", "plot", detail.plot || ""));
  if (detail.file) text.append(el("div", "file", detail.file));
  const changed = () => renderTitle(screen);
  const actions = el("div", "actions");
  (data.actions || []).forEach((action, index) => {
    const label = action.subtitle ? action.title + "  ·  " + action.subtitle : action.title;
    const button = el("button", "f btn" + (index === 0 ? " primary" : ""), label);
    button.onclick = () => {
      if (action.menu && action.menu.length) {
        dialog({title: action.title, buttons: [{label: "Zpět"}], items: action.menu.map((item) => ({
          label: item.title, action: () => openTarget(item.target, item.title, changed)}))});
      } else openTarget(action.target, action.title, changed);
    };
    actions.append(button);
  });
  text.append(actions);
  head.append(poster, text);
  page.append(backdrop, head, rowsNode(data.rows, opener(changed)));
  box.append(page);
  const first = actions.querySelector("button");
  if (first) first.focus();
  if (data.retry && !screen.retried) {
    screen.retried = true;
    setTimeout(() => { if (stack[stack.length - 1] === screen) renderTitle(screen); }, 8000);
  }
}

async function renderSearch(screen) {
  const box = $("#screen");
  box.innerHTML = "";
  const form = el("div", "search-box");
  const input = el("input", "f");
  input.placeholder = "Film, seriál, herec, režisér…";
  input.value = screen.query || "";
  const go = el("button", "f btn primary", "Hledat");
  form.append(input, go);
  const results = el("div");
  box.append(form, results);
  const run = async () => {
    const query = input.value.trim();
    if (!query) return;
    screen.query = query;
    results.innerHTML = "";
    results.append(el("div", "spinner"));
    const answer = await api("search", {q: query});
    results.innerHTML = "";
    if (!answer.ok) { results.append(el("div", "empty", answer.error)); return; }
    const rows = answer.data.rows || [];
    if (!rows.length) results.append(el("div", "empty", "Nic jsem nenašel."));
    results.append(rowsNode(rows, opener(run)));
  };
  go.onclick = run;
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") { event.preventDefault(); run(); } });
  if (screen.query) run();
  else {
    const history = await api("search_history");
    const rows = (history.ok && history.data.rows) || [];
    if (rows.length) results.append(rowsNode(rows, (card) => {
      input.value = (card.target.params && card.target.params.q) || card.title;
      run();
    }));
  }
  input.focus();
}

async function renderSettings(screen) {
  busy();
  const answer = await api("settings_get");
  const box = $("#screen");
  box.innerHTML = "";
  if (!answer.ok) { box.append(el("div", "empty", answer.error)); return; }
  const data = answer.data;
  const folder = await local("folder");
  const form = el("div", "form");
  const field = (label, name, value, password, saved) => {
    const wrap = el("label", "", label);
    const input = el("input", "f");
    input.name = name;
    input.type = password ? "password" : "text";
    input.value = value || "";
    if (password && (saved === undefined ? data.has_password : saved)) input.placeholder = "uložené – pro změnu napište nové";
    wrap.append(input);
    form.append(wrap);
    return input;
  };
  const user = field("E-mail k Přehraj.to", "username", data.username);
  const password = field("Heslo k Přehraj.to", "password", "", true);
  const tmdb = field("Klíč TMDB (zdarma na themoviedb.org)", "tmdb_key", data.tmdb_key);
  const dir = field("Kam stahovat (složka)", "download_dir", data.download_dir || (folder.ok ? folder.data.download_dir : ""));
  // titulky z OpenSubtitles.com: klíč k rozhraní dostanete zdarma po registraci „API consumer“ na opensubtitles.com
  const osKey = field("Klíč k rozhraní OpenSubtitles (pro hledání titulků)", "os_key", data.os_key);
  const osUser = field("Jméno na OpenSubtitles (víc stažení denně)", "os_user", data.os_user);
  const osPassword = field("Heslo na OpenSubtitles", "os_password", "", true, data.has_os_password);
  const cleanup = el("button", "f btn", "Mazat stažené po dokoukání: " + (data.delete_watched ? "zapnuto" : "vypnuto"));
  cleanup.onclick = async () => { await api("settings_set", {delete_watched: !data.delete_watched}); renderSettings(screen); };
  // seriál sledovaný ze stažených souborů: další díl (nebo dva) se stáhne sám, dokoukaný se smaže
  const ahead = el("button", "f btn", "Stahovat další díly seriálu dopředu: " + (data.download_ahead_text || "Vypnuto"));
  ahead.onclick = async () => { await api("settings_set", {download_ahead: ((data.download_ahead || 0) + 1) % 3}); renderSettings(screen); };
  const save = el("button", "f btn primary", "Uložit");
  save.onclick = async () => {
    const params = {username: user.value, tmdb_key: tmdb.value, download_dir: dir.value,
                    os_key: osKey.value, os_user: osUser.value};
    if (password.value) params.password = password.value;
    if (osPassword.value) params.os_password = osPassword.value;
    const saved = await api("settings_set", params);
    toast(saved.ok ? "Uloženo." : saved.error);
    if (saved.ok) loadHome();
  };
  const buttons = el("div", "actions");
  const check = el("button", "f btn", "Ověřit přihlášení");
  check.onclick = () => openTarget({type: "command", call: "account_status", params: {}}, "Ověření přihlášení");
  const sync = el("button", "f btn", "Synchronizovat s účtem");
  sync.onclick = () => openTarget({type: "command", call: "sync", params: {}}, "Synchronizace");
  const updates = el("button", "f btn", "Zkontrolovat aktualizace");
  updates.onclick = () => checkUpdate(true);
  buttons.append(save, cleanup, ahead, check, sync, updates);
  form.append(buttons);
  box.append(form);
  user.focus();
}

async function renderDiagnostics(screen) {
  busy();
  const answer = await api("diagnostics");
  const box = $("#screen");
  box.innerHTML = "";
  if (!answer.ok) { box.append(el("div", "empty", answer.error)); return; }
  const lines = el("div", "lines");
  for (const line of answer.data.lines || []) {
    const row = el("div", line.ok === false ? "bad" : "");
    row.append(el("span", "", line.ok === true ? "✓" : line.ok === false ? "!" : "·"), el("b", "", line.label), el("span", "", line.value));
    lines.append(row);
  }
  const buttons = el("div", "actions");
  const again = el("button", "f btn primary", "Zkontrolovat znovu");
  again.onclick = () => renderDiagnostics(screen);
  const test = el("button", "f btn", "Zkouška Přehraj.to");
  test.onclick = () => openTarget({type: "command", call: "prehrajto_test", params: {}}, "Zkouška Přehraj.to", () => renderDiagnostics(screen));
  const report = el("button", "f btn", "Hlášení (zkopírovat)");
  report.onclick = async () => {
    const device = [{label: "Aplikace", value: "Windows (přenosná verze)", ok: null}];
    const made = await api("diagnostics_report", {device, dirs: []});
    if (!made.ok) { toast(made.error); return; }
    try { await navigator.clipboard.writeText(made.data.text); toast("Hlášení je ve schránce – vložte ho, kam potřebujete."); }
    catch (error) { dialog({title: "Hlášení", pre: made.data.text}); }
  };
  buttons.append(again, test, report);
  box.append(buttons, lines);
  if ((answer.data.errors || []).length) {
    box.append(el("h2", "row", "Poslední chyby"));
    // každá chyba na jednom řádku přes celou šířku; celý text v bublině po najetí myší
    const errors = el("div", "errors");
    for (const error of answer.data.errors) {
      const row = el("div", "", error);
      row.title = error;
      errors.append(row);
    }
    box.append(errors);
  }
  again.focus();
}

// --- přehrávání (mpv) ----------------------------------------------------------------------------

const ASK_RESUME_AFTER = 60;

let starting = false;     // přehrávání se právě připravuje: druhé klepnutí nesmí pustit druhý přehrávač

async function play(target, title, tried) {
  if (starting) return;
  starting = true;
  let answer;
  try {
    answer = await api(target.call, target.params);
  } finally {
    starting = false;
  }
  if (!answer.ok) { info(title || "Přehrávání", answer.error); return; }
  const stream = answer.data;
  if (stream.official || stream.drm) {
    info(title || "Chráněný pořad", "Tento pořad ČT chrání. Na počítači ho pusťte na webu iVysílání (ivysilani.cz).");
    return;
  }
  const params = target.params || {};
  const position = stream.position || 0;
  const start = (from) => startPlayer(stream, from, title, tried);
  if (position >= ASK_RESUME_AFTER && !params.resume && !params.fresh && !stream.live) {
    const clock = (seconds) => new Date(seconds * 1000).toISOString().substr(seconds >= 3600 ? 11 : 14, seconds >= 3600 ? 8 : 5);
    dialog({title: stream.title, buttons: [{label: "Zpět"}], items: [
      {label: "Pokračovat od " + clock(position), action: () => start(position)},
      {label: "Přehrát od začátku", action: () => start(0)}]});
  } else start(position);
}

async function startPlayer(stream, position, title, tried) {
  if (starting) return;
  starting = true;
  let started;
  try {
    started = await local("play", {stream, position});
  } finally {
    starting = false;
  }
  if (!started.ok) { info("Přehrávač", started.error); return; }
  if (stream.notice) toast(stream.notice);   // např. díl je jen v nižší kvalitě, než je nastavená
  // jedna obrazovka přehrávání: stará (předchozí díl, jiná verze) se nahradí
  for (const old of stack.filter((screen) => screen.kind === "playing")) { old.replaced = true; drop(old); }
  // ``tried``: verze téhož titulu, které se už nepodařilo přehrát (ať se nezkoušejí dokola)
  show({kind: "playing", title: stream.title || title, stream, since: Date.now(), tried: tried || []});
}

// Obrazovka během přehrávání = panel se zvukem a titulky. mpv hraje přes celou obrazovku; klávesou M
// se zmenší a ukáže se tento panel (změny platí hned), „Zpět k filmu“ ho vrátí.
function renderPlaying(screen) {
  const box = $("#screen");
  box.innerHTML = "";
  const panel = el("div", "playing-panel");
  panel.append(el("h1", "", screen.stream.title || ""),
    el("div", "keys", "Film hraje v okně přehrávače. Klávesou M v přehrávači se sem vrátíte; mezerník – pauza, šipky – posun, F – celá obrazovka, Q – konec. U seriálu I – přeskočit znělku (poprvé I na jejím začátku a I na konci)."));
  const actions = el("div", "actions");
  const resume = el("button", "f btn primary", "▶  Zpět k filmu");
  resume.onclick = () => local("player_show", {visible: true});
  const stop = el("button", "f btn", "Ukončit přehrávání");
  stop.onclick = () => local("player_stop");
  const leave = el("button", "f btn", "Zpět do aplikace");
  leave.onclick = back;
  actions.append(resume, stop, leave);
  const stream = screen.stream;
  const episode = stream.episode || String(stream.choice || "").startsWith("tv:");
  if (episode && stream.track && !stream.live) offerNextEpisode(screen, actions);
  if (stream.choice && stream.track && !stream.live && !String(stream.track).startsWith("ivys:")) {
    // ve videu je něco jiného než vybraný titul: zapamatovat a pustit jinou verzi (jako na televizi)
    const wrong = el("button", "f btn", "Jiný obsah?");
    wrong.onclick = () => confirmWrong(screen);
    actions.append(wrong);
  }
  const options = el("div", "options");
  panel.append(actions, options);
  box.append(panel);
  resume.focus();
  screen.menu = screen.menu || 0;
  screen.options = options;
  fillOptions(screen);
  const round = screen.round = (screen.round || 0) + 1;   // jen jedno sledování přehrávače na obrazovku
  const poll = async () => {
    if (!onTop(screen) || screen.replaced || screen.round !== round) return;
    const status = await local("player");
    if (screen.replaced || screen.round !== round) return;
    const state = (status.ok && status.data) || {};
    if (screen.restarting) { setTimeout(poll, 1500); return; }
    if (state.playing === false) { afterPlayback(screen, state); return; }
    if ((state.menu || 0) > screen.menu) {       // v přehrávači stiskli M: panel do popředí s čerstvými stopami
      screen.menu = state.menu;
      local("player_show", {visible: false});
      window.focus();
      fillOptions(screen);
    } else if (!screen.tracksSeen) fillOptions(screen);   // stopy jsou známé až po načtení videa
    setTimeout(poll, 1500);
  };
  setTimeout(poll, 1500);
}

const langOf = (track) => (track && track.lang) || "";

async function fillOptions(screen) {
  const [tracksAnswer, styleAnswer] = await Promise.all([local("player_tracks"), api("subtitle_style")]);
  if (stack[stack.length - 1] !== screen) return;
  const tracks = (tracksAnswer.ok && tracksAnswer.data) || {audio: [], subs: []};
  const style = (styleAnswer.ok && styleAnswer.data) || {};
  if (tracks.audio.length || tracks.subs.length) screen.tracksSeen = true;
  const focused = document.activeElement && document.activeElement.dataset && document.activeElement.dataset.key;
  const box = screen.options;
  box.innerHTML = "";
  const group = (title, entries, note) => {
    const section = el("div", "option-group");
    section.append(el("h2", "row", title));
    const row = el("div", "opts");
    for (const entry of entries) {
      const button = el("button", "f opt" + (entry.on ? " on" : ""));
      if (entry.swatch) { const dot = el("span", "swatch"); dot.style.background = entry.swatch; button.append(dot); }
      button.append(document.createTextNode(entry.label));
      button.dataset.key = title + "|" + entry.label;
      button.onclick = async () => { await entry.action(); fillOptions(screen); };
      row.append(button);
    }
    section.append(row);
    if (note) section.append(el("div", "note", note));
    box.append(section);
  };
  const remember = (audio, subs) => {
    const key = (screen.stream.tracks || {}).key;
    if (key) api("track_prefs", {key, audio, subs});
  };
  const audioOn = tracks.audio.find((track) => track.selected);
  const subsOn = tracks.subs.find((track) => track.selected);
  group("Zvuková stopa", tracks.audio.map((track) => ({label: track.title, on: track.selected, action: async () => {
    await local("player_select", {kind: "audio", id: track.id});
    remember(langOf(track), subsOn ? langOf(subsOn) : "off");
  }})), tracks.audio.length ? "" : "Načítám stopy…");
  const search = screen.stream.subtitle_search && screen.stream.track ? [{label: "🔍  Najít titulky (OpenSubtitles)…",
    action: () => findSubtitles(screen, langOf(audioOn))}] : [];
  group("Titulky", [{label: "Vypnuté", on: !subsOn, action: async () => {
    await local("player_select", {kind: "subs", id: "no"});
    remember(langOf(audioOn), "off");
  }}].concat(tracks.subs.map((track) => ({label: track.title, on: track.selected, action: async () => {
    await local("player_select", {kind: "subs", id: track.id});
    remember(langOf(audioOn), langOf(track));
  }}))).concat(search), screen.stream.subtitle_search ? "" :
    "České titulky z OpenSubtitles.com: vyplňte v Nastavení klíč k rozhraní OpenSubtitles.");
  const restyle = (change) => async () => { await api("subtitle_style_set", change); await local("player_style"); };
  group("Velikost titulků", (style.sizes || []).map((item) => ({label: item.title, on: item.id === style.size,
    action: restyle({size: item.id})})));
  group("Barva titulků", (style.colors || []).map((item) => ({label: item.title, on: item.id === style.color,
    swatch: item.rgb, action: restyle({color: item.id})})));
  group("Pozadí titulků", (style.backgrounds || []).map((item) => ({label: item.title, on: item.id === style.background,
    action: restyle({background: item.id})})));
  const mode = style.audio_output || "auto";
  group("Výstup zvuku", (style.audio_outputs || []).map((item) => ({label: item.title, on: item.id === mode,
    action: async () => { if (item.id === mode) return; await api("audio_output_set", {mode: item.id}); await restartPlayer(screen); }})),
    ((style.audio_outputs || []).find((item) => item.id === mode) || {}).note || "");
  const delay = (style.audio_delays || {})[mode] || 0;
  const limits = style.audio_delay || {min: -300, max: 600, step: 25};
  const shift = (step) => async () => {
    const value = Math.max(limits.min, Math.min(limits.max, delay + step));
    await api("audio_delay_set", {mode, ms: value});
    await local("player_audio", {delay_ms: value});
  };
  group("Posun zvuku: " + (delay > 0 ? "+" : "") + delay + " ms", [
    {label: "− " + limits.step + " ms", action: shift(-limits.step)},
    {label: "Bez posunu", on: delay === 0, action: shift(-delay)},
    {label: "+ " + limits.step + " ms", action: shift(limits.step)}],
    "Kladný posun pozdrží obraz, když zvuk ze soundbaru zní později než obraz.");
  const night = !!style.audio_night;
  group("Noční režim", [{label: night ? "Zapnutý" : "Vypnutý", on: night, action: async () => {
    await api("audio_night_set", {on: !night});
    if (mode === "auto") await restartPlayer(screen);   // předávaný zvuk zpracovat nejde: přehrávač se spustí znovu
    else await local("player_audio", {night: !night});
  }}], "Tišší hlasité scény, hlasitější tiché, výraznější řeč.");
  const again = focused && [...box.querySelectorAll(".opt")].find((button) => button.dataset.key === focused);
  if (again) again.focus();
}

// Titulky z OpenSubtitles: nabídka nalezených, zvolené se stáhnou a hned zapnou (a příště přidají samy).
async function findSubtitles(screen, audioLang) {
  toast("Hledám titulky na OpenSubtitles…");
  const found = await api("subtitles_search", {track: screen.stream.track});
  if (!found.ok) { info("Titulky", found.error); return; }
  const items = found.data.items || [];
  if (!items.length) { info("Titulky", found.data.empty || "Nic se nenašlo."); return; }
  dialog({title: found.data.title, buttons: [{label: "Zpět"}], items: items.map((item) => ({
    label: item.title, note: item.subtitle, action: async () => {
      const got = await api("subtitles_download", {track: screen.stream.track, file_id: item.file_id, lang: item.lang});
      if (!got.ok) { info("Titulky", got.error); return; }
      await local("player_subfile", {path: got.data.path});
      const key = (screen.stream.tracks || {}).key;
      if (key) api("track_prefs", {key, audio: audioLang, subs: got.data.lang});
      toast(got.data.toast);
      fillOptions(screen);
    }}))});
}

// Díl seriálu: tlačítko „Další díl“ je v panelu po celou dobu přehrávání (další díl se zjistí hned).
async function offerNextEpisode(screen, actions) {
  const stream = screen.stream;
  const answer = await api("play_next", {track: stream.track, choice: stream.choice || "", early: true});
  const next = answer.ok && answer.data.next;
  if (!next || !next.target || next.target.type !== "play" || stack[stack.length - 1] !== screen) return;
  const button = el("button", "f btn", "Další díl ▶");
  button.title = next.subtitle || "";
  button.onclick = async () => {
    if (screen.replaced || screen.restarting) return;
    screen.restarting = true;            // konec přehrávání teď neznamená návrat do aplikace
    screen.replaced = true;
    await local("player_finish");        // tento díl se počítá jako zhlédnutý
    drop(screen);
    setCrumbs();
    render(true);                        // kdyby se další díl nepustil, nezůstane tu mrtvý panel
    openTarget(next.target, next.subtitle || next.title);
  };
  actions.append(button);
}

function confirmWrong(screen) {
  const episode = String(screen.stream.choice).startsWith("tv:");
  dialog({title: episode ? "Tohle není ten díl?" : "Tohle není ten film?",
    message: "Aplikace si tuto verzi zapamatuje jako jiný obsah, k tomuto " + (episode ? "dílu" : "filmu") +
      " ji už nenabídne a hned pustí jinou verzi.",
    buttons: [{label: "Pustit jinou verzi", primary: true, action: () => playWrong(screen)}, {label: "Zpět"}]});
}

async function playWrong(screen) {
  if (screen.replaced || screen.restarting) return;
  screen.restarting = true;            // zavření přehrávače teď není konec sledování
  screen.replaced = true;
  await local("player_stop");
  const other = await api("play_wrong", {track: screen.stream.track, choice: screen.stream.choice});
  const visible = onTop(screen);       // uživatel mezitím neodešel jinam
  drop(screen);
  setCrumbs();
  render(true);
  if (!other.ok) {
    info(screen.title || "Přehrávání", other.error || "Jiná verze na Přehraj.to není.");
    return;
  }
  if (!visible) return;
  toast("Pouštím jinou verzi: " + (other.data.switched || ""));
  return startPlayer(other.data, 0, screen.title);
}

// Nový výstup zvuku: přehrávač se spustí znovu na stejném místě.
async function restartPlayer(screen) {
  screen.restarting = true;
  const now = await local("player_tracks");
  const status = await local("player");
  // pozice z přehrávače; kdyby zrovna neodpověděl, poslední známá (ne začátek filmu)
  const position = (now.ok && now.data && now.data.position) || (status.ok && status.data && status.data.position) || 0;
  await local("play", {stream: screen.stream, position});
  screen.menu = 0;                     // nový přehrávač počítá stisky klávesy M znovu od nuly
  screen.since = Date.now();
  screen.tracksSeen = false;
  setTimeout(() => { screen.restarting = false; }, 3000);
}

async function afterPlayback(screen, state) {
  if (screen.replaced || screen.finished) return;   // mezitím hraje něco jiného, nebo už se konec zpracoval
  screen.finished = true;
  // ``state.error`` je jen tehdy, když přehrávač video vůbec neotevřel a skončil chybou – ne když ho
  // uživatel hned zavřel. Jen pak se verze bere jako nepřehratelná.
  const failed = !!state.error && !state.ended;
  const showError = () => {
    api("log_error", {where: "přehrávač mpv", text: state.error});
    info(screen.title || "Přehrávání", "Video se nepodařilo přehrát.\n\nPřehrávač hlásí:\n" + state.error +
      "\n\n(Uloženo i v Nástroje → Diagnostika.)");
  };
  if (failed && state.choice && state.track) {
    // verze nejde přehrát: zkusit jinou (jako na televizi), nejvýš dvakrát – pak ukázat proč
    const tried = screen.tried || [];
    const other = tried.length < 2
      ? await api("play_other", {track: state.track, choice: state.choice, tried}) : {ok: false};
    if (screen.replaced) return;
    if (other.ok && onTop(screen)) {
      toast("Verzi se nepodařilo přehrát – pouštím jinou: " + (other.data.switched || ""));
      return startPlayer(other.data, other.data.position || 0, screen.title, tried.concat([state.track]));
    }
  }
  drop(screen);
  setCrumbs();
  render(true);
  if (failed) { showError(); loadHome(); return; }
  if (!state.ended) { loadHome(); return; }
  const next = await api("play_next", {track: state.track, choice: state.choice});
  loadHome();
  const following = next.ok && next.data.next;
  if (!following) return;
  let seconds = following.auto ? 10 : 0;
  const box = dialog({title: following.title, message: following.subtitle + (seconds ? "\n\nSpustí se za " + seconds + " s." : ""),
    buttons: [{label: "Přehrát", primary: true, action: () => { clearInterval(timer); openTarget(following.target, following.subtitle); }},
              {label: "Zavřít", action: () => clearInterval(timer)}]});
  const timer = setInterval(() => {
    if (!document.contains(box)) { clearInterval(timer); return; }
    seconds -= 1;
    const message = box.querySelector(".message");
    if (message && seconds > 0) message.textContent = following.subtitle + "\n\nSpustí se za " + seconds + " s.";
    if (seconds === 0 && following.auto) { clearInterval(timer); box.close(); openTarget(following.target, following.subtitle); }
  }, 1000);
}

// --- cíle karet (stejné typy jako Navigator.kt na televizi) ------------------------------------------

async function runCommand(target, title, changed) {
  if (target.confirm) {
    const ask = target.confirm;
    dialog({title: ask.title || title, message: ask.text || ask.message || "", buttons: [
      {label: "Zpět"}, {label: ask.ok || "Pokračovat", primary: true,
        action: () => runCommand(Object.assign({}, target, {confirm: null}), title, changed)}]});
    return;
  }
  const waiting = dialog({title, message: "Pracuji…", buttons: []});
  const progress = setInterval(async () => {
    const state = await api("progress");
    const message = waiting.querySelector(".message");
    if (state.ok && state.data.text && message) message.textContent = state.data.text;
  }, 1000);
  const answer = await api(target.call, target.params);
  clearInterval(progress);
  waiting.close();
  const data = answer.data || {};
  if (answer.ok && data.start) local("downloads");
  if (data.toast) toast(data.toast);
  if (answer.ok && data.open) { openTarget(data.open, title); return; }
  const finished = () => {
    if (answer.ok && data.close && stack.length && stack[stack.length - 1].kind === "list") { back(); loadHome(); }
    else if (changed) changed();
  };
  const message = answer.ok ? data.message : answer.error;
  if (message) dialog({title, message, buttons: [{label: "OK", action: finished}]});
  else finished();
}

async function showChoices(target, changed) {
  const answer = await api(target.call, target.params);
  if (!answer.ok) { toast(answer.error || "Nabídku se nepodařilo načíst."); return; }
  const data = answer.data;
  dialog({title: data.title, buttons: [{label: "Zpět"}], items: (data.filters || []).map((group) => ({
    label: group.title + ": " + group.value, action: () => dialog({title: group.title, buttons: [{label: "Zpět"}],
      items: (group.options || []).map((option) => ({label: option.title, current: option.current, action: async () => {
        const applied = await api(data.apply, option.params);
        if (!applied.ok) toast(applied.error);
        if (changed) changed();
        loadHome();
      }}))})}))});
}

function backupMenu(changed) {
  dialog({title: "Záloha a obnova", buttons: [{label: "Zpět"}], items: [
    {label: "Zálohovat", note: "Do složky data\\Zálohy vedle programu", action: async () => {
      const folder = await local("folder");
      const made = await api("backup_export", {dir: folder.ok ? folder.data.backup_dir : "", version: "windows"});
      info("Záloha", made.ok ? (made.data.message || "Záloha je uložená.") : made.error);
    }},
    {label: "Obnovit ze zálohy", action: async () => {
      const folder = await local("folder");
      const found = await api("backup_list", {dirs: folder.ok ? [{dir: folder.data.backup_dir, label: "data\\Zálohy"}] : []});
      const items = (found.ok && found.data.backups) || [];
      if (!items.length) { info("Obnova", found.ok ? "Žádná záloha se nenašla." : found.error); return; }
      dialog({title: "Kterou zálohu obnovit?", buttons: [{label: "Zpět"}], items: items.map((backup) => ({
        label: backup.title, note: backup.path, action: () => dialog({
          title: "Obnovit zálohu?", message: "Současná data aplikace se nahradí zálohou.",
          buttons: [{label: "Zpět"}, {label: "Obnovit", primary: true, action: async () => {
            const restored = await api("backup_import", {path: backup.path});
            info("Obnova", restored.ok ? "Obnoveno. Aplikaci zavřete a spusťte znovu." : restored.error);
          }}]})}))});
    }}]});
}

async function openTarget(target, title, changed) {
  if (!target) return;
  title = target.title || title || "";
  switch (target.type) {
    case "list": return show({kind: "list", call: target.call, params: target.params || {}, title});
    case "page": return show({kind: "page", call: target.call, params: target.params || {}, title});
    case "title": return show({kind: "title", call: target.call, params: target.params || {}, title});
    case "search": return show({kind: "search", title: "Hledat", query: (target.params || {}).q || ""});
    case "settings": return show({kind: "settings", title: "Nastavení a přihlášení"});
    case "diagnostics": return show({kind: "diagnostics", title: "Diagnostika"});
    case "play": return play(target, title);
    case "refresh": return changed && changed();
    case "info": return info(title, (target.params || {}).text || "");
    case "open": {
      const params = target.params || {};
      const url = params.youtube ? "https://www.youtube.com/watch?v=" + params.youtube : params.url;
      if (url) local("open", {url});
      return;
    }
    case "command": return runCommand(target, title, changed);
    case "download": {
      const answer = await api(target.call, target.params);
      toast(answer.ok ? (answer.data || {}).message : answer.error);
      if (answer.ok) { local("downloads"); if (changed) changed(); }
      return;
    }
    case "choices": return showChoices(target, changed);
    case "input": {
      const params = target.params || {};
      return dialog({title: params.hint || title, input: {value: params.value || "", hint: params.hint},
        buttons: [{label: "Zrušit"}, {label: "Uložit", primary: true, action: (text) => runCommand(
          {type: "command", call: target.call, params: Object.assign({}, params, {text: text || params.value || ""})}, title, changed)}]});
    }
    case "backup": return backupMenu(changed);
    case "storage": return show({kind: "settings", title: "Nastavení a přihlášení"});
    case "move": return info(title, "Na počítači stažené soubory přesuňte v Průzkumníku a v Nastavení změňte, kam stahovat.");
    case "menu": return;
    default: toast("Tohle zatím ve Windows verzi nejde: " + target.type);
  }
}

// --- ovládání klávesnicí ----------------------------------------------------------------------------

function focusables() {
  const root = dialogs.length ? dialogs[dialogs.length - 1] : document;
  return [...root.querySelectorAll(".f")].filter((node) => node.offsetParent !== null && !node.disabled);
}

function moveFocus(direction) {
  const current = document.activeElement;
  const nodes = focusables();
  if (!nodes.includes(current)) { if (nodes[0]) nodes[0].focus(); return; }
  const from = current.getBoundingClientRect();
  const cx = from.left + from.width / 2, cy = from.top + from.height / 2;
  let best = null, bestScore = Infinity;
  for (const node of nodes) {
    if (node === current) continue;
    const rect = node.getBoundingClientRect();
    const x = rect.left + rect.width / 2, y = rect.top + rect.height / 2;
    const dx = x - cx, dy = y - cy;
    const ok = direction === "left" ? dx < -5 : direction === "right" ? dx > 5 : direction === "up" ? dy < -5 : dy > 5;
    if (!ok) continue;
    const along = direction === "left" || direction === "right" ? Math.abs(dx) : Math.abs(dy);
    const across = direction === "left" || direction === "right" ? Math.abs(dy) : Math.abs(dx);
    const score = along + across * 2.5;
    if (score < bestScore) { bestScore = score; best = node; }
  }
  if (best) { best.focus(); best.scrollIntoView({block: "nearest", inline: "nearest"}); }
}

// Klávesnice v horní nabídce: šipka dolů na hesle rozbalí podnabídku; v ní šipka vpravo otevře další
// úroveň (položka s ›), šipka vlevo nebo Esc ji zavře; v první úrovni šipka nahoru z první položky
// a Esc podnabídku zavřou (výběr se vrátí na heslo).
function dropKeys(event) {
  const active = document.activeElement;
  const navitem = active && active.closest && active.closest(".navitem");
  if (!navitem || dialogs.length) return false;
  const button = navitem.querySelector(":scope > button");
  if (active === button && event.key === "ArrowDown") {
    const drop = openDrop(navitem, button.index);
    const first = drop && drop.querySelector(".drop-item");
    if (first) first.focus();
    return true;
  }
  if (!active.classList.contains("drop-item")) return false;
  const panel = active.parentElement;
  const nested = panel.classList.contains("sub");
  const items = panelItems(panel);
  const at = items.indexOf(active);
  if (event.key === "ArrowRight" && active.sub) {
    clearTimeout(hoverTimer);
    openSub(active, panel, button.index, nestedDepth(panel)).then((sub) => {
      const first = sub && sub.querySelector(".drop-item");
      if (first) first.focus();
    });
    return true;
  }
  if (nested && (event.key === "ArrowLeft" || event.key === "Escape")) {
    const owner = panelItems(panel.parentElement).find((item) => item.classList.contains("opened"));
    if (owner) owner.focus();              // nejdřív výběr ven: odstranění vybrané položky by nabídku zavřelo
    closeSubs(panel.parentElement);
    return true;
  }
  if (event.key === "ArrowDown" || event.key === "ArrowUp") {
    const next = items[at + (event.key === "ArrowDown" ? 1 : -1)];
    if (next) {
      closeSubs(panel);
      next.focus();
      next.scrollIntoView({block: "nearest"});
      return true;
    }
    if (nested) return true;                 // v další úrovni se z ní šipkami neodchází
    navitem.classList.remove("open");
    if (event.key === "ArrowUp") { button.focus(); return true; }
    const content = $("#screen .f");     // pod poslední položkou: do obsahu obrazovky
    (content || button).focus();
    return true;
  }
  if (nested) return event.key === "ArrowRight";
  if (event.key === "Escape" || event.key === "ArrowLeft" || event.key === "ArrowRight") {
    navitem.classList.remove("open");
    button.focus();
    return event.key === "Escape";           // vlevo/vpravo: pak na vedlejší heslo
  }
  return false;
}

// úroveň podnabídky (1 = pod heslem)
function nestedDepth(panel) {
  let depth = 1;
  for (let node = panel; node && node.classList.contains("sub"); node = node.parentElement) depth += 1;
  return depth;
}

let escapeHeld = 0;
document.addEventListener("keydown", (event) => {
  const typing = event.target.tagName === "INPUT";
  if (dropKeys(event)) { event.preventDefault(); return; }
  const keys = {ArrowLeft: "left", ArrowRight: "right", ArrowUp: "up", ArrowDown: "down"};
  if (keys[event.key] && !(typing && (event.key === "ArrowLeft" || event.key === "ArrowRight"))) {
    event.preventDefault();
    moveFocus(keys[event.key]);
  } else if (event.key === "Escape" || (event.key === "Backspace" && !typing)) {
    event.preventDefault();
    if (event.repeat) {
      escapeHeld += 1;
      if (escapeHeld === 8 && stack.length) toMenu();     // podržený Esc: rovnou hlavní nabídka
    } else { escapeHeld = 0; back(); }
  } else if ((event.key === "ContextMenu" || (event.key === "m" && !typing)) && document.activeElement.card) {
    event.preventDefault();
    cardMenu(document.activeElement.card, document.activeElement.onclick && (() => render(true)));
  } else if (event.key === "Enter" && !typing && document.activeElement.classList.contains("card")) {
    event.preventDefault();
    document.activeElement.click();
  } else if (event.key === "/" && !typing && !dialogs.length) {
    event.preventDefault();
    show({kind: "search", title: "Hledat"});
  }
});
document.addEventListener("mousedown", (event) => {
  if (event.button === 3) back();     // tlačítko Zpět na myši
});

$("#back").onclick = () => back();
$("#search").onclick = () => show({kind: "search", title: "Hledat"});
window.addEventListener("resize", () => closeDrops());
$("#profile").onclick = () => show({kind: "list", call: "profiles", params: {}, title: "Kdo se dívá?"});

// okno se hlásí, že je otevřené (v prohlížeči podle toho aplikace pozná, že ji uživatel zavřel)
setInterval(() => local("alive"), 10000);
local("alive");
// zavřené okno prohlížeče: program skončí hned (ne až po 45 s), ať nedrží soubory ve složce
window.addEventListener("pagehide", () => {
  try { navigator.sendBeacon("/local/closed?t=" + encodeURIComponent(window.TOKEN), "{}"); } catch (error) { /* nic */ }
});

// --- start -------------------------------------------------------------------------------------------

(async () => {
  busy();
  await loadHome();
  const current = $("#side .current");
  if (current) current.focus();
  api("quick_sync").then((answer) => {
    if (answer.ok && (answer.data.new > 0 || answer.data.refresh)) { toast(answer.data.toast); loadHome(); }
  });
  const downloads = await api("downloads_pending");
  if (downloads.ok && downloads.data.pending) local("downloads");
  // nová verze programu: nabídnout chvíli po spuštění (ne přes jiné otevřené okno)
  setTimeout(() => { if (!dialogs.length) checkUpdate(false); }, 4000);
  // oblíbené: film nově na Přehraj.to nebo nový díl seriálu (jako na televizi; logika se ptá jen občas)
  setTimeout(async () => {
    const check = await api("favorites_check");
    const found = check.ok ? check.data.found || [] : [];
    if (!found.length || dialogs.length) return;
    dialog({title: check.data.heading || "Novinky u oblíbených",
            message: found.map((item) => [item.title, item.detail].filter(Boolean).join(" – ")).join("\n"),
            buttons: [{label: "Otevřít", primary: true, action: () => openTarget(found[0].target, found[0].title)},
                      {label: "Později"}]});
    loadHome();
  }, 9000);
})();
