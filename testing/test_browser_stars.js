/*
 * Headless test for the /browse card rating stars (web/static/app.js).
 *
 * Regression: card() used to call starsRow.remove() in non-static mode. The
 * `.stars` element is a *child* of `.stars-row`, so removing the row deleted
 * the star rating from every card in the local browser. This test runs the
 * real page script against a tiny DOM stub and inspects the card it builds.
 *
 * Run:  node testing/test_browser_stars.js
 */

"use strict";

const fs = require("fs");
const path = require("path");
const vm = require("vm");

let PASS = 0;
let FAIL = 0;

function check(name, condition, detail) {
  if (condition) {
    PASS += 1;
    console.log("  [PASS] " + name);
  } else {
    FAIL += 1;
    console.log("  [FAIL] " + name + "  " + (detail === undefined ? "" : detail));
  }
}

function makeClassList() {
  const set = new Set();
  return {
    add: (...names) => names.forEach(name => set.add(name)),
    remove: (...names) => names.forEach(name => set.delete(name)),
    contains: name => set.has(name),
    toggle: (name, force) => {
      const on = force === undefined ? !set.has(name) : !!force;
      if (on) set.add(name); else set.delete(name);
      return on;
    }
  };
}

class StubEl {
  constructor(tag) {
    this.tagName = String(tag || "div").toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.className = "";
    this.classList = makeClassList();
    this.hidden = false;
    this.textContent = "";
    this.style = {};
    this.attributes = {};
    this.onclick = null;
    this.title = "";
    this._innerHTML = "";
    this._lookup = null;
  }

  get options() { return []; }

  get innerHTML() { return this._innerHTML; }
  set innerHTML(value) { this._innerHTML = value; if (value === "") this.children = []; }

  appendChild(child) {
    if (child.parentNode) child.remove();
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  append(...nodes) { nodes.forEach(node => this.appendChild(node)); }

  removeChild(child) {
    this.children = this.children.filter(c => c !== child);
    child.parentNode = null;
  }

  remove() {
    if (this.parentNode) this.parentNode.removeChild(this);
  }

  replaceWith(node) {
    const parent = this.parentNode;
    if (!parent) return;
    const index = parent.children.indexOf(this);
    if (index < 0) return;
    if (node.parentNode) node.remove();
    node.parentNode = parent;
    parent.children[index] = node;
    this.parentNode = null;
  }

  setAttribute(name, value) { this.attributes[name] = String(value); }
  removeAttribute(name) { delete this.attributes[name]; }
  addEventListener() {}
  focus() {}
  setSelectionRange() {}

  querySelector(selector) {
    return this._lookup && this._lookup[selector] ? this._lookup[selector] : null;
  }
}


// Mirrors the <template id="cardTpl"> in web/browser.html closely enough for
// app.js card() to populate it.
function makeCardElement() {
  const card = new StubEl("article");
  const link = new StubEl("a");
  link.className = "thumbLink";
  const img = new StubEl("img");
  const body = new StubEl("div");
  body.className = "body";
  const name = new StubEl("h2");
  name.className = "name";
  const row = new StubEl("div");
  row.className = "stars-row";
  const stars = new StubEl("div");
  stars.className = "stars";
  stars.hidden = true;
  const desc = new StubEl("p");
  desc.className = "desc";
  const tags = new StubEl("div");
  tags.className = "tags";
  const actions = new StubEl("div");
  actions.className = "card-actions";
  // The template ships two install/uninstall pairs: roles and personas each use
  // one, while characters (installable either way) use both.
  const installBtnRole = new StubEl("button");
  installBtnRole.className = "installBtn installBtnRole";
  const installBtnPersona = new StubEl("button");
  installBtnPersona.className = "installBtn installBtnPersona";
  const installStatus = new StubEl("span");
  installStatus.className = "installStatus";
  const uninstallBtnRole = new StubEl("button");
  uninstallBtnRole.className = "uninstallBtn uninstallBtnRole";
  const uninstallBtnPersona = new StubEl("button");
  uninstallBtnPersona.className = "uninstallBtn uninstallBtnPersona";

  link.appendChild(img);
  row.appendChild(stars);
  body.append(name, row, desc, tags, actions);
  actions.append(installBtnRole, installBtnPersona, installStatus,
    uninstallBtnRole, uninstallBtnPersona);
  card.append(link, body);

  card._lookup = {
    "img": img,
    ".thumbLink": link,
    ".name": name,
    ".stars": stars,
    ".stars-row": row,
    ".desc": desc,
    ".tags": tags,
    ".installBtnRole": installBtnRole,
    ".installBtnPersona": installBtnPersona,
    ".installStatus": installStatus,
    ".uninstallBtnRole": uninstallBtnRole,
    ".uninstallBtnPersona": uninstallBtnPersona
  };
  card.body = body;
  card.row = row;
  card.stars = stars;
  card.actions = {
    installRole: installBtnRole,
    installPersona: installBtnPersona,
    uninstallRole: uninstallBtnRole,
    uninstallPersona: uninstallBtnPersona,
    status: installStatus
  };
  return card;
}

function walk(node, out) {
  out = out || [];
  out.push(node);
  (node.children || []).forEach(child => walk(child, out));
  return out;
}

const tick = () => new Promise(resolve => setTimeout(resolve, 10));

async function loadScript(scriptPath, search) {
  const elements = new Map();
  const cardTpl = { content: { cloneNode: () => makeCardElement() } };
  const body = new StubEl("body");
  const documentStub = {
    body,
    getElementById(id) {
      if (id === "cardTpl") return cardTpl;
      if (!elements.has(id)) elements.set(id, new StubEl("div"));
      return elements.get(id);
    },
    createElement(tag) { return new StubEl(tag); },
    createTextNode(text) {
      const node = new StubEl("#text");
      node.textContent = text;
      return node;
    },
    addEventListener() {}
  };
  const windowStub = {
    location: { search },
    innerWidth: 1200,
    addEventListener() {}
  };
  const context = vm.createContext({
    document: documentStub,
    window: windowStub,
    navigator: { clipboard: { writeText: () => Promise.resolve() } },
    URLSearchParams,
    fetch: async () => ({ ok: false, status: 404, json: async () => ({}), text: async () => "" }),
    setTimeout,
    clearTimeout,
    alert() {},
    confirm: () => true,
    console
  });
  vm.runInContext(fs.readFileSync(scriptPath, "utf8"), context, {
    filename: path.basename(scriptPath)
  });
  await tick(); // let the fire-and-forget load() settle
  return context;
}

function starsText(stars) {
  return stars.children.map(child => child.textContent).join("|");
}


async function runFile(scriptPath) {
  const label = path.relative(path.join(__dirname, ".."), scriptPath);
  console.log("\n" + label);

  const ROLE = {
    kind: "roles",
    id: "0123456789abcdef0123456789abcdef",
    title: "test_role",
    img: "https://example.test/thumb.jpg",
    desc: "A description.",
    tags: '["SFW","Romance"]',
    quality: 5,
    sfw: "safe",
    url: "https://gist.github.com/tester/0123456789abcdef0123456789abcdef",
    subtitle: "roommate"
  };

  // The local browser (/browse) is the non-static path.
  const local = await loadScript(scriptPath, "");
  const roleData = local.itemToCardArgs("roles", {
    rolename: "Jane_Doe",
    title: "roommate"
  });
  check("role JSON title is passed to the card subtitle",
        roleData.subtitle === "roommate", roleData.subtitle);
  const localCard = local.card(ROLE);
  const localNodes = walk(localCard);
  const localStars = localCard.stars;
  check("local card keeps the stars element in the DOM",
        localNodes.includes(localStars), "stars detached");
  check("local card places the stars directly in the card body",
        localCard.body.children.includes(localStars));
  check("local card no longer uses the copy-button row",
        !localNodes.includes(localCard.row));
  check("local card renders five filled stars",
        starsText(localStars) === "★★★★★|| 5/5", starsText(localStars));
  check("local card shows the 5/5 label",
        localStars.children.some(c => c.className === "stars-num" && c.textContent === " 5/5"));
  check("local card formats the title",
        localCard.querySelector(".name").textContent === "Test Role (roommate)",
        localCard.querySelector(".name").textContent);
  const localCardWithoutSubtitle = local.card({ ...ROLE, subtitle: " " });
  check("local card omits empty subtitles",
        localCardWithoutSubtitle.querySelector(".name").textContent === "Test Role");
  check("local card sets the star tooltip",
        localStars.title === "5 of 5 - completeness rating", localStars.title);

  const localNoQuality = local.card({ ...ROLE, quality: 0 });
  check("unrated local card keeps hidden stars (no row-removal crash)",
        walk(localNoQuality).includes(localNoQuality.stars) &&
        localNoQuality.stars.hidden === true);

  // Characters are published once but installable as a role or as a persona,
  // so their cards wire both button pairs; roles and personas keep one.
  const characterData = local.itemToCardArgs("characters", {
    charactername: "Mira_Vale",
    title: "detective"
  });
  check("character title comes from charactername",
        characterData.title === "Mira_Vale", characterData.title);
  check("character card subtitle is passed through",
        characterData.subtitle === "detective", characterData.subtitle);

  const roleOnlyCard = local.card({ ...ROLE, kind: "roles" });
  check("role card shows the role install button",
        roleOnlyCard.actions.installRole.hidden === false);
  check("role card hides the persona install button",
        roleOnlyCard.actions.installPersona.hidden === true,
        String(roleOnlyCard.actions.installPersona.hidden));

  const personaOnlyCard = local.card({ ...ROLE, kind: "personas" });
  check("persona card shows the persona install button",
        personaOnlyCard.actions.installPersona.hidden === false);
  check("persona card hides the role install button",
        personaOnlyCard.actions.installRole.hidden === true);

  const CHAR = { ...ROLE, kind: "characters", id: "abcdefabcdefabcdefabcdefabcdefab" };
  const characterCard = local.card(CHAR);
  check("character card shows both install targets",
        characterCard.actions.installRole.hidden === false &&
        characterCard.actions.installPersona.hidden === false);
  check("character card labels the role install target",
        characterCard.actions.installRole.textContent === "Install as Role",
        characterCard.actions.installRole.textContent);
  check("character card starts with both uninstall buttons hidden",
        characterCard.actions.uninstallRole.hidden === true &&
        characterCard.actions.uninstallPersona.hidden === true);
  check("character card labels the second install target",
        characterCard.actions.installPersona.textContent === "Install as Persona",
        characterCard.actions.installPersona.textContent);

  // Installing from the card must flip only the clicked target and report it.
  local.fetch = async () => ({ ok: true, status: 200, json: async () => ({ ok: true }) });
  const clickedCard = local.card(CHAR);
  await clickedCard.actions.installPersona.onclick();
  check("installing a character as a persona hides that install button",
        clickedCard.actions.installPersona.hidden === true);
  check("installing a character as a persona shows its uninstall button",
        clickedCard.actions.uninstallPersona.hidden === false);
  check("the role target stays installable after a persona install",
        clickedCard.actions.installRole.hidden === false);
  check("the status line names the persona target",
        clickedCard.actions.status.textContent === "Installed as Persona",
        clickedCard.actions.status.textContent);

  const stillNotRole = local.card(CHAR);
  check("re-rendered character card remembers the persona install",
        stillNotRole.actions.installPersona.hidden === true &&
        stillNotRole.actions.installRole.hidden === false);

  // The static browser (/browse?static=1) keeps the copy button next to stars.
  const stat = await loadScript(scriptPath, "?static=1");
  const staticCard = stat.card(ROLE);
  const staticRow = staticCard.row;
  const staticStars = staticCard.stars;
  check("static card keeps the stars inside the row",
        staticRow.children.includes(staticStars));
  check("static card renders the same rating",
        starsText(staticStars) === "★★★★★|| 5/5", starsText(staticStars));
  const copyBtn = staticRow.children.find(c => c.className === "copyGistBtn");
  check("static card adds the copy-gist button beside the stars", !!copyBtn);

  const staticCharacterCard = stat.card({ ...ROLE, kind: "characters", id: "abcdefabcdefabcdefabcdefabcdefab" });
  check("static card hides every install button",
        staticCharacterCard.actions.installRole.hidden === true &&
        staticCharacterCard.actions.installPersona.hidden === true &&
        staticCharacterCard.actions.uninstallRole.hidden === true &&
        staticCharacterCard.actions.uninstallPersona.hidden === true);

  const staticNoQuality = stat.card({ ...ROLE, quality: 0 });
  check("unrated static card hides the stars but keeps the copy button",
        staticNoQuality.stars.hidden === true &&
        staticNoQuality.row.children.some(c => c.className === "copyGistBtn"));
}

async function main() {
  const staticPath = path.join(__dirname, "..", "web", "static", "app.js");
  const sourcePath = path.join(__dirname, "..", "web", "app.js");

  // The page loads web/static/app.js, which is a hand-maintained copy of
  // web/app.js. A forgotten copy would silently ship stale code, so the two
  // must stay byte-identical.
  console.log("\nweb/static/app.js");
  check("static bundle matches web/app.js",
        fs.readFileSync(staticPath, "utf8") === fs.readFileSync(sourcePath, "utf8"),
        "copy web/app.js over web/static/app.js");

  await runFile(staticPath);
  await runFile(sourcePath);

  console.log("\n" + PASS + " passed, " + FAIL + " failed");
  if (FAIL) process.exitCode = 1;
}

main().catch(err => {
  console.error(err);
  process.exitCode = 1;
});
