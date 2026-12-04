"use strict";
const fs = require("node:fs");
const path = require("node:path");
const assert = require("node:assert/strict");

const root = path.resolve(__dirname, "..");
const htmlPath = path.join(root, "webui", "index.html");
const html = fs.readFileSync(htmlPath, "utf8");
const scripts = [...html.matchAll(/<script>([\s\S]*?)<\/script>/gi)];
assert.equal(scripts.length, 1, "The frontend should have exactly one bundled inline script.");
new Function(scripts[0][1]); // Parse the whole browser script without executing it.

const ids = [...html.matchAll(/\bid=["']([^"']+)["']/g)].map(match => match[1]);
const duplicates = ids.filter((id, index) => ids.indexOf(id) !== index);
assert.deepEqual([...new Set(duplicates)], [], "HTML element IDs must be unique.");

const dynamicIds = new Set([
  "palette-search", "spotify-query", "setup-model", "setup-context",
  "setup-geometry", "setup-theme", "setup-profile", "setup-voice",
  "visual-crop-stage", "visual-crop-image", "visual-crop-canvas",
  "job-modal-title", "job-modal-description", "job-modal-list",
]);
const references = [...scripts[0][1].matchAll(/\$\(["']([^"']+)["']\)/g)].map(match => match[1]);
const missing = [...new Set(references)].filter(id => !ids.includes(id) && !dynamicIds.has(id));
assert.deepEqual(missing, [], "Static JavaScript selectors must match HTML elements.");

const functionNames = [...scripts[0][1].matchAll(/^  (?:async )?function ([A-Za-z0-9_]+)\(/gm)]
  .map(match => match[1]);
const duplicateFunctions = [...new Set(functionNames.filter((name, index) => functionNames.indexOf(name) !== index))];
assert.deepEqual(duplicateFunctions, [], "Top-level UI helper functions must not be defined more than once.");

const startupStart = scripts[0][1].indexOf('window.addEventListener("pywebviewready"');
const startupEnd = scripts[0][1].indexOf(String.fromCharCode(10) + "  });", startupStart);
assert.ok(startupStart >= 0 && startupEnd > startupStart, "The WebView2 startup handler must exist.");
const startupHandler = scripts[0][1].slice(startupStart, startupEnd);
assert.equal(startupHandler.includes("refreshVoices("), false, "Windows speech voice discovery must not run during initial startup.");
assert.ok(scripts[0][1].includes('if(name==="voice")refreshVoices()'), "Voice Studio must discover voices when opened.");

assert.match(html, /<meta http-equiv="Content-Security-Policy"/i);
assert.doesNotMatch(html, /https?:\/\/(?:cdn\.tailwindcss\.com|fonts\.googleapis\.com|unpkg\.com)/i);
assert.match(html, /backdrop-filter\s*:\s*blur/i);
console.log("WebView2 frontend validation passed: JavaScript syntax, unique IDs, static selectors and local-only assets.");
