"use strict";

// Regression test: an animated WebP preview must start on the still 5 second
// poster frame (so an animation that opens on a fade-in from black never looks
// like a broken preview) and only swap in the full animation when the user
// presses Play animation.
//
// Run: node testing/test_character_gen_animation_preview.js

const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const html = fs.readFileSync(
  path.join(__dirname, "..", "web", "character_gen.html"),
  "utf8"
);
assert(html.includes('id="toggleAnimationButton"'), "the Play animation button markup should exist");

const start = html.indexOf("    const PREVIEW_FRAME_NOTE");
const end = html.indexOf("    async function processImageFile", start);
assert(start >= 0 && end > start, "animation preview helpers should exist");

const listeners = {};
const makeClassList = () => {
  const classes = new Set(["hidden"]);
  return {
    add: (name) => classes.add(name),
    remove: (name) => classes.delete(name),
    contains: (name) => classes.has(name),
    toggle: (name, force) => {
      if (force === undefined) {
        if (classes.has(name)) classes.delete(name);
        else classes.add(name);
      } else if (force) {
        classes.add(name);
      } else {
        classes.delete(name);
      }
    },
  };
};

const context = {
  processedImageAnimated: true,
  processedImageMeta: "Original 450 × 450 → 450 × 450 animated WebP (10.0 KB).",
  previewFrameUrl: "blob:poster",
  processedImageUrl: "blob:animation",
  canPlayImageAnimation: true,
  animationPlaying: false,
  imageMeta: { textContent: "" },
  imagePreview: { src: "" },
  toggleAnimationButton: {
    innerHTML: "",
    classList: makeClassList(),
    addEventListener: (name, handler) => { listeners[name] = handler; },
  },
  statuses: [],
};
context.setImageStatus = (message, isError) => { context.statuses.push([message, isError]); };

vm.runInNewContext(
  html.slice(start, end)
    + "\nthis.renderImageAnimation = renderImageAnimation;"
    + "\nthis.renderImageMeta = renderImageMeta;",
  context
);

// A supported browser opens on the poster frame, not the animation's first frame.
context.renderImageAnimation();
assert.strictEqual(context.imagePreview.src, "blob:poster", "poster frame is shown first");
assert.strictEqual(context.toggleAnimationButton.classList.contains("hidden"), false);
assert(context.toggleAnimationButton.innerHTML.includes("Play animation"));
assert(context.imageMeta.textContent.includes("press Play animation to watch the WebP"));
assert(context.imageMeta.textContent.includes("animated WebP is saved and uploaded"));

// Play swaps in the full animated WebP.
listeners.click();
assert.strictEqual(context.imagePreview.src, "blob:animation");
assert(context.toggleAnimationButton.innerHTML.includes("Pause animation"));
assert.strictEqual(context.statuses[context.statuses.length - 1][0], "Playing the animated WebP preview.");

// Pause returns to the poster frame.
listeners.click();
assert.strictEqual(context.imagePreview.src, "blob:poster");
assert(context.toggleAnimationButton.innerHTML.includes("Play animation"));
assert.strictEqual(context.statuses[context.statuses.length - 1][0], "Showing the frame at 5 seconds.");

// A browser that cannot play animated WebP gets the poster only, with the
// static note and no Play button.
context.canPlayImageAnimation = false;
context.renderImageAnimation();
assert.strictEqual(context.imagePreview.src, "blob:poster");
assert.strictEqual(context.toggleAnimationButton.classList.contains("hidden"), true);
assert(context.imageMeta.textContent.includes("Preview shows the frame at 5 seconds"));
listeners.click();
assert.strictEqual(context.imagePreview.src, "blob:poster", "Play does nothing when unsupported");

// Still images have no poster and no Play button: the PNG itself is previewed.
context.processedImageAnimated = false;
context.previewFrameUrl = "";
context.processedImageMeta = "Original 450 × 450 → 450 × 450 PNG (5.0 KB).";
context.processedImageUrl = "blob:still";
context.renderImageAnimation();
assert.strictEqual(context.imagePreview.src, "blob:still");
assert.strictEqual(context.toggleAnimationButton.classList.contains("hidden"), true);
assert.strictEqual(context.imageMeta.textContent, "Original 450 × 450 → 450 × 450 PNG (5.0 KB).");

console.log("Character Generator animation preview tests passed.");
