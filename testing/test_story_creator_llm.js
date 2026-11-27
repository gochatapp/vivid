/*
 * Headless test for the LLM Configuration wiring in web/story_creator.js.
 *
 * The Story Creator now carries the same server/model picker as role_maker.html
 * and passes the choice to /api/ai/enhance. This runs the real page script
 * against a small DOM stub with /api/servers, /api/server_models and
 * /api/ai/enhance stubbed, then checks the pickers populate, the filter works,
 * the choice is persisted and the enhance payload carries provider + model.
 *
 * Run:  node testing/test_story_creator_llm.js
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

class StubEl {
  constructor(tag) {
    this.tagName = String(tag || "div").toUpperCase();
    this.children = [];
    this.listeners = {};
    this.value = "";
    this.textContent = "";
    this.className = "";
    this.disabled = false;
    this.hidden = false;
    this.type = "";
    this.files = [];
    this.style = {};
    this.attributes = {};
    this.onclick = null;
    this.oninput = null;
    this.onchange = null;
    this._innerHTML = "";
    this.classList = {
      add() {},
      remove() {},
      contains() { return false; }
    };
  }

  get options() {
    const out = [];
    const walk = node => node.children.forEach(child => {
      if (child.tagName === "OPTGROUP") walk(child);
      else out.push(child);
    });
    walk(this);
    return out;
  }

  get innerHTML() { return this._innerHTML; }
  set innerHTML(value) { this._innerHTML = value; this.children = []; }

  appendChild(child) { this.children.push(child); return child; }
  append(child) { this.appendChild(child); }
  removeChild(child) { this.children = this.children.filter(c => c !== child); }
  addEventListener(type, fn) {
    (this.listeners[type] = this.listeners[type] || []).push(fn);
  }
  dispatch(type, event) {
    (this.listeners[type] || []).forEach(fn => fn(event || { target: this }));
  }
  removeAttribute(name) {
    delete this.attributes[name];
    if (name === "src") this._src = "";
  }
  setAttribute(name, value) { this.attributes[name] = value; if (name === "src") this._src = value; }
  focus() {}
  select() {}
  click() { this.dispatch("click"); }
  getContext() { return { drawImage() {} }; }
  toDataURL() { return "data:image/jpeg;base64,/9j/AAAA"; }
}

class StubImage extends StubEl {
  constructor() {
    super("img");
    this.onload = null;
  }
  set src(value) {
    this._src = value;
    if (this.onload) setTimeout(() => this.onload(), 0);
  }
  get src() { return this._src || ""; }
  get naturalWidth() { return 900; }
  get naturalHeight() { return 600; }
}

class StubFileReader {
  readAsDataURL() {
    this.result = "data:image/jpeg;base64,/9j/AAAA";
    if (this.onload) this.onload();
  }
}

const elements = new Map();
const documentStub = {
  getElementById(id) {
    if (!elements.has(id)) elements.set(id, new StubEl("div"));
    return elements.get(id);
  },
  createElement(tag) {
    return String(tag).toLowerCase() === "img" ? new StubImage() : new StubEl(tag);
  },
  addEventListener() {}
};

const requests = [];

function response(status, body) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body)
  };
}

const SLOTH_URL = "http://192.168.1.162:9931/v1";
const NVIDIA_URL = "https://integrate.api.nvidia.com/v1";

const serversPayload = {
  servers: [
    { name: "sloth-llama", url: SLOTH_URL, model: "supergemma4-26b-uncensored-fast-v2-Q4_K_M" },
    { name: "Nvidia", url: NVIDIA_URL, model: "nvidia/nemotron-3.5-super-vl-120b-a12b" }
  ],
  // /api/servers really returns a single fallback string here, not an array.
  models: "supergemma4-26b-uncensored-fast-v2-Q4_K_M",
  default_server: SLOTH_URL
};

const modelsByServer = {
  "sloth-llama": [
    "supergemma4-26b-uncensored-fast-v2-Q4_K_M",
    "qwen2.5-3b-instruct-q4_k_m",
    "free-model-x"
  ],
  "Nvidia": [
    "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "meta/llama-3.1-8b-instruct"
  ]
};

const enhanceQueue = [];

function fetchStub(url, options) {
  requests.push({ url: url, options: options || {} });
  if (url === "/api/servers") {
    return Promise.resolve(response(200, serversPayload));
  }
  const modelPrefix = "/api/server_models?server=";
  if (url.indexOf(modelPrefix) === 0) {
    const name = decodeURIComponent(url.slice(modelPrefix.length));
    const models = modelsByServer[name] || [];
    return Promise.resolve(response(200, { models: models, live: true }));
  }
  if (url === "/api/ai/enhance") {
    const next = enhanceQueue.shift();
    if (!next) return Promise.reject(new Error("No enhance response queued for " + url));
    return Promise.resolve(next);
  }
  throw new Error("Unexpected fetch: " + url);
}

const store = new Map();
const localStorageStub = {
  getItem: key => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => { store.set(key, String(value)); },
  removeItem: key => { store.delete(key); }
};

const context = vm.createContext({
  document: documentStub,
  window: { addEventListener() {} },
  navigator: { clipboard: { writeText: () => Promise.resolve() } },
  location: { href: "http://localhost/story_creator" },
  confirm: () => true,
  alert: () => {},
  Image: StubImage,
  FileReader: StubFileReader,
  fetch: fetchStub,
  AbortController: AbortController,
  localStorage: localStorageStub,
  setTimeout: setTimeout,
  clearTimeout: clearTimeout,
  console: console
});

const scriptPath = path.join(__dirname, "..", "web", "story_creator.js");
vm.runInContext(fs.readFileSync(scriptPath, "utf8"), context, {
  filename: "story_creator.js"
});

const el = id => documentStub.getElementById(id);
const tick = () => new Promise(resolve => setTimeout(resolve, 10));

async function main() {
  // Let scInit's unawaited scLoadLlmServers()/scLoadLlmModels() settle.
  await tick();
  await tick();

  console.log("\nllm servers");
  const serverSel = el("scLlmServer");
  check("server picker populated", serverSel.options.length === 2,
        String(serverSel.options.length));
  check("default server selected", serverSel.value === SLOTH_URL, serverSel.value);
  check("fetched /api/servers", requests.some(r => r.url === "/api/servers"));

  console.log("\nllm models");
  const modelsReq = requests.find(r => r.url.indexOf("/api/server_models") === 0);
  check("models request uses the provider name",
        modelsReq && modelsReq.url === "/api/server_models?server=sloth-llama",
        modelsReq && modelsReq.url);
  check("model picker populated from live models",
        el("scLlmModel").options.length === 3,
        String(el("scLlmModel").options.length));
  check("a model is selected", !!el("scLlmModel").value, el("scLlmModel").value);

  console.log("\nmodel filter");
  el("scLlmModelFilter").value = "free";
  el("scLlmModelFilter").oninput();
  check("filter narrows the list", el("scLlmModel").options.length === 1,
        String(el("scLlmModel").options.length));
  check("filter count updates",
        el("scLlmFilterCount").textContent === "1 of 3 models",
        el("scLlmFilterCount").textContent);
  el("scLlmModelFilter").value = "";
  el("scLlmModelFilter").oninput();
  check("clearing filter restores the list", el("scLlmModel").options.length === 3,
        String(el("scLlmModel").options.length));

  console.log("\nswitch server");
  el("scLlmModel").value = "qwen2.5-3b-instruct-q4_k_m";
  el("scLlmModel").onchange();
  serverSel.value = NVIDIA_URL;
  serverSel.onchange();
  await tick();
  await tick();
  check("server change refetches models",
        requests.some(r => r.url === "/api/server_models?server=Nvidia"),
        JSON.stringify(requests.map(r => r.url)));
  check("model list follows the server",
        el("scLlmModel").options.map(o => o.value).join(",") ===
        modelsByServer["Nvidia"].join(","),
        el("scLlmModel").options.map(o => o.value).join(","));

  console.log("\nchoice persisted");
  el("scLlmModel").value = "meta/llama-3.1-8b-instruct";
  el("scLlmModel").onchange();
  const saved = JSON.parse(store.get("storyCreatorLlm") || "{}");
  check("saves server and model",
        saved.server === NVIDIA_URL && saved.model === "meta/llama-3.1-8b-instruct",
        JSON.stringify(saved));

  console.log("\nai enhance uses the chosen llm");
  el("storyName").value = "Crystal Chronicles";
  el("storyDesc").value = "A crystal that remembers everything.";
  el("storyName").dispatch("input");
  el("storyDesc").dispatch("input");
  // scEnhance makes two calls: the description, then the image prompt.
  enhanceQueue.push(
    response(200, { ok: true, text: "An expanded story premise." }),
    response(200, { ok: true, text: "anime crystal city, centered" })
  );
  const before = requests.length;
  el("enhanceStoryBtn").click();
  await tick();
  await tick();
  const enhanceReqs = requests.slice(before).filter(r => r.url === "/api/ai/enhance");
  check("enhance called", enhanceReqs.length === 2, String(enhanceReqs.length));
  const body = enhanceReqs.length ? JSON.parse(enhanceReqs[0].options.body) : {};
  check("enhance sends the provider name", body.provider === "Nvidia", String(body.provider));
  check("enhance sends the chosen model",
        body.model === "meta/llama-3.1-8b-instruct", String(body.model));
  check("enhance still sends prompt + system",
        typeof body.prompt === "string" && body.prompt.length > 0 &&
        typeof body.system === "string" && body.system.length > 0);
  check("description replaced",
        el("storyDesc").value === "An expanded story premise.", el("storyDesc").value);
  check("status names the llm",
        el("makerMsg").textContent.includes("Nvidia / meta/llama-3.1-8b-instruct"),
        el("makerMsg").textContent);

  console.log(`\n=== ${PASS} passed, ${FAIL} failed ===`);
  process.exit(FAIL === 0 ? 0 : 1);
}

main().catch(error => {
  console.error("\nHARNESS ERROR:", error && error.stack ? error.stack : error);
  process.exit(1);
});


