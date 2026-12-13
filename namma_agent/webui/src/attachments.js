// The note that lists a turn's uploads in the user message. Pictures are attached to
// the model as images (core/images.py), so they're named as images to LOOK at:
// "use read_document" on a screenshot sent models off to OCR and shell commands.
const IMAGE_RE = /\.(png|jpe?g|webp|gif)$/i;

export function attachmentBlock(attachments = []) {
  const images = attachments.filter((a) => IMAGE_RE.test(a.path || ""));
  const docs = attachments.filter((a) => !IMAGE_RE.test(a.path || ""));
  const parts = [];
  if (images.length) {
    parts.push(`[Attached image(s) — shown to you with this message; look at them directly]:\n${images.map((a) => `- ${a.path}`).join("\n")}`);
  }
  if (docs.length) {
    parts.push(`[Attached document(s) — use read_document to read each]:\n${docs.map((a) => `- ${a.path}`).join("\n")}`);
  }
  return parts.join("\n\n");
}
