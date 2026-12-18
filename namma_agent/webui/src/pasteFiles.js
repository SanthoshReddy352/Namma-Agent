// Files from a paste or a drop, for the composer's attachments.
//
// Ctrl+V of a screenshot gives one image file (Chromium names it "image.png");
// Ctrl+V of files copied in File Explorer gives the files themselves, with their
// real names and types (checked in the desktop app's Electron 45 on Windows:
// CF_HDROP arrives in clipboardData.files). Both go through the same upload as
// the attach button.
//
// A copy from Word, Excel or a slide carries the text AND a picture of it; that
// paste is text, so files are only taken when the clipboard has no plain text.

export const MAX_ATTACH_MB = 50;          // the server's default server.max_upload_mb
export const MAX_FILES_PER_PASTE = 10;

/** The files in a DataTransfer (clipboardData or a drop), or []. */
export function transferFiles(dt) {
  if (!dt) return [];
  const files = Array.from(dt.files || []);
  if (files.length) return files;
  // Some hosts list pasted files only as items.
  return Array.from(dt.items || [])
    .filter((it) => it && it.kind === "file")
    .map((it) => it.getAsFile?.())
    .filter(Boolean);
}

/** The files a paste should attach ([] = let the text paste happen as usual). */
export function pastedFiles(clipboardData) {
  if (!clipboardData) return [];
  const text = typeof clipboardData.getData === "function" ? clipboardData.getData("text/plain") : "";
  if (text && text.trim()) return [];
  return transferFiles(clipboardData);
}

const pad = (n) => String(n).padStart(2, "0");
const EXT = { "image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/bmp": "bmp" };

/** A pasted screenshot's generic "image.png" becomes "pasted-image-<date>-<time>.png". */
export function nameForPaste(file, now = new Date(), n = 0) {
  const name = file?.name || "";
  const generic = !name || /^image\.(png|jpe?g|gif|webp|bmp)$/i.test(name);
  if (!generic) return name;
  const ext = EXT[file?.type] || (name.split(".").pop() || "png").toLowerCase();
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}${pad(now.getSeconds())}`;
  return `pasted-image-${stamp}${n ? `-${n + 1}` : ""}.${ext}`;
}

/** Give pasted screenshots a readable, distinct name (other files keep theirs). */
export function renamePasted(files, now = new Date()) {
  return files.map((f, i) => {
    const name = nameForPaste(f, now, i);
    if (name === f.name) return f;
    try { return new File([f], name, { type: f.type, lastModified: f.lastModified }); } catch { return f; }
  });
}

/** Split files into the ones to upload and a message about the rest ("" when all are fine). */
export function checkFiles(files, { maxMb = MAX_ATTACH_MB, maxFiles = MAX_FILES_PER_PASTE } = {}) {
  const limit = maxMb * 1024 * 1024;
  const ok = [];
  const problems = [];
  for (const f of files) {
    if (!f) continue;
    if (ok.length >= maxFiles) { problems.push(`only ${maxFiles} files at a time`); break; }
    if (!f.size) problems.push(`${f.name || "a file"} is empty (a folder can't be attached)`);
    else if (f.size > limit) problems.push(`${f.name} is over ${maxMb} MB`);
    else ok.push(f);
  }
  return { ok, error: problems.length ? `Not attached: ${problems.join("; ")}.` : "" };
}

/** True when a key/paste event targets some other text field (not the composer's own). */
export function isOtherEditable(target, own) {
  if (!target || target === own) return false;
  const tag = (target.tagName || "").toUpperCase();
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || !!target.isContentEditable;
}
