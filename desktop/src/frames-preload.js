// Doom (26.4): the bridge of the hidden capture page (pages/frames.html). Only these calls.
"use strict";
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("nammaFrames", {
  onStart: (fn) => ipcRenderer.on("frames:start", (_e, displays, opts) => fn(displays, opts || {})),
  onNudge: (fn) => ipcRenderer.on("frames:nudge", (_e, reason) => fn(reason)),
  onStop: (fn) => ipcRenderer.on("frames:stop", () => fn()),
  pick: (id) => ipcRenderer.invoke("frames:pick", String(id)),
  frame: (meta, bytes) => ipcRenderer.send("frames:frame", meta, bytes),
  // 26.13: older Windows can't leave Doom's windows out of a capture: hide them for the moment.
  hide: (on) => ipcRenderer.invoke("frames:hide", !!on),
  log: (line) => ipcRenderer.send("frames:log", String(line).slice(0, 300)),
});
