import { App } from "@modelcontextprotocol/ext-apps";
import { onLangChange, t, toggleLang } from "./i18n.js";
import { ICONS, stepKindIcon } from "./icons.js";
import { ParticleOrb, resolveOrbPhase, type OrbState } from "./particle-orb.js";
import {
  applyThemeFromContext,
  copyWithFeedback,
  escapeHtml,
  extractStructuredPayload,
  flashCopyButton,
  formatClockTime,
  formatDuration,
  formatTokens,
  FROSTED_BASE_CSS,
  openFileInAuxPane,
  renderFileChips,
  renderLangButton,
  renderModelBadge,
  renderTokenBreakdown,
  shortCwd,
  showToast,
  type TelemetryRecord,
  type TelemetrySnapshot,
} from "./shared.js";

const SIDEBAR_CSS = `
${FROSTED_BASE_CSS}
html, body { width: 100%; max-width: 100%; overflow-x: hidden; }
body { padding: 10px; }
.sb-card {
  display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px;
  padding: 12px 13px; width: 100%; max-width: 100%; overflow: hidden;
}
.sb-card > * { min-width: 0; }
.sb-head { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 8px; }
.sb-head-left { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; min-width: 0; }
.sb-head-title { font-size: 12px; font-weight: 600; color: var(--fg-muted); }
.sb-badge {
  display: inline-flex; align-items: center; justify-content: center;
  min-width: 20px; height: 18px; padding: 0 6px; border-radius: 999px;
  font-size: 11px; font-weight: 600; background: var(--fg-surface-2); color: var(--fg-muted);
}
.phase-pill {
  display: inline-flex; align-items: center; gap: 4px;
  padding: 2px 8px; border-radius: 999px;
  font-size: 11px; font-weight: 600;
}
.sb-hero { display: flex; align-items: flex-start; gap: 10px; min-width: 0; }
.sb-orb { width: 38px; height: 38px; flex: none; display: grid; place-items: center; margin-top: 1px; }
.sb-info { flex: 1; min-width: 0; display: grid; gap: 4px; }
.sb-title-row { display: flex; align-items: baseline; justify-content: space-between; flex-wrap: wrap; gap: 3px 8px; }
.sb-title { font-size: 14px; font-weight: 650; color: var(--fg-text); letter-spacing: -0.01em; }
.sb-meta { font-size: 11.5px; color: var(--fg-muted); overflow-wrap: anywhere; }
.sb-prompt {
  font-size: 12px; color: var(--fg-muted); line-height: 1.48;
  white-space: normal; overflow-wrap: anywhere; word-break: break-word;
  display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
}
.sb-ctx { display: flex; flex-wrap: wrap; align-items: center; gap: 5px; min-width: 0; }
.pill-proj { color: var(--fg-text); background: var(--fg-surface-2); }
.pill-sess { color: var(--fg-accent); background: color-mix(in srgb, var(--fg-accent) 9%, transparent); border-color: color-mix(in srgb, var(--fg-accent) 22%, transparent); }

.dot-progress { display: flex; align-items: center; gap: 6px; padding: 2px 0; }
.dot-pill {
  height: 6px; border-radius: 999px; background: var(--fg-text); opacity: 0.78;
  transition: width 280ms cubic-bezier(.22,1,.36,1), background 200ms ease;
}
.dot-pill.is-done { background: var(--fg-ok); opacity: 0.86; }
.dot-pill.is-failed { background: var(--fg-err); opacity: 0.86; }
.dot-ticks { display: flex; flex: 1; justify-content: space-between; align-items: center; gap: 4px; }
.dot-tick { width: 3.5px; height: 3.5px; border-radius: 50%; background: var(--fg-border-strong); }

.step-list { display: grid; grid-template-columns: minmax(0, 1fr); gap: 4px; min-width: 0; }
.step-item {
  display: flex; align-items: flex-start; gap: 7px; min-width: 0;
  padding: 5px 8px; border-radius: 8px;
  font-size: 12px; color: var(--fg-muted);
  transition: background 160ms ease, color 160ms ease;
}
.step-item.is-active { background: var(--fg-surface-2); color: var(--fg-text); font-weight: 550; }
.step-icon { width: 15px; height: 15px; flex: none; display: grid; place-items: center; margin-top: 2px; }
.step-icon.is-pulse { animation: sb-pulse 1.5s ease-in-out infinite; }
@keyframes sb-pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.42; } }
.step-label {
  flex: 1; min-width: 0; line-height: 1.45;
  white-space: normal; overflow-wrap: anywhere; word-break: break-word;
  display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
}
.step-time { flex: none; font-size: 10.5px; margin-top: 2px; }

.sb-summary {
  padding: 8px 10px; border-radius: var(--fg-radius-sm);
  background: var(--fg-surface-2); border: 1px solid var(--fg-border);
  font-size: 11.5px; line-height: 1.5; color: var(--fg-text);
  white-space: normal; overflow-wrap: anywhere; word-break: break-word;
  display: -webkit-box; -webkit-line-clamp: 4; -webkit-box-orient: vertical; overflow: hidden;
}
.sb-files { display: grid; gap: 6px; padding-top: 2px; min-width: 0; }
.sb-files-title { font-size: 11px; font-weight: 600; color: var(--fg-subtle); }
.sb-err {
  padding: 8px 10px; border-radius: var(--fg-radius-sm);
  background: color-mix(in srgb, var(--fg-err) 10%, transparent);
  color: var(--fg-err); font-size: 11.5px; overflow-wrap: anywhere;
}
.sb-foot {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 6px 8px;
  padding-top: 9px; border-top: 1px solid var(--fg-border);
  font-size: 11px; color: var(--fg-subtle);
}
`;

const style = document.createElement("style");
style.textContent = SIDEBAR_CSS;
document.head.append(style);

const root = document.getElementById("app") as HTMLDivElement;
const app = new App({ name: "Codex Status", version: "3.0.0" }, {});

let snapshot: TelemetrySnapshot | null = null;
let orb: ParticleOrb | null = null;
let liveStartMono: number | null = null;
let liveCallId: string | null = null;
let livePhase: OrbState = "idle";
let currentCwd = "";
let currentThreadId = "";
let lastRenderSig = "";
let lastSeq = 0;
let streamGen = 0;

const LONG_POLL_WAIT_MS = 25_000;
const RETRY_DELAY_MS = 2_000;

function phaseColor(phase: OrbState): string {
  switch (phase) {
    case "coding":
      return "var(--fg-info)";
    case "executing":
      return "var(--fg-warn)";
    case "completed":
      return "var(--fg-ok)";
    case "failed":
      return "var(--fg-err)";
    case "connecting":
    case "thinking":
      return "var(--fg-accent)";
    default:
      return "var(--fg-muted)";
  }
}

function phaseBadgeLabel(phase: OrbState): string {
  switch (phase) {
    case "connecting":
      return t("phaseConnecting");
    case "thinking":
      return t("phaseThinking");
    case "coding":
      return t("phaseCoding");
    case "executing":
      return t("phaseExecuting");
    case "completed":
      return t("phaseCompleted");
    case "failed":
      return t("phaseFailed");
    default:
      return t("phaseIdle");
  }
}

function phaseTitle(phase: OrbState, elapsed: string): string {
  switch (phase) {
    case "connecting":
      return t("orbWaiting", { time: elapsed });
    case "thinking":
      return t("orbThinking", { time: elapsed });
    case "coding":
      return t("orbCoding", { time: elapsed });
    case "executing":
      return t("orbExecuting", { time: elapsed });
    case "completed":
      return t("orbCompleted");
    case "failed":
      return t("orbFailed");
    default:
      return t("orbIdle");
  }
}

function mountShell(): void {
  orb?.destroy();
  orb = null;
  lastRenderSig = "";
  root.innerHTML = `
    <section class="fg-shell sb-card" id="sb-card">
      <div class="sb-head">
        <div class="sb-head-left">
          <span class="sb-head-title">${escapeHtml(t("sidebarHeader"))}</span>
          <span class="sb-badge mono tabular" id="sb-count">0</span>
          <span class="phase-pill" id="sb-phase"></span>
        </div>
        <div class="controls">
          <button type="button" class="btn btn-subtle" id="sb-copy-thread" hidden>${ICONS.copy}<span>Thread</span></button>
          ${renderLangButton()}
        </div>
      </div>
      <div class="sb-hero">
        <div class="sb-orb"><canvas id="sb-orb-canvas" aria-hidden="true"></canvas></div>
        <div class="sb-info">
          <div class="sb-title-row">
            <span class="sb-title" id="sb-title">${escapeHtml(t("orbIdle"))}</span>
            <span class="sb-meta mono tabular" id="sb-meta"></span>
          </div>
          <div class="sb-prompt" id="sb-prompt">${escapeHtml(t("orbIdleSub"))}</div>
        </div>
      </div>
      <div class="sb-ctx" id="sb-ctx"></div>
      <div id="sb-progress"></div>
      <div id="sb-steps"></div>
      <div id="sb-summary"></div>
      <div id="sb-files"></div>
      <div id="sb-err"></div>
      <div class="sb-foot mono tabular" id="sb-foot"></div>
    </section>`;

  const canvas = document.getElementById("sb-orb-canvas") as HTMLCanvasElement | null;
  if (canvas) {
    try {
      orb = new ParticleOrb(canvas, 36, 26);
    } catch {
      orb = null;
    }
  }
  renderState(true);
}

function renderRecord(rec: TelemetryRecord | null, isRunning: boolean, force = false): void {
  const sig = rec
    ? JSON.stringify([
        isRunning,
        rec.call_id,
        rec.status,
        rec.provider,
        rec.model,
        rec.reasoning_effort,
        rec.project,
        rec.session_key,
        rec.duration_ms,
        rec.progress_note,
        rec.summary_preview,
        rec.error,
        rec.steps?.length || 0,
        rec.steps?.[rec.steps.length - 1]?.label || "",
        rec.changed_files?.length || 0,
        rec.tool_calls_count || 0,
      ])
    : "empty";
  if (!force && sig === lastRenderSig) {
    if (isRunning && rec) {
      liveStartMono = performance.now() - (rec.elapsed_ms || 0);
    }
    return;
  }
  lastRenderSig = sig;

  const cardEl = document.getElementById("sb-card");
  const countEl = document.getElementById("sb-count");
  const phaseEl = document.getElementById("sb-phase");
  const copyBtn = document.getElementById("sb-copy-thread") as HTMLButtonElement | null;
  const titleEl = document.getElementById("sb-title");
  const metaEl = document.getElementById("sb-meta");
  const promptEl = document.getElementById("sb-prompt");
  const ctxEl = document.getElementById("sb-ctx");
  const progEl = document.getElementById("sb-progress");
  const stepsEl = document.getElementById("sb-steps");
  const summaryEl = document.getElementById("sb-summary");
  const filesEl = document.getElementById("sb-files");
  const errEl = document.getElementById("sb-err");
  const footEl = document.getElementById("sb-foot");

  if (!rec) {
    livePhase = "idle";
    orb?.setState("idle");
    cardEl?.classList.remove("fg-live-glow");
    liveStartMono = null;
    liveCallId = null;
    currentCwd = "";
    currentThreadId = "";
    if (copyBtn) copyBtn.hidden = true;
    if (countEl) countEl.textContent = "0";
    if (phaseEl) {
      phaseEl.textContent = t("phaseIdle");
      phaseEl.style.color = "var(--fg-muted)";
      phaseEl.style.background = "var(--fg-surface-2)";
    }
    if (titleEl) titleEl.textContent = t("orbIdle");
    if (metaEl) metaEl.textContent = "";
    if (promptEl) promptEl.textContent = t("orbIdleSub");
    if (ctxEl) ctxEl.innerHTML = "";
    if (progEl) progEl.innerHTML = "";
    if (stepsEl) stepsEl.innerHTML = "";
    if (summaryEl) summaryEl.innerHTML = "";
    if (filesEl) filesEl.innerHTML = "";
    if (errEl) errEl.innerHTML = "";
    if (footEl) footEl.innerHTML = "";
    return;
  }

  currentCwd = rec.cwd || "";
  currentThreadId = rec.thread_id || "";
  if (copyBtn) copyBtn.hidden = !currentThreadId;

  const steps = rec.steps || [];
  const phase = resolveOrbPhase(isRunning, rec.status, steps);
  const tone = phaseColor(phase);
  livePhase = phase;
  orb?.setState(phase);
  cardEl?.classList.toggle("fg-live-glow", isRunning);

  if (countEl) countEl.textContent = String(steps.length || (isRunning ? 1 : 0));
  if (phaseEl) {
    if (isRunning) {
      phaseEl.hidden = false;
      phaseEl.textContent = phaseBadgeLabel(phase);
      phaseEl.style.color = tone;
      phaseEl.style.background = `color-mix(in srgb, ${tone} 12%, transparent)`;
    } else {
      phaseEl.hidden = true;
    }
  }

  if (isRunning) {
    liveCallId = rec.call_id;
    liveStartMono = performance.now() - (rec.elapsed_ms || 0);
    const elapsed = formatDuration(rec.elapsed_ms || 0);
    const pct = Math.min(92, 16 + steps.length * 14);
    if (titleEl) titleEl.textContent = phaseTitle(phase, elapsed);
    if (metaEl) metaEl.textContent = `${pct}%`;
    if (progEl) {
      const ticks = 12;
      const done = Math.max(1, Math.round((pct / 100) * ticks));
      progEl.innerHTML = `<div class="dot-progress">
        <div class="dot-pill shimmer-bar" style="width:${Math.max(18, Math.round(pct * 0.52))}%;background:${tone};opacity:0.94;"></div>
        <div class="dot-ticks">${Array.from(
          { length: ticks },
          (_, i) => `<span class="dot-tick" style="${i < done ? `background:${tone};opacity:0.7;` : ""}"></span>`,
        ).join("")}</div>
      </div>`;
    }
  } else {
    liveStartMono = null;
    liveCallId = null;
    if (titleEl) titleEl.textContent = phaseTitle(phase, "");
    if (metaEl) metaEl.textContent = formatDuration(rec.duration_ms);
    if (progEl) {
      progEl.innerHTML = `<div class="dot-progress">
        <div class="dot-pill ${phase === "completed" ? "is-done" : "is-failed"}" style="width:100%"></div>
      </div>`;
    }
  }

  if (promptEl) {
    promptEl.textContent = rec.prompt_preview || rec.progress_note || shortCwd(rec.cwd);
    promptEl.title = rec.prompt_preview || rec.cwd || "";
  }

  if (ctxEl) {
    const kind = rec.provider_kind === "deepseek" || rec.provider === "deepseek"
      ? "deepseek"
      : rec.provider_kind === "relay" || (rec.provider && rec.provider !== "codex")
        ? "relay"
        : "official";
    const srcPill =
      kind === "deepseek"
        ? `<span class="pill pill-deepseek">${escapeHtml(t("providerBadgeDeepseek"))}</span>`
        : kind === "relay"
          ? `<span class="pill pill-relay">${escapeHtml(rec.provider && rec.provider !== "relay" ? rec.provider : t("providerBadgeRelay"))}</span>`
          : `<span class="pill pill-official">${escapeHtml(t("providerBadgeOfficial"))}</span>`;
    const effortPart = rec.reasoning_effort && rec.reasoning_effort !== "unknown" ? ` · ${rec.reasoning_effort}` : "";
    const modelPill = rec.model
      ? `<span class="pill pill-mono">${escapeHtml(rec.model + effortPart)}</span>`
      : renderModelBadge(rec.model);
    const projRaw = (rec.project || "").trim() || (() => {
      const base = (rec.cwd || "").replaceAll("\\", "/").replace(/\/+$/, "").split("/").pop() || "";
      return base && !base.startsWith("codex-mcp-ask-") ? base : "";
    })();
    const projPill = projRaw ? `<span class="pill pill-proj">${escapeHtml(projRaw)}</span>` : "";
    const sessPill = rec.session_key ? `<span class="pill pill-sess mono">#${escapeHtml(rec.session_key)}</span>` : "";
    const toolPill = rec.tool ? `<span class="pill mono">${escapeHtml(rec.tool)}</span>` : "";
    const toolCountPill = rec.tool_calls_count
      ? `<span class="pill mono">${escapeHtml(t("toolCallsCount", { n: rec.tool_calls_count }))}</span>`
      : "";
    ctxEl.innerHTML = `${srcPill}${modelPill}${projPill}${sessPill}${toolPill}${toolCountPill}`;
  }

  if (stepsEl) {
    const shown = steps.slice(-6);
    stepsEl.innerHTML = shown.length
      ? `<div class="step-list">${shown
          .map((step, i) => {
            const active = isRunning && i === shown.length - 1;
            const iconHtml = active ? stepKindIcon(step.kind) : ICONS.check;
            const iconColor = active ? tone : "var(--fg-ok)";
            return `<div class="step-item ${active ? "is-active" : ""}">
              <span class="step-icon ${active ? "is-pulse" : ""}" style="color:${iconColor};">${iconHtml}</span>
              <span class="step-label" title="${escapeHtml(step.label)}">${escapeHtml(step.label)}</span>
              <span class="mono subtle step-time">${escapeHtml(formatClockTime(step.ts))}</span>
            </div>`;
          })
          .join("")}</div>`
      : "";
  }

  if (summaryEl) {
    summaryEl.innerHTML =
      !isRunning && rec.summary_preview
        ? `<div class="sb-summary" title="${escapeHtml(rec.summary_preview)}">${escapeHtml(rec.summary_preview)}</div>`
        : "";
  }

  if (filesEl) {
    filesEl.innerHTML =
      !isRunning && rec.changed_files?.length
        ? `<div class="sb-files"><span class="sb-files-title">${escapeHtml(t("sidebarFilesLabel"))}</span>${renderFileChips(rec.changed_files)}</div>`
        : "";
  }

  if (errEl) {
    errEl.innerHTML = rec.error ? `<div class="sb-err">${escapeHtml(rec.error)}</div>` : "";
  }

  if (footEl) {
    const tokensText = rec.token_usage ? renderTokenBreakdown(rec.token_usage) : "";
    const leftParts = [rec.sandbox, shortCwd(rec.cwd)].filter(Boolean).join(" · ");
    const right =
      isRunning && rec.job_id
        ? `<button type="button" class="btn btn-danger" data-cancel="${escapeHtml(rec.job_id)}">${escapeHtml(t("cancel"))}</button>`
        : "";
    footEl.innerHTML = `
      <div style="display:grid;gap:3px;min-width:0;flex:1;">
        <span>${escapeHtml(leftParts || rec.tool)}</span>
        ${tokensText ? `<div class="tokens">${tokensText}</div>` : ""}
      </div>
      ${right}`;
  }
}

function renderState(force = false): void {
  if (!snapshot) return;
  const active = snapshot.active_calls[0];
  if (active) {
    renderRecord(active, true, force);
    return;
  }
  const latest = snapshot.history[0] || null;
  renderRecord(latest, false, force);
}

function applySnapshot(data: TelemetrySnapshot): void {
  if (typeof data.seq === "number" && data.seq > lastSeq) {
    lastSeq = data.seq;
  }
  snapshot = data;
  renderState();
}

async function fetchTelemetry(waitMs = 0): Promise<boolean> {
  try {
    const args: Record<string, unknown> = { limit: 5 };
    if (waitMs > 0 && lastSeq > 0) {
      args.since_seq = lastSeq;
      args.wait_ms = waitMs;
    }
    const res = await app.callServerTool({ name: "codex_get_telemetry", arguments: args });
    const data = extractStructuredPayload<TelemetrySnapshot>(res);
    if (data) {
      const hasSeq = typeof data.seq === "number";
      applySnapshot(data);
      return hasSeq;
    }
  } catch {
    // Ignore transient transport failures; loop will retry with backoff.
  }
  return false;
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

function stopTelemetryStream(): void {
  streamGen += 1;
}

function startTelemetryStream(): void {
  const gen = ++streamGen;
  void (async () => {
    await fetchTelemetry(0);
    while (gen === streamGen && !document.hidden) {
      const supported = await fetchTelemetry(LONG_POLL_WAIT_MS);
      if (gen !== streamGen || document.hidden) break;
      if (!supported) {
        await sleep(RETRY_DELAY_MS);
      }
    }
  })();
}

root.addEventListener("click", async (event) => {
  const button = (event.target as HTMLElement).closest("button");
  if (!button) return;
  if (button.hasAttribute("data-toggle-lang")) {
    toggleLang();
    return;
  }
  if (button.id === "sb-copy-thread" && currentThreadId) {
    await copyWithFeedback(currentThreadId, "Thread ID");
    flashCopyButton(button);
    return;
  }
  if (button.dataset.file) {
    await openFileInAuxPane(app, currentCwd, button.dataset.file);
    return;
  }
  if (button.dataset.cancel) {
    button.disabled = true;
    button.textContent = t("cancelling");
    await app.callServerTool({ name: "codex_cancel_task", arguments: { job_id: button.dataset.cancel } });
    showToast(t("cancelledToast"));
    await fetchTelemetry();
  }
});

onLangChange(() => mountShell());

window.setInterval(() => {
  if (document.hidden || liveStartMono === null || !liveCallId) return;
  const titleEl = document.getElementById("sb-title");
  if (!titleEl) return;
  const elapsed = formatDuration(performance.now() - liveStartMono);
  titleEl.textContent = phaseTitle(livePhase, elapsed);
}, 250);

document.addEventListener("visibilitychange", () => {
  if (document.hidden) {
    stopTelemetryStream();
  } else {
    startTelemetryStream();
  }
});

app.ontoolresult = (result) => {
  const data = extractStructuredPayload<TelemetrySnapshot>(result);
  if (data) {
    applySnapshot(data);
  }
};

app.onhostcontextchanged = (ctx) => {
  applyThemeFromContext(ctx);
  orb?.redraw();
};

mountShell();
await app.connect();
applyThemeFromContext(app.getHostContext());
orb?.redraw();
startTelemetryStream();
