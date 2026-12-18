let DATA = { stories: [], characters: [] };
let mode = "characters";
// Storage source: "curated" (pack owners in tiers.curated_users), "community"
// (every other published pack) or "local" (characters saved on this computer).
let source = "curated";
let LOCAL = { roles: [], personas: [], stories: [] };
let activeContrib = "all";
let activeTags = [];
const PAGE_SIZE = 20; // 5 rows x 4 cols
let currentPage = 1;
// Installed items are keyed by install target ("role:<gist>:<name>" /
// "persona:<gist>:<name>") because one creator pack holds many characters in a
// single gist: the gist id alone would mark every sibling card as installed, and
// a character installed as both a role and a persona would be indistinguishable.
// Records without a filename fall back to the gist-level key.
let installedSet = new Set();
function installedKey(kind, gistId, record) {
  const id = String(gistId || "");
  const name = String(record || "");
  return name ? `${kind}:${id}:${name}` : `${kind}:${id}`;
}
function isInstalledAs(kind, gistId, record) {
  const id = String(gistId || "");
  const name = String(record || "");
  if (name) return installedSet.has(installedKey(kind, id, name));
  // A record without a filename cannot be told apart from its siblings, so any
  // install from that gist counts (legacy payloads only).
  const prefix = `${kind}:${id}:`;
  for (const key of installedSet) {
    if (key.startsWith(prefix)) return true;
  }
  return installedSet.has(installedKey(kind, id));
}
const staticBrowser = new URLSearchParams(window.location.search).get("static") === "1";
const storeGistId = "4f4cde4c3ff29da02a89a613e039f900";
// The store record is the scan index the chatDB scanner publishes
// (chatDB/scan_data.py). /browser and this page only ever read it - publishing
// is the scanner's job, so nothing here writes the gist.
const storeDbFileName = "scan_data.json";
// The scanner publishes the index as two disjoint halves in the same gist.
const storeCommunityDbFileName = "scan_data_community.json";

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
  SOURCE: 'source',
  STATIC: 'static'
};

// Valid storage sources (the URL may only name these).
const SOURCES = ["curated", "community", "local"];

const TYPE_MAP = {
  'story': 'stories',
  'character': 'characters',
  'stories': 'stories',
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
    source: params.get(URL_PARAMS.SOURCE),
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

  // Apply storage source
  if (params.source && SOURCES.includes(params.source)) {
    source = params.source;
  }
  
  // Static browser flag is handled separately (const)
  // staticBrowser = params.static;
}

function buildUrlParams() {
  const params = new URLSearchParams();
  
  // Type - only add if not default (characters)
  const reverseTypeMap = { stories: 'story', characters: 'character' };
  if (mode !== 'characters') {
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

  // Storage source - only add if not the default (curated)
  if (source !== "curated") {
    params.set(URL_PARAMS.SOURCE, source);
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

// The store record is the scan index published by the chatDB scanner:
//
//   characters / stories: "<creator gist>:<record file>" -> record
//   gists:                "<creator gist>" -> {owner, scan metadata}
//   tag_rank:             optional tag -> section rank map
//
// The scanner does not export tag_rank yet, so the server defaults it to {}
// and the pills fall back to the rating section plus their original order.
//
// Records are flattened into the arrays the grid renders, and every card keeps
// its `filename` so install/uninstall can name the exact record of a creator
// pack. An array-shaped payload is accepted too, so a cached or older response
// keeps working.
const RECORD_NAME_PREFIX = /^(Character|Story)_/;

function storeRecords(value) {
  if (Array.isArray(value)) return value;
  if (value && typeof value === "object") return Object.values(value);
  return [];
}

// Installed names are the sanitized record slug ("Character_Julie-Sinclair.md"
// -> "Julie-Sinclair"), mirroring _sanitize_role_name in system/web_server.py so
// /api/installed names and card names compare equal.
function installName(value) {
  let name = String(value || "").trim().replace(/ /g, "_");
  name = name.replace(/[^A-Za-z0-9_-]/g, "");
  name = name.replace(/[_-]{2,}/g, "_");
  return name.replace(/^[_-]+|[_-]+$/g, "").slice(0, 80) || "role";
}

function recordInstallName(filename) {
  const name = String(filename || "").trim();
  if (!name) return "";
  return installName(name.replace(/\.[^.]+$/, "").replace(RECORD_NAME_PREFIX, ""));
}

function storeRecordName(record, filename) {
  return String(
    record.name || record.charactername || record.storyname
    || String(filename || "").replace(/\.[^.]+$/, "").replace(RECORD_NAME_PREFIX, "")
    || ""
  );
}

function normalizeStoreRecords(kind, value, payloadTier) {
  return storeRecords(value)
    .filter(record => record && typeof record === "object")
    .map(record => {
      const filename = String(record.filename || "").trim();
      const gistId = String(record.gist_id || record.id || "").trim();
      const item = {
        gist_id: gistId,
        id: gistId,
        filename,
        // Storage tier of the record's pack: curated or community.
        tier: String(record.tier || payloadTier || "curated").trim().toLowerCase(),
        owner: String(record.owner || ""),
        tags: parseTagsField(record.tags),
        quality: record.quality,
        // Only trust an explicit thumbnail check; otherwise an adult rating tag
        // blurs the image and an untagged record shows it (see itemToCardArgs).
        image_sfw: record.image_sfw,
        image_url: record.thumb || record.image_url || "",
        description: record.summary || record.description || record.premise || "",
        published_at: record.published_at || "",
        first_seen: record.first_seen || "",
        last_changed: record.last_changed || "",
        // scan_data.json exports no occupation, but every record it indexes
        // keeps its "Occupation:" profile line in the markdown, so the card
        // reads it from that file once (see loadOccupation).
        occupation: String(record.occupation || "").trim(),
        raw_url: String(record.raw_url || "").trim(),
        gist_url: record.url || record.gist_url
          || (gistId ? `https://gist.github.com/${gistId}` : "")
      };
      if (kind === "characters") item.charactername = storeRecordName(record, filename);
      else item.storyname = storeRecordName(record, filename);
      return item;
    });
}

function normalizeStoreData(payload, payloadTier) {
  const data = payload && typeof payload === "object" ? payload : {};
  return {
    stories: normalizeStoreRecords("stories", data.stories, payloadTier),
    characters: normalizeStoreRecords("characters", data.characters, payloadTier),
    tag_rank: data.tag_rank && typeof data.tag_rank === "object" ? data.tag_rank : {}
  };
}

// Merge store halves (curated + community) into one DATA object. Records keep
// their own `tier` so the source switcher can show one at a time.
function mergeStoreData(parts) {
  const merged = { stories: [], characters: [], tag_rank: {} };
  parts.forEach(part => {
    merged.stories.push(...(part.stories || []));
    merged.characters.push(...(part.characters || []));
    Object.assign(merged.tag_rank, part.tag_rank || {});
  });
  return merged;
}

async function parseStoreResponse(res, label) {
  const text = await res.text();
  try {
    return JSON.parse(text);
  } catch (e) {
    throw new Error("invalid JSON in " + label);
  }
}

// /api/store answers 502 whenever the server itself could not reach GitHub
// (rate limit, DNS/TLS failure, timeout) and puts the real cause in the JSON
// body: {"error": "Could not load store data: ..."}. Read that instead of
// reporting a bare status code, so the grid shows why the store is empty.
// A 502 from a reverse proxy has an HTML body, which leaves the generic hint.
async function storeFailureReason(res) {
  const status = "HTTP " + res.status + " loading /api/store";
  let detail = "";
  try {
    const body = await res.json();
    detail = String((body && (body.error || body.message)) || "").trim();
  } catch (_) {
    detail = "";
  }
  // The message built here already opens with "Could not load store data: ".
  detail = detail.replace(/^Could not load store data:\s*/i, "").replace(/\.\s*$/, "");
  if (!detail) {
    return "Could not load store data: " + status +
      ". Ensure the backend is running and /api/store is accessible.";
  }
  return "Could not load store data: " + status + ": " + detail + ".";
}

const grid = document.getElementById("grid");
const tpl = document.getElementById("cardTpl");
const tabStories = document.getElementById("tabStories");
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
const srcCuratedButton = document.getElementById("srcCurated");
const srcCommunityButton = document.getElementById("srcCommunity");
const srcLocalButton = document.getElementById("srcLocal");

// Local characters come from /api/character_gen/local: only the Name!local
// roles, personas and stories (installed copies of published records are not
// local). They are fetched once and refreshed after a delete.
async function loadLocalData() {
  try {
    const res = await fetch("/api/character_gen/local", { cache: "no-store" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const json = await res.json();
    LOCAL = {
      roles: Array.isArray(json.roles) ? json.roles : [],
      personas: Array.isArray(json.personas) ? json.personas : [],
      stories: Array.isArray(json.stories) ? json.stories : []
    };
  } catch (e) {
    LOCAL = { roles: [], personas: [], stories: [], error: String(e && e.message || e) };
  }
}

// One local role/persona as a card record (mirrors the store record shape).
// Every entry is a Name!local file, so it is simply local.
function localCharacterItem(kind, entry) {
  return {
    gist_id: "",
    id: "",
    filename: entry.file || "",
    tier: "local",
    owner: "Local",
    tags: [kind],
    image_url: "",
    description: kind === "persona" ? "Local persona" : "Local role",
    charactername: entry.name || entry.stem,
    localKind: kind,
    localStem: entry.stem,
    quality: undefined
  };
}

function localCharacterItems() {
  return [
    ...(LOCAL.roles || []).map(entry => localCharacterItem("role", entry)),
    ...(LOCAL.personas || []).map(entry => localCharacterItem("persona", entry))
  ];
}

function localStoryItems() {
  return (LOCAL.stories || []).map(entry => ({
    gist_id: "",
    id: "",
    filename: "",
    tier: "local",
    owner: "Local",
    tags: ["story"],
    image_url: "",
    description: "Local story folder",
    storyname: entry.name || entry.stem,
    localStem: entry.stem,
    quality: undefined
  }));
}

// Records shown for one mode in the active source.
function itemsForMode(kind, src) {
  if (src === "local") return kind === "stories" ? localStoryItems() : localCharacterItems();
  const list = kind === "stories" ? DATA.stories : DATA.characters;
  return (list || []).filter(r => String(r.tier || "curated").toLowerCase() === src);
}

function syncSourceUI() {
  [["curated", srcCuratedButton], ["community", srcCommunityButton], ["local", srcLocalButton]]
    .forEach(([name, button]) => {
      if (!button) return;
      button.classList.toggle("active", source === name);
      button.setAttribute("aria-pressed", String(source === name));
    });
}

async function setSource(next) {
  if (!SOURCES.includes(next) || next === source) return;
  if (next === "local" && staticBrowser) return;
  source = next;
  activeContrib = "all";
  activeTags = [];
  currentPage = 1;
  if (source === "local") await loadLocalData();
  selectNewestSort();
  syncSourceUI();
  syncSortOptions();
  renderContribs();
  renderTagUI();
  render();
  updateUrl(false);
}

if (srcCuratedButton) srcCuratedButton.onclick = () => setSource("curated");
if (srcCommunityButton) srcCommunityButton.onclick = () => setSource("community");
if (srcLocalButton) srcLocalButton.onclick = () => setSource("local");

// Local card actions: move the character's files into the local-deletes backup
// folder. Editing happens in the Character Generator's Edit a Character
// dropdown, not here.
async function deleteLocalCharacter(kind, stem, label) {
  const message = `Delete local ${kind} "${label}"?\n\n` +
    "Its files are moved to chats/backups/local_deletes/ — nothing is destroyed.";
  if (!window.confirm(message)) return false;
  try {
    const res = await fetch("/api/local_delete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ kind, stem })
    });
    if (!res.ok) {
      const data = await res.json().catch(() => ({}));
      alert("Delete failed: " + (data.error || ("HTTP " + res.status)));
      return false;
    }
    await loadLocalData();
    renderContribs();
    render();
    return true;
  } catch (e) {
    alert("Delete error: " + e);
    return false;
  }
}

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
      const files = gist.files || {};
      // Both index halves live in the store gist: curated + community.
      const halves = [
        [storeDbFileName, "curated"],
        [storeCommunityDbFileName, "community"]
      ];
      const parts = [];
      for (const [name, tier] of halves) {
        if (!files[name] || !files[name].raw_url) continue;
        const storeResponse = await fetch(files[name].raw_url, { cache: "no-store" });
        if (!storeResponse.ok) throw new Error("HTTP " + storeResponse.status + " loading " + name);
        parts.push(normalizeStoreData(await parseStoreResponse(storeResponse, name), tier));
      }
      if (!parts.length) throw new Error("The store record does not contain " + storeDbFileName);
      DATA = mergeStoreData(parts);
    } else {
      const res = await fetch("/api/store", { cache: "no-store" });
      if (!res.ok) {
        grid.textContent = await storeFailureReason(res);
        return;
      }
      DATA = normalizeStoreData(await parseStoreResponse(res, "/api/store"));
    }
  } catch (e) {
    grid.textContent = staticBrowser
      ? "Could not load store data: " + e.message + ". Check that GitHub Gist is reachable and allows browser requests."
      : "Could not load store data: " + e.message +
        ". Ensure the backend is running and /api/store is accessible.";
    return;
  }
  if (!staticBrowser) await refreshInstalled();
  if (staticBrowser && srcLocalButton) {
    // No backend on a static host: local characters cannot be listed.
    srcLocalButton.disabled = true;
    srcLocalButton.title = "Local characters need the local app";
    if (source === "local") source = "curated";
  }
  if (source === "local" && !staticBrowser) await loadLocalData();
  syncSourceUI();
  syncSortOptions();
  renderContribs();
  renderTagUI();
  render();
  
  // Set up popstate handler AFTER initial render
  window.onpopstate = () => {
    const params = getUrlParams();
    applyUrlParams(params);
    syncSourceUI();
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
      // A character record can be installed into either target under the same
      // name, so the key carries the target as well as gist and record name.
      installedSet = new Set(
        (json.installed || [])
          .filter(x => x.kind === "role" || x.kind === "persona")
          .map(x => installedKey(x.kind, x.gist_id, x.name))
          .filter(k => !k.endsWith(":"))
      );
    }
  } catch (_) {
    // ignore – keep existing set
  }
}

// Character cards can be installed as either a role or persona; stories cannot.
function syncSortOptions() {
  if (!sortSel) return;
  const opt = [...sortSel.options].find(o => o.value === "installed");
  if (!opt) return;
  const isCharacters = mode === "characters" && !staticBrowser && source !== "local";
  if (!isCharacters && sortOrder === "installed") {
    sortOrder = DEFAULT_SORT;
    sortSel.value = DEFAULT_SORT;
  }
  opt.hidden = !isCharacters;
  opt.disabled = !isCharacters;
}

async function installItem(kind, gistId, filename) {
  // The record filename names one character of a creator pack; the server
  // installs exactly that record instead of "whatever the gist holds first".
  const body = { kind, gist_id: gistId };
  if (filename) body.filename = filename;
  try {
    const res = await fetch("/api/store/install", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    });
    if (res.ok) {
      const result = await res.json();
      if (!result.ok) throw new Error(`The server did not confirm the ${kind} installation.`);
      installedSet.add(installedKey(kind, gistId, recordInstallName(filename)));
      if (sortOrder === "installed") render();
      return { ok: true };
    }
    const txt = await res.text();
    return { ok: false, error: txt || `HTTP ${res.status}` };
  } catch (e) {
    return { ok: false, error: String(e) };
  }
}

function installRole(gistId, filename) {
  return installItem("role", gistId, filename);
}

function installPersona(gistId, filename) {
  return installItem("persona", gistId, filename);
}

async function uninstallItem(kind, gistId, filename) {
  const record = recordInstallName(filename);
  const body = { kind, gist_id: gistId };
  if (record) body.name = record;
  try {
    const res = await fetch("/api/store/uninstall", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body)
    });
    if (res.ok) {
      installedSet.delete(installedKey(kind, gistId, record));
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

function uninstallRole(gistId, filename) {
  return uninstallItem("role", gistId, filename);
}

function uninstallPersona(gistId, filename) {
  return uninstallItem("persona", gistId, filename);
}

tabStories.onclick = () => setMode("stories");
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
// tags are the whole rating section of tag_allowed.txt, so they are the only
// tags that can answer "is this SFW or NSFW?". Lowercase for comparison
// against trimmed tags.
const RATING_TAGS = new Set(["sfw", "nsfw", "mature", "18+"]);
const NSFW_RATING_TAGS = new Set(["nsfw", "mature", "18+"]);

// Lead Character tags (section 2 of tag_allowed.txt). The Male/Female menu
// entries read these, lowercased for comparison against trimmed tags.
const MALE_LEAD_TAGS = new Set(["male lead"]);
const FEMALE_LEAD_TAGS = new Set(["female lead"]);

// Sort menu entries that also filter the list. They all rank by stars and
// then date, so render() can tell them apart from the plain orderings when the
// filter leaves nothing to show.
const FILTER_SORT_ORDERS = new Set([
  "sfw-stars-date",
  "nsfw-stars-date",
  "male-stars-date",
  "female-stars-date",
  "sfw-female-stars-date",
  "nsfw-female-stars-date"
]);

function hasAnyTag(r, tags) {
  return parseTagsField(r.tags)
    .some(t => tags.has(String(t).trim().toLowerCase()));
}

// isNsfwTagged reports whether the entry carries an adult rating tag. A card
// tagged both SFW and NSFW counts as NSFW so explicit content can never land in
// the SFW view, and an untagged card counts as SFW so no card disappears from
// both views.
function isNsfwTagged(r) {
  return hasAnyTag(r, NSFW_RATING_TAGS);
}

// Lead character gender comes from the "Male Lead" / "Female Lead" tags the
// Character Generator writes (tag_allowed.txt section 2).
function isMaleLeadTagged(r) {
  return hasAnyTag(r, MALE_LEAD_TAGS);
}

function isFemaleLeadTagged(r) {
  return hasAnyTag(r, FEMALE_LEAD_TAGS);
}

// Static mode has no backend, so the useful action is copying the install
// command. A character installs as a role or as a persona, a story installs
// with a plain `.install <link>`, so each button emits exactly what should be
// pasted into chat.
function staticCopyButton({ target, label, payload, title }) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "copyGistBtn";
  btn.setAttribute("data-copy-target", target);
  btn.setAttribute("aria-label", title);
  btn.title = title;
  const icon = document.createElement("i");
  icon.className = "fa-regular fa-copy";
  icon.setAttribute("aria-hidden", "true");
  const text = document.createElement("span");
  text.className = "copyLabel";
  text.textContent = label;
  btn.append(icon, text);
  let resetTimer;
  btn.onclick = async (e) => {
    e.preventDefault();
    e.stopPropagation();
    const ok = await copyToClipboard(payload || "");
    btn.classList.toggle("copied", ok);
    icon.className = ok ? "fa-solid fa-check" : "fa-regular fa-copy";
    btn.setAttribute("aria-label", ok ? "Copied" : "Copy failed - try again");
    clearTimeout(resetTimer);
    resetTimer = setTimeout(() => {
      btn.classList.remove("copied");
      icon.className = "fa-regular fa-copy";
      btn.setAttribute("aria-label", title);
    }, 1600);
  };
  return btn;
}

// Character occupations are not part of scan_data.json: the profile keeps them
// as an "Occupation: ..." line in the record markdown, and every scan record
// carries that file's raw_url. Resolving one means downloading the record, so
// results (including "this record has none") go into localStorage keyed by the
// raw_url, which pins a gist revision and never changes. Only records that are
// not cached are fetched, and a failed fetch is not cached so a reload retries.
const OCC_CACHE_KEY = "pychat.occupation.v1";
let occCache = null;
let occStorage = null;
try { occStorage = window.localStorage || null; } catch (e) { occStorage = null; }

function occupationCache() {
  if (occCache) return occCache;
  occCache = {};
  if (occStorage) {
    try {
      const parsed = JSON.parse(occStorage.getItem(OCC_CACHE_KEY) || "{}");
      if (parsed && typeof parsed === "object") occCache = parsed;
    } catch (e) { /* unreadable cache: start from empty */ }
  }
  return occCache;
}

function cachedOccupation(rawUrl) {
  const url = String(rawUrl || "").trim();
  if (!url) return "";
  const cache = occupationCache();
  return Object.prototype.hasOwnProperty.call(cache, url) ? String(cache[url] || "") : "";
}

function rememberOccupation(url, value) {
  occupationCache()[url] = value;
  if (!occStorage) return;
  try { occStorage.setItem(OCC_CACHE_KEY, JSON.stringify(occCache)); } catch (e) { /* quota / private mode */ }
}

// Reads the "Occupation: ..." profile line from a character record. Anything
// else (empty or unrelated markdown) resolves to an empty string.
function parseOccupation(markdown) {
  const m = String(markdown || "").match(/^\s*Occupation\s*:\s*(.+?)\s*$/mi);
  return m ? m[1].trim() : "";
}

// One in-flight fetch per record: the same character shown twice (or a quick
// re-render) must not download the same file twice.
const occPending = new Map();
function loadOccupation(rawUrl) {
  const url = String(rawUrl || "").trim();
  if (!url) return Promise.resolve("");
  const cache = occupationCache();
  if (Object.prototype.hasOwnProperty.call(cache, url)) return Promise.resolve(String(cache[url] || ""));
  if (occPending.has(url)) return occPending.get(url);
  const request = fetch(url, { cache: "force-cache" })
    .then(res => (res && res.ok ? res.text() : ""))
    .then(text => {
      const value = parseOccupation(text);
      // A downloaded record with no Occupation line is a valid answer too;
      // an empty body means the request failed, so leave it uncached.
      if (text) rememberOccupation(url, value);
      return value;
    })
    .catch(() => "")
    .then(value => { occPending.delete(url); return value; });
  occPending.set(url, request);
  return request;
}

function card({ kind, id, title, subtitle, img, desc, tags, quality, sfw, url, filename, occupation, raw_url, localKind, localStem }) {
  const el = tpl.content.cloneNode(true);
  const imgEl = el.querySelector("img");
  const link = el.querySelector(".thumbLink");
  const pretty = prettyTitle(title);
  if (img) {
    imgEl.src = img; imgEl.alt = pretty;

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
  // Occupation sits under the name. Only characters have one; the value comes
  // from the scan record when exported, otherwise from the record's own
  // "Occupation:" profile line once it is fetched and cached.
  const occEl = el.querySelector(".occupation");
  if (occEl) {
    const knownOcc = kind === "characters"
      ? String(occupation || "").trim() || cachedOccupation(raw_url)
      : "";
    if (knownOcc) {
      occEl.textContent = knownOcc;
      occEl.title = knownOcc;
      occEl.hidden = false;
    } else if (kind === "characters" && raw_url) {
      loadOccupation(raw_url).then(text => {
        if (!text) return;
        occEl.textContent = text;
        occEl.title = text;
        occEl.hidden = false;
      });
    }
  }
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
    // already links straight to the gist, so the useful action is copying the
    // install command next to the star rating: characters offer role and
    // persona, stories offer the plain link.
    if (staticBrowser) {
      const gistUrl = String(url || "").trim();
      if (kind === "characters") {
        starsRow.append(
          staticCopyButton({
            target: "role",
            label: "Role",
            payload: gistUrl ? `role ${gistUrl}` : "",
            title: "Copy the role install command"
          }),
          staticCopyButton({
            target: "persona",
            label: "Persona",
            payload: gistUrl ? `persona ${gistUrl}` : "",
            title: "Copy the persona install command"
          })
        );
      } else {
        starsRow.append(staticCopyButton({
          target: "story",
          label: "Link",
          payload: gistUrl,
          title: "Copy the story install link"
        }));
      }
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
    const isNsfwTag = NSFW_RATING_TAGS.has(String(t).trim().toLowerCase());
    b.className = "pill" + (isNsfwTag ? " nsfw" : "") + (activeTags.includes(t) ? " on" : "");
    b.textContent = t;
    b.title = "Filter by " + t;
    b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); toggleTag(t); };
    tagBox.appendChild(b);
  });
  // Open the published gist directly: this app has no /detail page, so the
  // store URL is both the detail view and the install source. A local card has
  // no gist behind it, so its thumbnail is not a link: editing happens in the
  // Character Generator's Edit a Character dropdown, not in the Browser.
  if (localKind) {
    link.removeAttribute("href");
    link.removeAttribute("target");
  } else {
    link.href = url || (staticBrowser ? "#" : "/browser");
    link.target = "_blank";
  }

  // A character is published once but can be installed as either target.
  const installTargets = kind === "characters" ? ["role", "persona"] : [];
  if (localKind && !staticBrowser) {
    // Local cards have no install targets: they already live on this computer.
    // Delete (move the files to chats/backups/local_deletes/) is the only
    // action; there is no edit UI here.
    [".installBtnRole", ".installBtnPersona", ".uninstallBtnRole", ".uninstallBtnPersona"]
      .forEach(sel => {
        const b = el.querySelector(sel);
        if (b) b.hidden = true;
      });
    const status = el.querySelector(".installStatus");
    if (status) status.hidden = true;
    const actions = el.querySelector(".card-actions");
    if (actions) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "uninstallBtn";
      delBtn.textContent = "Delete";
      delBtn.title = "Move this character's files to chats/backups/local_deletes/";
      delBtn.onclick = async (e) => {
        e.preventDefault();
        delBtn.disabled = true;
        const ok = await deleteLocalCharacter(localKind, localStem, title);
        if (!ok) delBtn.disabled = false;
      };
      actions.append(delBtn);
    }
  } else if (installTargets.length && !staticBrowser) {
    const installId = String(id || "");
    // The record names this card's character inside its creator pack; the
    // server installs that record, so siblings of the same gist stay untouched.
    const record = recordInstallName(filename);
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
      const installedTargets = installTargets.filter(t => isInstalledAs(t, installId, record));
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
        const result = t === "persona"
          ? await installPersona(installId, filename)
          : await installRole(installId, filename);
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
        const ok = t === "persona"
          ? await uninstallPersona(installId, filename)
          : await uninstallRole(installId, filename);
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
  // Scan records carry published_at; gist_created_at/first_seen/last_changed
  // keep older payloads (and their "newest" ordering) working.
  return Date.parse(
    r.gist_created_at || r.published_at || r.first_seen || r.last_changed || 0
  ) || 0;
}

// The SFW/NSFW/Male/Female menu entries read the content rating and lead
// character tags (see isNsfwTagged / isMaleLeadTagged / isFemaleLeadTagged).
// Male and Female include both ratings; the SFW/NSFW Female entries also
// filter by the content rating tag. The thumbnail check (image_sfw) is
// unrelated to this filter; it only decides whether a card's image is blurred.
function filteredItems() {
  const byOwner = (r) => activeContrib === "all" || (r.owner || "Unknown") === activeContrib;
  const byInstalled = (r) => sortOrder !== "installed"
    || isInstalledAs("role", r.gist_id || r.id, recordInstallName(r.filename))
    || (mode === "characters"
        && isInstalledAs("persona", r.gist_id || r.id, recordInstallName(r.filename)));
  const bySortFilter = (r) => {
    if (sortOrder === "sfw-stars-date") return !isNsfwTagged(r);
    if (sortOrder === "nsfw-stars-date") return isNsfwTagged(r);
    if (sortOrder === "male-stars-date") return isMaleLeadTagged(r);
    if (sortOrder === "female-stars-date") return isFemaleLeadTagged(r);
    if (sortOrder === "sfw-female-stars-date") return isFemaleLeadTagged(r) && !isNsfwTagged(r);
    if (sortOrder === "nsfw-female-stars-date") return isFemaleLeadTagged(r) && isNsfwTagged(r);
    return true;
  };
  const byTags = (r) => { const ts = parseTagsField(r.tags); return activeTags.every(t => ts.includes(t)); };
  const q = searchQuery.toLowerCase().trim();
  const bySearch = (r) => {
    if (!q) return true;
    const name = r.charactername || r.storyname || r.name || r.id || "";
    const hay = [name, r.description || "",
      parseTagsField(r.tags).join(" "), r.owner || ""].join(" ").toLowerCase();
    return q.split(/\s+/).every(w => hay.includes(w));
  };
  let list = itemsForMode(mode, source);
  list = list.filter(r => byOwner(r) && byInstalled(r) && bySortFilter(r) && byTags(r) && bySearch(r));
  // Characters carry charactername, so the name-based tie-break has to read it
  // too or every character card would sort as an empty name.
  const nameOf = (r) => r.charactername || r.storyname || r.name || r.id || "";
  const byName = (a, b) => String(nameOf(a)).localeCompare(String(nameOf(b)));
  const byStars = (a, b) => (Number(b.quality) || 0) - (Number(a.quality) || 0);
  const byNewestFirst = (a, b) => itemDate(b) - itemDate(a);
  const byOldestFirst = (a, b) => itemDate(a) - itemDate(b);
  if (sortOrder === "stars-oldest") list.sort((a, b) => byStars(a, b) || byOldestFirst(a, b) || byName(a, b));
  else if (sortOrder === "newest") list.sort((a, b) => byNewestFirst(a, b) || byName(a, b));
  else if (sortOrder === "oldest") list.sort((a, b) => byOldestFirst(a, b) || byName(a, b));
  // The filtering sort options (SFW/NSFW/Male/Female), Stars/Newest and
  // Installed only all rank the best rated entries first and break ties with
  // the most recently published.
  else list.sort((a, b) => byStars(a, b) || byNewestFirst(a, b) || byName(a, b));
  return list;
}

// Scan records carry no thumbnail check, so the rating tags decide the blur: an
// adult rating tag blurs the image, plain SFW/untagged records show it. An
// explicit image_sfw (older payloads) always wins.
function storeSfw(r) {
  const explicit = String(r.image_sfw || "").trim().toLowerCase();
  if (explicit) return explicit;
  return isNsfwTagged(r) ? "unchecked" : "safe";
}

function itemToCardArgs(kind, r) {
  const sfw = storeSfw(r);
  const local = { localKind: r.localKind || "", localStem: r.localStem || "" };
  if (kind === "characters") {
    return { kind, id: String(r.gist_id || r.id || ""), filename: r.filename, title: r.charactername || r.name || r.id, subtitle: r.title, img: r.image_url, desc: r.description, tags: r.tags, quality: r.quality, sfw, occupation: r.occupation, raw_url: r.raw_url, url: r.gist_url, ...local };
  } else {
    return { kind, id: r.id, filename: r.filename, title: r.storyname || r.id, subtitle: r.title, img: r.image_url, desc: r.description, tags: r.tags, sfw, url: r.gist_url, ...local };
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
    if (sortOrder === "installed") grid.innerHTML = "<p>No installed characters match the current filters.</p>";
    else if (source === "local" && LOCAL.error) grid.innerHTML = "<p>Could not list local characters: " + LOCAL.error + "</p>";
    else if (source === "local") grid.innerHTML = "<p>No local characters. Save one from the Character Generator.</p>";
    else if (FILTER_SORT_ORDERS.has(sortOrder)) {
      grid.innerHTML = "<p>No results. Pick another sort option to include every card.</p>";
    } else grid.innerHTML = "<p>No results.</p>";
  }
  if (resultCount) resultCount.textContent = `${items.length} result${items.length === 1 ? "" : "s"}`;
  renderPager(document.getElementById("pagerTop"), totalPages);
  renderPager(document.getElementById("pagerBottom"), totalPages);
}

function renderContribs() {
  contribList.innerHTML = "";
  const stories = itemsForMode("stories", source);
  const characters = itemsForMode("characters", source);
  const counts = {};
  const bump = (list, field) => list.forEach(r => {
    const o = r.owner || "Unknown";
    counts[o] = counts[o] || { stories: 0, characters: 0 };
    counts[o][field]++;
  });
  bump(stories, "stories");
  bump(characters, "characters");
  const mkRow = (owner, storyCount, characterCount) => {
    const wrap = document.createElement("div");
    wrap.className = "contrib" + (activeContrib === owner ? " active" : "");
    const nameBtn = document.createElement("button");
    nameBtn.className = "contribName";
    nameBtn.textContent = owner === "all" ? "All contributors" : owner;
    nameBtn.onclick = () => { activeContrib = owner; selectNewestSort(); currentPage = 1; renderContribs(); render(); updateUrl(true); };
    wrap.appendChild(nameBtn);
    const sub = document.createElement("div");
    sub.className = "contribLinks";
    const sBtn = document.createElement("button");
    sBtn.className = "linklike";
    sBtn.textContent = `Stories (${owner === "all" ? stories.length : storyCount})`;
    sBtn.onclick = () => { activeContrib = owner; setMode("stories"); };
    const cBtn = document.createElement("button");
    cBtn.className = "linklike";
    cBtn.textContent = `Characters (${owner === "all" ? characters.length : characterCount})`;
    cBtn.onclick = () => { activeContrib = owner; setMode("characters"); };
    sub.append(sBtn, document.createTextNode(" · "), cBtn);
    wrap.appendChild(sub);
    contribList.appendChild(wrap);
  };
  mkRow("all", stories.length, characters.length);
  Object.keys(counts).sort((a, b) => a.toLowerCase().localeCompare(b.toLowerCase()))
    .forEach(o => mkRow(o, counts[o].stories, counts[o].characters));
}

function setMode(m) {
  mode = m;
  selectNewestSort();
  currentPage = 1;
  syncSortOptions();
  tabStories.classList.toggle("active", m === "stories");
  tabCharacters.classList.toggle("active", m === "characters");
  renderContribs();
  renderTagUI();
  render();
  // Use pushState for type changes so back button navigates between types
  updateUrl(false);
}

function allTags() {
  const set = new Map();
  [...itemsForMode("stories", source), ...itemsForMode("characters", source)].forEach(r => {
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