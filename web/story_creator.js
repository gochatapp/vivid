/* story_creator.js - Story Creator for Character.XI.
 *
 * Builds a story in the browser and publishes it into the creator's pack gist
 * (see system/creator_pack.py): one Story_<Slug>.md record with a frontmatter
 * block, one Character_<Slug>.md record per cast member, and the
 * ROLEPLAYCREATORPACKDATA.md manifest. Nothing is kept in localStorage: the page
 * holds the story in memory, the backend uploads new images to ImgBB and adds
 * the records to the pack. Records are immutable -- publishing the same name
 * again adds a _2 file instead of overwriting the first one. */

"use strict";

const SC_IMG_SIZE = 450;
const SC_API = {
  save: "/api/creator_pack/story",
  gist: "/api/creator_pack/story",
  install: "/api/creator_pack/story/install",
  enhance: "/api/ai/enhance"
};

const sc$ = id => document.getElementById(id);

const scEl = {
  storyName: sc$("storyName"),
  storyDesc: sc$("storyDesc"),
  storyTags: sc$("storyTags"),
  llmServer: sc$("scLlmServer"),
  llmModel: sc$("scLlmModel"),
  llmFilter: sc$("scLlmModelFilter"),
  llmFilterCount: sc$("scLlmFilterCount"),
  storyImgPreview: sc$("storyImgPreview"),
  storyImgMeta: sc$("storyImgMeta"),
  gistBadge: sc$("gistBadge"),
  gistLink: sc$("gistLink"),
  enhanceStoryBtn: sc$("enhanceStoryBtn"),
  undoEnhanceBtn: sc$("undoEnhanceBtn"),
  charSel: sc$("charSel"),
  charName: sc$("charName"),
  charDesc: sc$("charDesc"),
  charImgPreview: sc$("charImgPreview"),
  charImgMeta: sc$("charImgMeta"),
  charList: sc$("charList"),
  charImagePrompt: sc$("charImagePrompt"),
  copyCharPromptBtn: sc$("copyCharPromptBtn"),
  addCharBtn: sc$("addCharBtn"),
  removeCharBtn: sc$("removeCharBtn"),
  enhanceCharBtn: sc$("enhanceCharBtn"),
  elemSel: sc$("elemSel"),
  elemName: sc$("elemName"),
  elemDesc: sc$("elemDesc"),
  elemImgPreview: sc$("elemImgPreview"),
  elemImgMeta: sc$("elemImgMeta"),
  elemList: sc$("elemList"),
  elemImagePrompt: sc$("elemImagePrompt"),
  copyElemPromptBtn: sc$("copyElemPromptBtn"),
  addElemBtn: sc$("addElemBtn"),
  removeElemBtn: sc$("removeElemBtn"),
  enhanceElemBtn: sc$("enhanceElemBtn"),
  imageTargetSel: sc$("imageTargetSel"),
  assignImgPreview: sc$("assignImgPreview"),
  assignImgMeta: sc$("assignImgMeta"),
  assignImageUpload: sc$("assignImageUpload"),
  uploadAssignImageBtn: sc$("uploadAssignImageBtn"),
  clearAssignImageBtn: sc$("clearAssignImageBtn"),
  applyImageBtn: sc$("applyImageBtn"),
  gistInput: sc$("gistInput"),
  loadGistBtn: sc$("loadGistBtn"),
  saveStoryBtn: sc$("saveStoryBtn"),
  installStoryBtn: sc$("installStoryBtn"),
  clearBtn: sc$("clearBtn"),
  makerMsg: sc$("makerMsg")
};

/* The story being edited. Characters/elements have no ids: the selects use the
 * array index, which is enough for a form that is published as a whole.
 * ``storyFile`` is the published Story_<Slug>.md name, so Load/Install can pick
 * this record out of the creator gist instead of guessing. */
const scStory = {
  gistId: "",
  gistUrl: "",
  storyFile: "",
  name: "",
  description: "",
  tags: "",
  image: { url: "", meta: "" },
  characters: [],
  storyElements: []
};

let scEditChar = -1;
let scEditElem = -1;
let scAssign = { url: "", meta: "" };
let scUndoSnapshot = null;
let scBusy = false;
let SC_PROMPTS = {};

/* Shared LLM server and model picker. */
const SC_LLM_STORE = "storyCreatorLlm";
const SC_LLM_FALLBACK = [{ name: "main-162", url: "http://192.168.1.162:8080",
                           model: "supergemma4-26b-uncensored-fast-v2-Q4_K_M" }];
let scLlmServers = [];
let scLlmModels = [];
let scLlmAllModels = [];
let scLlmLive = false;

/* ================= messaging / previews ================= */
function scMessage(text, cls) {
  if (!scEl.makerMsg) return;
  scEl.makerMsg.textContent = text || "";
  scEl.makerMsg.className = cls || "";
}

function scNormalizeImage(image) {
  if (!image) return { url: "", meta: "" };
  if (typeof image === "string") return { url: image, meta: "" };
  return {
    url: image.url || image.data_url || "",
    meta: image.meta || ""
  };
}

function scShowImage(imgEl, metaEl, image) {
  const normal = scNormalizeImage(image);
  if (normal.url) {
    imgEl.src = normal.url;
    imgEl.classList.add("show");
    if (metaEl) metaEl.textContent = normal.meta || "";
  } else {
    imgEl.removeAttribute("src");
    imgEl.classList.remove("show");
    if (metaEl) metaEl.textContent = "";
  }
}

function scSetBusy(busy) {
  scBusy = !!busy;
  [scEl.saveStoryBtn, scEl.loadGistBtn, scEl.enhanceStoryBtn,
   scEl.addCharBtn, scEl.removeCharBtn, scEl.enhanceCharBtn,
   scEl.addElemBtn, scEl.removeElemBtn, scEl.enhanceElemBtn,
   scEl.applyImageBtn, scEl.uploadAssignImageBtn, scEl.clearBtn,
   scEl.llmServer, scEl.llmModel, scEl.llmFilter].forEach(btn => {
    if (btn) btn.disabled = scBusy;
  });
  if (scEl.installStoryBtn) scEl.installStoryBtn.disabled = scBusy || !scStory.gistId;
}

/* ================= form <-> story ================= */
function scSyncForm() {
  scStory.name = (scEl.storyName.value || "").trim();
  scStory.description = (scEl.storyDesc.value || "").trim();
  if (scEl.storyTags) scStory.tags = (scEl.storyTags.value || "").trim();
}

function scUpdateGistBadge() {
  if (scStory.gistId) {
    scEl.gistBadge.textContent = "Gist " + scStory.gistId.slice(0, 10) + "...";
    scEl.gistBadge.classList.add("live");
  } else {
    scEl.gistBadge.textContent = "Not published";
    scEl.gistBadge.classList.remove("live");
  }
  if (scStory.gistUrl) {
    scEl.gistLink.href = scStory.gistUrl;
    scEl.gistLink.textContent = "Open gist: " + scStory.gistUrl;
    scEl.gistLink.hidden = false;
  } else {
    scEl.gistLink.removeAttribute("href");
    scEl.gistLink.textContent = "";
    scEl.gistLink.hidden = true;
  }
  if (scEl.installStoryBtn) scEl.installStoryBtn.disabled = scBusy || !scStory.gistId;
}

function scLoadStoryIntoForm() {
  scEl.storyName.value = scStory.name || "";
  scEl.storyDesc.value = scStory.description || "";
  if (scEl.storyTags) scEl.storyTags.value = scStory.tags || "";
  scShowImage(scEl.storyImgPreview, scEl.storyImgMeta, scStory.image);
  scRefreshCharSelects();
  scRefreshElemSelects();
  scRefreshImageTargetSelect();
  scRenderLists();
  scUpdateGistBadge();
}

function scRefreshCharSelects() {
  const sel = scEl.charSel;
  sel.innerHTML = "";
  const blank = document.createElement("option");
  blank.value = "";
  blank.textContent = "Select or create a character...";
  sel.appendChild(blank);
  scStory.characters.forEach((char, index) => {
    const opt = document.createElement("option");
    opt.value = String(index);
    opt.textContent = char.name || "Unnamed";
    sel.appendChild(opt);
  });
  sel.value = scEditChar >= 0 && scEditChar < scStory.characters.length
    ? String(scEditChar) : "";
}

function scRefreshElemSelects() {
  const sel = scEl.elemSel;
  sel.innerHTML = "";
  const blank = document.createElement("option");
  blank.value = "";
  blank.textContent = "Select or create a story element...";
  sel.appendChild(blank);
  scStory.storyElements.forEach((elem, index) => {
    const opt = document.createElement("option");
    opt.value = String(index);
    opt.textContent = elem.name || "Unnamed";
    sel.appendChild(opt);
  });
  sel.value = scEditElem >= 0 && scEditElem < scStory.storyElements.length
    ? String(scEditElem) : "";
}

function scTargetOption(value, label) {
  const opt = document.createElement("option");
  opt.value = value;
  opt.textContent = label || "Unnamed";
  return opt;
}

function scRefreshImageTargetSelect() {
  const sel = scEl.imageTargetSel;
  const previous = sel.value;
  sel.innerHTML = "";
  sel.appendChild(scTargetOption("story", "Story cover"));

  const charGroup = document.createElement("optgroup");
  charGroup.label = "Characters";
  scStory.characters.forEach((char, index) => {
    charGroup.appendChild(scTargetOption("c:" + index, char.name));
  });
  sel.appendChild(charGroup);

  const elemGroup = document.createElement("optgroup");
  elemGroup.label = "Story Elements";
  scStory.storyElements.forEach((elem, index) => {
    elemGroup.appendChild(scTargetOption("e:" + index, elem.name));
  });
  sel.appendChild(elemGroup);

  const stillThere = previous && Array.from(sel.options).some(o => o.value === previous);
  sel.value = stillThere ? previous : "story";
}

function scChildRow(entry, index, onEdit, onDelete) {
  const item = document.createElement("div");
  item.className = "storyChildItem";

  const img = document.createElement("img");
  img.alt = "";
  img.src = scNormalizeImage(entry.image).url ||
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='40' height='40'%3E%3C/svg%3E";

  const info = document.createElement("div");
  info.className = "storyChildInfo";
  const nameDiv = document.createElement("div");
  nameDiv.className = "storyChildName";
  nameDiv.textContent = entry.name || "Unnamed";
  const descDiv = document.createElement("div");
  descDiv.className = "storyChildDesc";
  const text = entry.description || "No description";
  descDiv.textContent = text.length > 60 ? text.slice(0, 60) + "..." : text;
  info.appendChild(nameDiv);
  info.appendChild(descDiv);

  const actions = document.createElement("div");
  actions.className = "storyChildActions";
  const editBtn = document.createElement("button");
  editBtn.type = "button";
  editBtn.className = "btn ghost sm";
  editBtn.textContent = "Edit";
  editBtn.onclick = () => onEdit(index);
  const delBtn = document.createElement("button");
  delBtn.type = "button";
  delBtn.className = "btn ghost sm danger";
  delBtn.textContent = "Delete";
  delBtn.onclick = () => onDelete(index);
  actions.appendChild(editBtn);
  actions.appendChild(delBtn);

  item.appendChild(img);
  item.appendChild(info);
  item.appendChild(actions);
  return item;
}

function scRenderLists() {
  const charList = scEl.charList;
  const elemList = scEl.elemList;
  if (!charList || !elemList) return;

  charList.innerHTML = "";
  scStory.characters.forEach((char, index) => {
    charList.appendChild(scChildRow(char, index, scSelectCharacter, scDeleteCharacter));
  });

  elemList.innerHTML = "";
  scStory.storyElements.forEach((elem, index) => {
    elemList.appendChild(scChildRow(elem, index, scSelectElement, scDeleteElement));
  });
}

/* ================= characters ================= */
function scClearCharForm() {
  scEl.charName.value = "";
  scEl.charDesc.value = "";
  scEl.charImagePrompt.value = "";
  scEl.copyCharPromptBtn.disabled = true;
  scShowImage(scEl.charImgPreview, scEl.charImgMeta, null);
}

function scSelectCharacter(index) {
  if (index < 0 || index >= scStory.characters.length) {
    scEditChar = -1;
    scEl.charSel.value = "";
    return;
  }
  scEditChar = index;
  const char = scStory.characters[index];
  scEl.charName.value = char.name || "";
  scEl.charDesc.value = char.description || "";
  scShowImage(scEl.charImgPreview, scEl.charImgMeta, char.image);
  scEl.charImagePrompt.value = "";
  scEl.copyCharPromptBtn.disabled = true;
  scEl.charSel.value = String(index);
}

function scSaveCharacter() {
  const name = (scEl.charName.value || "").trim();
  const description = (scEl.charDesc.value || "").trim();
  if (!name) {
    scMessage("Enter a character name first.", "err");
    scEl.charName.focus();
    return;
  }
  if (!description) {
    scMessage("Enter a character description first.", "err");
    scEl.charDesc.focus();
    return;
  }

  const isEdit = scEditChar >= 0 && scEditChar < scStory.characters.length;
  const existing = isEdit ? scStory.characters[scEditChar] : null;
  const entry = {
    name: name,
    description: description,
    image: scNormalizeImage(existing && existing.image)
  };
  if (isEdit) {
    scStory.characters[scEditChar] = entry;
  } else {
    scStory.characters.push(entry);
    scEditChar = scStory.characters.length - 1;
  }

  scSyncForm();
  scRefreshCharSelects();
  scRefreshImageTargetSelect();
  scRenderLists();
  scShowImage(scEl.charImgPreview, scEl.charImgMeta, entry.image);
  scMessage((isEdit ? "Updated character: " : "Added character: ") + name, "ok");
}

function scDeleteCharacter(index) {
  const char = scStory.characters[index];
  if (!char) return;
  if (!confirm("Delete character '" + (char.name || "Unnamed") + "'?")) return;

  scStory.characters.splice(index, 1);
  if (scEditChar === index) {
    scEditChar = -1;
    scClearCharForm();
  } else if (scEditChar > index) {
    scEditChar -= 1;
  }
  scRefreshCharSelects();
  scRefreshImageTargetSelect();
  scRenderLists();
  scMessage("Character removed.", "ok");
}

/* ================= story elements ================= */
function scClearElemForm() {
  scEl.elemName.value = "";
  scEl.elemDesc.value = "";
  scEl.elemImagePrompt.value = "";
  scEl.copyElemPromptBtn.disabled = true;
  scShowImage(scEl.elemImgPreview, scEl.elemImgMeta, null);
}

function scSelectElement(index) {
  if (index < 0 || index >= scStory.storyElements.length) {
    scEditElem = -1;
    scEl.elemSel.value = "";
    return;
  }
  scEditElem = index;
  const elem = scStory.storyElements[index];
  scEl.elemName.value = elem.name || "";
  scEl.elemDesc.value = elem.description || "";
  scShowImage(scEl.elemImgPreview, scEl.elemImgMeta, elem.image);
  scEl.elemImagePrompt.value = "";
  scEl.copyElemPromptBtn.disabled = true;
  scEl.elemSel.value = String(index);
}

function scSaveElement() {
  const name = (scEl.elemName.value || "").trim();
  const description = (scEl.elemDesc.value || "").trim();
  if (!name) {
    scMessage("Enter an element name first.", "err");
    scEl.elemName.focus();
    return;
  }
  if (!description) {
    scMessage("Enter an element description first.", "err");
    scEl.elemDesc.focus();
    return;
  }

  const isEdit = scEditElem >= 0 && scEditElem < scStory.storyElements.length;
  const existing = isEdit ? scStory.storyElements[scEditElem] : null;
  const entry = {
    name: name,
    description: description,
    image: scNormalizeImage(existing && existing.image)
  };
  if (isEdit) {
    scStory.storyElements[scEditElem] = entry;
  } else {
    scStory.storyElements.push(entry);
    scEditElem = scStory.storyElements.length - 1;
  }

  scSyncForm();
  scRefreshElemSelects();
  scRefreshImageTargetSelect();
  scRenderLists();
  scShowImage(scEl.elemImgPreview, scEl.elemImgMeta, entry.image);
  scMessage((isEdit ? "Updated element: " : "Added element: ") + name, "ok");
}

function scDeleteElement(index) {
  const elem = scStory.storyElements[index];
  if (!elem) return;
  if (!confirm("Delete element '" + (elem.name || "Unnamed") + "'?")) return;

  scStory.storyElements.splice(index, 1);
  if (scEditElem === index) {
    scEditElem = -1;
    scClearElemForm();
  } else if (scEditElem > index) {
    scEditElem -= 1;
  }
  scRefreshElemSelects();
  scRefreshImageTargetSelect();
  scRenderLists();
  scMessage("Element removed.", "ok");
}


/* ================= image assignment ================= */
function scClearAssign() {
  scAssign = { url: "", meta: "" };
  scShowImage(scEl.assignImgPreview, scEl.assignImgMeta, null);
  scMessage("");
}

function scApplyToTarget() {
  const value = scEl.imageTargetSel.value;
  if (!value) {
    scMessage("Select a target first.", "err");
    return;
  }
  if (!scAssign.url) {
    scMessage("Upload or paste an image first.", "err");
    return;
  }

  const image = { url: scAssign.url, meta: scAssign.meta };
  if (value === "story") {
    scStory.image = image;
    scShowImage(scEl.storyImgPreview, scEl.storyImgMeta, image);
    scMessage("Image applied to the story cover.", "ok");
  } else if (value.startsWith("c:")) {
    const index = Number(value.slice(2));
    const char = scStory.characters[index];
    if (!char) {
      scMessage("That character no longer exists.", "err");
      return;
    }
    char.image = image;
    if (index === scEditChar) {
      scShowImage(scEl.charImgPreview, scEl.charImgMeta, image);
    }
    scMessage("Image applied to character: " + (char.name || "Unnamed"), "ok");
  } else if (value.startsWith("e:")) {
    const index = Number(value.slice(2));
    const elem = scStory.storyElements[index];
    if (!elem) {
      scMessage("That story element no longer exists.", "err");
      return;
    }
    elem.image = image;
    if (index === scEditElem) {
      scShowImage(scEl.elemImgPreview, scEl.elemImgMeta, image);
    }
    scMessage("Image applied to element: " + (elem.name || "Unnamed"), "ok");
  }

  scAssign = { url: "", meta: "" };
  scShowImage(scEl.assignImgPreview, scEl.assignImgMeta, null);
  scRenderLists();
}

/* ================= image upload / paste (always 450x450) ================= */
function scFileToDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("Could not read that image."));
    reader.readAsDataURL(file);
  });
}

function scLoadImage(dataUrl) {
  return new Promise((resolve, reject) => {
    const img = new Image();
    img.onload = () => resolve(img);
    img.onerror = () => reject(new Error("That file is not a valid image."));
    img.src = dataUrl;
  });
}

function scResizeToSquare(image) {
  const width = image.naturalWidth || image.width;
  const height = image.naturalHeight || image.height;
  const side = Math.min(width, height);
  const sx = Math.max(0, (width - side) / 2);
  const sy = Math.max(0, (height - side) / 2);
  const canvas = document.createElement("canvas");
  canvas.width = SC_IMG_SIZE;
  canvas.height = SC_IMG_SIZE;
  const ctx = canvas.getContext("2d");
  ctx.drawImage(image, sx, sy, side, side, 0, 0, SC_IMG_SIZE, SC_IMG_SIZE);
  return canvas;
}

async function scApplyImageBlob(blob, sourceLabel) {
  if (!blob) return;
  const type = blob.type || "";
  if (type && type.indexOf("image/") !== 0) {
    scMessage("That is not an image file.", "err");
    return;
  }
  if (blob.size > 8 * 1024 * 1024) {
    scMessage("That image is over 8 MB - pick a smaller one.", "err");
    return;
  }
  try {
    const dataUrl = await scFileToDataUrl(blob);
    const image = await scLoadImage(dataUrl);
    const canvas = scResizeToSquare(image);
    const out = canvas.toDataURL("image/jpeg", 0.85);
    const kb = Math.round((out.length * 3) / 4 / 1024);
    const meta = SC_IMG_SIZE + "x" + SC_IMG_SIZE + " - JPEG ~" + kb + " KB - " + sourceLabel;
    scAssign = { url: out, meta: meta };
    scShowImage(scEl.assignImgPreview, scEl.assignImgMeta, scAssign);
    scMessage("Image ready. Pick a target, then Apply to Selected.", "ok");
  } catch (e) {
    scMessage("Could not use that image: " + e.message, "err");
  }
}

/* ================= LLM configuration ================= */
function scLlmChoice() {
  return {
    server: (scEl.llmServer && scEl.llmServer.value) || "",
    model: (scEl.llmModel && scEl.llmModel.value) || ""
  };
}

function scLlmLabel() {
  const choice = scLlmChoice();
  const srv = scLlmServers.find(s => s.url === choice.server) || {};
  return (srv.name || choice.server || "?") + " / " + (choice.model || "?");
}

function scSavedLlm() {
  try { return JSON.parse(localStorage.getItem(SC_LLM_STORE) || "{}"); } catch (e) { return {}; }
}

function scSaveLlm() {
  try { localStorage.setItem(SC_LLM_STORE, JSON.stringify(scLlmChoice())); } catch (e) {}
}

async function scFetchJson(url, ms) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), ms || 6000);
  try {
    return await fetch(url, { cache: "no-store", signal: ctrl.signal });
  } finally {
    clearTimeout(timer);
  }
}

async function scLoadPrompts() {
  /* /api/llm_prompts serves the story_creator prompt files, so AI Enhance uses
   * the same wording as the backend and picks up hand edits without a restart.
   * Prompts are optional: a failure leaves SC_PROMPTS empty, and scEnhance then
   * falls back to its own defaults. */
  try {
    const res = await fetch("/api/llm_prompts");
    if (!res.ok) return;
    const data = await res.json();
    SC_PROMPTS = (data && data.story_creator) || {};
  } catch (e) {
    SC_PROMPTS = {};
  }
}

async function scLoadLlmServers() {
  if (!scEl.llmServer) return;
  const saved = scSavedLlm();
  let data = null;
  try {
    const res = await scFetchJson("/api/servers", 6000);
    if (res.ok) data = await res.json();
  } catch (e) {}

  scLlmServers = (data && Array.isArray(data.servers) ? data.servers : []).filter(s => s && s.url);
  // Normalize "models" in case the backend sends one fallback string instead of a list.
  const rawModels = data && data.models;
  scLlmModels = Array.isArray(rawModels) ? rawModels : (rawModels ? [rawModels] : []);
  if (!scLlmServers.length) {
    scLlmServers = SC_LLM_FALLBACK.slice();
    scLlmModels = [SC_LLM_FALLBACK[0].model];
  }

  scEl.llmServer.innerHTML = "";
  scLlmServers.forEach(srv => {
    const opt = document.createElement("option");
    opt.value = srv.url;
    opt.textContent = srv.name + " \u2192 " + srv.url;
    scEl.llmServer.appendChild(opt);
  });
  const prefer = saved.server
    || (scLlmServers.find(s => /ollama/i.test(s.name)) || {}).url
    || (data && data.default_server)
    || scLlmServers[0].url;
  scEl.llmServer.value = prefer;
  scEl.llmServer.onchange = () => { scSaveLlm(); scLoadLlmModels(); };
  await scLoadLlmModels(saved.model);
}

async function scLoadLlmModels(forceModel) {
  if (!scEl.llmModel) return;
  const serverUrl = scEl.llmServer.value;
  const srv = scLlmServers.find(s => s.url === serverUrl) || {};
  let names = [];
  let live = false;
  scEl.llmModel.innerHTML = "";
  const loading = document.createElement("option");
  loading.value = "";
  loading.textContent = "Loading models...";
  scEl.llmModel.appendChild(loading);
  try {
    const res = await scFetchJson("/api/server_models?server=" + encodeURIComponent(srv.name || serverUrl), 8000);
    if (res.ok) {
      const data = await res.json();
      names = Array.isArray(data.models) ? data.models : [];
      live = !!data.live;
    }
  } catch (e) {}
  if (!names.length) {
    if (srv.model) names.push(srv.model);
    scLlmModels.forEach(m => { if (!names.includes(m)) names.push(m); });
  }
  scLlmAllModels = names;
  scLlmLive = live;
  scApplyLlmFilter(names, live);
  const saved = forceModel || scSavedLlm().model || "";
  scEl.llmModel.value = (saved && names.includes(saved)) ? saved
    : (srv.model && names.includes(srv.model)) ? srv.model
    : names[0] || "";
  scEl.llmModel.onchange = scSaveLlm;
  scSaveLlm();
}

function scApplyLlmFilter(names, live) {
  if (!scEl.llmModel) return;
  const isLive = (typeof live === "boolean") ? live : scLlmLive;
  const filter = ((scEl.llmFilter && scEl.llmFilter.value) || "").trim().toLowerCase();
  scEl.llmModel.innerHTML = "";
  let shown = 0;
  names.forEach(m => {
    if (!filter || m.toLowerCase().includes(filter)) {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = m + (isLive ? "" : " (config)");
      scEl.llmModel.appendChild(opt);
      shown++;
    }
  });
  if (scEl.llmFilterCount) {
    scEl.llmFilterCount.textContent = filter ? (shown + " of " + names.length + " models") : "all models";
  }
  if (!scEl.llmModel.options.length) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = "No models match filter";
    scEl.llmModel.appendChild(opt);
  }
  if (scEl.llmFilter && !scEl.llmFilter.oninput) {
    scEl.llmFilter.oninput = () => scApplyLlmFilter(scLlmAllModels.length ? scLlmAllModels : names, scLlmLive);
  }
}

/* The enhance API matches the provider by name, so map the chosen server URL to it. */
function scLlmProviderName() {
  const choice = scLlmChoice();
  const srv = scLlmServers.find(s => s.url === choice.server);
  return (srv && srv.name) || "";
}

/* ================= AI Enhance (proxied through the backend) ================= */
async function scCallAi(system, prompt) {
  const payload = { system: system, prompt: prompt };
  const provider = scLlmProviderName();
  const choice = scLlmChoice();
  if (provider) payload.provider = provider;
  if (choice.model) payload.model = choice.model;
  const res = await fetch(SC_API.enhance, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload)
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.ok) {
    throw new Error((data && data.error) || ("HTTP " + res.status));
  }
  const text = String(data.text || "").trim();
  if (!text) throw new Error("The model returned an empty reply.");
  return text;
}

function scEnhanceTargets(kind) {
  if (kind === "character") {
    return {
      label: "character",
      desc: scEl.charDesc,
      name: scEl.charName,
      promptField: scEl.charImagePrompt,
      copyBtn: scEl.copyCharPromptBtn,
      button: scEl.enhanceCharBtn
    };
  }
  if (kind === "element") {
    return {
      label: "story element",
      desc: scEl.elemDesc,
      name: scEl.elemName,
      promptField: scEl.elemImagePrompt,
      copyBtn: scEl.copyElemPromptBtn,
      button: scEl.enhanceElemBtn
    };
  }
  return {
    label: "story",
    desc: scEl.storyDesc,
    name: scEl.storyName,
    promptField: null,
    copyBtn: null,
    button: scEl.enhanceStoryBtn
  };
}

async function scEnhance(kind) {
  if (scBusy) return;
  const target = scEnhanceTargets(kind);
  const original = (target.desc.value || "").trim();
  if (!original) {
    scMessage("Write a " + target.label + " description first, then AI Enhance.", "err");
    target.desc.focus();
    return;
  }
  const displayName = (target.name.value || "").trim() ||
    ("Unnamed " + target.label);

  const button = target.button;
  const originalLabel = button ? button.textContent : "";
  scUndoSnapshot = {
    story: scEl.storyDesc.value,
    character: scEl.charDesc.value,
    element: scEl.elemDesc.value
  };
  if (target.promptField) target.promptField.value = "";
  if (target.copyBtn) target.copyBtn.disabled = true;

  scSetBusy(true);
  if (button) button.textContent = "Enhancing...";
  scMessage("Enhancing " + target.label + " (" + scLlmLabel() + ")...");

  try {
    const sysPrompt = SC_PROMPTS[target.label + "_description"]?.system ||
      "You write a " + target.label + " description for a story. Make things up to fill every field.\n" +
      "Keep the structure of the original, use clear headings and fields, and expand thin sections.\n" +
      "Invent plausible details for every missing field so the " + target.label + " feels complete. " +
      "Never leave a field blank and never write 'Not specified', 'Unknown', or similar filler.\n" +
      "Keep it concise and directly usable. No preamble, no commentary.";

    const enhanced = await scCallAi(
      sysPrompt,
      target.label.charAt(0).toUpperCase() + target.label.slice(1) + " name: " + displayName +
      "\n\nORIGINAL DESCRIPTION:\n" + original
    );

    let imagePrompt = "";
    try {
      imagePrompt = await scCallAi(
        target.label === "character"
          ? "You write a single detailed Perchance AI text-to-image prompt from a character description.\n" +
            "Use only appearance/visual details that can reasonably be gleaned from the description.\n" +
            "Frame from mid-thigh up and make the shot sexy and flattering. For an adult woman, use a skirt with " +
            "pantyhose, a short skirt, shorts, or tight pants where appropriate. For an adult man, use equally " +
            "flattering fitted or tailored clothing. Use age-appropriate, non-sexual styling for minors or characters whose age is unknown.\n" +
            "Always write a centered composition, drawn-anime style, square aspect ratio, clean background, soft lighting.\n" +
            "One paragraph only. No preamble, no explanation, no quotes, no bullet points."
          : "You write a single detailed Perchance AI text-to-image prompt from a " +
            target.label + " description.\n" +
            "Use only appearance/visual details that can reasonably be gleaned from the description; " +
            "where details are missing, choose simple, neutral, attractive defaults.\n" +
            "Always write a centered composition, drawn-anime style, square aspect ratio, " +
            "clean background, soft lighting.\n" +
            "One paragraph only. No preamble, no explanation, no quotes, no bullet points.",
        target.label.charAt(0).toUpperCase() + target.label.slice(1) +
        " description:\n" + enhanced
      );
    } catch (promptError) {
      imagePrompt = "";
    }

    if (target.promptField) target.promptField.value = imagePrompt;
    if (target.copyBtn) target.copyBtn.disabled = !imagePrompt;
    target.desc.value = enhanced;
    scSyncForm();
    scMessage("AI Enhance complete (" + scLlmLabel() + "). Review the description, then publish.", "ok");
  } catch (e) {
    scMessage("AI Enhance failed: " + e.message, "err");
  } finally {
    scSetBusy(false);
    if (button) button.textContent = originalLabel || "AI Enhance";
  }
}

function scUndoEnhance() {
  if (!scUndoSnapshot) {
    scMessage("Nothing to undo - run AI Enhance first.", "err");
    return;
  }
  scEl.storyDesc.value = scUndoSnapshot.story || "";
  scEl.charDesc.value = scUndoSnapshot.character || "";
  scEl.elemDesc.value = scUndoSnapshot.element || "";
  scUndoSnapshot = null;
  scSyncForm();
  scMessage("Undone - descriptions restored to before AI Enhance.", "ok");
}

function scCopyPrompt(field, okText, errText) {
  const text = (field.value || "").trim();
  if (!text) {
    scMessage(errText, "err");
    return;
  }
  navigator.clipboard.writeText(text).then(
    () => scMessage(okText, "ok"),
    () => {
      field.hidden = false;
      field.select();
      scMessage("Copy blocked - the prompt is selected, press Ctrl+C.", "err");
    }
  );
}


/* ================= publish / load / install ================= */
function scSyncOpenEditors() {
  /* Publish what is currently typed: an edited entry is updated in place, and a
   * completely new draft is added so nothing is silently dropped. */
  const charName = (scEl.charName.value || "").trim();
  const charDesc = (scEl.charDesc.value || "").trim();
  if (charName && charDesc) {
    if (scEditChar >= 0 && scStory.characters[scEditChar]) {
      scStory.characters[scEditChar].name = charName;
      scStory.characters[scEditChar].description = charDesc;
    } else if (!scStory.characters.some(c => c.name === charName)) {
      scStory.characters.push({
        name: charName, description: charDesc, image: { url: "", meta: "" }
      });
    }
  }

  const elemName = (scEl.elemName.value || "").trim();
  const elemDesc = (scEl.elemDesc.value || "").trim();
  if (elemName && elemDesc) {
    if (scEditElem >= 0 && scStory.storyElements[scEditElem]) {
      scStory.storyElements[scEditElem].name = elemName;
      scStory.storyElements[scEditElem].description = elemDesc;
    } else if (!scStory.storyElements.some(e => e.name === elemName)) {
      scStory.storyElements.push({
        name: elemName, description: elemDesc, image: { url: "", meta: "" }
      });
    }
  }
}

function scStoryPayload() {
  scSyncForm();
  scSyncOpenEditors();
  return {
    name: scStory.name,
    description: scStory.description,
    // Comma-separated tags -> a frontmatter list on the story record.
    tags: scStory.tags,
    image: scStory.image,
    characters: scStory.characters.map(char => ({
      name: char.name,
      description: char.description,
      image: scNormalizeImage(char.image)
    })),
    // The server maps these to "## Scene N: <title>" sections.
    story_elements: scStory.storyElements.map(elem => ({
      name: elem.name,
      description: elem.description,
      image: scNormalizeImage(elem.image)
    }))
  };
}

async function scPublishStory() {
  if (scBusy) return;
  const payload = scStoryPayload();
  if (!payload.name) {
    scMessage("Enter a story name first.", "err");
    scEl.storyName.focus();
    return;
  }

  scSetBusy(true);
  scEl.saveStoryBtn.textContent = "Publishing...";
  scMessage("Uploading images and adding the record to your creator gist...");
  try {
    const res = await fetch(SC_API.save, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      throw new Error((data && data.error) || ("HTTP " + res.status));
    }
    scStory.gistId = data.gist_id || "";
    scStory.gistUrl = data.html_url || "";
    scStory.storyFile = data.filename || "";
    scEl.gistInput.value = scStory.gistUrl || scStory.gistId;
    scUpdateGistBadge();
    scMessage(
      "Published " + (scStory.storyFile || "the story record") + " to " +
      (scStory.gistUrl || scStory.gistId) + " with " +
      (data.files || []).length + " record(s). Published records are immutable: " +
      "publishing the same name again adds a _2 record.",
      "ok"
    );
  } catch (e) {
    scMessage("Publish failed: " + e.message, "err");
  } finally {
    scEl.saveStoryBtn.textContent = "Publish to Gist";
    scSetBusy(false);
  }
}

async function scLoadStoryGist() {
  if (scBusy) return;
  const raw = (scEl.gistInput.value || "").trim();
  if (!raw) {
    scMessage("Paste a gist URL or gist id first.", "err");
    scEl.gistInput.focus();
    return;
  }

  scSetBusy(true);
  scMessage("Loading the pack...");
  try {
    let url = SC_API.gist + "?gist_id=" + encodeURIComponent(raw);
    // Re-loading the gist we already published: keep the same story record
    // instead of switching to whichever one GitHub reports as newest.
    const sameGist = scStory.gistId &&
      raw.toLowerCase().includes(scStory.gistId.toLowerCase());
    if (sameGist && scStory.storyFile) {
      url += "&filename=" + encodeURIComponent(scStory.storyFile);
    }
    const res = await fetch(url);
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      throw new Error((data && data.error) || ("HTTP " + res.status));
    }
    const story = data.story || {};
    scStory.gistId = data.gist_id || "";
    scStory.gistUrl = data.html_url || "";
    scStory.storyFile = data.filename || "";
    scStory.name = story.name || "";
    scStory.description = story.description || "";
    scStory.tags = (story.tags || []).join(", ");
    scStory.image = scNormalizeImage(story.image);
    scStory.characters = (story.characters || []).map(char => ({
      name: char.name || "",
      description: char.description || "",
      image: scNormalizeImage(char.image)
    }));
    scStory.storyElements = (story.story_elements || []).map(elem => ({
      name: elem.name || "",
      description: elem.description || "",
      image: scNormalizeImage(elem.image)
    }));
    scEditChar = -1;
    scEditElem = -1;
    scClearCharForm();
    scClearElemForm();
    scLoadStoryIntoForm();
    scMessage(
      "Loaded " + (scStory.storyFile || "the story record") + " with " +
      scStory.characters.length + " character(s) and " +
      scStory.storyElements.length + " element(s). Publishing adds a new record.",
      "ok"
    );
  } catch (e) {
    scMessage("Load failed: " + e.message, "err");
  } finally {
    scSetBusy(false);
  }
}

async function scInstallStory() {
  if (scBusy) return;
  if (!scStory.gistId) {
    scMessage("Publish or load a gist first.", "err");
    return;
  }

  scSetBusy(true);
  scMessage("Installing locally...");
  try {
    const res = await fetch(SC_API.install, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ gist_id: scStory.gistId, filename: scStory.storyFile })
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok || !data.ok) {
      throw new Error((data && data.error) || ("HTTP " + res.status));
    }
    scMessage(
      "Installed as " + data.name + " (" + (data.files || []).length +
      " files). Select the story in chat to start using it.",
      "ok"
    );
  } catch (e) {
    scMessage("Install failed: " + e.message, "err");
  } finally {
    scSetBusy(false);
  }
}

function scClearForm() {
  if (scBusy) return;
  if (!confirm("Clear the whole form? The published gist is not affected.")) return;

  scStory.gistId = "";
  scStory.gistUrl = "";
  scStory.storyFile = "";
  scStory.name = "";
  scStory.description = "";
  scStory.tags = "";
  scStory.image = { url: "", meta: "" };
  scStory.characters = [];
  scStory.storyElements = [];
  scEditChar = -1;
  scEditElem = -1;
  scAssign = { url: "", meta: "" };
  scUndoSnapshot = null;

  scEl.storyName.value = "";
  scEl.storyDesc.value = "";
  if (scEl.storyTags) scEl.storyTags.value = "";
  scEl.gistInput.value = "";
  scEl.charImagePrompt.value = "";
  scEl.elemImagePrompt.value = "";
  scClearCharForm();
  scClearElemForm();
  scShowImage(scEl.storyImgPreview, scEl.storyImgMeta, null);
  scShowImage(scEl.assignImgPreview, scEl.assignImgMeta, null);
  scLoadStoryIntoForm();
  scMessage("Form cleared.", "ok");
}


/* ================= wiring ================= */
function scInit() {
  scRefreshCharSelects();
  scRefreshElemSelects();
  scRefreshImageTargetSelect();
  scRenderLists();
  scUpdateGistBadge();
  scLoadLlmServers();

  scEl.storyName.addEventListener("input", scSyncForm);
  scEl.storyDesc.addEventListener("input", scSyncForm);

  scEl.charSel.addEventListener("change", () => {
    if (scEl.charSel.value === "") {
      scEditChar = -1;
      scClearCharForm();
      return;
    }
    scSelectCharacter(Number(scEl.charSel.value));
  });

  scEl.elemSel.addEventListener("change", () => {
    if (scEl.elemSel.value === "") {
      scEditElem = -1;
      scClearElemForm();
      return;
    }
    scSelectElement(Number(scEl.elemSel.value));
  });

  scEl.enhanceStoryBtn.addEventListener("click", () => scEnhance("story"));
  scEl.enhanceCharBtn.addEventListener("click", () => scEnhance("character"));
  scEl.enhanceElemBtn.addEventListener("click", () => scEnhance("element"));
  scEl.undoEnhanceBtn.addEventListener("click", scUndoEnhance);

  // Prompt text from settings/llm_prompts/story_creator/*.txt (AI Enhance).
  scLoadPrompts();

  scEl.copyCharPromptBtn.addEventListener("click", () => scCopyPrompt(
    scEl.charImagePrompt,
    "Character image prompt copied.",
    "No character image prompt yet - run AI Enhance on a character first."
  ));
  scEl.copyElemPromptBtn.addEventListener("click", () => scCopyPrompt(
    scEl.elemImagePrompt,
    "Element image prompt copied.",
    "No element image prompt yet - run AI Enhance on an element first."
  ));

  scEl.addCharBtn.addEventListener("click", scSaveCharacter);
  scEl.removeCharBtn.addEventListener("click", () => {
    if (scEditChar < 0) {
      scMessage("Select a character to remove.", "err");
      return;
    }
    scDeleteCharacter(scEditChar);
  });
  scEl.addElemBtn.addEventListener("click", scSaveElement);
  scEl.removeElemBtn.addEventListener("click", () => {
    if (scEditElem < 0) {
      scMessage("Select an element to remove.", "err");
      return;
    }
    scDeleteElement(scEditElem);
  });

  scEl.uploadAssignImageBtn.addEventListener("click", () => {
    scEl.assignImageUpload.click();
  });
  scEl.assignImageUpload.addEventListener("change", event => {
    const file = event.target.files && event.target.files[0];
    if (file) scApplyImageBlob(file, "uploaded");
    event.target.value = "";
  });
  scEl.clearAssignImageBtn.addEventListener("click", scClearAssign);
  scEl.applyImageBtn.addEventListener("click", scApplyToTarget);

  scEl.loadGistBtn.addEventListener("click", scLoadStoryGist);
  scEl.gistInput.addEventListener("keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault();
      scLoadStoryGist();
    }
  });
  scEl.saveStoryBtn.addEventListener("click", scPublishStory);
  scEl.installStoryBtn.addEventListener("click", scInstallStory);
  scEl.clearBtn.addEventListener("click", scClearForm);

  // Ctrl+V anywhere on the page stages a pasted image for Section 4.
  document.addEventListener("paste", event => {
    const items = (event.clipboardData && event.clipboardData.items) || [];
    for (const item of items) {
      if ((item.type || "").indexOf("image/") === 0) {
        const file = item.getAsFile();
        if (file) {
          event.preventDefault();
          scApplyImageBlob(file, "pasted");
          return;
        }
      }
    }
  });
}

scInit();
