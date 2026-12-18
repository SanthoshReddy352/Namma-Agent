"use strict";
const { contextBridge, ipcRenderer } = require("electron");
contextBridge.exposeInMainWorld("bench", {
  onStart: (fn) => ipcRenderer.on("start", (_e, a) => fn(a)),
  done: (r) => ipcRenderer.send("done", r),
  streaming: () => ipcRenderer.send("streaming"),
});
