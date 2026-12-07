let DATA = { roles: [], stories: [], personas: [], characters: [] };
let mode = "roles";
let activeContrib = "all";
let activeTags = [];
const PAGE_SIZE = 20; // 5 rows x 4 cols
let currentPage = 1;
// Installed items are keyed by install target ("role:<gist>" / "persona:<gist>")
// because one character gist can be installed as a role and as a persona at the
// same time, so a plain gist-id set could not tell the two apart.
let installedSet = new Set();
function installedKey(kind, gistId) { return `${kind}:${String(gistId || "")}`; }
function isInstalledAs(kind, gistId) { return installedSet.has(installedKey(kind, gistId)); }
const staticBrowser = new URLSearchParams(window.location.search).get("static") === "1";
const storeGistId = "4f4cde4c3ff29da02a89a613e039f900";
// Current store file name first, then the legacy name the gist was published
// under before the rename.
const storeDbFileName = "db_chatgo.json";
const currentStoreOwner = "gochatapp";

// Copy text to the clipboard with a mobile-safe fallback. The async Clipboard
// API needs a secure context (https:// or http://localhost) and, on iOS
// Safari, a direct user gesture; fall back to a temporary textarea +
// execCommand("copy") so in-app webviews / non-secure LAN contexts still
// work. Returns true when the copy was attempted successfully.
async function copyToClipboard(text) {
  if (!text) return false;
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
    throw new Error("clipboard API unavailable");
  } catch (e) {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "0";
    ta.style.left = "0";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.focus({ preventScroll: true });
    ta.select();
    ta.setSelectionRange(0, ta.value.length);
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (_) { ok = false; }
    ta.remove();
    if (!ok) throw new Error("copy fallback failed");
    return true;
  }
}

// ============================================================================
// URL State Management
// ============================================================================

const URL_PARAMS = {
  TYPE: 'type',
  PAGE: 'page',
  SORT: 'sort',
  TAGS: 'tags',
  CONTRIB: 'contrib',
  SEARCH: 'search',
  STATIC: 'static'
};

const TYPE_MAP = {
  'role': 'roles',
  'story': 'stories',
  'persona': 'personas',
  'character': 'characters',
  'roles': 'roles',
  'stories': 'stories',
  'personas': 'personas',
  'characters': 'characters'
};

function getUrlParams() {
  const params = new URLSearchParams(window.location.search);
  return {
    type: params.get(URL_PARAMS.TYPE),
    page: parseInt(params.get(URL_PARAMS.PAGE), 10) || 1,
    sort: params.get(URL_PARAMS.SORT),
    tags: params.get(URL_PARAMS.TAGS),
    contrib: params.get(URL_PARAMS.CONTRIB),
    search: params.get(URL_PARAMS.SEARCH),
    static: params.get(URL_PARAMS.STATIC) === '1'
  };
}

function applyUrlParams(params) {
  // Apply type/mode
  if (params.type && TYPE_MAP[params.type]) {
    mode = TYPE_MAP[params.type];
  }
  
  // Apply page
  if (params.page && params.page > 0) {
    currentPage = params.page;
  }
  
  // Apply sort
  if (params.sort && sortSel) {
    const validSorts = Array.from(sortSel.options).map(o => o.value);
    if (validSorts.includes(params.sort)) {
      sortOrder = params.sort;
      sortSel.value = params.sort;
    }
  }
  
  // Apply tags
  if (params.tags) {
    activeTags = params.tags.split(',').map(t => t.trim()).filter(Boolean);
  }
  
  // Apply contributor
  if (params.contrib) {
    activeContrib = params.contrib;
  }
  
  // Apply search
  if (params.search !== null && searchInput) {
    searchQuery = params.search;
    searchInput.value = params.search;
  }
  
  // Static browser flag is handled separately (const)
  // staticBrowser = params.static;
}

function buildUrlParams() {
  const params = new URLSearchParams();
  
  // Type - only add if not default (roles)
  const reverseTypeMap = { roles: 'role', stories: 'story', personas: 'persona', characters: 'character' };
  if (mode !== 'roles') {
    params.set(URL_PARAMS.TYPE, reverseTypeMap[mode]);
  }
  
  // Page - only add if not page 1
  if (currentPage > 1) {
    params.set(URL_PARAMS.PAGE, String(currentPage));
  }
  
  // Sort - only add if not default
  if (sortOrder !== DEFAULT_SORT) {
    params.set(URL_PARAMS.SORT, sortOrder);
  }
  
  // Tags - only add if any active
  if (activeTags.length > 0) {
    params.set(URL_PARAMS.TAGS, activeTags.join(','));
  }
  
  // Contributor - only add if not 'all'
  if (activeContrib !== 'all') {
    params.set(URL_PARAMS.CONTRIB, activeContrib);
  }
  
  // Search - only add if not empty
  if (searchQuery) {
    params.set(URL_PARAMS.SEARCH, searchQuery);
  }
  
  // Static - preserve if set
  if (staticBrowser) {
    params.set(URL_PARAMS.STATIC, '1');
  }
  
  return params.toString();
}

function updateUrl(replace = true) {
  const urlParams = buildUrlParams();
  const newUrl = urlParams ? `${window.location.pathname}?${urlParams}` : window.location.pathname;
  
  if (replace) {
    history.replaceState(null, '', newUrl);
  } else {
    history.pushState(null, '', newUrl);
  }
}

// Debounce helper for search input
let searchDebounceTimer = null;
function debouncedUpdateSearch() {
  clearTimeout(searchDebounceTimer);
  searchDebounceTimer = setTimeout(() => {
    updateUrl(true); // replace for search
  }, 300);
}

// normalizeStoreText is a no-op kept so the static browser path still parses
// the store document uniformly; the legacy owner rewrite was removed.
function normalizeStoreText(text) {
  return text;
}

async function parseStoreResponse(res, label) {
  const text = await res.text();
  try {
    return JSON.parse(normalizeStoreText(text));
  } catch (e) {
    throw new Error("invalid JSON in " + label);
  }
}

const grid = document.getElementById("grid");
const tpl = document.getElementById("cardTpl");
const tabRoles = document.getElementById("tabRoles");
const tabStories = document.getElementById("tabStories");
const tabPersonas = document.getElementById("tabPersonas");
const tabCharacters = document.getElementById("tabCharacters");
const contribList = document.getElementById("contribList");
const tagOptions = document.getElementById("tagOptions");
const tagActive = document.getElementById("tagActive");
const searchInput = document.getElementById("searchInput");
const sortSel = document.getElementById("sortSel");
const resultCount = document.getElementById("resultCount");
let searchQuery = "";
// The first <option> in browser.html is the default choice, so the menu and the
// first render can never disagree about what is selected.
const DEFAULT_SORT = (sortSel && sortSel.options.length) ? sortSel.options[0].value : "sfw-stars-date";
let sortOrder = DEFAULT_SORT;
const menuBtn = document.getElementById("menuBtn");
const scrim = document.getElementById("scrim");

function selectNewestSort() {
  sortOrder = "newest";
  if (sortSel) sortSel.value = sortOrder;
}

function setNav(open) {
  document.body.classList.toggle("nav-open", open);
  if (menuBtn) menuBtn.setAttribute("aria-expanded", String(open));
  if (scrim) scrim.hidden = !open;
  document.body.style.overflow = open ? "hidden" : "";
}
if (menuBtn) menuBtn.onclick = () => setNav(!document.body.classList.contains("nav-open"));
if (scrim) scrim.onclick = () => setNav(false);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") setNav(false); });
// auto-close drawer after picking a filter on mobile
document.getElementById("sidebar")?.addEventListener("click", (e) => {
  if (e.target.closest("button") && window.innerWidth <= 860) setNav(false);
});

async function load() {
  // Parse and apply URL parameters FIRST (before rendering)
  const urlParams = getUrlParams();
  applyUrlParams(urlParams);
  
  try {
    if (staticBrowser) {
      document.body.classList.add("static-browser");
      const gistResponse = await fetch(`https://api.github.com/gists/${storeGistId}`, { cache: "no-store" });
      if (!gistResponse.ok) throw new Error("HTTP " + gistResponse.status + " loading the store record");
      const gist = await gistResponse.json();
      const dbFileName = gist.files?.[storeDbFileName]?.raw_url ? storeDbFileName : null;
      if (!dbFileName) throw new Error("The store record does not contain " + storeDbFileName);
      const databaseUrl = gist.files[dbFileName].raw_url;
      const storeResponse = await fetch(databaseUrl, { cache: "no-store" });
      if (!storeResponse.ok) throw new Error("HTTP " + storeResponse.status + " loading " + dbFileName);
      DATA = await parseStoreResponse(storeResponse, dbFileName);
    } else {
      const res = await fetch("/api/store", { cache: "no-store" });
      if (!res.ok) throw new Error("HTTP " + res.status + " loading /api/store");
      DATA = await parseStoreResponse(res, "/api/store");
    }
  } catch (e) {
    grid.textContent = staticBrowser
      ? "Could not load store data: " + e.message + ". Check that GitHub Gist is reachable and allows browser requests."
      : "Could not load store data: " + e.message +
        ". Ensure the backend is running and /api/store is accessible.";
    return;
  }
  if (!staticBrowser) await refreshInstalled();
  syncSortOptions();
  renderContribs();
  renderTagUI();
  render();
  
  // Set up popstate handler AFTER initial render
  window.onpopstate = () => {
    const params = getUrlParams();
    applyUrlParams(params);
    syncSortOptions();
    renderContribs();
    renderTagUI();
    render();
  };
  
  // Initialize URL with current state (replace to not pollute history on first load)
  updateUrl(true);
}

async function refreshInstalled() {
  try {
    const res = await fetch("/api/installed", { cache: "no-store" });
    if (res.ok) {
      const json = await res.json();
      // /api/installed reports the target kind of every installed file, so the
      // same gist can show up twice (once as a role, once as a persona).
      installedSet = new Set(
        (json.installed || [])
          .filter(x => x.kind === "role" || x.kind === "persona")
          .map(x => installedKey(x.kind, x.gist_id))
          .filter(k => !k.endsWith(":"))
      );
    }
  } catch (_) {
    // ignore – keep existing set
  }
}

// "Installed only" filters Roles down to what is present in chats/roles.
// It has no meaning for Stories, Personas or Characters, so the option is
// hidden while browsing those.
function syncSortOptions() {
  if (!sortSel) return;
  const opt = [...sortSel.options].find(o => o.value === "installed");
  if (!opt) return;
  const isRoles = mode === "roles" && !staticBrowser;
  if (!isRoles && sortOrder === "installed") {
    sortOrder = DEFAULT_SORT;
    sortSel.value = DEFAULT_SORT;
  }
  opt.hidden = !isRoles;
  opt.disabled = !isRoles;
}

async function installRole(gistId) {
  try {
    const res = await fetch("/api/store/install", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "role", gist_id: gistId })
    });
    if (res.ok) {
      const result = await res.json();
      if (!result.ok) throw new Error("The server did not confirm the role installation.");
      installedSet.add(installedKey("role", gistId));
      if (sortOrder === "installed") render();
      return { ok: true };
    }
    const txt = await res.text();
    return { ok: false, error: txt || `HTTP ${res.status}` };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

async function installPersona(gistId) {
  try {
    const res = await fetch("/api/store/install", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "persona", gist_id: gistId })
    });
    if (res.ok) {
      const result = await res.json();
      if (!result.ok) throw new Error("The server did not confirm the persona installation.");
      installedSet.add(installedKey("persona", gistId));
      if (sortOrder === "installed") render();
      return { ok: true };
    }
    const txt = await res.text();
    return { ok: false, error: txt || `HTTP ${res.status}` };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

async function uninstallRole(gistId) {
  try {
    const res = await fetch("/api/store/uninstall", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "role", gist_id: gistId })
    });
    if (res.ok) {
      installedSet.delete(installedKey("role", gistId));
      if (sortOrder === "installed") render();
      return true;
    }
    const txt = await res.text();
    alert("Uninstall failed: " + txt);
    return false;
  } catch (e) {
    alert("Uninstall error: " + e);
    return false;
  }
}

async function uninstallPersona(gistId) {
  try {
    const res = await fetch("/api/store/uninstall", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind: "persona", gist_id: gistId })
    });
    if (res.ok) {
      installedSet.delete(installedKey("persona", gistId));
      if (sortOrder === "installed") render();
      return true;
    }
    const txt = await res.text();
    alert("Uninstall failed: " + txt);
    return false;
  } catch (e) {
    alert("Uninstall error: " + e);
    return false;
  }
}

tabRoles.onclick = () => setMode("roles");
tabStories.onclick = () => setMode("stories");
tabPersonas.onclick = () => setMode("personas");
tabCharacters.onclick = () => setMode("characters");

function prettyTitle(s) {
  s = String(s || "").replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  return s.replace(/\b\w/g, c => c.toUpperCase());
}

function trunc(s, n) {
  s = String(s || "").replace(/\s+/g, " ").trim();
  return s.length > n ? s.slice(0, n).trimEnd() + "..." : s;
}

function parseTagsField(t) {
  if (Array.isArray(t)) return t;
  if (typeof t === "string" && t.trim()) {
    try { const a = JSON.parse(t); return Array.isArray(a) ? a : []; }
    catch (e) { return []; }
  }
  return [];
}

// The content rating lives in the tags, not in the thumbnail check. These four
// tags are the whole rating section of tag_allowed.txt (they are the entries
// exported with tag_rank 0), so they are the only tags that can answer
// "is this SFW or NSFW?". Lowercase for comparison against trimmed tags.
const RATING_TAGS = new Set(["sfw", "nsfw", "mature", "18+"]);
const NSFW_RATING_TAGS = new Set(["nsfw", "mature", "18+"]);

// isNsfwTagged reports whether the entry carries an adult rating tag. A card
// tagged both SFW and NSFW counts as NSFW so explicit content can never land in
// the SFW view, and an untagged card counts as SFW so no card disappears from
// both views.
function isNsfwTagged(r) {
  return parseTagsField(r.tags)
    .some(t => NSFW_RATING_TAGS.has(String(t).trim().toLowerCase()));
}

function card({ kind, id, title, subtitle, img, desc, tags, quality, sfw, url }) {
  const el = tpl.content.cloneNode(true);
  const imgEl = el.querySelector("img");
  const link = el.querySelector(".thumbLink");
  const pretty = prettyTitle(title);
  if (img) {
    imgEl.src = img; imgEl.alt = pretty;
    if (sfw !== "safe") imgEl.classList.add("is-blurred");
    // Handle private/unavailable images gracefully
    imgEl.onerror = () => {
      const d = document.createElement("div");
      d.className = "noimg";
      d.textContent = "No image found";
      imgEl.replaceWith(d);
    };
  }
  else { const d = document.createElement("div"); d.className = "noimg"; d.textContent = "No thumbnail"; imgEl.replaceWith(d); }
  const displaySubtitle = subtitle == null ? "" : String(subtitle).trim();
  el.querySelector(".name").textContent = displaySubtitle
    ? `${pretty} (${displaySubtitle})`
    : pretty;
  const starsEl = el.querySelector(".stars");
  const starsRow = el.querySelector(".stars-row");
  const q = Number(quality) || 0;
  if (starsEl && starsRow) {
    if (q >= 1 && q <= 5) {
      starsEl.innerHTML = "";
      const full = document.createElement("span");
      full.className = "full";
      full.textContent = "★".repeat(q);
      full.setAttribute("aria-hidden", "true");
      const empty = document.createElement("span");
      empty.className = "empty";
      empty.textContent = "★".repeat(5 - q);
      empty.setAttribute("aria-hidden", "true");
      const num = document.createElement("span");
      num.className = "stars-num";
      num.textContent = ` ${q}/5`;
      starsEl.append(full, empty, num);
      starsEl.title = `${q} of 5 - completeness rating`;
      starsEl.setAttribute("aria-label", `Rated ${q} out of 5`);
      starsEl.hidden = false;
    } else {
      // No rating: hide the stars but keep the row so the static-mode copy
      // button still has a target when the card has no quality score.
      starsEl.hidden = true;
    }
    // In static mode (GitHub Pages, no detail/install backend) the thumbnail
    // already links straight to the gist, so sharing the link is the useful
    // action: copy the gist URL beside the star rating.
    if (staticBrowser) {
      const copyBtn = document.createElement("button");
      copyBtn.type = "button";
      copyBtn.className = "copyGistBtn";
      copyBtn.setAttribute("aria-label", "Copy gist URL");
      copyBtn.title = "Copy gist URL";
      copyBtn.innerHTML = '<i class="fa-regular fa-copy" aria-hidden="true"></i>';
      let resetTimer;
      copyBtn.onclick = async (e) => {
        e.preventDefault();
        e.stopPropagation();
        const ok = await copyToClipboard(url || "");
        copyBtn.classList.toggle("copied", ok);
        copyBtn.innerHTML = ok
          ? '<i class="fa-solid fa-check" aria-hidden="true"></i>'
          : '<i class="fa-regular fa-copy" aria-hidden="true"></i>';
        copyBtn.setAttribute("aria-label", ok ? "Copied" : "Copy failed - try again");
        clearTimeout(resetTimer);
        resetTimer = setTimeout(() => {
          copyBtn.classList.remove("copied");
          copyBtn.innerHTML = '<i class="fa-regular fa-copy" aria-hidden="true"></i>';
          copyBtn.setAttribute("aria-label", "Copy gist URL");
        }, 1600);
      };
      starsRow.appendChild(copyBtn);
    } else {
      // Non-static cards don't need the copy button. Unwrap the stars from
      // the row instead of deleting the row: `.stars` is a child of
      // `.stars-row`, so removing the row also removed the rating and left
      // every card in the local browser without stars.
      starsRow.replaceWith(starsEl);
    }
  }
  el.querySelector(".desc").textContent = trunc(desc, 170);
  const tagBox = el.querySelector(".tags");
  // Display order: content rating first, then relationship tags, then the
  // rest in their original (LLM) order. Ranks come from tag_allowed.txt
  // sections, exported as tag_rank; stable sort keeps groups unmixed.
  const rankOf = (t) => {
    const r = DATA.tag_rank ? DATA.tag_rank[t] : undefined;
    if (r !== undefined) return r;
    return RATING_TAGS.has(String(t).trim().toLowerCase()) ? 0 : 2;
  };
  parseTagsField(tags)
    .map((t, i) => [t, i])
    .sort((a, b) => (rankOf(a[0]) - rankOf(b[0])) || (a[1] - b[1]))
    .map(([t]) => t)
    .forEach(t => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pill" + (activeTags.includes(t) ? " on" : "");
    b.textContent = t;
    b.title = "Filter by " + t;
    b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); toggleTag(t); };
    tagBox.appendChild(b);
  });
  // Open the published gist directly: this app has no /detail page, so the
  // store URL is both the detail view and the install source.
  link.href = url || (staticBrowser ? "#" : "/browse");
  link.target = "_blank";

  // Install / Uninstall buttons. Roles and personas have a single install
  // target; a character is published once but can be installed as either, so
  // its card wires both button pairs and hides the one already installed.
  const installTargets = kind === "characters" ? ["role", "persona"]
    : kind === "personas" ? ["persona"]
    : kind === "roles" ? ["role"]
    : [];
  if (installTargets.length && !staticBrowser) {
    const installId = String(id || "");
    const status = el.querySelector(".installStatus");
    const buttons = {
      role: {
        install: el.querySelector(".installBtnRole"),
        uninstall: el.querySelector(".uninstallBtnRole"),
        installLabel: "Install as Role"
      },
      persona: {
        install: el.querySelector(".installBtnPersona"),
        uninstall: el.querySelector(".uninstallBtnPersona"),
        installLabel: "Install as Persona"
      }
    };
    const targetLabel = (t) => (t === "persona" ? "Persona" : "Role");
    // Both targets share one status line, so it always reports the whole card
    // instead of only the button that was just clicked.
    const syncCard = () => {
      const installedTargets = installTargets.filter(t => isInstalledAs(t, installId));
      // Reset both pairs first: a single-target card must not leave the other
      // pair's buttons visible.
      ["role", "persona"].forEach(t => {
        const b = buttons[t];
        if (!b.install || !b.uninstall) return;
        b.install.hidden = true;
        b.uninstall.hidden = true;
        b.install.disabled = false;
        b.install.textContent = b.installLabel;
        b.uninstall.disabled = false;
      });
      installTargets.forEach(t => {
        const b = buttons[t];
        if (!b.install || !b.uninstall) return;
        const installed = installedTargets.includes(t);
        b.install.hidden = installed;
        b.uninstall.hidden = !installed;
      });
      if (!installedTargets.length) {
        status.hidden = true;
        return;
      }
      status.hidden = false;
      status.classList.remove("error");
      // A single-target card keeps the plain "Installed" label; characters say
      // which target(s) they went into.
      status.textContent = installTargets.length === 1 ? "Installed"
        : installedTargets.length > 1 ? "Installed as Role & Persona"
        : `Installed as ${targetLabel(installedTargets[0])}`;
    };
    installTargets.forEach(t => {
      const b = buttons[t];
      if (!b.install || !b.uninstall) return;
      b.install.onclick = async () => {
        b.install.disabled = true;
        b.install.textContent = "Installing...";
        status.textContent = `Installing ${t} and image...`;
        status.classList.remove("error");
        status.hidden = false;
        const result = t === "persona" ? await installPersona(installId) : await installRole(installId);
        if (result.ok) {
          syncCard();
        } else {
          b.install.disabled = false;
          b.install.textContent = b.installLabel;
          status.textContent = "Install failed: " + result.error;
          status.classList.add("error");
          alert("Install failed: " + result.error);
        }
      };
      b.uninstall.onclick = async () => {
        const msg = `Uninstall "${pretty}"?` + "\n\n" +
          `This will delete all of your chats and history with this ${t}. ` +
          "This cannot be undone.";
        if (!window.confirm(msg)) return;
        b.uninstall.disabled = true;
        const ok = t === "persona" ? await uninstallPersona(installId) : await uninstallRole(installId);
        if (ok) syncCard();
        else b.uninstall.disabled = false;
      };
    });
    syncCard();
  } else {
    // Stories (and the static browser) never install, so every action stays hidden.
    [".installBtnRole", ".installBtnPersona", ".uninstallBtnRole", ".uninstallBtnPersona"].forEach(sel => {
      const b = el.querySelector(sel);
      if (b) b.hidden = true;
    });
    el.querySelector(".installStatus").hidden = true;
  }

  return el;
}

function itemDate(r) {
  return Date.parse(r.gist_created_at || r.first_seen || r.last_changed || 0) || 0;
}

// The SFW/NSFW menu entries read the content rating tags (see isNsfwTagged).
// The thumbnail check (image_sfw) is unrelated to this filter; it only decides
// whether a card's image is blurred.
function filteredItems() {
  const byOwner = (r) => activeContrib === "all" || (r.owner || "Unknown") === activeContrib;
  // "Installed only" is only offered for Roles, but a character can be
  // installed as either target, so both are checked before a card is dropped.
  const installedTarget = mode === "personas" ? "persona" : "role";
  const byInstalled = (r) => sortOrder !== "installed"
    || isInstalledAs(installedTarget, r.gist_id || r.id)
    || (mode === "characters" && isInstalledAs("persona", r.gist_id || r.id));
  const byRating = (r) => {
    if (sortOrder === "sfw-stars-date") return !isNsfwTagged(r);
    if (sortOrder === "nsfw-stars-date") return isNsfwTagged(r);
    return true;
  };
  const byTags = (r) => { const ts = parseTagsField(r.tags); return activeTags.every(t => ts.includes(t)); };
  const q = searchQuery.toLowerCase().trim();
  const bySearch = (r) => {
    if (!q) return true;
    const name = r.rolename || r.storyname || r.personaname || r.charactername || r.name || r.id || "";
    const hay = [name, r.description || "",
      parseTagsField(r.tags).join(" "), r.owner || ""].join(" ").toLowerCase();
    return q.split(/\s+/).every(w => hay.includes(w));
  };
  let list;
  if (mode === "roles") {
    list = DATA.roles || [];
  } else if (mode === "stories") {
    list = DATA.stories || [];
  } else if (mode === "characters") {
    list = DATA.characters || [];
  } else {
    list = DATA.personas || [];
  }
  list = list.filter(r => byOwner(r) && byInstalled(r) && byRating(r) && byTags(r) && bySearch(r));
  // Characters carry charactername, so the name-based tie-break has to read it
  // too or every character card would sort as an empty name.
  const nameOf = (r) => r.rolename || r.storyname || r.personaname || r.charactername || r.name || r.id || "";
  const byName = (a, b) => String(nameOf(a)).localeCompare(String(nameOf(b)));
  const byStars = (a, b) => (Number(b.quality) || 0) - (Number(a.quality) || 0);
  const byNewestFirst = (a, b) => itemDate(b) - itemDate(a);
  const byOldestFirst = (a, b) => itemDate(a) - itemDate(b);
  if (sortOrder === "stars-oldest") list.sort((a, b) => byStars(a, b) || byOldestFirst(a, b) || byName(a, b));
  else if (sortOrder === "newest") list.sort((a, b) => byNewestFirst(a, b) || byName(a, b));
  else if (sortOrder === "oldest") list.sort((a, b) => byOldestFirst(a, b) || byName(a, b));
  // SFW/Stars/Date, NSFW/Stars/Date, Stars/Newest and Installed only all rank the
  // best rated entries first and break ties with the most recently published.
  else list.sort((a, b) => byStars(a, b) || byNewestFirst(a, b) || byName(a, b));
  return list;
}

function itemToCardArgs(kind, r) {
  const sfw = String(r.image_sfw || "").trim().toLowerCase();
  if (kind === "roles") {
    return { kind, id: String(r.gist_id || r.id || ""), title: r.rolename || r.id, subtitle: r.title, img: r.image_url, desc: r.description, tags: r.tags, quality: r.quality, sfw: sfw || "unchecked", url: r.gist_url };
  } else if (kind === "personas") {
    return { kind, id: String(r.gist_id || r.id || ""), title: r.personaname || r.id, subtitle: r.title, img: r.image_url, desc: r.description, tags: r.tags, quality: r.quality, sfw: sfw || "unchecked", url: r.gist_url };
  } else if (kind === "characters") {
    return { kind, id: String(r.gist_id || r.id || ""), title: r.charactername || r.name || r.id, subtitle: r.title, img: r.image_url, desc: r.description, tags: r.tags, quality: r.quality, sfw: sfw || "unchecked", url: r.gist_url };
  } else {
    return { kind, id: r.id, title: r.storyname || r.id, subtitle: r.title, img: r.image_url, desc: r.description, tags: r.tags, sfw: sfw || "unchecked", url: r.gist_url };
  }
}

function renderPager(el, totalPages) {
  if (!el) return;
  el.innerHTML = "";
  if (totalPages <= 1) { el.hidden = true; return; }
  el.hidden = false;
  const mk = (label, page, opts = {}) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pageBtn" + (opts.active ? " active" : "");
    b.textContent = label;
    b.disabled = !!opts.disabled;
    if (opts.title) b.title = opts.title;
    b.onclick = () => { 
      currentPage = page; 
      render(); 
      window.scrollTo({ top: 0, behavior: "smooth" }); 
      updateUrl(true); // replaceState for page changes
    };
    return b;
  };
  el.appendChild(mk("‹ Prev", Math.max(1, currentPage - 1), { disabled: currentPage <= 1, title: "Previous page" }));
  // compact page numbers with window around current
  const pages = [];
  for (let p = 1; p <= totalPages; p++) {
    if (p === 1 || p === totalPages || Math.abs(p - currentPage) <= 2) pages.push(p);
    else if (pages[pages.length - 1] !== "…") pages.push("…");
  }
  pages.forEach(p => {
    if (p === "…") {
      const s = document.createElement("span");
      s.className = "pageGap";
      s.textContent = "…";
      el.appendChild(s);
    } else {
      el.appendChild(mk(String(p), p, { active: p === currentPage, title: "Page " + p }));
    }
  });
  el.appendChild(mk("Next ›", Math.min(totalPages, currentPage + 1), { disabled: currentPage >= totalPages, title: "Next page" }));
  const info = document.createElement("span");
  info.className = "pageInfo";
  info.textContent = `Page ${currentPage} of ${totalPages}`;
  el.appendChild(info);
}

function render() {
  grid.innerHTML = "";
  const items = filteredItems();
  const totalPages = Math.max(1, Math.ceil(items.length / PAGE_SIZE));
  if (currentPage > totalPages) currentPage = totalPages;
  if (currentPage < 1) currentPage = 1;
  const start = (currentPage - 1) * PAGE_SIZE;
  items.slice(start, start + PAGE_SIZE).forEach(r => {
    grid.appendChild(card(itemToCardArgs(mode, r)));
  });
  if (!grid.children.length) {
    if (sortOrder === "installed") grid.innerHTML = "<p>No installed roles match the current filters.</p>";
    else if (sortOrder === "sfw-stars-date" || sortOrder === "nsfw-stars-date") {
      grid.innerHTML = "<p>No results. Pick another sort option to include every card.</p>";
    } else grid.innerHTML = "<p>No results.</p>";
  }
  if (resultCount) resultCount.textContent = `${items.length} result${items.length === 1 ? "" : "s"}`;
  renderPager(document.getElementById("pagerTop"), totalPages);
  renderPager(document.getElementById("pagerBottom"), totalPages);
}

function renderContribs() {
  contribList.innerHTML = "";
  const counts = {};
  [...(DATA.roles || []), ...(DATA.stories || []), ...(DATA.personas || []), ...(DATA.characters || [])].forEach(r => {
    const o = r.owner || "Unknown";
    counts[o] = counts[o] || { roles: 0, stories: 0, personas: 0, characters: 0 };
    if ((DATA.roles || []).includes(r)) counts[o].roles++;
    else if ((DATA.stories || []).includes(r)) counts[o].stories++;
    else if ((DATA.characters || []).includes(r)) counts[o].characters++;
    else counts[o].personas++;
  });
  const mkRow = (owner, roles, stories, personas, characters) => {
    const wrap = document.createElement("div");
    wrap.className = "contrib" + (activeContrib === owner ? " active" : "");
    const nameBtn = document.createElement("button");
    nameBtn.className = "contribName";
    nameBtn.textContent = owner === "all" ? "All contributors" : owner;
    nameBtn.onclick = () => { activeContrib = owner; selectNewestSort(); currentPage = 1; renderContribs(); render(); updateUrl(true); };
    wrap.appendChild(nameBtn);
    const sub = document.createElement("div");
    sub.className = "contribLinks";
    const rBtn = document.createElement("button");
    rBtn.className = "linklike";
    rBtn.textContent = `Roles (${owner === "all" ? (DATA.roles || []).length : roles})`;
    rBtn.onclick = () => { activeContrib = owner; setMode("roles"); };
    const sBtn = document.createElement("button");
    sBtn.className = "linklike";
    sBtn.textContent = `Stories (${owner === "all" ? (DATA.stories || []).length : stories})`;
    sBtn.onclick = () => { activeContrib = owner; setMode("stories"); };
    const pBtn = document.createElement("button");
    pBtn.className = "linklike";
    pBtn.textContent = `Personas (${owner === "all" ? (DATA.personas || []).length : personas})`;
    pBtn.onclick = () => { activeContrib = owner; setMode("personas"); };
    const cBtn = document.createElement("button");
    cBtn.className = "linklike";
    cBtn.textContent = `Characters (${owner === "all" ? (DATA.characters || []).length : characters})`;
    cBtn.onclick = () => { activeContrib = owner; setMode("characters"); };
    sub.append(rBtn, document.createTextNode(" · "), sBtn, document.createTextNode(" · "), pBtn,
      document.createTextNode(" · "), cBtn);
    wrap.appendChild(sub);
    contribList.appendChild(wrap);
  };
  mkRow("all");
  Object.keys(counts).sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()))
    .forEach(o => mkRow(o, counts[o].roles, counts[o].stories, counts[o].personas, counts[o].characters));
}

function setMode(m) {
  mode = m;
  selectNewestSort();
  currentPage = 1;
  syncSortOptions();
  tabRoles.classList.toggle("active", m === "roles");
  tabStories.classList.toggle("active", m === "stories");
  tabPersonas.classList.toggle("active", m === "personas");
  tabCharacters.classList.toggle("active", m === "characters");
  renderContribs();
  renderTagUI();
  render();
  // Use pushState for type changes so back button navigates between types
  updateUrl(false);
}

function allTags() {
  const set = new Map();
  [...(DATA.roles || []), ...(DATA.stories || []), ...(DATA.personas || []), ...(DATA.characters || [])].forEach(r => {
    parseTagsField(r.tags).forEach(t => set.set(t, (set.get(t) || 0) + 1));
  });
  return [...set.entries()].sort((a, b) => (b[1] - a[1]) || a[0].toLowerCase().localeCompare(b[0].toLowerCase()));
}

function toggleTag(t) {
  selectNewestSort();
  const i = activeTags.indexOf(t);
  if (i >= 0) activeTags.splice(i, 1);
  else activeTags.push(t);
  currentPage = 1;
  renderTagUI();
  render();
  updateUrl(true);
}

function renderTagUI() {
  tagOptions.innerHTML = "";
  const avail = allTags().filter(([t]) => !activeTags.includes(t));
  if (!avail.length) {
    tagOptions.innerHTML = allTags().length ? "<div class='tagOptEmpty'>All tags selected</div>" : "<div class='tagOptEmpty'>No tags yet — run scan_gists.py</div>";
  } else {
    avail.forEach(([t, n]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "tagOpt";
      b.textContent = `${t} (${n})`;
      b.onclick = () => toggleTag(t);
      tagOptions.appendChild(b);
    });
  }
  tagActive.innerHTML = "";
  activeTags.forEach(t => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "pill on";
    b.textContent = t + " ✕";
    b.title = "Remove filter";
    b.onclick = () => toggleTag(t);
    tagActive.appendChild(b);
  });
  if (activeTags.length) {
    const c = document.createElement("button");
    c.type = "button";
    c.className = "linklike";
    c.textContent = "Clear tags";
    c.onclick = () => { activeTags = []; selectNewestSort(); currentPage = 1; renderTagUI(); render(); updateUrl(true); };
    tagActive.appendChild(c);
  }
}

if (searchInput) searchInput.oninput = () => { searchQuery = searchInput.value || ""; selectNewestSort(); currentPage = 1; render(); debouncedUpdateSearch(); };
if (sortSel) sortSel.onchange = () => { sortOrder = sortSel.value; currentPage = 1; render(); updateUrl(true); };

load();