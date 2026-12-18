/*
 * Headless test for /browser cards and character install actions.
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
  const occupation = new StubEl("div");
  occupation.className = "occupation";
  occupation.hidden = true;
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
  // Character cards can install the same gist as either a role or persona.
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
  body.append(name, occupation, row, desc, tags, actions);
  actions.append(installBtnRole, installBtnPersona, installStatus,
    uninstallBtnRole, uninstallBtnPersona);
  card.append(link, body);

  card._lookup = {
    "img": img,
    ".thumbLink": link,
    ".name": name,
    ".occupation": occupation,
    ".stars": stars,
    ".stars-row": row,
    ".desc": desc,
    ".tags": tags,
    ".card-actions": actions,
    ".installBtnRole": installBtnRole,
    ".installBtnPersona": installBtnPersona,
    ".installStatus": installStatus,
    ".uninstallBtnRole": uninstallBtnRole,
    ".uninstallBtnPersona": uninstallBtnPersona
  };
  card.body = body;
  card.occupation = occupation;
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
  const copied = [];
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
  // copyToClipboard uses the async Clipboard API when the page is a secure
  // context, so the stub records every copied string for the copy-button tests.
  const windowStub = {
    location: { search },
    innerWidth: 1200,
    isSecureContext: true,
    addEventListener() {}
  };
  const context = vm.createContext({
    document: documentStub,
    window: windowStub,
    navigator: {
      clipboard: {
        writeText: (text) => {
          copied.push(text);
          return Promise.resolve();
        }
      }
    },
    URLSearchParams,
    fetch: async () => ({ ok: false, status: 404, json: async () => ({}), text: async () => "" }),
    setTimeout,
    clearTimeout,
    alert() {},
    confirm: () => true,
    console
  });
  context.__copied = copied;
  vm.runInContext(fs.readFileSync(scriptPath, "utf8"), context, {
    filename: path.basename(scriptPath)
  });
  await tick(); // let the fire-and-forget load() settle
  return context;
}

// The copy buttons live in the stars row next to the rating.
function copyButtons(row) {
  return row.children.filter(c => c.className === "copyGistBtn");
}

function copyTarget(row, target) {
  return copyButtons(row).find(c => c.attributes["data-copy-target"] === target);
}

function copyLabel(btn) {
  const label = btn.children.find(c => c.className === "copyLabel");
  return label ? label.textContent : "";
}

const click = (btn) => btn.onclick({ preventDefault() {}, stopPropagation() {} });

function starsText(stars) {
  return stars.children.map(child => child.textContent).join("|");
}


async function runFile(scriptPath) {
  const label = path.relative(path.join(__dirname, ".."), scriptPath);
  console.log("\n" + label);

  const ITEM = {
    kind: "stories",
    id: "0123456789abcdef0123456789abcdef",
    title: "test_story",
    img: "https://example.test/thumb.jpg",
    desc: "A description.",
    tags: '["SFW","Romance"]',
    quality: 5,
    sfw: "safe",
    url: "https://gist.github.com/tester/0123456789abcdef0123456789abcdef",
    subtitle: "roommate"
  };

  // The local browser (/browser) is the non-static path.
  const local = await loadScript(scriptPath, "");
  const storyData = local.itemToCardArgs("stories", {
    storyname: "The_Detective",
    title: "roommate"
  });
  check("story title is passed to the card subtitle",
        storyData.subtitle === "roommate", storyData.subtitle);
  const localCard = local.card(ITEM);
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
        localCard.querySelector(".name").textContent === "Test Story (roommate)",
        localCard.querySelector(".name").textContent);
  const localCardWithoutSubtitle = local.card({ ...ITEM, subtitle: " " });
  check("local card omits empty subtitles",
        localCardWithoutSubtitle.querySelector(".name").textContent === "Test Story");
  check("local card sets the star tooltip",
        localStars.title === "5 of 5 - completeness rating", localStars.title);

  // Local cards come from /api/character_gen/local (only Name!local stems).
  // They have no edit UI and no install targets: Delete is the only action and
  // the thumbnail is not a link.
  console.log("\nlocal cards");
  const localRoleCard = local.card({
    ...ITEM,
    kind: "characters",
    localKind: "role",
    localStem: "Ada_Lovelace!local"
  });
  const localRoleNodes = walk(localRoleCard);
  check("local card hides every install button",
        localRoleCard.actions.installRole.hidden === true &&
        localRoleCard.actions.installPersona.hidden === true &&
        localRoleCard.actions.uninstallRole.hidden === true &&
        localRoleCard.actions.uninstallPersona.hidden === true);
  check("local card has no edit button",
        !localRoleNodes.some(n => /^Edit (Role|Persona)$/.test(String(n.textContent || ""))),
        localRoleNodes.map(n => n.textContent).filter(Boolean).join(" | "));
  if (!vm.runInContext("staticBrowser", local)) {
    check("local card offers Delete",
          localRoleNodes.some(n => n.textContent === "Delete"));
  }
  check("local card thumbnail is not a link",
        localRoleCard.querySelector(".thumbLink").attributes.href === undefined,
        String(localRoleCard.querySelector(".thumbLink").attributes.href));
  const localItem = local.localCharacterItem("role", {
    stem: "Ada_Lovelace!local",
    name: "Ada Lovelace",
    file: "Ada_Lovelace!local.md"
  });
  check("local item is owned by Local", localItem.owner === "Local", localItem.owner);
  check("local item has no local/online state", localItem.state === undefined,
        String(localItem.state));
  check("local item keeps its kind and stem",
        localItem.localKind === "role" && localItem.localStem === "Ada_Lovelace!local");
  check("the local/online state filter is gone",
        vm.runInContext("typeof localState", local) === "undefined",
        vm.runInContext("typeof localState", local));

  const localNoQuality = local.card({ ...ITEM, quality: 0 });
  check("unrated local card keeps hidden stars (no row-removal crash)",
        walk(localNoQuality).includes(localNoQuality.stars) &&
        localNoQuality.stars.hidden === true);

  // Characters are published once but installable as a role or as a persona.
  const characterData = local.itemToCardArgs("characters", {
    charactername: "Mira_Vale",
    title: "detective"
  });
  check("character title comes from charactername",
        characterData.title === "Mira_Vale", characterData.title);
  check("character card subtitle is passed through",
        characterData.subtitle === "detective", characterData.subtitle);

  const CHAR = { ...ITEM, kind: "characters", id: "abcdefabcdefabcdefabcdefabcdefab" };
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

  // The static browser (/browser?static=1) copies the install commands.
  const stat = await loadScript(scriptPath, "?static=1");
  const staticCard = stat.card(ITEM);
  const staticRow = staticCard.row;
  const staticStars = staticCard.stars;
  check("static card keeps the stars inside the row",
        staticRow.children.includes(staticStars));
  check("static card renders the same rating",
        starsText(staticStars) === "★★★★★|| 5/5", starsText(staticStars));
  check("static story card adds one copy button",
        copyButtons(staticRow).length === 1, copyButtons(staticRow).length);
  const storyCopy = copyTarget(staticRow, "story");
  check("story copy button is labelled",
        !!storyCopy && copyLabel(storyCopy) === "Link",
        storyCopy ? copyLabel(storyCopy) : "missing");
  await click(storyCopy);
  check("story copy button copies the plain gist link",
        stat.__copied[stat.__copied.length - 1] === ITEM.url,
        stat.__copied[stat.__copied.length - 1]);
  check("story copy button reports success",
        storyCopy.attributes["aria-label"] === "Copied",
        storyCopy.attributes["aria-label"]);

  const staticCharacterCard = stat.card({ ...ITEM, kind: "characters", id: "abcdefabcdefabcdefabcdefabcdefab" });
  check("static card hides every install button",
        staticCharacterCard.actions.installRole.hidden === true &&
        staticCharacterCard.actions.installPersona.hidden === true &&
        staticCharacterCard.actions.uninstallRole.hidden === true &&
        staticCharacterCard.actions.uninstallPersona.hidden === true);

  const staticCharacterRow = staticCharacterCard.row;
  check("static character card offers role and persona copy buttons",
        copyButtons(staticCharacterRow).length === 2,
        copyButtons(staticCharacterRow).length);
  const roleCopy = copyTarget(staticCharacterRow, "role");
  const personaCopy = copyTarget(staticCharacterRow, "persona");
  check("character copy buttons are labelled",
        !!roleCopy && copyLabel(roleCopy) === "Role" &&
        !!personaCopy && copyLabel(personaCopy) === "Persona",
        (roleCopy ? copyLabel(roleCopy) : "missing") + "/" +
        (personaCopy ? copyLabel(personaCopy) : "missing"));
  await click(roleCopy);
  check("role copy button copies the `.install role` command",
        stat.__copied[stat.__copied.length - 1] === `role ${ITEM.url}`,
        stat.__copied[stat.__copied.length - 1]);
  await click(personaCopy);
  check("persona copy button copies the `.install persona` command",
        stat.__copied[stat.__copied.length - 1] === `persona ${ITEM.url}`,
        stat.__copied[stat.__copied.length - 1]);

  const staticNoQuality = stat.card({ ...ITEM, quality: 0 });
  check("unrated static card hides the stars but keeps the copy button",
        staticNoQuality.stars.hidden === true &&
        copyButtons(staticNoQuality.row).length === 1);
  const staticCharacterNoQuality = stat.card({
    ...ITEM, kind: "characters", quality: 0
  });
  check("unrated static character keeps both copy buttons",
        copyButtons(staticCharacterNoQuality.row).length === 2);

  const noUrlCard = stat.card({ ...ITEM, url: "" });
  const noUrlCopy = copyTarget(noUrlCard.row, "story");
  await click(noUrlCopy);
  check("a card without a gist URL reports the copy failure",
        noUrlCopy.attributes["aria-label"] === "Copy failed - try again",
        noUrlCopy.attributes["aria-label"]);

  // --- scan_data.json records -------------------------------------------
  // The store index is map-shaped ("<creator gist>:<record file>" -> record),
  // so one creator pack contributes several cards that must be installed and
  // uninstalled one record at a time.
  console.log("\nstore records");
  const GIST = "0123456789abcdef0123456789abcdef";
  const storeData = local.normalizeStoreData({
    gists: { [GIST]: { owner: "tester" } },
    characters: {
      [`${GIST}:Character_Ada-Lovelace.md`]: {
        filename: "Character_Ada-Lovelace.md",
        gist_id: GIST,
        name: "Ada Lovelace",
        summary: "Analytical engine pioneer.",
        tags: ["SFW"],
        quality: 4
      },
      [`${GIST}:Character_Grace-Hopper.md`]: {
        filename: "Character_Grace-Hopper.md",
        gist_id: GIST,
        name: "Grace Hopper",
        summary: "Compiler pioneer.",
        tags: ["NSFW"],
        quality: 3
      }
    },
    stories: {
      [`${GIST}:Story_First-Boot.md`]: {
        filename: "Story_First-Boot.md",
        gist_id: GIST,
        storyname: "First Boot",
        summary: "A story.",
        tags: ["SFW"]
      }
    },
    tag_rank: { SFW: 0 }
  });
  check("character records flattened from the map",
        storeData.characters.length === 2, String(storeData.characters.length));
  check("flattened records keep their filename",
        storeData.characters[0].filename === "Character_Ada-Lovelace.md",
        storeData.characters[0].filename);
  check("record name becomes the card title",
        storeData.characters[0].charactername === "Ada Lovelace",
        storeData.characters[0].charactername);
  check("story records flattened from the map",
        storeData.stories.length === 1 &&
        storeData.stories[0].storyname === "First Boot");
  check("tag_rank kept", storeData.tag_rank.SFW === 0);

  const ada = storeData.characters[0];
  const grace = storeData.characters[1];
  const adaCardArgs = local.itemToCardArgs("characters", ada);
  check("card args carry the record filename",
        adaCardArgs.filename === "Character_Ada-Lovelace.md",
        adaCardArgs.filename);
  check("an SFW record keeps its image unblurred",
        adaCardArgs.sfw === "safe", adaCardArgs.sfw);
  check("an adult-tagged record blurs its image",
        local.itemToCardArgs("characters", grace).sfw === "unchecked",
        local.itemToCardArgs("characters", grace).sfw);
  check("record name drops the prefix and extension",
        local.recordInstallName("Character_Ada-Lovelace.md") === "Ada-Lovelace",
        local.recordInstallName("Character_Ada-Lovelace.md"));
  check("record name sanitizes the slug",
        local.recordInstallName("Character_J.R.R..md") === "JRR",
        local.recordInstallName("Character_J.R.R..md"));

  const requests = [];
  local.fetch = async (url, options = {}) => {
    requests.push({
      url: String(url),
      body: options.body ? JSON.parse(options.body) : null
    });
    return {
      ok: true,
      status: 200,
      json: async () => ({ ok: true }),
      text: async () => ""
    };
  };

  await local.installRole(ada.gist_id, ada.filename);
  check("install posts to /api/store/install",
        requests[0].url === "/api/store/install", requests[0].url);
  check("install posts the record filename",
        requests[0].body.filename === "Character_Ada-Lovelace.md",
        JSON.stringify(requests[0].body));
  check("installed key carries the record name",
        local.isInstalledAs("role", ada.gist_id, "Ada-Lovelace") === true);
  check("a sibling record is not installed",
        local.isInstalledAs("role", ada.gist_id, "Grace-Hopper") === false);
  check("recordless payloads fall back to the gist key",
        local.isInstalledAs("role", ada.gist_id, "") === true);

  const adaCard = local.card(adaCardArgs);
  check("the installed record offers uninstall",
        adaCard.actions.uninstallRole.hidden === false &&
        adaCard.actions.installRole.hidden === true);
  const graceCard = local.card(local.itemToCardArgs("characters", grace));
  check("the sibling record still offers install",
        graceCard.actions.installRole.hidden === false &&
        graceCard.actions.uninstallRole.hidden === true);

  await local.uninstallPersona(ada.gist_id, ada.filename);
  const uninstallReq = requests[requests.length - 1];
  check("uninstall posts to /api/store/uninstall",
        uninstallReq.url === "/api/store/uninstall", uninstallReq.url);
  check("uninstall posts the record name",
        uninstallReq.body.name === "Ada-Lovelace",
        JSON.stringify(uninstallReq.body));
  check("uninstall clears only that record",
        local.isInstalledAs("persona", ada.gist_id, "Ada-Lovelace") === false &&
        local.isInstalledAs("role", ada.gist_id, "Ada-Lovelace") === true);

  // --- /api/store failures -----------------------------------------------
  // The server answers 502 with the real cause in its JSON body (GitHub rate
  // limit, DNS/TLS failure, timeout). The grid must show that text: a bare
  // "HTTP 502" hides why the browser is empty on another machine.
  console.log("\nstore load failure");
  const jsonFailure = (body) => ({
    ok: false,
    status: 502,
    json: async () => body,
    text: async () => JSON.stringify(body)
  });
  const htmlFailure = {
    ok: false,
    status: 502,
    json: async () => { throw new SyntaxError("Unexpected token <"); },
    text: async () => "<html><body>502 Bad Gateway</body></html>"
  };
  const rateLimitMessage = await local.storeFailureReason(jsonFailure({
    error: "Could not load store data: GitHub API rate limit exceeded. " +
      "Add GITHUB_TOKEN to config.yaml for higher limits (5000/hr vs 60/hr)."
  }));
  check("a server 502 shows the upstream reason",
        rateLimitMessage.startsWith("Could not load store data: HTTP 502 loading /api/store: ") &&
        rateLimitMessage.includes("GitHub API rate limit exceeded"),
        rateLimitMessage);
  check("the server message is not repeated",
        !rateLimitMessage.includes("Could not load store data: Could not load store data"),
        rateLimitMessage);
  check("the reason ends with a single period",
        rateLimitMessage.endsWith(".") && !rateLimitMessage.endsWith(".."),
        rateLimitMessage);
  const proxyMessage = await local.storeFailureReason(htmlFailure);
  check("a proxy 502 with an HTML body keeps the generic hint",
        proxyMessage === "Could not load store data: HTTP 502 loading /api/store. " +
          "Ensure the backend is running and /api/store is accessible.",
        proxyMessage);
  const emptyBodyMessage = await local.storeFailureReason(jsonFailure({}));
  check("a 502 without an error field keeps the generic hint",
        emptyBodyMessage.includes("Ensure the backend is running"),
        emptyBodyMessage);

  // scan_data.json exports no occupation, so a character card resolves it from
  // the record markdown's "Occupation:" profile line.
  console.log("\ncharacter occupation");
  const profileRecord = "## Character Profile\n\nName: Mira Vale\nOccupation: Freelance graphic designer\nLiving Situation: Roommate\n";
  check("occupation is read from the record profile line",
        local.parseOccupation(profileRecord) === "Freelance graphic designer",
        local.parseOccupation(profileRecord));
  check("a record without an occupation line yields nothing",
        local.parseOccupation("Name: Nobody\nCurrent Goal: Sleep\n") === "",
        local.parseOccupation("Name: Nobody\n"));
  check("occupation parsing tolerates odd casing and spacing",
        local.parseOccupation("occupation : Barista ") === "Barista",
        local.parseOccupation("occupation : Barista "));

  const occCard = local.card({ ...ITEM, kind: "characters", occupation: "Barista" });
  check("character card renders the occupation under the name",
        occCard.occupation.textContent === "Barista" &&
        occCard.occupation.hidden === false,
        occCard.occupation.textContent);
  check("occupation sits between the name and the stars",
        occCard.body.children.indexOf(occCard.occupation) ===
        occCard.body.children.indexOf(occCard.querySelector(".name")) + 1);
  const noOccCard = local.card({ ...ITEM, kind: "characters" });
  check("a character without an occupation keeps the line hidden",
        noOccCard.occupation.hidden === true && noOccCard.occupation.textContent === "",
        noOccCard.occupation.textContent);

  const occFetches = [];
  local.fetch = async (url) => {
    occFetches.push(String(url));
    return {
      ok: true,
      status: 200,
      json: async () => ({}),
      text: async () => "## Character Profile\n\nOccupation: Dock worker\n"
    };
  };
  const storyWithRecord = local.card({
    ...ITEM,
    kind: "stories",
    occupation: "Dock worker",
    raw_url: "https://example.test/Story.md"
  });
  await tick();
  check("story cards never show or fetch an occupation",
        storyWithRecord.occupation.hidden === true && occFetches.length === 0,
        "hidden=" + storyWithRecord.occupation.hidden + " fetches=" + occFetches.length);

  const recordUrl = "https://example.test/Character_Mira-Vale.md";
  const fetchedA = local.card({ ...ITEM, kind: "characters", raw_url: recordUrl });
  const fetchedB = local.card({ ...ITEM, kind: "characters", raw_url: recordUrl });
  await tick();
  check("occupation is fetched from the record markdown",
        fetchedA.occupation.textContent === "Dock worker" &&
        fetchedA.occupation.hidden === false,
        fetchedA.occupation.textContent);
  check("the same record is fetched once and shared",
        fetchedB.occupation.textContent === "Dock worker" && occFetches.length === 1,
        fetchedB.occupation.textContent + " fetches=" + occFetches.join(", "));
  const cachedCard = local.card({ ...ITEM, kind: "characters", raw_url: recordUrl });
  check("later cards resolve the occupation without refetching",
        cachedCard.occupation.textContent === "Dock worker" && occFetches.length === 1,
        cachedCard.occupation.textContent + " fetches=" + occFetches.length);

  // --- Male / Female / SFW Female / NSFW Female sort options --------------
  // These entries filter on the lead character tag ("Male Lead" /
  // "Female Lead") and, for SFW/NSFW Female, on the content rating tags too.
  console.log("\ngender sort filters");
  local.__genderStore = local.normalizeStoreData({
    characters: [
      { filename: "Character_Ada-Lovelace.md", gist_id: GIST, name: "Ada Lovelace",
        tags: ["sfw", "female lead", "romance"], quality: 4,
        published_at: "2026-01-01T00:00:00Z" },
      { filename: "Character_Grace-Hopper.md", gist_id: GIST, name: "Grace Hopper",
        tags: ["NSFW", "Female Lead"], quality: 3,
        published_at: "2026-01-02T00:00:00Z" },
      { filename: "Character_Mira-Vale.md", gist_id: GIST, name: "Mira Vale",
        tags: ["Mature", "Female Lead"], quality: 5,
        published_at: "2026-01-03T00:00:00Z" },
      { filename: "Character_Marcus-Vale.md", gist_id: GIST, name: "Marcus Vale",
        tags: ["SFW", "Male Lead"], quality: 2,
        published_at: "2026-01-04T00:00:00Z" },
      { filename: "Character_Rook.md", gist_id: GIST, name: "Rook",
        tags: ["NSFW", "Male Lead"], quality: 5,
        published_at: "2026-01-05T00:00:00Z" },
      { filename: "Character_Sam.md", gist_id: GIST, name: "Sam",
        tags: ["SFW", "Nonbinary Lead"], quality: 5,
        published_at: "2026-01-06T00:00:00Z" },
      { filename: "Character_Untagged.md", gist_id: GIST, name: "Untagged",
        tags: [], quality: 1, published_at: "2026-01-07T00:00:00Z" }
    ],
    stories: []
  });
  vm.runInContext(
    "DATA = __genderStore; mode = 'characters'; source = 'curated';" +
    "activeContrib = 'all'; activeTags = []; searchQuery = ''; currentPage = 1;",
    local);
  const namesFor = (order) => {
    vm.runInContext(`sortOrder = ${JSON.stringify(order)};`, local);
    return local.filteredItems().map(r => r.charactername).join(",");
  };
  check("SFW keeps its existing filter, lowercased lead tags included",
        namesFor("sfw-stars-date") === "Sam,Ada Lovelace,Marcus Vale,Untagged",
        namesFor("sfw-stars-date"));
  check("NSFW keeps its existing filter",
        namesFor("nsfw-stars-date") === "Rook,Mira Vale,Grace Hopper",
        namesFor("nsfw-stars-date"));
  check("Male lists every Male Lead, SFW and NSFW, by stars then date",
        namesFor("male-stars-date") === "Rook,Marcus Vale",
        namesFor("male-stars-date"));
  check("Female lists every Female Lead, SFW and NSFW, by stars then date",
        namesFor("female-stars-date") === "Mira Vale,Ada Lovelace,Grace Hopper",
        namesFor("female-stars-date"));
  check("SFW Female keeps SFW and untagged Female Leads only",
        namesFor("sfw-female-stars-date") === "Ada Lovelace",
        namesFor("sfw-female-stars-date"));
  check("NSFW Female keeps adult-tagged Female Leads only",
        namesFor("nsfw-female-stars-date") === "Mira Vale,Grace Hopper",
        namesFor("nsfw-female-stars-date"));
  check("lead filters leave nonbinary and untagged cards out",
        namesFor("male-stars-date") + "|" + namesFor("female-stars-date")
          === "Rook,Marcus Vale|Mira Vale,Ada Lovelace,Grace Hopper");
  ["male-stars-date", "female-stars-date", "sfw-female-stars-date", "nsfw-female-stars-date"]
    .forEach(order => check(`${order} reports the filtered-empty message hint`,
      vm.runInContext(`FILTER_SORT_ORDERS.has(${JSON.stringify(order)})`, local)));
}

async function main() {
  const staticPath = path.join(__dirname, "..", "web", "static", "app.js");
  const sourcePath = path.join(__dirname, "..", "web", "app.js");
  const browserPath = path.join(__dirname, "..", "web", "browser.html");
  const browserHtml = fs.readFileSync(browserPath, "utf8");

  console.log("\nweb/browser.html");
  check("character tab remains", browserHtml.includes('id="tabCharacters"'));
  check("story tab remains", browserHtml.includes('id="tabStories"'));
  check("role tab removed", !browserHtml.includes('id="tabRoles"'));
  check("persona tab removed", !browserHtml.includes('id="tabPersonas"'));
  // The Male/Female menu entries filter on the lead character tags; the first
  // option stays SFW/Stars/Date because it is the default sort.
  const firstSortOption = browserHtml.indexOf("<option value=\"sfw-stars-date\">");
  check("sort menu keeps SFW/Stars/Date as its first option",
        firstSortOption > 0 &&
        firstSortOption < browserHtml.indexOf("<option value=\"nsfw-stars-date\">"),
        "SFW/Stars/Date must stay the first <option>");
  [[ "male-stars-date", "Male" ],
   [ "female-stars-date", "Female" ],
   [ "sfw-female-stars-date", "SFW Female" ],
   [ "nsfw-female-stars-date", "NSFW Female" ]].forEach(([ value, label ]) => {
    check(`sort menu offers ${label}`,
          browserHtml.includes(`<option value="${value}">${label}</option>`),
          `${value} / ${label}`);
  });
  // Local is simply every Name!local character: no Local/Online state filter.
  check("local source button present", browserHtml.includes('id="srcLocal"'));
  check("no local state dropdown", !browserHtml.includes('id="stateSel"'));
  check("no local state wrapper", !browserHtml.includes('id="stateWrap"'));
  check("static copy labels are styled", browserHtml.includes(".copyLabel"));
  // The occupation subtitle sits directly under the character name.
  const nameIdx = browserHtml.indexOf('<h2 class="name"></h2>');
  const occIdx = browserHtml.indexOf('<div class="occupation" hidden></div>');
  check("the card template places an occupation line under the name",
        nameIdx > 0 && occIdx > nameIdx,
        "occupation element missing or above the name");
  check("the occupation line is styled", browserHtml.includes(".card .occupation"));
  // The header Home button used to point at /browser, which is this page, so
  // it never left the store. It has to return to the dashboard.
  check("home button returns to the dashboard",
        /<a href="\/"[^>]*>\s*<i class="fa-solid fa-arrow-left"><\/i> Home/
          .test(browserHtml),
        "Home must link to /, not to /browser");

  // One page, one name: the store page is "Browser" at /browser everywhere,
  // and /browse survives only as a server-side redirect for old bookmarks.
  console.log("\nstore page naming");
  const indexHtml = fs.readFileSync(
    path.join(__dirname, "..", "web", "index.html"), "utf8");
  const appSource = fs.readFileSync(sourcePath, "utf8");
  check("the dashboard card opens /browser",
        /class="homeCard group" href="\/browser"/.test(indexHtml),
        (indexHtml.match(/class="homeCard group" href="[^"]*"/g) || []).join(" "));
  check("the dashboard card is called Browser",
        indexHtml.includes("</i> Browser"));
  check("no page uses the /browse name",
        !/\/browse\b/.test(browserHtml) && !/\/browse\b/.test(indexHtml),
        "rename /browse links to /browser");
  check("cards fall back to /browser",
        !/\/browse\b/.test(appSource), "rename the /browse fallback link");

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
