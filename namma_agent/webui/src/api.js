import { useCallback, useEffect, useRef, useState } from "react";
import { playSound } from "./sounds.js";
import { notify } from "./notify.js";
import { createHandsFree, handsFreeSupported } from "./handsfree.js";
import { createTokenBatcher } from "./tokenBatcher.js";
import { speak, stopSpeaking } from "./voice.js";
import { lastPrompt, promptKey } from "./promptGroups.js";
import { listStartedChatNow, mergeSessions } from "./sessionList.js";
import { restoreLiveTurn } from "./liveTurn.js";
import { attachmentBlock } from "./attachments.js";

// ── Access token (Phase 6a — self-hosted servers) ────────────────────────────
// When the backend has server.auth_token / NAMMA_AUTH_TOKEN set, every /api/*
// call and the websocket must carry it. The token lives in localStorage (the
// unlock screen writes it); locally-run instances have no token and none of
// this activates.
const TOKEN_KEY = "namma_auth_token";
export const getAuthToken = () => { try { return localStorage.getItem(TOKEN_KEY) || ""; } catch { return ""; } };
export const setAuthToken = (t) => { try { localStorage.setItem(TOKEN_KEY, t || ""); } catch { /* private mode */ } };

export function wsURL() {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const t = getAuthToken();
  return `${proto}://${location.host}/ws${t ? `?token=${encodeURIComponent(t)}` : ""}`;
}

async function j(url, opts) {
  try {
    const t = getAuthToken();
    const r = await fetch(url, t
      ? { ...(opts || {}), headers: { ...((opts || {}).headers || {}), "X-Namma-Token": t } }
      : opts);
    if (r.status === 401) {
      // Tell the app shell to show the unlock screen; callers just see null.
      window.dispatchEvent(new CustomEvent("namma-auth-required"));
      return null;
    }
    return await r.json();
  } catch {
    return null;
  }
}

// ── REST helpers ────────────────────────────────────────────────────────────
export const fetchConfig = () => j("/api/config");
export const fetchSettings = () => j("/api/settings");
export const saveSettings = (config, env) =>
  j("/api/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ config, env }) });
export const clearMemory = (scope) =>
  j("/api/memory/clear", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ scope }) });
export const fetchProviders = () => j("/api/providers");
export const fetchEnvStatus = (keys) => j(`/api/env_status?keys=${encodeURIComponent((keys || []).join(","))}`);
// WhatsApp panel (redesign 2026-11-27): one status endpoint for both backends.
const _wa = (path, body) =>
  j(`/api/whatsapp/${path}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
export const fetchWhatsappStatus = () => j("/api/whatsapp/status");
export const setWhatsappMode = (mode) => _wa("mode", { mode });
export const setWhatsappNumber = (number) => _wa("number", { number });
// action: start | retry | relink | unlink | stop; phone → a pairing code instead of a QR
export const whatsappLink = (action, phone = "") => _wa("link", { action, phone });
export const whatsappVerify = () => _wa("verify");
export const whatsappTest = (text = "") => _wa("test", { text });
export const fetchConfiguredModels = () => j("/api/configured_models");
// Phase 15.4: model prices for the per-turn cost, and the rupee rate.
export const fetchDoomSettings = () => j("/api/doom/settings");
export const saveDoomSettings = (changes) =>
  j("/api/doom/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(changes) });
// 26.12: "Check my setup" (parts: null = the PC's parts; ["model"] after its cost was shown).
export const runDoomCheck = (parts) =>
  j("/api/doom/check", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(parts ? { parts } : {}) });
export const fetchDoomCheckCost = () => j("/api/doom/check/cost");
// 26.10: where Doom's pictures go, and the once-per-provider OK.
export const fetchDoomDestination = () => j("/api/doom/destination");
export const saveDoomConsent = (provider, allow = true) =>
  j("/api/doom/consent", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ provider, allow }) });
export const fetchPricing = () => j("/api/pricing");
export const savePricing = (custom, inrPerUsd) =>
  j("/api/pricing", { method: "PUT", headers: { "Content-Type": "application/json" },
                      body: JSON.stringify({ custom, inr_per_usd: inrPerUsd }) });
export const saveConfiguredModels = (models) =>
  j("/api/configured_models", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ models }) });
export const fetchModels = (type, baseUrl = "", apiKey = "") =>
  j(`/api/models?type=${encodeURIComponent(type)}&base_url=${encodeURIComponent(baseUrl)}` +
    (apiKey ? `&api_key=${encodeURIComponent(apiKey)}` : ""));
// List a configured provider's models — server resolves its base_url + key.
export const fetchModelsForProvider = (providerId) =>
  j(`/api/models?provider_id=${encodeURIComponent(providerId)}`);
export const fetchConfiguredProviders = () => j("/api/configured_providers");
export const saveConfiguredProviders = (providers) =>
  j("/api/configured_providers", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ providers }) });
export const listSessions = () => j("/api/sessions");
// Sidebar label for a chat that has started but has no reply/title yet
// (mirrors core/memory.py UNTITLED_SESSION).
export const UNTITLED_SESSION = "Untitled session";
// Cross-chat keyword search (the sidebar search box): [{session_id, title, snippet, ...}]
export const searchChats = (q) => j(`/api/search?q=${encodeURIComponent(q)}`);
export const loadSession = (id) => j(`/api/sessions/${id}`);
export const deleteSession = (id) => j(`/api/sessions/${id}`, { method: "DELETE" });
export const shutdownApi = () => j("/api/shutdown", { method: "POST" });
// Start-on-login (Phase 5): HKCU Run key on Windows, XDG autostart on Linux.
export const fetchAutostart = () => j("/api/autostart");
export const setAutostart = (enabled) =>
  j("/api/autostart", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) });

// ── Comms gateway (inbound messaging service) ────────────────────────────────
export const fetchCommsStatus = () => j("/api/comms/status");
export const startComms = () => j("/api/comms/start", { method: "POST" });
export const stopComms = () => j("/api/comms/stop", { method: "POST" });
// Per-channel trust level (owner/trusted/untrusted) — persisted + applied live.
export const setChannelTrust = (channel, level) =>
  j("/api/comms/trust", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ channel, level }) });
// The Security tab's one payload: trust, sandbox, secrets (names), quarantine, audit.
export const fetchSecurityOverview = () => j("/api/security/overview");
// Phase 17.5: the typed vault — handles and metadata only, never values.
export const fetchVaultEntries = () => j("/api/vault");
export const addVaultEntry = (body) => j("/api/vault", {
  method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});
export const updateVaultEntry = (handle, body) => j(`/api/vault?handle=${encodeURIComponent(handle)}`, {
  method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});
export const removeVaultEntry = (handle) => j(`/api/vault?handle=${encodeURIComponent(handle)}`, { method: "DELETE" });
// Phase 18: the Connector Hub — sign-in, accounts, toggles, custom connectors.
const cjson = (url, body, method = "POST") => j(url, {
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}),
});
// Phase 24: Lab switches.
export const fetchLab = () => j("/api/lab");
export const saveLab = (body) => cjson("/api/lab", body);
export const fetchMesh = () => j("/api/mesh");
export const fetchCloudBrowser = () => j("/api/cloud-browser");
export const saveCloudBrowser = (cdp_url) => cjson("/api/cloud-browser", { cdp_url });
// BUG-38/39: open a page in the agent's own browser (to sign in there via the live view).
export const openAgentBrowser = (url) => cjson("/api/browser/open", { url });
export const fetchMailbox = () => j("/api/mailbox");
export const fetchOpenCommerce = () => j("/api/open-commerce");
export const saveOpenCommerce = (body) => cjson("/api/open-commerce", body);
export const newCommerceKeys = () => cjson("/api/open-commerce/keys", {});
export const saveMailboxSenders = (allowed_senders) => cjson("/api/mailbox/settings", { allowed_senders });
export const newMailboxSecret = () => cjson("/api/mailbox/secret", {});
export const deleteMail = (id) => j(`/api/mailbox/${encodeURIComponent(id)}`, { method: "DELETE" });
// Phase 23: spending, payments, phone approval keys, undo.
export const fetchSpending = () => j("/api/spending");
export const saveSpending = (caps) => cjson("/api/spending", { caps });
export const paymentResult = (id, body) => cjson(`/api/payments/${encodeURIComponent(id)}/result`, body);
export const setApprovalMode = (mode) => cjson("/api/approvals/mode", { mode });
export const revokeApprovalKey = (deviceId) => j(`/api/approvals/keys/${encodeURIComponent(deviceId)}`, { method: "DELETE" });
export const fetchUndo = (sessionId = "") => j(`/api/undo${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`);
export const runUndo = (id) => cjson(`/api/undo/${encodeURIComponent(id)}`, {});

export const fetchConnectors = () => j("/api/connectors");
export const connectConnector = (id, body) => cjson(`/api/connectors/${encodeURIComponent(id)}/connect`, body);
export const pollConnectorDevice = (id, flowId) => cjson(`/api/connectors/${encodeURIComponent(id)}/device/poll`, { flow_id: flowId });
export const setConnectorCredential = (id, value, label) => cjson(`/api/connectors/${encodeURIComponent(id)}/credential`, { value, label });
export const updateConnector = (id, body) => cjson(`/api/connectors/${encodeURIComponent(id)}`, body, "PATCH");
export const testConnector = (id, account) => cjson(`/api/connectors/${encodeURIComponent(id)}/test`, { account });
export const disconnectConnector = (id, account) => j(`/api/connectors/${encodeURIComponent(id)}?account=${encodeURIComponent(account || "")}`, { method: "DELETE" });
export const saveCustomConnector = (body) => cjson("/api/connectors/custom", body);
export const deleteCustomConnector = (id) => j(`/api/connectors/custom/${encodeURIComponent(id)}`, { method: "DELETE" });
export const exportConnector = (id, asPlugin = false) => j(`/api/connectors/${encodeURIComponent(id)}/export${asPlugin ? "?plugin=true" : ""}`);
// 18.7 aggregator add-ons (Composio, Pipedream Connect, Nango).
export const fetchAddons = () => j("/api/connectors/addons");
export const updateAddon = (id, body) => cjson(`/api/connectors/addons/${encodeURIComponent(id)}`, body, "PATCH");
// 18.11 plugin bundles: preview (the permission prompt), install with the approved digest.
export const fetchPlugins = () => j("/api/plugins");
export const previewPlugin = (src) => cjson("/api/plugins/preview", src);
export const installPlugin = (src, approvedDigest) => cjson("/api/plugins/install", { ...src, approved_digest: approvedDigest });
export const uninstallPlugin = (name) => j(`/api/plugins/${encodeURIComponent(name)}`, { method: "DELETE" });
export const importConnector = (bundle, confirmed) => cjson("/api/connectors/import", { bundle, confirmed });
export const discoverConnector = (service) => cjson("/api/connectors/discover", { service });
export const signInMcpServer = (name) => cjson(`/api/mcp/servers/${encodeURIComponent(name)}/sign-in`, {});
// Phase 20: the attention budget (Settings → Proactivity) and the Tasks inbox.
export const fetchProactivity = () => j("/api/proactivity");
export const saveProactivity = (body) => cjson("/api/proactivity", body, "PUT");
export const nudgeFeedback = (id, outcome) =>
  cjson(`/api/proactivity/nudges/${encodeURIComponent(id)}/feedback`, { outcome });
export const setFocus = (on, minutes = 0) => cjson("/api/proactivity/focus", { on, minutes });
export const resetAttentionWeights = (category = "") => cjson("/api/proactivity/weights/reset", { category });
export const sendBriefNow = (slot = "morning") => cjson("/api/proactivity/brief", { slot });
export const fetchLatestBrief = () => j("/api/proactivity/brief/latest");
// Opening a run's result tells the attention budget its nudge was worth sending.
export const markRunOpened = (runId) =>
  cjson(`/api/proactivity/runs/${encodeURIComponent(runId)}/opened`, {}).catch(() => null);
export const fetchTasks = (status = "", kind = "") =>
  j(`/api/tasks?status=${encodeURIComponent(status)}&kind=${encodeURIComponent(kind)}`);
export const addTask = (body) => cjson("/api/tasks", body);
export const updateTask = (id, body) => cjson(`/api/tasks/${id}`, body);
export const approveTask = (id) => cjson(`/api/tasks/${id}/approve`, {});
export const deleteTask = (id) => j(`/api/tasks/${id}`, { method: "DELETE" });
// Phase 17: the action gate's standing rules (Settings → Rules).
export const fetchPolicy = () => j("/api/policy");
export const savePolicy = (body) => j("/api/policy", {
  method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
});
// Opt-in: move secret-looking .env entries into the OS vault.
export const migrateSecrets = (scrub = false) =>
  j("/api/secrets/migrate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ scrub }) });

// ── Background-work status + routines ────────────────────────────────────────
// One glance at every background subsystem (memory writer, consolidator,
// routines, background tasks, reminders, comms) + a 7-day token-usage summary.
export const fetchStatus = () => j("/api/status");
export const listRoutines = () => j("/api/routines");
export const toggleRoutine = (id, enabled) =>
  j("/api/routines/toggle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, enabled }) });
export const deleteRoutine = (id) => j(`/api/routines/${id}`, { method: "DELETE" });
export const runRoutine = (id) => j(`/api/routines/${id}/run`, { method: "POST" });

// ── Event watchers (trigger + "does it matter" gate + action → comms) ─────────
export const listWatchers = () => j("/api/watchers");
export const toggleWatcher = (id, enabled) =>
  j("/api/watchers/toggle", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ id, enabled }) });
export const deleteWatcher = (id) => j(`/api/watchers/${id}`, { method: "DELETE" });
export const runWatcher = (id) => j(`/api/watchers/${id}/run`, { method: "POST" });

// ── Automation run history (Phase 16): every routine / watcher / reminder /
// background run, newest first. Live starts and finishes arrive over /ws and are
// re-broadcast as "namma-automation-run" window events.
export const listAutomationRuns = ({ kind = "", id = "", status = "", since = null, limit = 50, offset = 0 } = {}) => {
  const q = new URLSearchParams();
  if (kind) q.set("kind", kind);
  if (id !== "" && id != null) q.set("id", String(id));
  if (status) q.set("status", status);
  if (since != null) q.set("since", String(since));
  q.set("limit", String(limit));
  q.set("offset", String(offset));
  return j(`/api/automations/runs?${q}`);
};
export const getAutomationRun = (runId) => j(`/api/automations/runs/${encodeURIComponent(runId)}`);
export const retryAutomationRun = (runId) =>
  j(`/api/automations/runs/${encodeURIComponent(runId)}/retry`, { method: "POST" });

// ── Checkpoints (Phase 7b): undo what a tool did to your files ──────────────
export const listCheckpoints = (sessionId = "") =>
  j(`/api/checkpoints${sessionId ? `?session_id=${encodeURIComponent(sessionId)}` : ""}`);
export const restoreCheckpoint = (id) => j(`/api/checkpoints/${id}/restore`, { method: "POST" });
export const deleteCheckpoint = (id) => j(`/api/checkpoints/${id}`, { method: "DELETE" });

// ── Learning settings (weekly-review schedule + Learning-Room knobs) ─────────
export const fetchLearningSettings = () => j("/api/learning_settings");
export const saveLearningSettings = (settings) =>
  j("/api/learning_settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ settings }) });

// ── Weekly self-review (report + metric trend + proposals) ────────────────────
export const fetchSelfReview = () => j("/api/self_review");
export const runSelfReview = () => j("/api/self_review/run", { method: "POST" });
export const resolveProposal = (id, action) =>
  j(`/api/self_review/proposals/${id}/${action}`, { method: "POST" });

// ── Version + self-update ─────────────────────────────────────────────────────
export const fetchVersion = () => j("/api/version");
export const checkUpdate = () => j("/api/update/check");
export const applyUpdate = () => j("/api/update/apply", { method: "POST" });
export const uninstallApp = (scope) =>
  j("/api/uninstall", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ scope }) });

// ── Linked devices / gateway (Phase 8) ───────────────────────────────────────
export const fetchDevices = () => j("/api/devices");
// The key this client reaches the agent with (master token or this device's own key).
export const fetchAccessKey = () => j("/api/devices/access-key");
// A one-time pairing code typed on the token screen links this browser as a device.
export const looksLikePairingCode = (s) => /^[A-Za-z0-9]{4}[- ]?[A-Za-z0-9]{4}$/.test(String(s || "").trim());
export async function pairThisBrowser(code) {
  const r = await fetch("/api/devices/pair", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ code: String(code).trim(), name: "Browser", platform: "web" }) });
  const body = await r.json().catch(() => ({}));
  if (!r.ok || !body.token) throw new Error(body.error || "That code didn't work.");
  return body.token;
}
export const createPairing = (url = "") =>
  j("/api/devices/pairing", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(url ? { url } : {}) });
export const revokeDevice = (id) => j(`/api/devices/${encodeURIComponent(id)}`, { method: "DELETE" });
export const renameDevice = (id, name) =>
  j(`/api/devices/${encodeURIComponent(id)}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) });
export const fetchGatewaySettings = () => j("/api/gateway/settings");
export const setLanAccess = (enabled, port = 8765) =>
  j("/api/gateway/lan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled, port }) });
export const setTunnel = (kind) =>
  j("/api/gateway/tunnel", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ kind }) });
export const saveGatewaySettings = (public_url) =>
  j("/api/gateway/settings", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ public_url }) });

// ── Personas ─────────────────────────────────────────────────────────────────
const _post = (url, body) =>
  j(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
export const fetchPersonas = () => j("/api/personas");
export const fetchPersona = (id) => j(`/api/personas/${encodeURIComponent(id)}`);
export const setPersona = (id) => _post("/api/persona", { id });
export const savePersona = (persona) => _post("/api/personas", persona);
export const generatePersona = (description) => _post("/api/personas/generate", { description });
export const deletePersona = (id) => j(`/api/personas/${encodeURIComponent(id)}`, { method: "DELETE" });

// ── Projects + chat organisation ────────────────────────────────────────────
const jpost = (url, body) =>
  j(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
const jpatch = (url, body) =>
  j(url, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });

export const listProjects = () => j("/api/projects");
export const createProject = (name, description = "") => jpost("/api/projects", { name, description });
export const getProject = (id) => j(`/api/projects/${id}`);
export const updateProject = (id, fields) => jpatch(`/api/projects/${id}`, fields);
export const deleteProject = (id) => j(`/api/projects/${id}`, { method: "DELETE" });
export const newProjectSession = (id) => jpost(`/api/projects/${id}/sessions`);
export const addProjectMemory = (id, content) => jpost(`/api/projects/${id}/memory`, { content });
// Switch a project chat to another configured model: the server recaps the
// current session and returns a fresh session id (seeded with that recap, kept in
// the same project) to open — the exact mirror of switchLearningModel.
export const switchProjectModel = (sessionId, model) =>
  jpost("/api/projects/switch_model", { session_id: sessionId, model });
export const deleteScopeMemory = (entryId) => j(`/api/scope_memory/${entryId}`, { method: "DELETE" });
export const renameSession = (id, title) => jpatch(`/api/sessions/${id}`, { title });
// Download the whole chat (transcript + generated media) as a zip. A plain
// navigation, not fetch — the browser streams it straight to a file, and the
// server's Content-Disposition names it after the chat.
export function downloadChat(id) {
  const a = document.createElement("a");
  a.href = `/api/sessions/${encodeURIComponent(id)}/export`;
  a.download = "";
  document.body.appendChild(a);
  a.click();
  a.remove();
}
export const fileChat = (id, projectId) => jpost(`/api/sessions/${id}/project`, { project_id: projectId });

// ── Learning Room ───────────────────────────────────────────────────────────
export const listLearning = () => j("/api/learning");
export const createLearning = (topic, depth = "solid") => jpost("/api/learning", { topic, depth });
export const getLearning = (id) => j(`/api/learning/${id}`);
export const deleteLearning = (id) => j(`/api/learning/${id}`, { method: "DELETE" });
export const updateLearningPlan = (id, modules) => jpatch(`/api/learning/${id}/plan`, { modules });
export const learningModuleSession = (id, moduleId) => jpost(`/api/learning/${id}/module/${moduleId}/session`);
export const learningPathSession = (id) => jpost(`/api/learning/${id}/session`);
// Switch a learning thread to another configured model: the server recaps the
// current session and returns a fresh session id (seeded with that recap) to open.
export const switchLearningModel = (sessionId, model) =>
  jpost("/api/learning/switch_model", { session_id: sessionId, model });
export const recordLearningQuiz = (id, body) => jpost(`/api/learning/${id}/quiz`, body);
// Phase 12-13: locked rooms (Magister / Paedagogus / Faber / Mensor).
export const getRoomsCatalog = () => j("/api/rooms/catalog");
export const getLearningStudio = (id) => j(`/api/learning/${id}/studio`);
export const openDoubtDesk = (topicId, moduleId) => jpost(`/api/learning/${topicId}/module/${moduleId}/doubts`);
export const resolveMisconception = (id, mid) => jpost(`/api/learning/${id}/misconceptions/${mid}/resolve`);
export const getProjectAgent = (id) => j(`/api/projects/${id}/agent`);
export const setProjectAgent = (id, body) => jpost(`/api/projects/${id}/agent`, body);
export const getSessionChanges = (sid) => j(`/api/sessions/${sid}/changes`);
export const revertSessionChange = (sid, path) => jpost(`/api/sessions/${sid}/changes/revert`, { path });
export const deleteTeachingPreference = (id, index) =>
  j(`/api/learning/${id}/preferences/${index}`, { method: "DELETE" });

export async function createLearningFromDocument(file) {
  const form = new FormData();
  form.append("file", file);
  return j("/api/learning/from_document", { method: "POST", body: form });
}

// ── Project documents (multi-document RAG) ──────────────────────────────────
export async function uploadProjectDocument(projectId, file) {
  const form = new FormData();
  form.append("file", file);
  return j(`/api/projects/${projectId}/documents`, { method: "POST", body: form });
}
export const deleteProjectDocument = (projectId, docId) =>
  j(`/api/projects/${projectId}/documents/${docId}`, { method: "DELETE" });
export const trustProjectDocument = (projectId, docId) =>
  jpost(`/api/projects/${projectId}/documents/${docId}/trust`);

export async function uploadFile(file) {
  const form = new FormData();
  form.append("file", file);
  return j("/api/upload", { method: "POST", body: form });
}

// ── Skill & Tool packs (export / import) ─────────────────────────────────────
export const fetchPackItems = () => j("/api/pack/items");
export const exportPack = (skills, tools) => jpost("/api/pack/export", { skills, tools });
export const packDownloadUrl = (filename) => `/api/pack/download/${encodeURIComponent(filename)}`;
export async function inspectPack(file) {
  const form = new FormData();
  form.append("file", file);
  return j("/api/pack/inspect", { method: "POST", body: form });
}
export async function installPack(file, { approvedTools = [], skills = null, overwrite = false } = {}) {
  const form = new FormData();
  form.append("file", file);
  form.append("approved_tools", (approvedTools || []).join(","));
  if (skills !== null) form.append("skills", (skills || []).join(","));
  form.append("overwrite", overwrite ? "true" : "false");
  return j("/api/pack/install", { method: "POST", body: form });
}

// ── Skills (Settings → Skills tab) ───────────────────────────────────────────
export const listSkills = () => j("/api/skills");
export const toggleSkill = (name, enabled) => jpost("/api/skills/toggle", { name, enabled });
// Discard a learned skill — used by the drafts review queue's "Discard".
export const deleteSkill = (name) => jpost("/api/skills/delete", { name });

// ── Tools / toolsets (Settings → Toolsets tab) ───────────────────────────────
export const listTools = () => j("/api/tools");
export const toggleTool = (name, enabled) => jpost("/api/tools/toggle", { name, enabled });
export const toggleToolset = (category, enabled) => jpost("/api/toolset/toggle", { category, enabled });
export const setToolProfile = (profile) => jpost("/api/tools/profile", { profile });
// ── Sub-agent runs (Phase 3 delegation runtime) ──────────────────────────────
export const listRuns = (sessionId = "", limit = 30) =>
  j(`/api/runs?session_id=${encodeURIComponent(sessionId)}&limit=${limit}`);
export const cancelRun = (id) => jpost(`/api/runs/${encodeURIComponent(id)}/cancel`, {});
// A visual (mermaid / chart / sandboxed HTML / A2UI) failed to render: the server
// tells the model on its next turn so it can fix it.
export const reportRenderError = (body) => jpost("/api/render_error", body);
// Message actions (Phase 4).
export const deleteTurn = (sid, turnId) =>
  j(`/api/sessions/${encodeURIComponent(sid)}/turns/${turnId}`, { method: "DELETE" });
export const truncateFrom = (sid, turnId) =>
  jpost(`/api/sessions/${encodeURIComponent(sid)}/truncate`, { from_turn_id: turnId });
export const branchFrom = (sid, turnId) =>
  jpost(`/api/sessions/${encodeURIComponent(sid)}/branch`, { upto_turn_id: turnId });
export const setToolSearchMode = (mode) => jpost("/api/tools/search", { mode });

// ── MCP servers (Settings → MCP) ───────────────────────
export const fetchMcp = () => j("/api/mcp");
export const reloadMcp = () => jpost("/api/mcp/reload");
export const toggleMcpServer = (name, enabled) => jpost("/api/mcp/server/toggle", { name, enabled });
// Phase 5 — MCP setup: validation, the add-server wizard, import, detection.
export const validateMcp = (servers) => jpost("/api/mcp/validate", { servers });
export const saveMcpServers = (servers) => jpost("/api/mcp/servers", { servers });
export const addMcpServer = (server, replace = false) => jpost("/api/mcp/server/add", { server, replace });
export const removeMcpServer = (name) => jpost("/api/mcp/server/remove", { name });
export const importMcp = (config, url = "") => jpost("/api/mcp/import", { config, url });
export const detectMcp = () => j("/api/mcp/detect");
export const mcpCatalog = () => j("/api/mcp/catalog");
export const buildMcpPreset = (preset, params = {}, name = "") => jpost("/api/mcp/preset", { preset, params, name });

// Phase 5 — setup: secrets go ONLY through saveSecret (straight to the vault).
export const saveSecret = (name, value) => jpost("/api/setup/secret", { name, value });
// Settings → Security: add, replace or delete any vault secret by name.
export const setVaultSecret = (name, value) => jpost("/api/secrets", { name, value });
export const deleteVaultSecret = (name) => j(`/api/secrets/${encodeURIComponent(name)}`, { method: "DELETE" });
export const setupStatus = (google = true) => j(`/api/setup/status?google=${google}`);
export const setupIntegrations = (google = true) => j(`/api/setup/integrations?google=${google}`);
export const verifyProvider = (provider, model = "") => jpost("/api/setup/verify", { provider, model });
export const onboardProvider = (type, model, key = "", base_url = "") =>
  jpost("/api/setup/onboard", { type, model, key, base_url });
export const fetchOnboarding = () => j("/api/onboarding");
export const fetchProviderCatalog = () => j("/api/providers");
export const listProviderModels = (type, base_url = "") =>
  j(`/api/models?type=${encodeURIComponent(type)}&base_url=${encodeURIComponent(base_url)}`);

// Phase 5 — skills marketplace.
export const skillsMarket = () => j("/api/skills/market");
// Fetching a skill goes out to GitHub; never leave the UI on "Fetching…"
// forever — give up after 90 s (the server's own fetch budget is 60 s).
const jpostTimed = (url, body, ms = 90000) => {
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), ms);
  return j(url, { method: "POST", headers: { "Content-Type": "application/json" },
                  body: JSON.stringify(body || {}), signal: ctl.signal })
    .finally(() => clearTimeout(timer));
};
export const previewSkill = (url) => jpostTimed("/api/skills/market/preview", { url });
export const installSkill = (url, overwrite = false) => jpostTimed("/api/skills/market/install", { url, overwrite });

// ── Engram memory (Memory tab — native engine, always on) ────────────────────
export const memoryStatus = () => j("/api/memory/status");
export const memoryRecall = (query, topK = 8, includeExpired = false) =>
  jpost("/api/memory/recall", { query, top_k: topK, include_expired: includeExpired });
export const memoryRemember = (text) => jpost("/api/memory/remember", { text });
export const memoryConsolidate = () => jpost("/api/memory/consolidate", {});
export const memoryForget = (opts = {}) => jpost("/api/memory/forget", opts);
export const memoryGraph = (includeExpired = false, asOf = "") =>
  j(`/api/memory/graph?include_expired=${includeExpired}&as_of=${encodeURIComponent(asOf)}`);
// Phase 10 graph primitives: schema, ranking, one entity's neighbourhood,
// search, and the two entity-management writes (merge, rename/retype).
export const memoryGraphSchema = () => j("/api/memory/graph/schema");
export const memoryGraphRanked = (limit = 50, includeSelf = true) =>
  j(`/api/memory/graph/ranked?limit=${limit}&include_self=${includeSelf}`);
export const memoryGraphEntity = (id) => j(`/api/memory/graph/entity/${encodeURIComponent(id)}`);
export const memoryGraphSearch = (q, limit = 20) =>
  j(`/api/memory/graph/search?q=${encodeURIComponent(q)}&limit=${limit}`);
export const memoryGraphMerge = (source, target) => jpost("/api/memory/graph/merge", { source, target });
export const memoryGraphUpdateEntity = (id, body) =>
  jpost(`/api/memory/graph/entity/${encodeURIComponent(id)}`, body);
export const memoryGraphRebuild = () => jpost("/api/memory/graph/rebuild", {});
export const memoryItems = (kind = "", includeExpired = false) =>
  j(`/api/memory/items?kind=${encodeURIComponent(kind)}&include_expired=${includeExpired}`);
export const memoryLowQuality = (limit = 50) =>
  j(`/api/memory/low_quality?limit=${limit}`);
export const memoryCore = () => j("/api/memory/core");
export const saveMemoryCore = (body) => jpost("/api/memory/core", body);
export const memoryEnvironment = (refresh = false) =>
  j(`/api/memory/environment?refresh=${refresh}`);

// ── Memory settings (the single Settings → Memory section) ───────────────────
// Phase 7c — the write-approval queue (facts the agent inferred on its own).
export const memoryPending = (limit = 100) => j(`/api/memory/pending?limit=${limit}`);
export const resolveMemoryPending = (opts = {}) =>
  jpost("/api/memory/pending/resolve", opts);

export const fetchMemorySettings = () => j("/api/memory/settings");
export const saveMemorySettings = (settings) => jpost("/api/memory/settings", { settings });

let _id = 0;
const nextId = () => `m${++_id}`;

// Strip markdown so browser TTS reads words, not symbols.
function toPlainText(md) {
  return (md || "")
    .replace(/```[\s\S]*?```/g, ". code block. ")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^\s{0,3}#{1,6}\s+/gm, "")
    .replace(/[*_>#]/g, "")
    .replace(/\n{2,}/g, ". ")
    .replace(/\s+/g, " ")
    .trim();
}

// Speak via the browser's built-in TTS (Web Speech API). No server, no deps.
// Narration / auto-read uses the OS voice (falls back to the browser's) —
// see voice.js (Phase 9).
function browserSpeak(text) { speak(text); }
const browserHush = () => stopSpeaking();

const EMPTY = { messages: [], timeline: [], status: "idle", streamId: null };
const EMPTY_OBJ = Object.freeze({});
const blank = () => ({ messages: [], timeline: [], status: "idle", streamId: null });
const isProvisional = (k) => typeof k === "string" && k.startsWith("ref");
const LAST_SESSION_KEY = "namma-current-session";
const SERVER_ID_KEY = "namma-server-id";
// The "active model" — the brain the user last picked. New chats inherit it so a
// model choice sticks across chats instead of snapping back to the first profile.
const ACTIVE_MODEL_KEY = "namma-active-model";

/**
 * Core hook: one WebSocket turn channel feeding *per-session* state. Every chat
 * keeps its own messages / timeline / status, keyed by session id, so a turn
 * started in one chat keeps streaming while you read another, and several chats
 * can run at once. Events are routed by the `session_id` the server tags on each
 * message. A brand-new chat is held under a provisional `ref…` key until the
 * server assigns a real session id (`session_started`).
 */
// Events that belong to one turn (and only make sense for that turn's bubble,
// timeline and status). Session-level events — sub-agent runs, titles, history
// changes, learning signals — are never filtered.
const TURN_SCOPED = new Set([
  "token", "preamble", "thinking", "tool_started", "tool_output", "tool_finished",
  "turn_result", "plan_updated", "todo_updated", "reflex", "planner", "tools_trimmed",
  "context_compacted", "turn_budget_exceeded", "prompt_saved", "error", "turn_queued",
  "quiz", "route_suggestion", "lesson_state", "question_graded", "first_token",
]);

/** True when ``msg`` comes from a turn the chat has already moved past: it carries
 * a turn_ref and the chat's current turn has a different one. */
export function isStaleTurnEvent(msg, all) {
  if (!msg || !msg.turn_ref || !TURN_SCOPED.has(msg.type)) return false;
  const key = msg.session_id;
  const slice = key && all ? all[key] : null;
  if (!slice || !slice.turnRef) return false;
  return slice.turnRef !== msg.turn_ref;
}

/** Finalize the reply of a turn the chat moved past (a prompt was queued behind
 * it). Its bubble is updated in place when it is still there; when it never
 * streamed, the reply is inserted just before the newest prompt. A bubble that
 * a rewind removed stays removed. */
/** The footer stats of a finished turn (Phase 15.4/15.5): time to first token,
 * tokens and cache reads for the WHOLE turn (sub-agents included), the cost
 * (null when no price is known), and what it was spent on. */
/** Milliseconds from a monotonic clock (performance.now when available). */
export const nowMs = () => (typeof performance !== "undefined" && performance.now
  ? performance.now() : Date.now());

/** Seconds since ``sentAt`` (a nowMs() stamp), less any time an approval card
 * waited for the user before the answer began (owner decision D-8). */
export const clientTtftSince = (sentAt, approval = 0) =>
  Math.max(0, (nowMs() - sentAt) / 1000 - (Number(approval) || 0));

/** Add the browser-measured time to first token to a turn's footer meta. */
export function withClientTtft(meta, clientTtft) {
  if (typeof clientTtft !== "number") return meta;
  return { ...(meta || {}), client_ttft: clientTtft };
}

export function turnMeta(msg) {
  const meta = { ttft: msg.ttft, tokens: msg.tokens, cached: msg.cached };
  for (const k of ["cost", "cost_partial", "unpriced", "estimated", "by_kind", "own_tokens", "calls", "cost_inr", "timing", "background"]) {
    if (msg[k] !== undefined) meta[k] = msg[k];
  }
  return meta;
}

/** Phase 15.4: a call the turn caused after its reply was saved (memory writer,
 * chat title, summary) updated that reply's footer. Patch the reply with that
 * saved turn id; if the reply isn't stamped with its id yet (turn_result still on
 * its way), keep the numbers until it is. */
export function applyTurnUsage(cur, assistantTurnId, stats) {
  const messages = cur.messages || [];
  const i = messages.findIndex((m) => m.role === "assistant" && m.dbId === assistantTurnId);
  if (i < 0) return { pendingUsage: { ...(cur.pendingUsage || {}), [assistantTurnId]: stats } };
  const next = [...messages];
  next[i] = { ...next[i], meta: { ...(next[i].meta || {}), ...stats } };
  return { messages: next };
}

export function finalizeOrphan(cur, msg) {
  const orphans = { ...(cur.orphans || {}) };
  const bubbleId = orphans[msg.turn_ref];
  delete orphans[msg.turn_ref];
  const messages = [...(cur.messages || [])];
  const filled = { content: msg.content || "", tools: msg.tools_used || [],
                   meta: turnMeta(msg),
                   steps: msg.steps || [], dbId: msg.assistant_turn_id };
  if (bubbleId) {
    const i = messages.findIndex((m) => m.id === bubbleId);
    if (i < 0) return { orphans };
    messages[i] = { ...messages[i], ...filled };
    return { messages, orphans };
  }
  if (!msg.content) return { orphans };
  let u = messages.length - 1;
  while (u >= 0 && messages[u].role !== "user") u--;
  if (u < 0) return { orphans };
  messages.splice(u, 0, { id: "o" + msg.assistant_turn_id, role: "assistant", at: Date.now(), ...filled });
  return { messages, orphans };
}

export function useNammaAgent() {
  const [connected, setConnected] = useState(false);
  const [data, setData] = useState({});           // { [sid]: {messages,timeline,status,streamId} }
  const [currentSid, setCurrentSid] = useState(null); // viewed key (sid | ref… | null=empty)
  const [passwordReq, setPasswordReq] = useState(null);
  const [mode, setMode] = useState("agent");
  const [sessions, setSessions] = useState([]);
  const [shuttingDown, setShuttingDown] = useState(false);
  const [learningSignal, setLearningSignal] = useState(null); // {topic_id, at} — dashboard refresh
  const [voiceOn, setVoiceOn] = useState(false); // browser TTS auto-speak
  // Hands-free mode: wake-word listening + spoken replies (see handsfree.js).
  // NOT restored from localStorage on load — starting the mic needs a user
  // gesture; the toggle in the composer is that gesture.
  const [handsfree, setHandsfreeState] = useState(false);
  const [handsfreeStatus, setHandsfreeStatus] = useState("off"); // listening|awaiting|speaking|denied
  const handsfreeRef = useRef(false);
  handsfreeRef.current = handsfree;
  const hfRef = useRef(null);            // the controller
  const assistantNameRef = useRef(localStorage.getItem("namma-assistant-name") || "Namma Agent");
  const [configuredModels, setConfiguredModels] = useState([]); // switchable brains
  const configuredModelsRef = useRef([]);
  configuredModelsRef.current = configuredModels;
  // The persisted active model — what new chats default to (see ACTIVE_MODEL_KEY).
  const [activeModel, setActiveModel] = useState(() => localStorage.getItem(ACTIVE_MODEL_KEY) || "");
  const activeModelRef = useRef(activeModel);
  activeModelRef.current = activeModel;
  const setActive = useCallback((modelId) => {
    if (!modelId) return;
    activeModelRef.current = modelId;
    setActiveModel(modelId);
    localStorage.setItem(ACTIVE_MODEL_KEY, modelId);
  }, []);
  const voiceRef = useRef(voiceOn);
  voiceRef.current = voiceOn;
  const dataRef = useRef({});                     // synchronous mirror of `data`
  const currentRef = useRef(null);
  currentRef.current = currentSid;
  const wsRef = useRef(null);
  const stopReconnectRef = useRef(false);
  // Event protocol v2: the last event seq we applied and the server boot it
  // belongs to — sent back as `resume` on reconnect so nothing is lost or doubled.
  const seqRef = useRef(0);
  const bootRef = useRef(null);
  const backoffRef = useRef(1500);
  const modeRef = useRef(mode);
  modeRef.current = mode;

  const now = () => Date.now();

  // Immutably update one session's slice (and keep the synchronous mirror fresh).
  const patch = useCallback((key, updater) => {
    if (!key) return;
    setData((all) => {
      const cur = all[key] || blank();
      const next = { ...cur, ...updater(cur) };
      const out = { ...all, [key]: next };
      dataRef.current = out;
      return out;
    });
  }, []);

  const refreshSessions = useCallback(async () => {
    const r = await listSessions();
    // Merge, don't replace: a chat that just started isn't saved server-side yet.
    if (r?.sessions) setSessions((cur) => mergeSessions(r.sessions, cur));
  }, []);

  // State we can't replay any more (server restart, or the gap fell out of the
  // server's event ring): clear stuck spinners and reload the open chat.
  const resync = useCallback(() => {
    setData((all) => {
      let changed = false;
      const out = {};
      for (const [k, v] of Object.entries(all)) {
        if (["thinking", "stopping", "queued"].includes(v.status)) {
          out[k] = { ...v, status: "idle", streamId: null }; changed = true;
        } else out[k] = v;
      }
      if (changed) dataRef.current = out;
      return changed ? out : all;
    });
    refreshSessions();
    const cur = currentRef.current;
    if (cur && !isProvisional(cur)) openSessionRef.current?.(cur);
  }, [refreshSessions]);

  const connect = useCallback(() => {
    const ws = new WebSocket(wsURL());
    wsRef.current = ws;
    ws.onopen = () => {
      setConnected(true);
      backoffRef.current = 1500;
      refreshSessions(); // the server may have restarted while we were away
    };
    ws.onclose = (ev) => {
      setConnected(false);
      if (ev?.code === 4401) {
        // Server rejected our token (Phase 6a) — show the unlock screen and
        // don't reconnect-spin against a closed door.
        window.dispatchEvent(new CustomEvent("namma-auth-required"));
        return;
      }
      // In-flight turns keep running on the server; on reconnect we `resume`
      // from the last seq and their events (tokens included) are replayed. Back
      // off exponentially (1.5 s → 15 s) instead of hammering a dead server.
      if (!stopReconnectRef.current) {
        setTimeout(connect, backoffRef.current);
        backoffRef.current = Math.min(backoffRef.current * 2, 15000);
      }
    };
    ws.onmessage = (e) => {
      let msg;
      try { msg = JSON.parse(e.data); } catch { return; }   // BUG-14: never crash on a bad frame
      receive(ws, msg);
    };
  }, [refreshSessions]);

  // Streamed tokens are coalesced (~50 ms) into one update per session; every
  // other event flushes them first, so ordering is unchanged (Phase 6).
  const tokenBatchRef = useRef(null);
  if (!tokenBatchRef.current) {
    tokenBatchRef.current = createTokenBatcher((key, text) => handle({ type: "token", session_id: key, text }));
  }

  // Protocol layer: hello/resume handshake, seq de-duplication, resync.
  function receive(ws, msg) {
    if (msg.type !== "token") tokenBatchRef.current.flush();
    if (msg.type === "hello") {
      const sameServer = bootRef.current && bootRef.current === msg.boot;
      const from = sameServer ? seqRef.current : msg.seq;
      if (!sameServer) {
        if (bootRef.current) resync();          // the server restarted while we were away
        bootRef.current = msg.boot;
        seqRef.current = msg.seq;
      }
      ws.send(JSON.stringify({ type: "resume", from_seq: from, boot: msg.boot }));
      return;
    }
    if (msg.type === "resync_required") {
      bootRef.current = msg.boot;
      seqRef.current = msg.seq;
      resync();
      return;
    }
    if (typeof msg.seq === "number") {
      if (msg.seq <= seqRef.current) return;    // already applied (replay overlap)
      seqRef.current = msg.seq;
    }
    if (msg.type === "token" && msg.session_id) {
      tokenBatchRef.current.push(msg.session_id, msg.text);
      return;
    }
    handle(msg);
  }

  // Append a streamed assistant chunk, opening a fresh assistant bubble if needed.
  // `meta` (on finalize) carries per-turn stats — { ttft, tokens } — for the footer.
  const appendToken = (cur, text, finalize, meta, steps) => {
    let { messages, streamId } = cur;
    if (!streamId) {
      streamId = nextId();
      messages = [...messages, { id: streamId, role: "assistant", content: "", at: now() }];
    }
    messages = messages.map((x) => (x.id === streamId
      ? { ...x, content: finalize ? (text ?? x.content) : x.content + text,
          ...(finalize ? { tools: finalize } : {}), ...(meta ? { meta } : {}),
          ...(steps ? { steps } : {}) }
      : x));
    return { messages, streamId };
  };

  // Fold a thinking/preamble/tool event into a session's live activity timeline —
  // the SAME reducer the backend uses (_record_step), so live and persisted match.
  const foldStep = (timeline, step) => {
    const tl = [...timeline];
    if (step.kind === "thinking" && tl.length && tl[tl.length - 1].kind === "thinking") {
      tl[tl.length - 1] = { ...tl[tl.length - 1], text: tl[tl.length - 1].text + step.text };
    } else {
      tl.push(step);
    }
    return tl;
  };

  function handle(msg) {
    const key = msg.session_id;
    // A late event from a turn this chat has moved past (stopped, then edited or
    // regenerated before it wound down) must not touch the new turn: its
    // turn_result used to reset the chat to idle (hiding the live timeline and
    // plan) and stamp the deleted prompt's id on the new message (hiding its
    // sub-agent runs). Events carry the turn_ref the client sent with the prompt.
    if (isStaleTurnEvent(msg, dataRef.current)) {
      // A prompt queued behind a still-running turn (no rewind): that earlier
      // turn's reply is saved server-side, so finalize ITS bubble in place.
      if (msg.type === "turn_result" && msg.assistant_turn_id) {
        patch(key, (cur) => finalizeOrphan(cur, msg));
      }
      return;
    }
    switch (msg.type) {
      case "turn_queued":
        // This prompt waits behind a turn still running (or stopping) in the chat.
        patch(msg.client_ref && dataRef.current[msg.client_ref] ? msg.client_ref : key,
              () => ({ status: "queued" }));
        break;
      case "tools_trimmed":
      case "context_compacted":
      case "reflex":
      case "planner":
      case "turn_budget_exceeded": {
        // Turn notices show in the live activity timeline (the persisted steps
        // carry the same text, built server-side).
        const text = msg.type === "tools_trimmed"
          ? `${(msg.dropped || []).length} tools weren't sent this turn (the provider allows ${msg.limit})`
          : msg.type === "context_compacted"
            ? (msg.phase === 1 ? "Cleared old tool outputs to fit the context window"
                               : "Summarized earlier messages to fit the context window")
            : msg.type === "reflex"
              ? `Decision layer: ${msg.detail || msg.name}`
            : msg.type === "planner"
              ? `Setup planner: ${msg.detail || msg.branch}`
            : `Stopped at the turn token budget (${(msg.tokens || 0).toLocaleString()} of ${(msg.budget || 0).toLocaleString()})`;
        patch(key, (cur) => ({ timeline: [...cur.timeline, { kind: "notice", text }] }));
        break;
      }
      case "secret_redacted": {
        // A key pasted into the chat was removed server-side before the model or
        // transcript saw it — scrub it from this tab's copy of the message too.
        const labels = (msg.labels || []).join(", ") || "secret";
        patch(key, (cur) => {
          const msgs = [...cur.messages];
          for (let i = msgs.length - 1; i >= 0; i--) {
            if (msgs[i].role === "user") { msgs[i] = { ...msgs[i], content: msg.text || "(removed)" }; break; }
          }
          return { messages: msgs, timeline: [...cur.timeline, { kind: "notice",
            text: `Removed a pasted ${labels} before it reached the model — use setup mode's secure field` }] };
        });
        break;
      }
      case "mcp_status":
        // Background MCP connects: Settings → MCP listens for these.
        window.dispatchEvent(new CustomEvent("namma-mcp-status", { detail: msg }));
        break;
      case "connector_connected":
      case "connector_failed":
      case "connector_disconnected":
        // Phase 18: Settings → Connectors and the chat's sign-in cards listen for these.
        window.dispatchEvent(new CustomEvent("namma-connector", { detail: msg }));
        break;
      case "browser_frame":
      case "browser_state":
      case "browser_control":
      case "browser_handoff":
      case "browser_input_error":
        // Phase 24.4 (Lab): the agent's browser, live — the shell's LiveBrowser panel listens.
        window.dispatchEvent(new CustomEvent("namma-browser", { detail: msg }));
        break;
      case "mailbox_item":
        // Phase 24.5 (Lab): mail arrived in the agent's mailbox — Settings → Lab refreshes.
        window.dispatchEvent(new CustomEvent("namma-mailbox", { detail: msg }));
        break;
      case "automation_run":
        // Phase 16: an automation run started / finished — the History drawer,
        // the Activity view and the routine/watcher rows listen for these.
        window.dispatchEvent(new CustomEvent("namma-automation-run", { detail: msg }));
        break;
      case "nudge":
        // Phase 20: a nudge was scored — the shell toasts sent ones, Settings →
        // Proactivity and the Tasks view refresh.
        window.dispatchEvent(new CustomEvent("namma-nudge", { detail: msg }));
        break;
      case "automation_notice":
        // Phase 16.4: a run failed (or reached no channel) — the shell toasts it.
        window.dispatchEvent(new CustomEvent("namma-automation-notice", { detail: msg }));
        break;
      case "plan_updated":
        patch(key, (cur) => ({ timeline: [...cur.timeline.filter((t) => t.kind !== "plan"),
                                          { kind: "plan", plan: msg.plan || [] }] }));
        break;
      case "history_changed":
        // A message was deleted / the chat rewound (maybe in another tab): reload
        // the open chat unless a turn is streaming into it right now.
        if (key && key === currentRef.current && !localEditRef.current.has(key)
            && (dataRef.current[key]?.status || "idle") === "idle") {
          openSessionRef.current?.(key);
        }
        break;
      case "notice":
        // Phase 23: a short message from the server (a refused signed approval…).
        window.dispatchEvent(new CustomEvent("namma-automation-notice", { detail: { ...msg, title: "Approval" } }));
        break;
      case "undo_done":
        // An Undo ran (here or in another tab): the step's button goes away.
        if (key) patch(key, (cur) => ({ timeline: cur.timeline.map((t) => (t.undo?.id === msg.id ? { ...t, undo: { ...t.undo, done: msg.ok ? "undone" : "failed" } } : t)) }));
        break;
      case "checkout_status":
        // Phase 23.4: a card checkout's live steps — one card per chat, updated in place.
        patch(key, (cur) => {
          const prev = cur.timeline.find((t) => t.kind === "checkout");
          const end = ["done", "unconfirmed", "stopped"].includes(msg.step);
          const item = { kind: "checkout", step: msg.step, text: msg.text || "", merchant: msg.merchant,
                         reached: end ? (prev?.reached || "fill") : msg.step,
                         amount: msg.amount, currency: msg.currency, at: Date.now() };
          return { timeline: prev ? cur.timeline.map((t) => (t === prev ? item : t)) : [...cur.timeline, item] };
        });
        break;
      case "approval_resolved":
        // Answered (here or in another tab/window) or expired: drop the card.
        if (key) patch(key, (cur) => ({ timeline: cur.timeline.filter((t) => !(t.kind === "approval" && t.id === msg.id)) }));
        break;
      case "session_started": {
        if (msg.session_id) patch(msg.session_id, (cur) => (
          cur.status === "queued" || (msg.turn_ref && cur.turnRef === msg.turn_ref && cur.status !== "stopping")
            ? { status: "thinking" } : {}));
        // Promote the provisional `ref…` slice to the real session id.
        const ref = msg.client_ref, sid = msg.session_id;
        // A provisional slice for this client_ref exists only in the window that sent the prompt.
        const mine = !!(ref && dataRef.current[ref]);
        if (ref && sid) {
          setData((all) => {
            const out = { ...all };
            const prov = out[ref];
            if (prov) { out[sid] = { ...(out[sid] || blank()), ...prov }; delete out[ref]; }
            else if (!out[sid]) out[sid] = blank();
            dataRef.current = out;
            return out;
          });
          setCurrentSid((c) => (c === ref ? sid : c));
        }
        // List the chat in the sidebar right away as "Untitled session", so you
        // can leave it working and come back to it; the model names it once the
        // first reply lands (session_titled). Learning-Room threads aren't listed.
        // Only a chat THIS window started is listed ahead of the server: a turn
        // started on another device (the phone, Telegram) may be a Learning-Room
        // or project chat this window knows nothing about — the server's list
        // files those correctly (owner report 2026-11-29).
        if (sid) {
          const slice = dataRef.current[sid] || {};
          const ctx = slice.context || {};
          if (!listStartedChatNow({ mine, kind: msg.kind, projectId: msg.project_id, context: ctx, side: slice.side })) {
            if (!mine) setTimeout(() => refreshSessions(), 1500);
          } else {
            setSessions((list) => (list.some((x) => x.id === sid) ? list : [
              { id: sid, title: UNTITLED_SESSION, pending: true, project_id: ctx.project?.id || null,
                created_at: new Date().toISOString(), updated_at: new Date().toISOString() },
              ...list,
            ]));
            // Then take the server's view once the user message is stored.
            setTimeout(() => refreshSessions(), 1500);
          }
        }
        break;
      }
      case "token":
        patch(key, (cur) => ({ ...appendToken(cur, msg.text, null), status: "thinking" }));
        break;
      case "first_token":
        // Phase 15.5: time to first token as the user feels it, from this
        // browser's own send time (network and queue included; approval waits,
        // which the server reports, left out).
        patch(key, (cur) => (cur.sentAt && cur.clientTtft == null
          ? { ...cur, clientTtft: clientTtftSince(cur.sentAt, msg.approval) } : cur));
        break;
      case "preamble":
        patch(key, (cur) => {
          // The progress line belongs to the Activity timeline, not the chat
          // bubble. When the agent sends `visible` (the canonical bubble content
          // so far — media only), rewind the streamed bubble to it so the
          // just-typed mini update collapses into the timeline and the bubble
          // ends the turn holding the final answer alone. (Teaching turns omit
          // `visible` — their explanations stay in the answer.)
          const next = { timeline: foldStep(cur.timeline, { kind: "preamble", text: msg.text }) };
          if (cur.streamId && msg.visible !== undefined) {
            next.messages = cur.messages.map((x) =>
              (x.id === cur.streamId ? { ...x, content: msg.visible } : x));
          }
          return next;
        });
        break;
      case "thinking":
        // Reasoning deltas — accumulate into a single running "Thinking" entry.
        patch(key, (cur) => ({ timeline: foldStep(cur.timeline, { kind: "thinking", text: msg.text }), status: "thinking" }));
        break;
      case "tool_started":
        patch(key, (cur) => ({ timeline: [...cur.timeline, { kind: "tool", tool: msg.tool, args: msg.args, state: "running", call_id: msg.call_id }] }));
        playSound("tool");
        break;
      case "tool_output":
        // Live output chunk (the mini-terminal view) — append to the running step.
        patch(key, (cur) => {
          const copy = [...cur.timeline];
          for (let i = copy.length - 1; i >= 0; i--) {
            if (copy[i].kind === "tool" && copy[i].tool === msg.tool && copy[i].state === "running") {
              copy[i] = { ...copy[i], output: (copy[i].output || "") + (msg.text || "") };
              break;
            }
          }
          return { timeline: copy };
        });
        break;
      case "tool_finished":
        patch(key, (cur) => {
          const copy = [...cur.timeline];
          // Match by call id (parallel calls all start first), else the OLDEST
          // running step of that tool: matching the newest reversed results.
          const isRun = (t) => t.kind === "tool" && t.tool === msg.tool && t.state === "running";
          let idx = msg.call_id ? copy.findIndex((t) => isRun(t) && t.call_id === msg.call_id) : -1;
          if (idx < 0) idx = copy.findIndex(isRun);
          if (idx >= 0) {
            // The finished event carries the authoritative output (it replaces the
            // streamed chunks — same text, plus anything held back mid-stream).
            copy[idx] = { ...copy[idx], state: msg.ok ? "ok" : "fail", summary: msg.summary,
                          output: msg.output || copy[idx].output, ms: msg.ms,
                          ...(msg.decision ? { decision: msg.decision } : {}),
                          ...(msg.undo ? { undo: msg.undo } : {}) };
          }
          return { timeline: copy };
        });
        break;
      case "speak":
        // Only voice the chat you're actually looking at.
        if (voiceRef.current && key === currentRef.current) browserSpeak(msg.text);
        break;
      case "turn_usage":
        if (msg.session_id && msg.assistant_turn_id && msg.stats) {
          patch(msg.session_id, (cur) => applyTurnUsage(cur, msg.assistant_turn_id, msg.stats));
        }
        break;
      case "session_titled":
        // Model-generated chat title landed — patch the sidebar list in place, and
        // re-fetch to cover the case where the session isn't in the list yet.
        setSessions((list) => list.map((s) => (s.id === msg.session_id ? { ...s, title: msg.title } : s)));
        // Also update the chat's breadcrumb leaf ("New Chat" → the title) live.
        patch(msg.session_id, (cur) => ({ context: { ...(cur.context || {}), title: msg.title } }));
        refreshSessions();
        break;
      case "stop_speaking":
        browserHush();
        break;
      case "approval_request":
        // Inline approval: drop a card into THIS chat's live activity timeline (it
        // renders in place inside the working block, not as a global modal). It's
        // removed when the user answers (respondApproval).
        patch(key, (cur) => ({
          timeline: [...cur.timeline, { kind: "approval", id: msg.id, tool: msg.tool, args: msg.args,
                                        reason: msg.reason || "", warning: !!msg.warning,
                                        // Phase 23: signed on the phone; a dry-run preview
                                        signed: !!msg.signed, preview: msg.preview || null,
                                        // Phase 23.4 (Nod-style): the card takes the security code
                                        needsCvc: !!msg.needs_cvc,
                                        // desktop use: "Allow notepad for this chat"
                                        session_label: msg.session_label || "" }],
          status: "thinking",
        }));
        playSound("approval");
        notify("approval", { title: "Approval needed", body: `Allow ${msg.tool}?` });
        break;
      case "password_request":
        setPasswordReq({ id: msg.id, prompt: msg.prompt });
        playSound("input");
        notify("input", { title: "Input needed", body: msg.prompt || "Your assistant needs input." });
        break;
      case "turn_result": {
        patch(key, (cur) => {
          // Pin the activity timeline (thinking + tool steps) under the reply. Prefer
          // the server's structured steps; fall back to what we accumulated live.
          const steps = (msg.steps && msg.steps.length) ? msg.steps : cur.timeline;
          const done = appendToken(cur, msg.content, msg.tools_used || [],
                                   withClientTtft(turnMeta(msg), cur.clientTtft),
                                   steps);
          // Stamp the persisted turn ids so message actions can address them.
          let messages = done.messages;
          const ai = messages.findIndex((m) => m.id === done.streamId);
          if (ai >= 0 && msg.assistant_turn_id) {
            // A later call's numbers may have arrived before this reply had its id.
            const early = cur.pendingUsage?.[msg.assistant_turn_id];
            messages[ai] = { ...messages[ai], dbId: msg.assistant_turn_id,
                             ...(early ? { meta: { ...(messages[ai].meta || {}), ...early } } : {}) };
          }
          if (msg.user_turn_id) {
            for (let i = (ai >= 0 ? ai : messages.length) - 1; i >= 0; i--) {
              if (messages[i].role === "user") {
                if (!messages[i].dbId) messages[i] = { ...messages[i], dbId: msg.user_turn_id };
                break;
              }
            }
          }
          return { ...done, messages, timeline: [], streamId: null, status: "idle",
                   sentAt: null, clientTtft: null };
        });
        hfRef.current?.setBusy(false);
        if (handsfreeRef.current && msg.content && key === currentRef.current) {
          // Hands-free reads the reply aloud with the mic paused (no feedback loop).
          hfRef.current?.speakReply(toPlainText(msg.content));
        } else if (voiceRef.current && msg.content && key === currentRef.current) {
          browserSpeak(msg.content);
        }
        playSound("complete");
        // Desktop notification: the viewed chat finishing = "Response ready"; any
        // *other* chat finishing = a backgrounded task.
        {
          const snippet = toPlainText(msg.content || "").slice(0, 140);
          if (key === currentRef.current) notify("response", { title: "Response ready", body: snippet });
          // A side chat (the doubt desk) answering isn't a "background task".
          else if (!dataRef.current[key]?.side) notify("background", { title: "Background task finished", body: snippet });
        }
        refreshSessions();
        if ((msg.tools_used || []).includes("exit_namma")) {
          stopReconnectRef.current = true;
          setTimeout(() => setShuttingDown(true), 1200);
        }
        break;
      }
      case "quiz": {
        // Interactive multiple-choice card rendered inline in the chat thread. The
        // question lives ONLY in this card — never let it go missing: if the event
        // somehow arrives without a session id, fall back to the open chat so the
        // learner always sees the artifact the teacher promised.
        const qsid = key || currentRef.current;
        const quiz = key ? msg : { ...msg, session_id: qsid };
        patch(qsid, (cur) => ({ messages: [...cur.messages, { id: nextId(), role: "quiz", quiz, at: now() }] }));
        break;
      }
      case "subagent": {
        // A sub-agent run changed state (queued → running → finished). Upsert it
        // into its chat's run list; a finished background task also brings its
        // report, which the server already saved into that chat's history.
        const run = msg.run;
        if (!key || !run) break;
        patch(key, (cur) => {
          const runs = [...(cur.runs || [])];
          const i = runs.findIndex((r) => r.id === run.id);
          if (i >= 0) runs[i] = { ...runs[i], ...run }; else runs.unshift(run);
          const next = { runs };
          if (msg.report) {
            next.messages = [...cur.messages,
              { id: nextId(), role: "assistant", content: msg.report, at: now() }];
          }
          return next;
        });
        break;
      }
      case "todo_updated":
        // The agent's live TODO plan (update_todos tool) — full-list replace, so
        // the panel above the message bar always mirrors the latest call. It's
        // stamped with the prompt it belongs to: the dock shows only the
        // current prompt's plan; older plans live in the side panel.
        patch(key || currentRef.current, (cur) => ({ todos: msg.todos || [], todosFor: promptKey(lastPrompt(cur.messages)) }));
        break;
      case "prompt_saved":
        // The server saved this turn's prompt: remember its id on the newest
        // user message, so runs/plans/files group under it.
        patch(key, (cur) => {
          const msgs = [...cur.messages];
          for (let i = msgs.length - 1; i >= 0; i--) {
            if (msgs[i].role === "user") { if (msgs[i].dbId == null) msgs[i] = { ...msgs[i], dbId: msg.turn_id }; break; }
          }
          return { messages: msgs };
        });
        break;
      case "route_suggestion":
        // Normal chat that is really learning / project work: a banner points
        // at the Learning Room (Magister) or Projects (Faber).
        patch(key, () => ({ routeHint: { target: msg.target, label: msg.label || "" } }));
        break;
      case "question_graded":
        patch(key, (cur) => ({ graded: { ...(cur.graded || {}), [msg.question_id]: {
          correct: msg.correct, score: msg.score, expected: msg.expected,
          explanation: msg.explanation, feedback: msg.feedback } } }));
        break;
      case "lesson_state":
        if (key) patch(key, () => ({ lesson: { phase: msg.phase, objectives: msg.objectives || [] } }));
        break;
      case "learning_suggestions":
        if (key) patch(key, () => ({ learnSuggestions: msg.suggestions || [] }));
        break;
      case "code_changed":
      case "code_checks":
      case "code_plan_saved":
        if (key) patch(key, (cur) => ({ codeSignal: Date.now(),
          ...(msg.type === "code_checks" ? { lastCheck: { ok: msg.ok, at: Date.now() } } : {}) }));
        break;
      case "learn_suggestion":
        // A gentle "want me to teach this?" chip under the reply for this chat.
        patch(key, () => ({ suggestion: msg.topic }));
        break;
      case "learning_progress":
        // A module was completed: refresh dashboards AND drop a "continue" card
        // into the module's chat so the learner always has a concrete next step.
        setLearningSignal({ topic_id: msg.topic_id, at: Date.now() });
        if (msg.session_id && msg.module_title) {
          patch(msg.session_id, (cur) => ({
            messages: [...cur.messages, { id: nextId(), role: "module_done", info: msg, at: now() }],
          }));
        }
        break;
      case "learning_plan_updated":
      case "learning_insights":
        // Nudge any open Learning-Room dashboard to refresh from the server.
        setLearningSignal({ topic_id: msg.topic_id, at: Date.now() });
        break;
      case "stopped":
        // A running turn takes a moment to wind down: show "Stopping…" until its
        // turn_result arrives. Nothing was running → idle at once.
        if (key) patch(key, (cur) => (msg.running
          ? (cur.status === "idle" ? {} : { status: "stopping" })
          : { status: "idle", streamId: null }));
        hfRef.current?.setBusy(false);
        break;
      case "error":
        hfRef.current?.setBusy(false);
        patch(key || currentRef.current, (cur) => ({
          messages: [...cur.messages, { id: nextId(), role: "error", content: msg.message }],
          streamId: null, status: "idle",
        }));
        playSound("error");
        notify("error", { title: "Turn failed", body: msg.message || "Something went wrong." });
        break;
      default:
        break;
    }
  }

  useEffect(() => {
    connect();
    refreshSessions();
    // Restore the last-viewed chat on a page *reload* (same server boot), but start
    // fresh after a server *restart*: a new server_id means relaunching the app, so
    // we drop the saved chat rather than reopening it.
    (async () => {
      const cfg = await fetchConfig();
      if (cfg?.assistant_name) assistantNameRef.current = cfg.assistant_name; // the wake word
      const boot = cfg?.server_id;
      const prevBoot = localStorage.getItem(SERVER_ID_KEY);
      if (boot && boot !== prevBoot) {
        localStorage.setItem(SERVER_ID_KEY, boot);
        localStorage.removeItem(LAST_SESSION_KEY);
        return; // fresh start
      }
      const saved = localStorage.getItem(LAST_SESSION_KEY);
      if (saved && !isProvisional(saved)) openSessionRef.current?.(saved);
    })();
    return () => wsRef.current && wsRef.current.close();
  }, [connect, refreshSessions]);

  // Persist the viewed chat so a page reload reopens it. (Clearing on "New chat"
  // is done in newChat() — not here — so it can't race the mount-time restore.)
  useEffect(() => {
    if (currentSid && !isProvisional(currentSid)) localStorage.setItem(LAST_SESSION_KEY, currentSid);
  }, [currentSid]);

  // opts.keepUpTo (regenerate / edit-and-resend): drop every message from that
  // index on and append the new prompt in ONE update — never an empty thread
  // (which would flash the home screen) or a prompt-less one.
  const send = useCallback((text, attachments = [], opts = {}) => {
    const clean = (text || "").trim();
    if ((!clean && attachments.length === 0) || !wsRef.current || wsRef.current.readyState !== 1) return;
    let payloadText = clean;
    if (attachments.length) {
      payloadText = `${clean}\n\n${attachmentBlock(attachments)}`.trim();
    }
    let key = currentRef.current;
    let clientRef = null;
    let sessionId = null;
    if (!key) { key = "ref" + nextId(); clientRef = key; setCurrentSid(key); }
    else if (isProvisional(key)) { clientRef = key; }
    else { sessionId = key; }
    // The chat's chosen brain: this chat's own pick, else the active model the user
    // last chose, else the first configured profile. Sticky: the server binds it on
    // the first turn and ignores it on later turns.
    const model = dataRef.current[key]?.model || activeModelRef.current
      || configuredModelsRef.current[0]?.id || null;
    const userMsg = { id: nextId(), role: "user", content: clean || "(sent attachment)", attachments, at: now() };
    const turnRef = "t" + nextId();
    patch(key, (cur) => ({
      messages: [...(typeof opts.keepUpTo === "number" ? cur.messages.slice(0, opts.keepUpTo) : cur.messages), userMsg],
      timeline: [], streamId: null, status: "thinking", suggestion: null, turnRef,
      sentAt: nowMs(), clientTtft: null,
      // The bubble a still-running turn was streaming into, so its late
      // turn_result can finalize it (see finalizeOrphan).
      orphans: cur.turnRef && cur.streamId
        ? { ...(cur.orphans || {}), [cur.turnRef]: cur.streamId } : (cur.orphans || {}) }));
    hfRef.current?.setBusy(true); // hands-free ignores chatter while the turn runs
    playSound("sent");
    wsRef.current.send(JSON.stringify({
      type: "user_input", text: payloadText, session_id: sessionId, client_ref: clientRef,
      // A project chat carries its own Build / Plan pick (Faber / Mensor); other
      // locked rooms are resolved server-side from the session.
      mode: opts.mode || (dataRef.current[key]?.context?.project ? (dataRef.current[key]?.projectMode || "build") : modeRef.current),
      model, turn_ref: turnRef,
    }));
  }, [patch]);

  // Hands-free toggle: create the controller lazily (the click IS the user
  // gesture the mic needs), route commands into the normal send path.
  const sendHandsfreeRef = useRef(null);
  sendHandsfreeRef.current = send;
  const setHandsfree = useCallback((on) => {
    if (on && !handsFreeSupported()) return;
    if (on) {
      if (!hfRef.current) {
        hfRef.current = createHandsFree({
          wakeWord: () => assistantNameRef.current,
          onCommand: (text) => sendHandsfreeRef.current?.(text),
          onState: (s) => {
            setHandsfreeStatus(s);
            if (s === "denied") { handsfreeRef.current = false; setHandsfreeState(false); }
          },
        });
      }
      hfRef.current.start();
      setHandsfreeState(true);
    } else {
      hfRef.current?.stop();
      setHandsfreeState(false);
    }
  }, []);
  // Stop listening when the tab unmounts (WS teardown already runs on unmount).
  useEffect(() => () => hfRef.current?.stop(), []);

  // Run a turn in a specific session WITHOUT switching the viewed chat — used by
  // the Learning Room to build/modify a topic's path in its overview thread while
  // the learner stays on the dashboard. Events route back by session_id.
  const sendToSession = useCallback((sessionId, text, mode = "agent") => {
    const clean = (text || "").trim();
    if (!sessionId || !clean || !wsRef.current || wsRef.current.readyState !== 1) return false;
    const turnRef = "t" + nextId();
    patch(sessionId, (cur) => ({
      messages: [...(cur.messages || []), { id: nextId(), role: "user", content: clean, at: now() }],
      status: "thinking",
      turnRef,
    }));
    wsRef.current.send(JSON.stringify({ type: "user_input", text: clean, session_id: sessionId, mode, turn_ref: turnRef }));
    return true;
  }, [patch]);

  // Run a turn in a side session that has its own visible thread (the doubt
  // desk): like send(), but for the given session and never the viewed chat.
  const sendIn = useCallback((sid, text) => {
    const clean = (text || "").trim();
    if (!sid || !clean || !wsRef.current || wsRef.current.readyState !== 1) return false;
    const turnRef = "t" + nextId();
    patch(sid, (cur) => ({
      messages: [...cur.messages, { id: nextId(), role: "user", content: clean, at: now() }],
      timeline: [], streamId: null, status: "thinking", turnRef, side: true }));
    wsRef.current.send(JSON.stringify({ type: "user_input", text: clean, session_id: sid,
                                        mode: "agent", turn_ref: turnRef }));
    return true;
  }, [patch]);
  const stopIn = useCallback((sid) => {
    if (!sid) return;
    if (wsRef.current?.readyState === 1) wsRef.current.send(JSON.stringify({ type: "stop", session_id: sid }));
    patch(sid, () => ({ status: "stopping" }));
  }, [patch]);

  const stop = useCallback(() => {
    const key = currentRef.current;
    const sid = key && !isProvisional(key) ? key : null;
    const live = sid && wsRef.current?.readyState === 1;
    if (live) wsRef.current.send(JSON.stringify({ type: "stop", session_id: sid }));
    browserHush();
    // "Stopping…" until the server's turn_result lands (it ends the turn for real).
    if (key) patch(key, () => (live ? { status: "stopping" } : { status: "idle", streamId: null }));
  }, [patch]);

  // Answer an inline approval card. `scope` is "once" (allow this time) or "session"
  // (allow this tool for the rest of the chat — the server then stops prompting for
  // it). Sends the decision, then drops the card from whichever session's timeline
  // holds it (so it stops rendering).
  // Phase 24.4: raw socket messages (the live browser's watch / take over / input).
  const sendSocket = useCallback((obj) => {
    if (wsRef.current?.readyState === 1) { wsRef.current.send(JSON.stringify(obj)); return true; }
    return false;
  }, []);
  const respondApproval = useCallback((id, approved, scope = "once", secret = "") => {
    if (scope === "secret") {
      // Phase 23.4: the card's security code typed in an open checkout card. The
      // card stays open (the fingerprint on the phone approves); "" clears it.
      if (id != null && wsRef.current?.readyState === 1) {
        wsRef.current.send(JSON.stringify({ type: "approval_secret", id, cvc: secret }));
      }
      return;
    }
    if (id != null && wsRef.current?.readyState === 1) {
      wsRef.current.send(JSON.stringify({ type: "approval_response", id, approved, scope }));
    }
    setData((all) => {
      let changed = false;
      const out = {};
      for (const [k, v] of Object.entries(all)) {
        const tl = (v.timeline || []).filter((it) => !(it.kind === "approval" && it.id === id));
        if (tl.length !== (v.timeline || []).length) { out[k] = { ...v, timeline: tl }; changed = true; }
        else out[k] = v;
      }
      if (changed) dataRef.current = out;
      return changed ? out : all;
    });
  }, []);

  // Send the sudo password straight over the socket (never kept in app state/history).
  const respondPassword = useCallback((password) => {
    if (passwordReq && wsRef.current) {
      wsRef.current.send(JSON.stringify({ type: "password_response", id: passwordReq.id, password: password || "" }));
    }
    setPasswordReq(null);
  }, [passwordReq]);

  // Load a chat's history into its slice WITHOUT switching the view to it — the
  // side doubt desk (Phase 12) uses this; openSession uses it after switching.
  const hydrateSession = useCallback(async (id) => {
    // Don't clobber a chat that's mid-turn — keep its live streaming state.
    const existing = dataRef.current[id];
    if (existing && existing.status === "thinking") return;
    const r = await loadSession(id);
    if (!r) return;
    const messages = (r.turns || [])
      // "[quiz answer]" continuations and "[build path]" dashboard prompts are
      // plumbing for the model — the quiz card shows the pick, the dashboard
      // shows the path; neither needs a raw technical bubble in the history.
      .filter((t) => !(t.role === "user" &&
        (t.content?.startsWith("[quiz answer]") || t.content?.startsWith("[build path]"))))
      .map((t) => (t.role === "quiz"
        ? { id: nextId(), role: "quiz", quiz: t.quiz,
            at: t.created_at ? Date.parse(t.created_at) : undefined }
        : { id: nextId(), role: t.role === "user" ? "user" : t.role === "error" ? "error" : "assistant", content: t.content,
            at: t.created_at ? Date.parse(t.created_at) : undefined,
            // Restore the assistant footer (tools used + stats) and the activity
            // timeline (thinking + tool steps, from turn meta) so both persist on reload.
            dbId: t.id,
            ...(t.role === "assistant"
              ? { tools: t.tools_used || [], meta: t.meta || null,
                  steps: (t.meta && t.meta.steps) || [] } : {}) }));
    // Re-derive the "module complete → continue" card from persisted state. The
    // live `learning_progress` event only appends it once and isn't saved with the
    // turns, so without this the button vanishes on reload (or never shows if the
    // event was missed). The server flags a finished module via topic.module_done.
    if (r.topic?.module_done) {
      messages.push({ id: nextId(), role: "module_done", info: r.topic.module_done, at: now() });
    }
    // A turn still running (started before this window loaded it, or on another
    // device): bring back its text, thinking, steps, approvals and plan.
    const live = restoreLiveTurn(messages, r.live, nextId);
    patch(id, () => ({
      messages,
      timeline: [], status: "idle", streamId: null, model: r.model || "",
      todos: r.todos || [], todosFor: null,   // a reloaded chat docks no old plan
      ...(live || {}),
      context: { project: r.project || null, topic: r.topic || null, title: r.title || "",
                 room: r.room || null },
      questions: r.questions || {}, graded: {},
      lesson: r.lesson ? { phase: r.lesson.phase, objectives: r.lesson.objectives || [] } : null,
    }));
    // This chat's sub-agent runs (live updates arrive as `subagent` events).
    listRuns(id).then((rr) => { if (rr?.runs) patch(id, () => ({ runs: rr.runs })); }).catch(() => {});
  }, [patch]);
  const openSession = useCallback(async (id) => {
    setCurrentSid(id);
    await hydrateSession(id);
  }, [hydrateSession]);
  const openSessionRef = useRef(openSession);
  openSessionRef.current = openSession;

  // New chat: detach the view (other chats keep running) and forget the persisted
  // session, so reloading an empty New chat stays a New chat.
  const newChat = useCallback(() => {
    localStorage.removeItem(LAST_SESSION_KEY);
    setCurrentSid(null);
  }, []);

  const removeSession = useCallback(async (id) => {
    await deleteSession(id);
    setSessions((list) => list.filter((s) => s.id !== id));   // a pending row too
    setData((all) => { const o = { ...all }; delete o[id]; dataRef.current = o; return o; });
    setCurrentSid((c) => (c === id ? null : c));
    if (localStorage.getItem(LAST_SESSION_KEY) === id) localStorage.removeItem(LAST_SESSION_KEY);
    refreshSessions();
  }, [refreshSessions]);

  // ── Model selection / switching ───────────────────────────────────────────
  const reloadConfiguredModels = useCallback(
    () => fetchConfiguredModels().then((r) => {
      const models = r?.models || [];
      setConfiguredModels(models);
      // Drop a stale active model that's no longer in the configured list.
      setActiveModel((am) => {
        if (am && !models.some((m) => m.id === am)) { localStorage.removeItem(ACTIVE_MODEL_KEY); return ""; }
        return am;
      });
      return models;
    }),
    []);
  useEffect(() => { reloadConfiguredModels(); }, [reloadConfiguredModels]);

  // Pick the brain for a chat that hasn't bound a model yet (empty / not-yet-sent).
  // No new session needed — the first turn binds it server-side.
  const selectModel = useCallback((modelId) => {
    let key = currentRef.current;
    if (!key) { key = "ref" + nextId(); setCurrentSid(key); }
    patch(key, () => ({ model: modelId }));
    setActive(modelId); // remember it as the default for future new chats
  }, [patch, setActive]);

  // A thin labelled divider in the open thread (e.g. "Switched to X").
  const showDivider = useCallback((text) => {
    const key = currentRef.current;
    if (!key) return;
    patch(key, (cur) => ({ messages: [...cur.messages, { id: nextId(), role: "divider", content: text, at: now() }] }));
  }, [patch]);

  // ── message actions (Phase 4) ────────────────────────────────────────────────
  const sendRef = useRef(send);
  sendRef.current = send;
  // Chats this tab is rewinding right now: their own history_changed echo must
  // not reload the thread over the turn that is just starting.
  const localEditRef = useRef(new Set());
  const rewindAndSend = async (sid, turnId, keepUpTo, text) => {
    localEditRef.current.add(sid);
    try {
      await truncateFrom(sid, turnId);
      sendRef.current?.(text, [], { keepUpTo });
    } finally {
      setTimeout(() => localEditRef.current.delete(sid), 1500);
    }
  };
  const currentRealSid = () => {
    const k = currentRef.current;
    return k && !isProvisional(k) ? k : null;
  };
  const regenerate = useCallback(async (aiMsg) => {
    const sid = currentRealSid();
    const cur = sid && dataRef.current[sid];
    if (!cur) return;
    const idx = cur.messages.findIndex((m) => m.id === aiMsg.id);
    let u = idx - 1;
    while (u >= 0 && cur.messages[u].role !== "user") u--;
    if (u < 0 || !cur.messages[u].dbId) return;
    const userMsg = cur.messages[u];
    await rewindAndSend(sid, userMsg.dbId, u, userMsg.content);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const editResend = useCallback(async (userMsg, text) => {
    const sid = currentRealSid();
    const cur = sid && dataRef.current[sid];
    if (!cur || !userMsg.dbId || !text.trim()) return;
    const idx = cur.messages.findIndex((m) => m.id === userMsg.id);
    await rewindAndSend(sid, userMsg.dbId, Math.max(0, idx), text);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps
  const branch = useCallback(async (msg) => {
    const sid = currentRealSid();
    if (!sid || !msg.dbId) return;
    const r = await branchFrom(sid, msg.dbId);
    if (r?.session_id) {
      await refreshSessions();
      setCurrentSid(r.session_id);
      openSessionRef.current?.(r.session_id);
    }
  }, [refreshSessions]);
  const removeMessage = useCallback(async (msg) => {
    const sid = currentRealSid();
    if (!sid || !msg.dbId) return;
    const r = await deleteTurn(sid, msg.dbId);
    if (r?.ok) patch(sid, (c) => ({ messages: c.messages.filter((m) => m.id !== msg.id) }));
  }, [patch]);

  // Project chats: Build (Faber) / Plan (Mensor), per chat.
  const setProjectMode = useCallback((m) => {
    const key = currentRef.current;
    if (key) patch(key, () => ({ projectMode: m === "plan" ? "plan" : "build" }));
  }, [patch]);
  const dismissRouteHint = useCallback(() => {
    const key = currentRef.current;
    if (key) patch(key, () => ({ routeHint: null }));
  }, [patch]);

  // Show a local (client-only) assistant message — used by /help and /clear.
  const showLocal = useCallback((content) => {
    let key = currentRef.current;
    if (!key) { key = "ref" + nextId(); setCurrentSid(key); }
    patch(key, (cur) => ({ messages: [...cur.messages, { id: nextId(), role: "assistant", content, at: now() }] }));
  }, [patch]);

  const cur = data[currentSid] || EMPTY;
  // Chats with a turn in flight right now (the sidebar's "working" pulse).
  const busySessions = Object.keys(data).filter((k) => ["thinking", "queued", "stopping"].includes(data[k]?.status));
  return {
    connected, messages: cur.messages, timeline: cur.timeline, status: cur.status, busySessions,
    todos: cur.todos || [],
    todosFor: cur.todosFor ?? null,
    runs: cur.runs || [],
    chatContext: cur.context || null, suggestion: cur.suggestion || null, learningSignal,
    routeHint: cur.routeHint || null, questions: cur.questions || EMPTY_OBJ, graded: cur.graded || EMPTY_OBJ,
    lesson: cur.lesson || null, learnSuggestions: cur.learnSuggestions || null,
    codeSignal: cur.codeSignal || 0, lastCheck: cur.lastCheck || null,
    projectMode: cur.projectMode || "build", setProjectMode, dismissRouteHint,
    passwordReq, mode, setMode, sessions, shuttingDown,
    voiceOn, setVoiceOn,
    handsfree, setHandsfree, handsfreeStatus,
    configuredModels, currentModel: cur.model || activeModel || configuredModels[0]?.id || "",
    activeModel, setActiveModel: setActive, selectModel, showDivider, reloadConfiguredModels,
    chatHasTurns: (cur.messages || []).some((m) => m.role === "user"),
    send, sendToSession, stop, respondApproval, sendSocket,
    sessionData: data, hydrateSession, sendIn, stopIn,
    regenerate, editResend, branch, removeMessage, respondPassword, openSession, newChat, refreshSessions, removeSession, showLocal,
    currentSessionId: () => (currentRef.current && !isProvisional(currentRef.current) ? currentRef.current : null),
  };
}
