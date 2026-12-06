import { App } from "@modelcontextprotocol/ext-apps";
import { onLangChange, t, toggleLang } from "./i18n.js";
import { ICONS, stepKindIcon } from "./icons.js";
import { renderLightMarkdown } from "./markdown.js";
import { ParticleOrb, resolveOrbPhase, type OrbState } from "./particle-orb.js";
import {
  applyThemeFromContext,
  CODEX_MARK_SVG,
  copyWithFeedback,
  escapeHtml,
  extractStructuredPayload,
  flashCopyButton,
  formatClockTime,
  formatDuration,
  formatTokens,
  FROSTED_BASE_CSS,
  openFileInAuxPane,
  pulseReloaded,
  renderColorizedDiff,
  renderEffortPips,
  renderFileChips,
  renderLangButton,
  renderModelBadge,
  renderStepsStrip,
  renderTokenBreakdown,
  renderTokenVial,
  SHIELD_SVG,
  shortCwd,
  showToast,
  triggerButtonSpin,
  type HealthPayload,
  type ModelListPayload,
  type ProviderItem,
  type ProviderPreset,
  type ProvidersPayload,
  type ProviderTestPayload,
  type QuotaPayload,
  type QuotaWindow,
  type SettingsPayload,
  type TelemetryDay,
  type TelemetryRecord,
  type TelemetrySnapshot,
  type ThreadListPayload,
} from "./shared.js";

const DASHBOARD_CSS = `
${FROSTED_BASE_CSS}
body { padding: clamp(10px, 2vw, 20px); }
.dash-wrap { container-type: inline-size; max-width: 1080px; margin: 0 auto; }
.dash { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; }
.dash h1, .dash h2, .dash h3, .dash p { margin: 0; }
.topbar-inner { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px 12px; padding: 12px 15px; }
.brand h1 { font-size: 15.5px; font-weight: 700; letter-spacing: -0.01em; }
.topbar-tabs { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 0 15px; border-top: 1px solid var(--fg-border); overflow-x: auto; }
.nav-tabs { display: flex; gap: 18px; }
.nav-tab {
  position: relative; display: inline-flex; align-items: center; gap: 6px;
  padding: 9px 2px; border: 0; background: transparent;
  color: var(--fg-muted); font: 550 12.5px/1.2 var(--fg-sans); cursor: pointer;
  white-space: nowrap; transition: color 150ms ease;
}
.tab-badge {
  padding: 0 6px; border-radius: 999px; font-size: 10.5px; font-weight: 650;
  background: color-mix(in srgb, var(--fg-accent) 12%, transparent);
  color: var(--fg-accent);
}
.nav-tab:hover { color: var(--fg-text); }
.nav-tab[aria-selected="true"] { color: var(--fg-text); font-weight: 650; }
.nav-tab[aria-selected="true"]::after {
  content: ""; position: absolute; left: 0; right: 0; bottom: -1px; height: 2px;
  border-radius: 2px; background: var(--fg-accent);
}
.dashboard-tab { display: grid; grid-template-columns: minmax(0, 1fr); gap: 12px; min-width: 0; }
.dashboard-tab[hidden] { display: none !important; }
#live-overview:empty { display: none; }
.section { display: grid; grid-template-columns: minmax(0, 1fr); gap: 11px; padding: 14px 15px; min-width: 0; overflow: hidden; }
.section-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px 12px; }
.section-title { display: inline-flex; align-items: center; gap: 7px; }
.section-title .icon-md, .section-title .icon-sm { color: var(--fg-accent); opacity: 0.9; }
.section h2 { font-size: 13px; font-weight: 650; letter-spacing: -0.005em; }

.kpi-grid { display: grid; gap: 10px; grid-template-columns: repeat(4, minmax(0, 1fr)); }
.kpi-card { display: grid; align-content: start; gap: 4px; padding: 13px 14px; }
.kpi-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.kpi-card h2 { color: var(--fg-muted); font-size: 11.5px; font-weight: 600; }
.kpi-icon { color: var(--fg-muted); opacity: 0.48; transition: opacity 180ms ease, color 180ms ease, transform 180ms ease; }
.kpi-card:hover .kpi-icon { opacity: 0.95; color: var(--fg-accent); transform: scale(1.07); }
.kpi-value { font: 700 20px/1.2 var(--fg-mono); overflow-wrap: anywhere; padding-top: 2px; }
.kpi-model { font-size: 15px; }
.kpi-foot { font-size: 11.5px; color: var(--fg-subtle); }
.kpi-card .vial-track { margin: 4px 0 2px; }

.bento { display: grid; gap: 12px; grid-template-columns: minmax(0, 7fr) minmax(0, 5fr); align-items: stretch; }
.bento-col { display: grid; gap: 12px; min-width: 0; }
#overview-chart { height: 100%; }
#overview-chart > .section { height: 100%; display: flex; flex-direction: column; }

.call, .local-model, .thread, .hist-row {
  min-width: 0; padding: 10px 12px;
  border: 1px solid var(--fg-border); border-radius: var(--fg-radius-sm);
  background: var(--fg-surface-2);
}
.call { display: grid; gap: 8px; border-color: color-mix(in srgb, var(--fg-warn) 32%, var(--fg-border)); }
.call-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 6px 10px; }
.call p, .hist-body p, .local-model p { white-space: pre-wrap; overflow-wrap: anywhere; font-size: 12px; }
.call-meta { font-size: 11.5px; color: var(--fg-muted); }

.orb-hero { display: grid; grid-template-columns: minmax(0, 1fr); gap: 11px; padding: 14px 15px; min-width: 0; overflow: hidden; }
#orb-progress, #orb-steps { min-width: 0; overflow: hidden; }
.orb-hero-top { display: flex; align-items: flex-start; gap: 12px; min-width: 0; }
.orb-canvas-wrap { width: 42px; height: 42px; flex: none; display: grid; place-items: center; }
.orb-head-info { flex: 1; min-width: 0; display: grid; grid-template-columns: minmax(0, 1fr); gap: 4px; }
.orb-title-row { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.orb-title-left { display: inline-flex; align-items: center; gap: 7px; min-width: 0; }
.orb-title { font-size: 14px; font-weight: 650; color: var(--fg-text); letter-spacing: -0.01em; }
.phase-chip {
  display: inline-flex; align-items: center; padding: 1.5px 8px; border-radius: 999px;
  font-size: 11px; font-weight: 600;
}
.orb-pct { font-size: 12px; color: var(--fg-muted); flex: none; }
.orb-sub {
  font-size: 11.5px; line-height: 1.45; color: var(--fg-muted);
  white-space: normal; overflow-wrap: anywhere; word-break: break-word;
  display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden;
}

.dot-progress { display: flex; align-items: center; gap: 6px; padding: 2px 0; }
.dot-pill {
  height: 6px; border-radius: 999px;
  background: var(--fg-text); opacity: 0.72;
  transition: width 280ms cubic-bezier(.22,1,.36,1), background 200ms ease;
}
.dot-ticks { display: flex; flex: 1; justify-content: space-between; align-items: center; gap: 4px; }
.dot-tick { width: 3.5px; height: 3.5px; border-radius: 50%; background: var(--fg-border-strong); }

.orb-step-list { display: grid; grid-template-columns: minmax(0, 1fr); gap: 3px; min-width: 0; }
.orb-step-item {
  display: flex; align-items: flex-start; gap: 8px;
  padding: 6px 8px; border-radius: 8px;
  font-size: 12px; line-height: 1.45; color: var(--fg-muted);
  min-width: 0; max-width: 100%; overflow: hidden;
}
.orb-step-item.is-active { background: var(--fg-surface-2); color: var(--fg-text); font-weight: 550; }
.orb-step-icon { width: 15px; height: 15px; flex: none; display: grid; place-items: center; margin-top: 2px; }
.orb-step-icon.is-pulse { animation: fg-step-pulse 1.5s ease-in-out infinite; }
@keyframes fg-step-pulse { 0%, 100% { opacity: 1; } 50% { opacity: 0.42; } }
.orb-step-label {
  flex: 1; min-width: 0; white-space: normal; overflow-wrap: anywhere; word-break: break-word;
  display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden;
}
.orb-step-ts { flex: none; white-space: nowrap; font-size: 10.5px; margin-top: 1px; }
.orb-hero-foot {
  display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px;
  padding-top: 8px; border-top: 1px solid var(--fg-border);
  font-size: 11.5px; color: var(--fg-subtle);
}

.chart-stage { position: relative; flex: 1; display: flex; flex-direction: column; padding: 18px 0 4px; min-height: 176px; }
.chart-gridlines {
  position: absolute; left: 0; right: 0; top: 36px; bottom: 26px;
  display: flex; flex-direction: column; justify-content: space-between; pointer-events: none;
}
.chart-gridlines i { display: block; border-top: 1px dashed var(--fg-border); }
.chart-bars { position: relative; z-index: 1; flex: 1; display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); gap: 8px; align-items: end; }
.chart-col { position: relative; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 6px; height: 100%; }
.chart-val { font-size: 11px; color: var(--fg-subtle); }
.chart-col.is-today .chart-val { color: var(--fg-text); font-weight: 650; }
.chart-bar-wrap { width: 100%; flex: 1; min-height: 110px; display: flex; align-items: flex-end; justify-content: center; }
.chart-bar {
  width: 100%; max-width: 28px; border-radius: 7px 7px 3px 3px;
  background: linear-gradient(180deg, color-mix(in srgb, var(--fg-bar-1) 56%, var(--fg-surface-2)), color-mix(in srgb, var(--fg-bar-1) 34%, var(--fg-surface-2)));
  transition: height 260ms cubic-bezier(.22,1,.36,1), filter 160ms ease, transform 160ms ease;
}
.chart-col.is-today .chart-bar {
  background: linear-gradient(180deg, var(--fg-bar-1), color-mix(in srgb, var(--fg-bar-1) 78%, #1d4ed8));
}
.chart-col:hover .chart-bar { filter: brightness(1.1); transform: scaleX(1.06); }
.chart-day { font-size: 11px; color: var(--fg-subtle); }
.chart-tooltip {
  position: absolute; bottom: calc(100% + 6px); left: 50%;
  transform: translateX(-50%) translateY(4px);
  opacity: 0; pointer-events: none; z-index: 30;
  padding: 7px 10px; border-radius: 10px; white-space: nowrap;
  background: color-mix(in srgb, var(--fg-surface) 94%, transparent);
  backdrop-filter: blur(10px);
  border: 1px solid var(--fg-border-strong);
  box-shadow: 0 10px 26px rgba(0, 0, 0, 0.18);
  color: var(--fg-text); font-size: 11px; line-height: 1.45;
  transition: opacity 150ms ease, transform 150ms cubic-bezier(.22,1,.36,1);
}
.chart-col:hover .chart-tooltip { opacity: 1; transform: translateX(-50%) translateY(0); }

.model-row { display: grid; gap: 6px; }
.model-row + .model-row { border-top: 1px solid var(--fg-border); padding-top: 10px; }
.bar-track { height: 6px; border-radius: 999px; overflow: hidden; background: var(--fg-surface-2); }
.bar-fill { height: 100%; border-radius: inherit; background: var(--fg-bar-1); transition: width 260ms ease; }

.health-list { display: grid; gap: 7px; font-size: 12px; }
.health-row { display: flex; justify-content: space-between; align-items: baseline; gap: 12px; }
.health-key { color: var(--fg-subtle); flex: none; }
.health-val { color: var(--fg-text); text-align: right; overflow-wrap: anywhere; }

.quota-grid { display: grid; gap: 12px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.quota-item {
  display: flex; align-items: center; gap: 13px; padding: 12px 14px;
  border-radius: var(--fg-radius-sm);
  background: var(--fg-surface-soft); border: 1px solid var(--fg-border);
}
.quota-ring { width: 28px; height: 28px; flex: none; }
.quota-body { flex: 1; min-width: 0; display: grid; gap: 6px; }
.quota-top { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; }
.quota-name { font-size: 12px; font-weight: 600; color: var(--fg-muted); }
.quota-rem { font-size: 15.5px; font-weight: 700; color: var(--fg-text); }
.quota-bar { height: 6px; border-radius: 999px; overflow: hidden; background: var(--fg-surface); border: 1px solid var(--fg-border); }
.quota-fill { height: 100%; border-radius: inherit; transition: width 320ms cubic-bezier(.22,1,.36,1); }
.quota-fill.q-ok { background: var(--fg-bar-1); }
.quota-fill.q-warn { background: var(--fg-warn); }
.quota-fill.q-err { background: var(--fg-err); }
.quota-foot { display: flex; justify-content: space-between; align-items: center; gap: 8px; font-size: 11px; color: var(--fg-subtle); }
.quota-meta { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 11.5px; color: var(--fg-subtle); }

.filters { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.filters input, .filters select {
  min-width: 0; border: 1px solid var(--fg-border); border-radius: 9px;
  padding: 6px 10px; background: var(--fg-bg); color: var(--fg-text); font: inherit;
}
.filters input { flex: 1 1 180px; }
.filters select { max-width: 190px; }

.history-list, .live-list, .thread-list { display: grid; gap: 8px; }
.model-grid { display: grid; gap: 10px; grid-template-columns: repeat(auto-fit, minmax(min(100%, 240px), 1fr)); }
.hist-row summary { cursor: pointer; list-style: none; }
.hist-row summary::-webkit-details-marker { display: none; }
.hist-body { display: grid; gap: 9px; margin-top: 10px; border-top: 1px solid var(--fg-border); padding-top: 10px; }
.local-model, .thread { display: grid; align-content: start; gap: 6px; }
.local-model h3 { font-size: 12.5px; }
.notice { color: var(--fg-muted); font-size: 12px; padding: 6px 0; }
.error { color: var(--fg-err); font-size: 12px; overflow-wrap: anywhere; }
#telemetry-error:empty { display: none; }

@container (max-width: 680px) {
  .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .bento, .quota-grid, .provider-meta-grid, .form-row-2 { grid-template-columns: 1fr; }
}
@container (max-width: 520px) {
  .hide-narrow { display: none !important; }
  .topbar-inner { padding: 10px 12px; }
  .section { padding: 12px; }
}

.providers-banner { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; padding: 14px 16px; }
.banner-copy { display: grid; gap: 4px; max-width: 640px; }
.banner-copy h2 { font-size: 14px; font-weight: 650; display: inline-flex; align-items: center; gap: 7px; }
.banner-copy p { font-size: 12px; color: var(--fg-muted); line-height: 1.55; }
.banner-actions { display: flex; flex-wrap: wrap; gap: 8px; }
.provider-grid { display: grid; gap: 10px; }
.provider-card { padding: 14px 16px; display: grid; gap: 11px; transition: opacity 180ms ease, border-color 180ms ease, transform 180ms ease; }
.provider-card.is-disabled { opacity: 0.66; }
.provider-card.is-official {
  background: linear-gradient(135deg, color-mix(in srgb, var(--fg-ok) 4%, var(--fg-surface)), var(--fg-surface));
  border-color: color-mix(in srgb, var(--fg-ok) 22%, var(--fg-border));
}
.provider-top { display: flex; justify-content: space-between; align-items: flex-start; flex-wrap: wrap; gap: 10px; }
.provider-ident { display: flex; align-items: center; gap: 10px; min-width: 0; }
.provider-avatar {
  width: 34px; height: 34px; border-radius: 10px; flex: none;
  display: grid; place-items: center; font-weight: 700; font-size: 12.5px;
  border: 1px solid var(--fg-border); background: var(--fg-surface-2); color: var(--fg-text);
}
.provider-avatar.av-official { color: var(--fg-ok); background: color-mix(in srgb, var(--fg-ok) 11%, var(--fg-surface)); border-color: color-mix(in srgb, var(--fg-ok) 25%, transparent); }
.provider-avatar.av-deepseek { color: var(--fg-deepseek); background: color-mix(in srgb, var(--fg-deepseek) 12%, var(--fg-surface)); border-color: color-mix(in srgb, var(--fg-deepseek) 25%, transparent); }
.provider-avatar.av-relay { color: var(--fg-relay); background: color-mix(in srgb, var(--fg-relay) 12%, var(--fg-surface)); border-color: color-mix(in srgb, var(--fg-relay) 25%, transparent); }
.provider-title-wrap { display: grid; gap: 3px; min-width: 0; }
.provider-name-row { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.provider-name { font-size: 13.5px; font-weight: 650; color: var(--fg-text); }
.provider-sub { font-size: 11.5px; color: var(--fg-muted); display: flex; flex-wrap: wrap; gap: 6px 12px; align-items: center; }
.provider-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; }
.switch { position: relative; display: inline-flex; align-items: center; cursor: pointer; user-select: none; }
.switch input { position: absolute; opacity: 0; width: 0; height: 0; }
.switch-track { width: 34px; height: 19px; border-radius: 999px; background: var(--fg-border-strong); padding: 2px; display: inline-flex; align-items: center; transition: background 180ms ease; }
.switch-thumb { width: 15px; height: 15px; border-radius: 50%; background: #ffffff; box-shadow: 0 1px 3px rgba(0,0,0,0.22); transition: transform 180ms cubic-bezier(.22,1,.36,1); }
.switch input:checked + .switch-track { background: var(--fg-accent); }
.switch input:checked + .switch-track .switch-thumb { transform: translateX(15px); }
.provider-meta-grid { display: grid; gap: 8px; grid-template-columns: repeat(3, minmax(0, 1fr)); padding: 9px 11px; border-radius: var(--fg-radius-sm); background: var(--fg-surface-2); border: 1px solid var(--fg-border); }
.meta-cell { display: grid; gap: 2px; min-width: 0; }
.meta-label { font-size: 10.5px; color: var(--fg-subtle); font-weight: 550; }
.meta-val { font-size: 11.5px; color: var(--fg-text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.model-chips { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.model-chip { display: inline-flex; align-items: center; gap: 5px; padding: 3px 9px; border-radius: 8px; background: var(--fg-surface-soft); border: 1px solid var(--fg-border); font: 11.5px/1.35 var(--fg-mono); color: var(--fg-text); }
.chip-tag { font-family: var(--fg-sans); font-size: 10px; font-weight: 600; padding: 0 5px; border-radius: 999px; background: color-mix(in srgb, var(--fg-deepseek) 12%, transparent); color: var(--fg-deepseek); }

.modal-backdrop { position: fixed; inset: 0; z-index: 60; background: rgba(15, 23, 42, 0.45); backdrop-filter: blur(5px); display: grid; place-items: center; padding: 16px; }
.modal-backdrop[hidden] { display: none; }
.modal-card { width: min(100%, 560px); max-height: 90vh; overflow-y: auto; background: var(--fg-surface); border: 1px solid var(--fg-border-strong); border-radius: 16px; box-shadow: 0 22px 60px rgba(0,0,0,0.28); padding: 16px 18px; display: grid; gap: 14px; }
.modal-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.modal-head h3 { font-size: 14.5px; font-weight: 700; margin: 0; }
.preset-row { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; }
.form-grid { display: grid; gap: 11px; }
.form-row-2 { display: grid; gap: 10px; grid-template-columns: repeat(2, minmax(0, 1fr)); }
.field { display: grid; gap: 5px; }
.field label { font-size: 11.5px; font-weight: 600; color: var(--fg-muted); display: flex; justify-content: space-between; align-items: center; gap: 8px; }
.input, .textarea { width: 100%; border: 1px solid var(--fg-border-strong); border-radius: 9px; padding: 7px 10px; background: var(--fg-bg); color: var(--fg-text); font: 12.5px/1.4 var(--fg-sans); outline: none; }
.input.mono, .textarea.mono { font-family: var(--fg-mono); font-size: 12px; }
.input:focus, .textarea:focus { border-color: var(--fg-accent); box-shadow: 0 0 0 3px color-mix(in srgb, var(--fg-accent) 16%, transparent); }
.input-group { display: flex; gap: 6px; align-items: center; }
.tag-editor { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; padding: 6px 8px; border: 1px solid var(--fg-border-strong); border-radius: 9px; background: var(--fg-bg); min-height: 38px; }
.tag-pill { display: inline-flex; align-items: center; gap: 5px; padding: 2px 7px; border-radius: 6px; background: var(--fg-surface); border: 1px solid var(--fg-border); font: 11.5px/1.3 var(--fg-mono); }
.tag-pill button { border: 0; background: transparent; color: var(--fg-subtle); cursor: pointer; padding: 0 2px; font-size: 13px; line-height: 1; }
.tag-pill button:hover { color: var(--fg-err); }
.tag-input { border: 0; background: transparent; color: var(--fg-text); outline: none; font: 12px var(--fg-mono); min-width: 140px; flex: 1; }
.modal-foot { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; padding-top: 10px; border-top: 1px solid var(--fg-border); }

.thread-project-group { display: grid; gap: 8px; padding: 11px 12px; border-radius: var(--fg-radius-sm); border: 1px solid var(--fg-border); background: var(--fg-surface-soft); }
.thread-project-head { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.thread-project-title { display: inline-flex; align-items: center; gap: 7px; font-size: 12.5px; font-weight: 650; }
.thread-group-turns { display: grid; gap: 8px; }
.turn-subcard { padding: 9px 11px; border-radius: 9px; border: 1px solid var(--fg-border); background: var(--fg-surface); display: grid; gap: 7px; }
.pill-proj { color: var(--fg-text); background: var(--fg-surface); }
.pill-sess { color: var(--fg-accent); background: color-mix(in srgb, var(--fg-accent) 9%, transparent); border-color: color-mix(in srgb, var(--fg-accent) 22%, transparent); }

.remote-picker { display: grid; gap: 8px; padding: 9px 10px; border-radius: 10px; border: 1px solid var(--fg-border-strong); background: var(--fg-surface-2); margin-top: 4px; }
.remote-picker-head { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.remote-picker-head input { flex: 1 1 180px; min-width: 0; border: 1px solid var(--fg-border); border-radius: 8px; padding: 5px 8px; background: var(--fg-surface); color: var(--fg-text); font: 12px var(--fg-mono); outline: none; }
.remote-picker-list { display: flex; flex-wrap: wrap; gap: 6px; max-height: 184px; overflow-y: auto; align-content: flex-start; padding-right: 2px; }
.remote-model-opt {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 4px 8px; border-radius: 7px; border: 1px solid var(--fg-border);
  background: var(--fg-surface); color: var(--fg-text);
  font: 11.5px/1.3 var(--fg-mono); cursor: pointer;
  transition: border-color 120ms ease, background 120ms ease, color 120ms ease;
}
.remote-model-opt:hover { border-color: var(--fg-border-strong); background: var(--fg-surface-soft); }
.remote-model-opt[aria-pressed="true"] {
  border-color: var(--fg-accent);
  background: color-mix(in srgb, var(--fg-accent) 12%, var(--fg-surface));
  color: var(--fg-accent);
  font-weight: 600;
}

.ds-balance-card {
  display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 10px;
  padding: 11px 14px; border-radius: var(--fg-radius-sm);
  background: var(--fg-surface-soft); border: 1px solid var(--fg-border);
}
.ds-balance-left { display: flex; align-items: center; gap: 9px; flex-wrap: wrap; }
.ds-balance-vals { display: flex; align-items: baseline; flex-wrap: wrap; gap: 8px 14px; }
.ds-balance-total { font-size: 16px; font-weight: 700; color: var(--fg-text); }
.ds-balance-sub { font-size: 11px; color: var(--fg-subtle); }

.settings-list { display: grid; gap: 8px; }
.setting-row {
  display: flex; align-items: center; justify-content: space-between; gap: 14px;
  padding: 10px 12px; border-radius: var(--fg-radius-sm);
  border: 1px solid var(--fg-border); background: var(--fg-surface-2);
}
.setting-info { display: grid; gap: 2px; min-width: 0; }
.setting-title { font-size: 12.5px; font-weight: 600; color: var(--fg-text); }
.setting-desc { font-size: 11.5px; color: var(--fg-muted); line-height: 1.45; }
.check-row { display: flex; align-items: center; gap: 8px; margin-top: 8px; font-size: 12px; color: var(--fg-muted); cursor: pointer; user-select: none; }
`;

type Tab = "overview" | "providers" | "timeline" | "system";
type TypeFilter = "all" | "task" | "ask" | "failed" | "files";
type ProviderFilter = "all" | "official" | "deepseek" | "relay";
type HistoryView = "flat" | "grouped";
type ChartMetric = "calls" | "tokens";

let activeTab: Tab = "overview";
let chartMetric: ChartMetric = "calls";
const expandedCallIds = new Set<string>();
const expandedGroupIds = new Set<string>();
let searchQuery = "";
let projectFilter = "";
let modelFilter = "";
let providerFilter: ProviderFilter = "all";
let historyView: HistoryView = "flat";
let typeFilter: TypeFilter = "all";
let autoRefresh = true;
let snapshot: TelemetrySnapshot | null = null;
let healthData: HealthPayload | null = null;
let quotaData: QuotaPayload | null = null;
let modelsData: ModelListPayload | null = null;
let threadsData: ThreadListPayload | null = null;
let providersData: ProvidersPayload | null = null;
let settingsData: SettingsPayload | null = null;
let systemLoaded = false;

function settingEnabled(key: string, fallback = true): boolean {
  const val = settingsData?.values?.[key];
  return typeof val === "boolean" ? val : fallback;
}

let modalEditingId: string | null = null;
let modalModels: string[] = [];
let modalKeyMode: "raw" | "env" = "raw";
let modalKind: "deepseek" | "relay" = "deepseek";
let modalHasExistingKey = false;
let remoteFetchedModels: string[] = [];
let remoteModelQuery = "";

const domSig = new Map<string, string>();
const activeClocks = new Map<string, number>();
let orbInstance: ParticleOrb | null = null;
let activeOrbPhase: OrbState = "idle";

const app = new App({ name: "Codex Monitor", version: "3.0.0" }, {});
const style = document.createElement("style");
style.textContent = DASHBOARD_CSS;
document.head.append(style);
const root = document.getElementById("app") as HTMLDivElement;

function setHtmlIfChanged(id: string, sig: string, html: string): void {
  if (domSig.get(id) === sig) return;
  const el = document.getElementById(id);
  if (!el) return;
  el.innerHTML = html;
  domSig.set(id, sig);
}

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

function mountOrb(): void {
  orbInstance?.destroy();
  orbInstance = null;
  const canvas = document.getElementById("codex-orb") as HTMLCanvasElement | null;
  if (canvas) {
    try {
      orbInstance = new ParticleOrb(canvas, 40, 26);
    } catch {
      orbInstance = null;
    }
  }
}

function renderQuotaSkeleton(): string {
  return `<section class="fg-shell section">
    <div class="section-head">
      <span class="section-title">${ICONS.gauge}<h2>${escapeHtml(t("quotaTitle"))}</h2></span>
      <div class="skeleton" style="height:22px;width:132px;border-radius:999px;"></div>
    </div>
    <div class="quota-grid">
      ${[0, 1]
        .map(
          () => `<div class="quota-item">
        <div class="skeleton" style="width:28px;height:28px;border-radius:50%;flex:none;"></div>
        <div class="quota-body">
          <div style="display:flex;justify-content:space-between;gap:8px;">
            <div class="skeleton" style="height:12px;width:72px;"></div>
            <div class="skeleton" style="height:15px;width:64px;"></div>
          </div>
          <div class="skeleton" style="height:6px;width:100%;border-radius:999px;"></div>
          <div style="display:flex;justify-content:space-between;gap:8px;">
            <div class="skeleton" style="height:11px;width:48px;"></div>
            <div class="skeleton" style="height:11px;width:78px;"></div>
          </div>
        </div>
      </div>`,
        )
        .join("")}
    </div>
  </section>`;
}

function renderSkeletonKpis(): string {
  return `<div class="kpi-grid">${Array.from(
    { length: 4 },
    () => `<div class="fg-shell kpi-card">
      <div class="skeleton" style="height:12px;width:58%;"></div>
      <div class="skeleton" style="height:24px;width:72%;margin-top:4px;"></div>
      <div class="skeleton" style="height:11px;width:48%;margin-top:4px;"></div>
    </div>`,
  ).join("")}</div>`;
}

function renderShell(): void {
  domSig.clear();
  const enabledProviders = (providersData?.providers || []).filter((p) => p.enabled).length;
  const tabs: [Tab, string, string, string?][] = [
    ["overview", t("tabOverview"), ICONS.overview],
    ["providers", t("tabProviders"), ICONS.layers, String(1 + enabledProviders)],
    ["timeline", t("tabTimeline"), ICONS.history],
    ["system", t("tabSystem"), ICONS.sliders],
  ];
  const filters: [TypeFilter, string][] = [
    ["all", t("filterAll")],
    ["task", t("filterTask")],
    ["ask", t("filterAsk")],
    ["failed", t("filterFailed")],
    ["files", t("filterFiles")],
  ];

  root.innerHTML = `
    <div class="dash-wrap">
      <main class="dash">
        <header class="fg-shell" style="overflow:hidden;">
          <div class="topbar-inner">
            <div class="controls brand">
              ${CODEX_MARK_SVG}
              <h1>${escapeHtml(t("monitorTitle"))}</h1>
              <span id="top-status"></span>
              <span class="pill pill-official hide-narrow" title="${escapeHtml(t("officialBadgeTitle"))}">
                ${SHIELD_SVG} ${escapeHtml(t("officialBadge"))}
              </span>
            </div>
            <div class="controls">
              ${renderLangButton()}
              <button type="button" class="btn" id="auto" aria-pressed="${autoRefresh}">${escapeHtml(autoRefresh ? t("autoOn") : t("autoOff"))}</button>
              <button type="button" class="btn" id="refresh">${ICONS.refresh}<span>${escapeHtml(t("refresh"))}</span></button>
              <button type="button" class="btn btn-danger hide-narrow" id="clear">${ICONS.trash}<span>${escapeHtml(t("clearHistory"))}</span></button>
            </div>
          </div>
          <div class="topbar-tabs">
            <div class="nav-tabs" role="tablist" aria-label="${escapeHtml(t("monitorTitle"))}">
              ${tabs
                .map(
                  ([id, label, icon, badge]) => `<button type="button" class="nav-tab" role="tab" data-tab="${id}"
                aria-selected="${id === activeTab}">${icon}<span>${escapeHtml(label)}</span>${badge ? `<span class="tab-badge" id="tab-${id}-count">${escapeHtml(badge)}</span>` : ""}</button>`,
                )
                .join("")}
            </div>
          </div>
          <div class="top-loader" id="top-loader" aria-hidden="true"></div>
        </header>

        <div class="error" id="telemetry-error" role="status"></div>

        <div class="dashboard-tab" id="tab-overview" ${activeTab !== "overview" ? "hidden" : ""}>
          <section class="fg-shell orb-hero" id="orb-hero">
            <div class="orb-hero-top">
              <div class="orb-canvas-wrap"><canvas id="codex-orb" aria-hidden="true"></canvas></div>
              <div class="orb-head-info">
                <div class="orb-title-row">
                  <span class="orb-title-left">
                    <span class="orb-title" id="orb-title">${escapeHtml(t("orbIdle"))}</span>
                    <span class="phase-chip" id="orb-phase-chip"></span>
                  </span>
                  <span class="orb-pct mono tabular" id="orb-pct"></span>
                </div>
                <div class="orb-sub" id="orb-sub">${escapeHtml(t("orbIdleSub"))}</div>
              </div>
            </div>
            <div id="orb-progress"></div>
            <div id="orb-steps"></div>
            <div class="orb-hero-foot mono tabular" id="orb-foot"></div>
          </section>
          <div id="live-overview"></div>
          <div id="overview-quota">${quotaData ? renderQuotaCard() : renderQuotaSkeleton()}</div>
          <div id="overview-kpis">${renderSkeletonKpis()}</div>
          <div class="bento">
            <div class="bento-col">
              <div id="overview-chart"></div>
            </div>
            <div class="bento-col">
              <div id="overview-models"></div>
              <div id="overview-health"></div>
            </div>
          </div>
        </div>

        <div class="dashboard-tab" id="tab-providers" ${activeTab !== "providers" ? "hidden" : ""}>
          <section class="fg-shell providers-banner">
            <div class="banner-copy">
              <h2>${ICONS.layers}<span>${escapeHtml(t("providersBannerTitle"))}</span></h2>
              <p>${escapeHtml(t("providersBannerDesc"))}</p>
            </div>
            <div class="banner-actions">
              <button type="button" class="btn btn-primary" id="btn-add-deepseek">${escapeHtml(t("addDeepseek"))}</button>
              <button type="button" class="btn" id="btn-add-custom">${escapeHtml(t("addCustomRelay"))}</button>
            </div>
          </section>
          <div id="provider-list" class="provider-grid"></div>
        </div>

        <section class="dashboard-tab fg-shell section" id="tab-timeline" ${activeTab !== "timeline" ? "hidden" : ""}>
          <div class="section-head">
            <span class="section-title">${ICONS.history}<h2>${escapeHtml(t("timelineTitle"))}</h2></span>
            <div class="controls">
              <div class="segmented" role="group">
                <button type="button" class="seg-btn" data-hist-view="flat" aria-pressed="${historyView === "flat"}">${escapeHtml(t("viewFlat"))}</button>
                <button type="button" class="seg-btn" data-hist-view="grouped" aria-pressed="${historyView === "grouped"}">${escapeHtml(t("viewGrouped"))}</button>
              </div>
              <span class="mono tabular muted" id="history-count"></span>
              <button type="button" class="btn btn-subtle" id="export-json">${ICONS.download}<span>${escapeHtml(t("exportJson"))}</span></button>
            </div>
          </div>
          <div class="filters">
            <input type="search" id="history-search" value="${escapeHtml(searchQuery)}" placeholder="${escapeHtml(t("searchPlaceholder"))}">
            <select id="history-project"><option value="">${escapeHtml(t("allProjects"))}</option></select>
            <select id="history-provider">
              <option value="all" ${providerFilter === "all" ? "selected" : ""}>${escapeHtml(t("providerFilterAll"))}</option>
              <option value="official" ${providerFilter === "official" ? "selected" : ""}>${escapeHtml(t("providerFilterOfficial"))}</option>
              <option value="deepseek" ${providerFilter === "deepseek" ? "selected" : ""}>${escapeHtml(t("providerFilterDeepseek"))}</option>
              <option value="relay" ${providerFilter === "relay" ? "selected" : ""}>${escapeHtml(t("providerFilterRelay"))}</option>
            </select>
            <select id="history-model"><option value="">${escapeHtml(t("allModels"))}</option></select>
            <div class="controls">
              ${filters
                .map(
                  ([id, label]) => `<button type="button" class="btn" data-filter="${id}" aria-pressed="${id === typeFilter}">${escapeHtml(label)}</button>`,
                )
                .join("")}
            </div>
          </div>
          <div id="history-list" class="history-list"></div>
          <p id="history-empty" class="notice" hidden>${escapeHtml(t("timelineEmpty"))}</p>
        </section>

        <div class="dashboard-tab" id="tab-system" ${activeTab !== "system" ? "hidden" : ""}>
          <section class="fg-shell section">
            <div class="section-head">
              <span class="section-title">${ICONS.sliders}<h2>${escapeHtml(t("settingsTitle"))}</h2></span>
              <span class="subtle" style="font-size:11.5px;">${escapeHtml(t("settingsDesc"))}</span>
            </div>
            <div id="system-settings" class="settings-list"></div>
          </section>
          <section class="fg-shell section">
            <div class="section-head">
              <span class="section-title">${SHIELD_SVG}<h2>${escapeHtml(t("healthTitle"))}</h2></span>
              <button type="button" class="btn" id="refresh-health">${ICONS.refresh}<span>${escapeHtml(t("healthRefresh"))}</span></button>
            </div>
            <div id="system-health"></div>
          </section>
          <section class="fg-shell section">
            <span class="section-title">${ICONS.layers}<h2>${escapeHtml(t("localModelsTitle"))}</h2></span>
            <div id="local-models"></div>
          </section>
          <section class="fg-shell section">
            <div class="section-head">
              <span class="section-title">${ICONS.terminal}<h2>${escapeHtml(t("threadsTitle"))}</h2></span>
              <button type="button" class="btn btn-danger" id="reset">${ICONS.refresh}<span>${escapeHtml(t("resetServer"))}</span></button>
            </div>
            <div id="thread-list" class="thread-list"></div>
          </section>
        </div>
      </main>
    </div>`;

  mountOrb();
  bindInputEvents();
  renderAllData();
}

function miniRingSvg(usedPct: number, toneColor: string): string {
  const r = 11;
  const c = 2 * Math.PI * r;
  const offset = c * (1 - usedPct / 100);
  return `<svg class="quota-ring" viewBox="0 0 28 28" aria-hidden="true">
    <circle cx="14" cy="14" r="${r}" fill="none" stroke="var(--fg-border-strong)" stroke-width="2.5" opacity="0.45"/>
    <circle cx="14" cy="14" r="${r}" fill="none" stroke="${toneColor}" stroke-width="2.5"
      stroke-linecap="round" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}"
      transform="rotate(-90 14 14)" style="transition:stroke-dashoffset 360ms cubic-bezier(.22,1,.36,1);"/>
  </svg>`;
}

function formatResetLabel(resetsAt?: number | null, isWeekly = false): string {
  if (!resetsAt) return "";
  const nowSec = Math.floor(Date.now() / 1000);
  const diffSec = Math.max(0, resetsAt - nowSec);
  if (!isWeekly && diffSec < 24 * 3600) {
    const h = Math.floor(diffSec / 3600);
    const m = Math.floor((diffSec % 3600) / 60);
    const span = h > 0 ? `${h}h ${m}m` : `${Math.max(1, m)}m`;
    return t("quotaResetIn", { time: span });
  }
  const d = new Date(resetsAt * 1000);
  const pad = (n: number) => String(n).padStart(2, "0");
  const stamp = `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return t("quotaResetAt", { time: stamp });
}

function renderQuotaWindow(label: string, win: QuotaWindow | null | undefined, isWeekly: boolean): string {
  if (!win) return "";
  const rem = Math.max(0, Math.min(100, win.remaining_percent));
  const used = Math.max(0, Math.min(100, win.used_percent));
  const toneClass = used >= 90 ? "q-err" : used >= 70 ? "q-warn" : "q-ok";
  const toneColor = used >= 90 ? "var(--fg-err)" : used >= 70 ? "var(--fg-warn)" : "var(--fg-bar-1)";
  const resetText = formatResetLabel(win.resets_at, isWeekly);
  return `
    <div class="quota-item">
      ${miniRingSvg(used, toneColor)}
      <div class="quota-body">
        <div class="quota-top">
          <span class="quota-name">${escapeHtml(label)}</span>
          <span class="quota-rem mono tabular">${escapeHtml(t("quotaRemaining", { pct: rem }))}</span>
        </div>
        <div class="quota-bar"><div class="quota-fill ${toneClass}" style="width:${used}%"></div></div>
        <div class="quota-foot mono tabular">
          <span>${escapeHtml(t("quotaUsed", { pct: used }))}</span>
          <span>${escapeHtml(resetText)}</span>
        </div>
      </div>
    </div>`;
}

function renderDeepSeekBalanceBlock(q: QuotaPayload | null): string {
  if (!settingEnabled("show_deepseek_balance", true)) return "";
  const ds = q?.deepseek_balance;
  if (!ds) return "";
  if (!ds.configured) {
    return `<div class="ds-balance-card">
      <div class="ds-balance-left">
        <span class="pill pill-deepseek">${escapeHtml(t("deepseekBalanceTitle"))}</span>
        <span class="muted" style="font-size:12px;">${escapeHtml(t("deepseekBalanceNotConfigured"))}</span>
      </div>
    </div>`;
  }
  if (!ds.available) {
    return `<div class="ds-balance-card">
      <div class="ds-balance-left">
        <span class="pill pill-deepseek">${escapeHtml(t("deepseekBalanceTitle"))}</span>
        <span class="error">${escapeHtml(t("deepseekBalanceUnavailable", { msg: ds.reason || "Error" }))}</span>
      </div>
    </div>`;
  }
  const infos = ds.balances || [];
  const valHtml = infos.length
    ? infos
        .map((b) => {
          const cur = b.currency === "CNY" ? "¥" : b.currency === "USD" ? "$" : `${b.currency} `;
          const parts = [
            b.topped_up_balance ? t("deepseekBalanceToppedUp", { val: `${cur}${b.topped_up_balance}` }) : "",
            b.granted_balance ? t("deepseekBalanceGranted", { val: `${cur}${b.granted_balance}` }) : "",
          ]
            .filter(Boolean)
            .join(" · ");
          return `<div class="ds-balance-vals">
            <span class="ds-balance-total mono tabular">${escapeHtml(`${cur}${b.total_balance}`)}</span>
            ${parts ? `<span class="ds-balance-sub mono tabular">${escapeHtml(parts)}</span>` : ""}
          </div>`;
        })
        .join("")
    : `<span class="mono">—</span>`;
  return `<div class="ds-balance-card">
    <div class="ds-balance-left">
      <span class="pill pill-deepseek">${escapeHtml(t("deepseekBalanceTitle"))}</span>
      ${ds.provider_name ? `<span class="muted" style="font-size:11.5px;">${escapeHtml(ds.provider_name)}</span>` : ""}
    </div>
    ${valHtml}
  </div>`;
}

function renderQuotaCard(): string {
  const showCodex = settingEnabled("show_codex_quota", true);
  const showDs = settingEnabled("show_deepseek_balance", true);
  if (!showCodex && !showDs) return "";

  const q = quotaData;
  if (!q) return renderQuotaSkeleton();

  const dsBlock = renderDeepSeekBalanceBlock(q);
  const settingsBtn = `<button type="button" class="btn btn-subtle" id="open-settings">${ICONS.sliders}<span>${escapeHtml(t("openSettings"))}</span></button>`;
  const refreshBtn = `<button type="button" class="btn btn-subtle" id="refresh-quota">${ICONS.refresh}<span>${escapeHtml(t("quotaRefresh"))}</span></button>`;

  if (!showCodex) {
    return `<section class="fg-shell section">
      <div class="section-head">
        <span class="section-title">${ICONS.gauge}<h2>${escapeHtml(t("deepseekBalanceTitle"))}</h2></span>
        <div class="controls">${settingsBtn}${refreshBtn}</div>
      </div>
      ${dsBlock}
    </section>`;
  }

  if (q.mode === "api_key") {
    return `<section class="fg-shell section">
      <div class="section-head">
        <span class="section-title">${ICONS.gauge}<h2>${escapeHtml(t("quotaTitle"))}</h2></span>
        <div class="controls"><span class="pill">API Key</span>${settingsBtn}${refreshBtn}</div>
      </div>
      <p class="notice">${escapeHtml(t("quotaApiKey"))}</p>
      ${dsBlock}
    </section>`;
  }
  if (!q.available) {
    return `<section class="fg-shell section">
      <div class="section-head">
        <span class="section-title">${ICONS.gauge}<h2>${escapeHtml(t("quotaTitle"))}</h2></span>
        <div class="controls">${settingsBtn}${refreshBtn}</div>
      </div>
      <p class="notice">${escapeHtml(t("quotaUnavailable"))}</p>
      ${dsBlock}
    </section>`;
  }
  const plan = (q.plan_type || "ChatGPT").toUpperCase();
  const credits = q.reset_credits_available ? t("quotaCredits", { n: q.reset_credits_available }) : "";
  return `
    <section class="fg-shell section">
      <div class="section-head">
        <span class="section-title">${ICONS.gauge}<h2>${escapeHtml(t("quotaTitle"))}</h2></span>
        <div class="controls">
          <span class="pill pill-official">${SHIELD_SVG} ${escapeHtml(t("quotaSource", { plan }))}</span>
          ${settingsBtn}
          ${refreshBtn}
        </div>
      </div>
      <div class="quota-grid">
        ${renderQuotaWindow(t("quota5h"), q.primary, false)}
        ${renderQuotaWindow(t("quotaWeekly"), q.secondary, true)}
      </div>
      ${dsBlock}
      ${credits ? `<div class="quota-meta"><span>${escapeHtml(credits)}</span></div>` : ""}
    </section>`;
}

function renderHealthCard(compact: boolean): string {
  const h = healthData;
  const authLabel = !h
    ? t("healthChecking")
    : h.auth_mode === "api_key"
      ? t("healthAuthApiKey")
      : t("healthAuthChatgpt");
  const badge = !h
    ? `<span class="pill">${escapeHtml(t("healthChecking"))}</span>`
    : h.ok
      ? `<span class="pill pill-official">${SHIELD_SVG} ${escapeHtml(t("healthVerified"))}</span>`
      : `<span class="pill pill-err">${escapeHtml(t("healthDegraded"))}</span>`;

  const rows: [string, string, boolean][] = [
    [t("healthProtocol"), h?.protocol || "codex app-server --stdio", true],
    [t("healthAuth"), authLabel, false],
    [t("healthProxy"), t("healthProxyNone"), false],
    [t("healthTelemetry"), t("healthTelemetryLocal"), false],
  ];
  if (!compact && h) {
    rows.push(
      [t("healthBinary"), h.codex_exe || "—", true],
      [t("healthPython"), `Python ${h.python_version || "—"} · v${h.server_version || "3.0.0"}`, true],
    );
    if (h.ui_bundles) {
      const bSummary = Object.entries(h.ui_bundles)
        .map(([k, v]) => `${k}.html (${v.exists ? `${Math.round(v.size_bytes / 1024)}KB` : "missing"})`)
        .join(" · ");
      rows.push([t("healthBundles"), bSummary, true]);
    }
  }

  return `
    <div class="${compact ? "fg-shell section" : ""}">
      ${compact ? `<div class="section-head"><span class="section-title">${SHIELD_SVG}<h2>${escapeHtml(t("healthTitle"))}</h2></span>${badge}</div>` : `<div class="controls" style="margin-bottom:8px;">${badge}</div>`}
      <div class="health-list">
        ${rows
          .map(
            ([k, v, mono]) => `<div class="health-row">
          <span class="health-key">${escapeHtml(k)}</span>
          <span class="health-val ${mono ? "mono" : ""}">${escapeHtml(v)}</span>
        </div>`,
          )
          .join("")}
      </div>
      ${h?.errors?.length ? `<div class="error" style="margin-top:8px;">${escapeHtml(h.errors.join(" | "))}</div>` : ""}
    </div>`;
}

function renderLive(calls: TelemetryRecord[]): string {
  if (!calls.length) return "";
  return `<section class="fg-shell section">
    <h2>${escapeHtml(t("liveTitle"))}</h2>
    <div class="live-list">${calls
      .map(
        (call) => `
      <article class="call">
        <div class="call-head">
          <div class="controls">
            <span class="pill pill-run"><span class="dot dot-pulse"></span>${escapeHtml(call.tool)}</span>
            ${renderModelBadge(call.model)}${renderEffortPips(call.reasoning_effort)}
          </div>
          <div class="controls mono tabular call-meta">
            <span>${escapeHtml(shortCwd(call.cwd))}</span>
            <span data-clock="${escapeHtml(call.call_id)}">${formatDuration(call.elapsed_ms)}</span>
            ${call.job_id ? `<button type="button" class="btn btn-danger" data-cancel="${escapeHtml(call.job_id)}">${escapeHtml(t("cancel"))}</button>` : ""}
          </div>
        </div>
        ${call.prompt_preview ? `<p>${escapeHtml(call.prompt_preview)}</p>` : ""}
        ${call.steps?.length ? renderStepsStrip(call.steps, 5) : call.progress_note ? `<p class="muted">${escapeHtml(call.progress_note)}</p>` : ""}
      </article>`,
      )
      .join("")}</div>
  </section>`;
}

function renderChart(days: TelemetryDay[]): string {
  if (!days.length) {
    return `<section class="fg-shell section">
      <span class="section-title">${ICONS.chart}<h2>${escapeHtml(t("chartTitle"))}</h2></span>
      <p class="notice">${escapeHtml(t("chartEmpty"))}</p>
    </section>`;
  }
  const vals = days.map((d) => (chartMetric === "calls" ? d.calls : d.tokens));
  const maxVal = Math.max(1, ...vals);
  const lastIdx = days.length - 1;
  return `<section class="fg-shell section">
    <div class="section-head">
      <span class="section-title">${ICONS.chart}<h2>${escapeHtml(t("chartTitle"))}</h2></span>
      <div class="segmented" role="group">
        <button type="button" class="seg-btn" data-metric="calls" aria-pressed="${chartMetric === "calls"}">${escapeHtml(t("chartCalls"))}</button>
        <button type="button" class="seg-btn" data-metric="tokens" aria-pressed="${chartMetric === "tokens"}">${escapeHtml(t("chartTokens"))}</button>
      </div>
    </div>
    <div class="chart-stage">
      <div class="chart-gridlines" aria-hidden="true"><i></i><i></i><i></i></div>
      <div class="chart-bars">
        ${days
          .map((day, i) => {
            const val = chartMetric === "calls" ? day.calls : day.tokens;
            const pct = val > 0 ? Math.max(8, Math.round((val / maxVal) * 100)) : 3;
            const labelVal = chartMetric === "calls" ? String(day.calls) : formatTokens(day.tokens);
            return `<div class="chart-col ${i === lastIdx ? "is-today" : ""}">
              <div class="chart-tooltip mono tabular">
                <div style="font-weight:650;margin-bottom:2px;">${escapeHtml(day.date)}</div>
                <div>${escapeHtml(t("chartCalls"))}: <b>${day.calls}</b> · ${escapeHtml(t("filterFailed"))}: <b>${day.failed}</b></div>
                <div>Tokens: <b>${day.tokens.toLocaleString()}</b></div>
              </div>
              <span class="chart-val mono tabular">${escapeHtml(labelVal)}</span>
              <div class="chart-bar-wrap"><div class="chart-bar" style="height:${pct}%"></div></div>
              <span class="chart-day mono">${escapeHtml(day.label || day.date.slice(-5))}</span>
            </div>`;
          })
          .join("")}
      </div>
    </div>
  </section>`;
}

function updateOrbHero(snap: TelemetrySnapshot): void {
  const { active_calls, stats } = snap;
  const primary = active_calls[0];
  const lastHistory = snap.history[0];
  const phase = resolveOrbPhase(
    Boolean(primary),
    primary ? primary.status : lastHistory?.status,
    primary ? primary.steps : lastHistory?.steps,
  );
  const tone = phaseColor(phase);
  activeOrbPhase = phase;
  orbInstance?.setState(phase);

  const heroEl = document.getElementById("orb-hero");
  heroEl?.classList.toggle("fg-live-glow", Boolean(primary));

  const heroSig = JSON.stringify([
    phase,
    primary?.call_id || lastHistory?.call_id || "none",
    primary?.steps?.length || 0,
    primary?.steps?.[primary.steps.length - 1]?.label || "",
    stats.total_calls,
    stats.today_calls,
    stats.avg_duration_ms,
  ]);
  if (domSig.get("orb-hero-content") === heroSig) return;
  domSig.set("orb-hero-content", heroSig);

  const titleEl = document.getElementById("orb-title");
  const chipEl = document.getElementById("orb-phase-chip");
  const pctEl = document.getElementById("orb-pct");
  const subEl = document.getElementById("orb-sub");
  const progEl = document.getElementById("orb-progress");
  const stepsEl = document.getElementById("orb-steps");
  const footEl = document.getElementById("orb-foot");

  if (chipEl) {
    if (primary) {
      chipEl.hidden = false;
      chipEl.textContent = phaseBadgeLabel(phase);
      chipEl.style.color = tone;
      chipEl.style.background = `color-mix(in srgb, ${tone} 12%, transparent)`;
    } else {
      chipEl.hidden = true;
    }
  }

  const successRate = stats.total_calls ? Math.round((100 * stats.success_count) / stats.total_calls) : 100;
  if (primary) {
    const stepCount = primary.steps?.length || 0;
    const elapsed = formatDuration(primary.elapsed_ms);
    if (titleEl) {
      titleEl.innerHTML = `<span data-orb-clock="${escapeHtml(primary.call_id)}">${escapeHtml(phaseTitle(phase, elapsed))}</span>`;
    }
    const pct = Math.min(92, 16 + stepCount * 14);
    if (pctEl) pctEl.textContent = `${primary.model || "codex"} · ${pct}%`;
    if (subEl) {
      const subText = primary.prompt_preview || primary.progress_note || shortCwd(primary.cwd);
      subEl.textContent = subText;
      subEl.title = subText;
    }

    if (progEl) {
      const tickCount = 14;
      const doneTicks = Math.max(1, Math.round((pct / 100) * tickCount));
      progEl.innerHTML = `<div class="dot-progress">
        <div class="dot-pill shimmer-bar" style="width:${Math.max(18, Math.round(pct * 0.48))}%;background:${tone};opacity:0.94;"></div>
        <div class="dot-ticks">${Array.from(
          { length: tickCount },
          (_, i) => `<span class="dot-tick" style="${i < doneTicks ? `background:${tone};opacity:0.7;` : ""}"></span>`,
        ).join("")}</div>
      </div>`;
    }

    if (stepsEl) {
      const shown = (primary.steps || []).slice(-5);
      stepsEl.innerHTML = shown.length
        ? `<div class="orb-step-list">${shown
            .map((step, i) => {
              const active = i === shown.length - 1;
              return `<div class="orb-step-item ${active ? "is-active" : ""}">
                <span class="orb-step-icon ${active ? "is-pulse" : ""}" style="color:${active ? tone : "var(--fg-ok)"};">${active ? stepKindIcon(step.kind) : ICONS.check}</span>
                <span class="orb-step-label" title="${escapeHtml(step.label)}">${escapeHtml(step.label)}</span>
                <span class="mono subtle orb-step-ts">${escapeHtml(formatClockTime(step.ts))}</span>
              </div>`;
            })
            .join("")}</div>`
        : "";
    }
  } else {
    if (titleEl) titleEl.textContent = phaseTitle(phase, "");
    if (pctEl) pctEl.textContent = stats.total_calls ? `${successRate}%` : "";
    if (subEl) {
      const subText = lastHistory?.prompt_preview || t("orbIdleSub");
      subEl.textContent = subText;
      subEl.title = subText;
    }
    if (progEl) {
      const tickCount = 14;
      progEl.innerHTML = `<div class="dot-progress">
        <div class="dot-pill" style="width:${stats.total_calls ? Math.max(14, Math.round(successRate * 0.36)) : 14}%;background:${tone};"></div>
        <div class="dot-ticks">${Array.from({ length: tickCount }, () => '<span class="dot-tick"></span>').join("")}</div>
      </div>`;
    }
    if (stepsEl) stepsEl.innerHTML = "";
  }

  if (footEl) {
    footEl.innerHTML = `<span>${escapeHtml(t("orbCallsFooter", { total: stats.total_calls, today: stats.today_calls }))}</span><span>${escapeHtml(t("orbDurationFooter", { avg: formatDuration(stats.avg_duration_ms) }))}</span>`;
  }
}

function resolveSourceKind(provider?: string, providerKind?: string): "official" | "deepseek" | "relay" {
  if (providerKind === "deepseek" || provider === "deepseek") return "deepseek";
  if (providerKind === "relay" || (provider && provider !== "codex")) return "relay";
  return "official";
}

function renderProviderBadge(provider?: string, providerKind?: string): string {
  const kind = resolveSourceKind(provider, providerKind);
  if (kind === "deepseek") return `<span class="pill pill-deepseek">${escapeHtml(t("providerBadgeDeepseek"))}</span>`;
  if (kind === "relay") return `<span class="pill pill-relay">${escapeHtml(provider && provider !== "relay" ? provider : t("providerBadgeRelay"))}</span>`;
  return `<span class="pill pill-official">${escapeHtml(t("providerBadgeOfficial"))}</span>`;
}

function providerBarColor(provider?: string, providerKind?: string): string {
  const kind = resolveSourceKind(provider, providerKind);
  if (kind === "deepseek") return "var(--fg-deepseek)";
  if (kind === "relay") return "var(--fg-relay)";
  return "var(--fg-bar-1)";
}

function renderProviders(): void {
  const items = providersData?.providers || [];
  const enabledCount = items.filter((p) => p.enabled).length;
  const badgeEl = document.getElementById("tab-providers-count");
  if (badgeEl) badgeEl.textContent = String(1 + enabledCount);

  const officialModels = (modelsData?.models || [])
    .filter((m) => (m.provider || "codex") === "codex")
    .slice(0, 6)
    .map((m) => m.id);
  const shownOfficial = officialModels.length
    ? officialModels
    : [snapshot?.defaults?.default_model || "gpt-6.2-sol"];

  const officialCard = `
    <article class="fg-shell provider-card is-official">
      <div class="provider-top">
        <div class="provider-ident">
          <div class="provider-avatar av-official">CX</div>
          <div class="provider-title-wrap">
            <div class="provider-name-row">
              <span class="provider-name">${escapeHtml(t("officialCardTitle"))}</span>
              <span class="pill pill-official">${escapeHtml(t("officialBadge"))}</span>
              <span class="pill pill-ok"><span class="dot"></span>${escapeHtml(t("officialCardIsolated"))}</span>
            </div>
            <div class="provider-sub"><span>${escapeHtml(t("officialCardSub"))}</span></div>
          </div>
        </div>
        <div class="provider-actions">
          <span class="pill">${escapeHtml(t("officialCardLock"))}</span>
        </div>
      </div>
      <div class="model-chips">
        ${shownOfficial.map((m) => `<span class="model-chip">${escapeHtml(m)}</span>`).join("")}
      </div>
    </article>`;

  const customCards = items
    .map((p) => {
      const isDs = p.kind === "deepseek";
      const avatarText = isDs ? "DS" : p.id.slice(0, 2).toUpperCase();
      const avClass = isDs ? "av-deepseek" : "av-relay";
      const badgeClass = isDs ? "pill-deepseek" : "pill-relay";
      const badgeText = isDs ? t("presetDeepseek") : t("presetRelay");
      const statusPill = p.enabled
        ? `<span class="pill pill-ok"><span class="dot"></span>${escapeHtml(t("providerEnabled"))}</span>`
        : `<span class="pill"><span class="dot"></span>${escapeHtml(t("providerDisabled"))}</span>`;
      const toolMode = p.tool_mode || "auto";
      const toolBadgeLabel =
        toolMode === "write_no_cmd"
          ? t("toolBadgeWriteNoCmd")
          : toolMode === "read_only"
            ? t("toolBadgeReadOnly")
            : toolMode === "disabled"
              ? t("toolBadgeDisabled")
              : t("toolBadgeAuto");
      const toolBadgeClass = toolMode === "disabled" ? "pill-warn" : "";
      const latencyPill =
        p.last_latency_ms !== null && p.last_latency_ms !== undefined
          ? `<span class="pill pill-mono">${escapeHtml(p.last_check || "OK")} · ${p.last_latency_ms}ms</span>`
          : "";

      return `
      <article class="fg-shell fg-lift provider-card ${p.enabled ? "" : "is-disabled"}" data-provider-id="${escapeHtml(p.id)}">
        <div class="provider-top">
          <div class="provider-ident">
            <div class="provider-avatar ${avClass}">${escapeHtml(avatarText)}</div>
            <div class="provider-title-wrap">
              <div class="provider-name-row">
                <span class="provider-name">${escapeHtml(p.name)}</span>
                <span class="pill ${badgeClass}">${escapeHtml(badgeText)}</span>
                ${statusPill}
                <span class="pill ${toolBadgeClass}">${escapeHtml(toolBadgeLabel)}</span>
                ${p.insecure_skip_verify ? `<span class="pill pill-warn">${escapeHtml(t("sslSkippedBadge"))}</span>` : ""}
                ${latencyPill}
              </div>
              <div class="provider-sub">
                <span>${escapeHtml(t("providerRoutePrefix"))}<code class="mono">${escapeHtml(p.id)}/&lt;model&gt;</code></span>
              </div>
            </div>
          </div>
          <div class="provider-actions">
            <button type="button" class="btn btn-sm" data-provider-test="${escapeHtml(p.id)}">${ICONS.refresh}<span>${escapeHtml(t("providerTest"))}</span></button>
            <button type="button" class="btn btn-sm" data-provider-edit="${escapeHtml(p.id)}">${escapeHtml(t("providerEdit"))}</button>
            <button type="button" class="btn btn-sm btn-danger" data-provider-delete="${escapeHtml(p.id)}">${escapeHtml(t("providerDelete"))}</button>
            <label class="switch" title="${escapeHtml(p.enabled ? t("providerEnabled") : t("providerDisabled"))}">
              <input type="checkbox" ${p.enabled ? "checked" : ""} data-provider-toggle="${escapeHtml(p.id)}">
              <span class="switch-track"><span class="switch-thumb"></span></span>
            </label>
          </div>
        </div>
        <div class="provider-meta-grid">
          <div class="meta-cell">
            <span class="meta-label">${escapeHtml(t("providerBaseUrl"))}</span>
            <span class="meta-val mono" title="${escapeHtml(p.base_url)}">${escapeHtml(p.base_url)}</span>
          </div>
          <div class="meta-cell">
            <span class="meta-label">${escapeHtml(t("providerApiKey"))}</span>
            <span class="meta-val mono">${escapeHtml(p.api_key_masked || "—")}</span>
          </div>
          <div class="meta-cell">
            <span class="meta-label">${escapeHtml(t("providerExposed"))}</span>
            <span class="meta-val">${escapeHtml(p.enabled ? t("providerExposedCount", { n: p.models.length }) : t("providerExposedPaused"))}</span>
          </div>
        </div>
        <div class="model-chips">
          ${p.models
            .map((m) => {
              const low = m.toLowerCase();
              const tag =
                low.includes("reasoner") || low.endsWith("-r1") || low.includes("thinking")
                  ? `<span class="chip-tag">${escapeHtml(t("providerReasoningTag"))}</span>`
                  : "";
              return `<span class="model-chip">${escapeHtml(p.id)}/${escapeHtml(m)}${tag}</span>`;
            })
            .join("")}
        </div>
      </article>`;
    })
    .join("");

  setHtmlIfChanged(
    "provider-list",
    JSON.stringify([items, shownOfficial, t("tabProviders")]),
    officialCard + (customCards || `<div class="fg-shell section notice">${escapeHtml(t("providerEmpty"))}</div>`),
  );
}

function renderOverview(): void {
  if (!snapshot) return;
  if (!quotaData && snapshot.quota && !settingEnabled("fresh_quota_on_open", true)) {
    quotaData = snapshot.quota;
  }
  const { active_calls, stats, defaults } = snapshot;

  setHtmlIfChanged(
    "top-status",
    `status:${active_calls.length}`,
    active_calls.length
      ? `<span class="pill pill-run"><span class="dot dot-pulse"></span>${escapeHtml(t("statusRunning", { n: active_calls.length }))}</span>`
      : `<span class="pill pill-ok"><span class="dot"></span>${escapeHtml(t("statusReady"))}</span>`,
  );

  const now = performance.now();
  activeClocks.clear();
  for (const call of active_calls) {
    activeClocks.set(call.call_id, now - (call.elapsed_ms || 0));
  }

  updateOrbHero(snapshot);

  const extraCalls = active_calls.length > 1 ? active_calls.slice(1) : [];
  setHtmlIfChanged(
    "live-overview",
    JSON.stringify(extraCalls.map((c) => [c.call_id, c.steps?.length || 0])),
    renderLive(extraCalls),
  );

  setHtmlIfChanged(
    "overview-quota",
    JSON.stringify([quotaData, settingEnabled("show_codex_quota", true), settingEnabled("show_deepseek_balance", true), t("quotaTitle")]),
    renderQuotaCard(),
  );

  const successRate = stats.total_calls ? Math.round((100 * stats.success_count) / stats.total_calls) : 0;
  const models = [...stats.by_model].sort((a, b) => b.calls - a.calls);
  const top = models[0];
  const topModel = top?.model || defaults.default_model || "—";

  setHtmlIfChanged(
    "overview-kpis",
    JSON.stringify([
      stats.today_calls,
      stats.total_calls,
      stats.failed_count,
      stats.total_tokens,
      stats.cache_hit_rate,
      stats.avg_duration_ms,
      stats.p95_duration_ms,
      topModel,
      top?.calls || 0,
    ]),
    `<div class="kpi-grid">
      <article class="fg-shell fg-lift kpi-card">
        <div class="kpi-head"><h2>${escapeHtml(t("kpiCalls"))}</h2><span class="kpi-icon">${ICONS.bolt}</span></div>
        <div class="kpi-value tabular">${stats.today_calls} <span class="subtle" style="font-size:14px;font-weight:500;">/ ${stats.total_calls}</span></div>
        <div class="kpi-foot">${escapeHtml(stats.total_calls ? t("kpiSuccess", { rate: successRate, failed: stats.failed_count }) : t("kpiNoCalls"))}</div>
      </article>
      <article class="fg-shell fg-lift kpi-card">
        <div class="kpi-head"><h2>${escapeHtml(t("kpiTokens"))}</h2><span class="kpi-icon">${ICONS.chip}</span></div>
        <div class="kpi-value tabular">${formatTokens(stats.total_tokens)}</div>
        ${renderTokenVial(stats)}
        <div class="kpi-foot">${escapeHtml(t("kpiCacheHit", { rate: stats.cache_hit_rate.toFixed(0) }))}</div>
      </article>
      <article class="fg-shell fg-lift kpi-card">
        <div class="kpi-head"><h2>${escapeHtml(t("kpiLatency"))}</h2><span class="kpi-icon">${ICONS.clock}</span></div>
        <div class="kpi-value tabular">${formatDuration(stats.avg_duration_ms)}</div>
        <div class="kpi-foot">${escapeHtml(t("kpiP95", { p95: formatDuration(stats.p95_duration_ms) }))}</div>
      </article>
      <article class="fg-shell fg-lift kpi-card">
        <div class="kpi-head"><h2>${escapeHtml(t("kpiTopModel"))}</h2><span class="kpi-icon">${ICONS.spark}</span></div>
        <div class="kpi-value kpi-model mono">${escapeHtml(topModel)}</div>
        <div class="kpi-foot">${escapeHtml(top ? t("kpiTopCalls", { n: top.calls }) : "—")}</div>
      </article>
    </div>`,
  );

  setHtmlIfChanged(
    "overview-chart",
    JSON.stringify([chartMetric, stats.daily_7d]),
    renderChart(stats.daily_7d || []),
  );

  const maxCalls = Math.max(1, ...models.map((m) => m.calls));
  setHtmlIfChanged(
    "overview-models",
    JSON.stringify(models),
    `<section class="fg-shell section">
      <div class="section-head">
        <span class="section-title">${ICONS.layers}<h2>${escapeHtml(t("modelsShareTitle"))}</h2></span>
        <span class="mono subtle" style="font-size:11.5px;">${escapeHtml(t("modelsCount", { n: models.length }))}</span>
      </div>
      ${
        models.length
          ? models
              .map(
                (m) => `
        <div class="model-row">
          <div class="call-head">
            <div class="controls">${renderModelBadge(m.model)}${renderProviderBadge(m.provider, m.provider_kind)}</div>
            <span class="mono tabular muted" style="font-size:11.5px;">${m.calls} · ${formatTokens(m.total_tokens)}</span>
          </div>
          <div class="bar-track"><div class="bar-fill" style="width:${(100 * m.calls) / maxCalls}%;background:${providerBarColor(m.provider, m.provider_kind)};"></div></div>
          <div class="controls">${Object.entries(m.efforts)
            .map(([eff, cnt]) => renderEffortPips(eff, cnt))
            .join("")}</div>
        </div>`,
              )
              .join("")
          : `<p class="notice">${escapeHtml(t("noModelUsage"))}</p>`
      }
    </section>`,
  );

  setHtmlIfChanged("overview-health", JSON.stringify(healthData), renderHealthCard(true));
}

function resolveProjectLabel(project?: string | null, cwd?: string | null): string {
  const trimmed = (project || "").trim();
  if (trimmed) return trimmed;
  const raw = (cwd || "").replaceAll("\\", "/").replace(/\/+$/, "");
  if (!raw) return "";
  const base = raw.split("/").pop() || "";
  if (!base || base.startsWith("codex-mcp-ask-")) return "";
  return base;
}

function getFilteredHistory(): TelemetryRecord[] {
  if (!snapshot) return [];
  const q = searchQuery.trim().toLowerCase();
  return snapshot.history.filter((rec) => {
    const recProj = resolveProjectLabel(rec.project, rec.cwd) || "__general__";
    if (projectFilter && recProj !== projectFilter) return false;
    if (providerFilter !== "all" && resolveSourceKind(rec.provider, rec.provider_kind) !== providerFilter) return false;
    if (modelFilter && rec.model !== modelFilter) return false;
    if (typeFilter === "task" && !rec.tool.includes("task")) return false;
    if (typeFilter === "ask" && rec.tool !== "codex_ask") return false;
    if (typeFilter === "failed" && rec.status === "completed") return false;
    if (typeFilter === "files" && !(rec.changed_files && rec.changed_files.length)) return false;
    if (!q) return true;
    const hay = [
      rec.prompt_preview,
      rec.summary_preview,
      rec.model,
      rec.project || "",
      rec.session_key || "",
      rec.thread_id || "",
      rec.cwd,
      ...(rec.changed_files || []).map((f) => f.path),
    ]
      .join(" ")
      .toLowerCase();
    return hay.includes(q);
  });
}

function renderHistoryBody(rec: TelemetryRecord): string {
  return `
    ${rec.changed_files?.length ? renderFileChips(rec.changed_files) : ""}
    ${rec.summary_preview ? renderLightMarkdown(rec.summary_preview) : ""}
    ${rec.diff_stat ? renderColorizedDiff(rec.diff_stat) : ""}
    ${rec.error ? `<div class="error">${escapeHtml(rec.error)}</div>` : ""}
    <div class="tokens">${renderTokenBreakdown(rec.token_usage)}</div>
    <div class="controls">
      ${rec.prompt_preview ? `<button type="button" class="btn btn-subtle" data-copy-prompt="${escapeHtml(rec.call_id)}">${ICONS.copy}<span>${escapeHtml(t("copyPrompt"))}</span></button>` : ""}
      ${rec.thread_id ? `<button type="button" class="btn btn-subtle" data-copy-thread="${escapeHtml(rec.thread_id)}">${ICONS.copy}<span>${escapeHtml(t("copyThread"))}</span></button>` : ""}
    </div>`;
}

function renderTimeline(): void {
  if (!snapshot) return;
  const projSelect = document.getElementById("history-project") as HTMLSelectElement | null;
  if (projSelect) {
    const projects = new Set<string>();
    let hasGeneral = false;
    for (const r of snapshot.history) {
      const p = resolveProjectLabel(r.project, r.cwd);
      if (p) projects.add(p);
      else hasGeneral = true;
    }
    const opts =
      `<option value="">${escapeHtml(t("allProjects"))}</option>` +
      [...projects]
        .sort()
        .map((p) => `<option value="${escapeHtml(p)}" ${p === projectFilter ? "selected" : ""}>${escapeHtml(p)}</option>`)
        .join("") +
      (hasGeneral ? `<option value="__general__" ${projectFilter === "__general__" ? "selected" : ""}>${escapeHtml(t("projectGeneral"))}</option>` : "");
    if (projSelect.innerHTML !== opts) projSelect.innerHTML = opts;
  }

  const select = document.getElementById("history-model") as HTMLSelectElement | null;
  if (select) {
    const models = [...new Set(snapshot.history.map((r) => r.model).filter(Boolean))].sort();
    const currentOpts =
      `<option value="">${escapeHtml(t("allModels"))}</option>` +
      models
        .map((m) => `<option value="${escapeHtml(m)}" ${m === modelFilter ? "selected" : ""}>${escapeHtml(m)}</option>`)
        .join("");
    if (select.innerHTML !== currentOpts) select.innerHTML = currentOpts;
  }

  const filtered = getFilteredHistory();
  const countEl = document.getElementById("history-count");
  if (countEl) countEl.textContent = t("timelineCount", { shown: filtered.length, total: snapshot.history.length });

  const emptyEl = document.getElementById("history-empty");
  if (emptyEl) emptyEl.hidden = filtered.length > 0;

  const listSig = JSON.stringify([
    historyView,
    searchQuery,
    projectFilter,
    providerFilter,
    modelFilter,
    typeFilter,
    filtered.map((r) => [r.call_id, r.status, expandedCallIds.has(r.call_id), expandedGroupIds.has(r.thread_id || r.call_id)]),
  ]);

  if (historyView === "grouped") {
    const groups = new Map<string, TelemetryRecord[]>();
    for (const rec of filtered) {
      const key = rec.thread_id || rec.call_id;
      const arr = groups.get(key);
      if (arr) arr.push(rec);
      else groups.set(key, [rec]);
    }
    setHtmlIfChanged(
      "history-list",
      listSig,
      [...groups.entries()]
        .map(([gid, recs]) => {
          const latest = recs[0];
          const open = expandedGroupIds.has(gid);
          const proj = resolveProjectLabel(latest.project, latest.cwd);
          const sessionTag = recs.find((r) => r.session_key)?.session_key;
          const totalDur = recs.reduce((acc, r) => acc + (r.duration_ms || 0), 0);
          const totalTok = recs.reduce((acc, r) => acc + (r.token_usage?.total_tokens || 0), 0);
          const allOk = recs.every((r) => r.status === "completed");
          return `
          <details class="hist-row" data-group-id="${escapeHtml(gid)}" ${open ? "open" : ""}>
            <summary>
              <div class="call-head">
                <div class="controls">
                  <span class="pill ${allOk ? "pill-ok" : "pill-err"}"><span class="dot"></span>${escapeHtml(t("threadGroupCalls", { n: recs.length }))}</span>
                  ${proj ? `<span class="pill pill-proj">${escapeHtml(proj)}</span>` : ""}
                  ${sessionTag ? `<span class="pill pill-sess mono">#${escapeHtml(sessionTag)}</span>` : ""}
                  ${renderProviderBadge(latest.provider, latest.provider_kind)}
                  ${renderModelBadge(latest.model)}
                </div>
                <div class="controls mono tabular call-meta">
                  <span>${escapeHtml(formatClockTime(latest.timestamp))}</span>
                  <span>${formatDuration(totalDur)}</span>
                  ${totalTok ? `<span>${formatTokens(totalTok)}</span>` : ""}
                </div>
              </div>
              ${latest.prompt_preview ? `<p class="muted" style="margin-top:6px;">${escapeHtml(latest.prompt_preview)}</p>` : ""}
            </summary>
            <div class="hist-body">
              <div class="thread-group-turns">
                ${recs
                  .map((rec, idx) => {
                    const ok = rec.status === "completed";
                    return `
                  <div class="turn-subcard" data-call-id="${escapeHtml(rec.call_id)}">
                    <div class="call-head">
                      <div class="controls">
                        <span class="pill ${ok ? "pill-ok" : "pill-err"}"><span class="dot"></span>#${recs.length - idx} · ${escapeHtml(rec.tool)}</span>
                        ${renderModelBadge(rec.model)}
                        ${renderEffortPips(rec.reasoning_effort)}
                        ${rec.tool_calls_count ? `<span class="pill pill-mono">${escapeHtml(t("toolCallsCount", { n: rec.tool_calls_count }))}</span>` : ""}
                      </div>
                      <div class="controls mono tabular call-meta">
                        <span>${escapeHtml(formatClockTime(rec.timestamp))}</span>
                        <span>${formatDuration(rec.duration_ms)}</span>
                        ${rec.token_usage ? `<span>${formatTokens(rec.token_usage.total_tokens)}</span>` : ""}
                      </div>
                    </div>
                    ${rec.prompt_preview ? `<p class="muted">${escapeHtml(rec.prompt_preview)}</p>` : ""}
                    ${renderHistoryBody(rec)}
                  </div>`;
                  })
                  .join("")}
              </div>
            </div>
          </details>`;
        })
        .join(""),
    );
    return;
  }

  setHtmlIfChanged(
    "history-list",
    listSig,
    filtered
      .map((rec) => {
        const open = expandedCallIds.has(rec.call_id);
        const ok = rec.status === "completed";
        const proj = resolveProjectLabel(rec.project, rec.cwd);
        return `
        <details class="hist-row" data-call-id="${escapeHtml(rec.call_id)}" ${open ? "open" : ""}>
          <summary>
            <div class="call-head">
              <div class="controls">
                <span class="pill ${ok ? "pill-ok" : "pill-err"}"><span class="dot"></span>${escapeHtml(rec.tool)}</span>
                ${proj ? `<span class="pill pill-proj">${escapeHtml(proj)}</span>` : ""}
                ${rec.session_key ? `<span class="pill pill-sess mono">#${escapeHtml(rec.session_key)}</span>` : ""}
                ${renderProviderBadge(rec.provider, rec.provider_kind)}
                ${renderModelBadge(rec.model)}
                ${renderEffortPips(rec.reasoning_effort)}
                ${rec.tool_calls_count ? `<span class="pill pill-mono">${escapeHtml(t("toolCallsCount", { n: rec.tool_calls_count }))}</span>` : ""}
              </div>
              <div class="controls mono tabular call-meta">
                <span>${escapeHtml(formatClockTime(rec.timestamp))}</span>
                <span>${formatDuration(rec.duration_ms)}</span>
                ${rec.token_usage ? `<span>${formatTokens(rec.token_usage.total_tokens)}</span>` : ""}
              </div>
            </div>
            ${rec.prompt_preview ? `<p class="muted" style="margin-top:6px;">${escapeHtml(rec.prompt_preview)}</p>` : ""}
          </summary>
          <div class="hist-body">${renderHistoryBody(rec)}</div>
        </details>`;
      })
      .join(""),
  );
}

function renderSettingsPanel(): void {
  const defs = settingsData?.definitions || [];
  const vals = settingsData?.values || {};
  const isZh = t("tabSystem") === "系统与线程";
  setHtmlIfChanged(
    "system-settings",
    JSON.stringify([defs, vals, isZh]),
    defs.length
      ? defs
          .map((d) => {
            const checked = typeof vals[d.key] === "boolean" ? vals[d.key] : d.default;
            const title = isZh ? d.label_zh : d.label_en;
            const desc = isZh ? d.desc_zh : d.desc_en;
            return `<div class="setting-row">
              <div class="setting-info">
                <span class="setting-title">${escapeHtml(title)}</span>
                <span class="setting-desc">${escapeHtml(desc)}</span>
              </div>
              <label class="switch">
                <input type="checkbox" ${checked ? "checked" : ""} data-setting-toggle="${escapeHtml(d.key)}">
                <span class="switch-track"><span class="switch-thumb"></span></span>
              </label>
            </div>`;
          })
          .join("")
      : `<p class="notice">${escapeHtml(t("healthChecking"))}</p>`,
  );
}

function renderSystem(): void {
  renderSettingsPanel();
  setHtmlIfChanged("system-health", JSON.stringify(healthData), renderHealthCard(false));

  setHtmlIfChanged(
    "local-models",
    JSON.stringify(modelsData),
    !modelsData
      ? `<p class="notice">${escapeHtml(t("loadingModels"))}</p>`
      : !modelsData.models.length
        ? `<p class="notice">${escapeHtml(t("noModels"))}</p>`
        : `<div class="model-grid">${modelsData.models
            .map(
              (m) => `
          <article class="local-model">
            <div class="call-head">
              <h3 class="mono">${escapeHtml(m.id)}</h3>
              <div class="controls">
                ${renderProviderBadge(m.provider, m.provider_kind)}
                ${m.is_configured_default ? `<span class="pill pill-ok">${escapeHtml(t("configuredDefault"))}</span>` : ""}
                ${m.is_cli_default ? `<span class="pill">${escapeHtml(t("cliDefault"))}</span>` : ""}
              </div>
            </div>
            ${m.description ? `<p class="muted">${escapeHtml(m.description)}</p>` : ""}
            <div class="controls">${m.supported_reasoning_efforts.map((e) => renderEffortPips(e)).join("")}</div>
          </article>`,
            )
            .join("")}</div>`,
  );

  const list = threadsData?.threads || [];
  const grouped = new Map<string, typeof list>();
  for (const th of list) {
    const p = resolveProjectLabel(th.project, th.cwd) || t("projectGeneral");
    const arr = grouped.get(p);
    if (arr) arr.push(th);
    else grouped.set(p, [th]);
  }
  setHtmlIfChanged(
    "thread-list",
    JSON.stringify([list, t("tabSystem")]),
    list.length
      ? [...grouped.entries()]
          .map(([projName, items]) => {
            const hasRealProject = items.some((th) => Boolean(resolveProjectLabel(th.project, th.cwd)));
            return `
          <div class="thread-project-group">
            <div class="thread-project-head">
              <span class="thread-project-title">
                <span>${escapeHtml(projName)}</span>
                <span class="pill pill-mono">${items.length}</span>
              </span>
              ${hasRealProject ? `<button type="button" class="btn btn-sm btn-danger" data-close-project="${escapeHtml(projName)}">${escapeHtml(t("closeProjectThreads"))}</button>` : ""}
            </div>
            ${items
              .map(
                (th) => `
              <article class="thread">
                <div class="call-head">
                  <div class="controls">
                    <span class="mono" style="font-size:12px;">${escapeHtml(th.thread_id)}</span>
                    ${th.ephemeral ? `<span class="pill">${escapeHtml(t("ephemeralBadge"))}</span>` : ""}
                    ${th.session_key ? `<span class="pill pill-sess mono">#${escapeHtml(th.session_key)}</span>` : ""}
                    ${renderProviderBadge(th.provider, th.provider_kind)}
                    ${renderModelBadge(th.model)}
                    ${renderEffortPips(th.reasoning_effort)}
                  </div>
                  <div class="controls">
                    <span class="muted" style="font-size:11.5px;">${escapeHtml(t("turnsCount", { n: th.turn_count }))}</span>
                    <button type="button" class="btn btn-subtle" data-copy-thread="${escapeHtml(th.thread_id)}">${ICONS.copy}<span>${escapeHtml(t("copyThread"))}</span></button>
                    <button type="button" class="btn btn-danger" data-close-thread="${escapeHtml(th.thread_id)}">${escapeHtml(t("closeThread"))}</button>
                  </div>
                </div>
                <span class="mono subtle" style="font-size:11px;">${escapeHtml(th.cwd)}</span>
              </article>`,
              )
              .join("")}
          </div>`;
          })
          .join("")
      : `<p class="notice">${escapeHtml(t("noThreads"))}</p>`,
  );
}

function renderAllData(): void {
  renderOverview();
  renderProviders();
  renderTimeline();
  renderSystem();
}

function setError(message: string): void {
  const el = document.getElementById("telemetry-error");
  if (el) el.textContent = message;
}

let lastSeq = 0;
let streamGen = 0;

const LONG_POLL_WAIT_MS = 25_000;
const RETRY_DELAY_MS = 2_000;

function applySnapshot(data: TelemetrySnapshot): void {
  if (typeof data.seq === "number" && data.seq > lastSeq) {
    lastSeq = data.seq;
  }
  snapshot = data;
  setError("");
  renderOverview();
  renderTimeline();
}

async function fetchTelemetry(waitMs = 0): Promise<boolean> {
  try {
    const args: Record<string, unknown> = { limit: 120 };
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
  } catch (err) {
    setError(String(err));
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
    while (gen === streamGen && autoRefresh && !document.hidden) {
      const supported = await fetchTelemetry(LONG_POLL_WAIT_MS);
      if (gen !== streamGen || !autoRefresh || document.hidden) break;
      if (!supported) {
        await sleep(RETRY_DELAY_MS);
      }
    }
  })();
}

async function fetchHealth(): Promise<void> {
  try {
    const res = await app.callServerTool({ name: "codex_app_health", arguments: {} });
    const data = extractStructuredPayload<HealthPayload>(res);
    if (data) {
      healthData = data;
      setHtmlIfChanged("overview-health", JSON.stringify(healthData), renderHealthCard(true));
      setHtmlIfChanged("system-health", JSON.stringify(healthData), renderHealthCard(false));
    }
  } catch {
    // Health endpoint is best-effort.
  }
}

async function fetchQuota(force = false): Promise<void> {
  try {
    const res = await app.callServerTool({ name: "codex_app_quota", arguments: { force } });
    const data = extractStructuredPayload<QuotaPayload>(res);
    if (data) {
      quotaData = data;
      setHtmlIfChanged(
        "overview-quota",
        JSON.stringify([quotaData, settingEnabled("show_codex_quota", true), settingEnabled("show_deepseek_balance", true), t("quotaTitle")]),
        renderQuotaCard(),
      );
    }
  } catch {
    // Quota endpoint is best-effort.
  }
}

async function fetchSettings(): Promise<void> {
  try {
    const res = await app.callServerTool({ name: "codex_app_settings", arguments: { action: "get" } });
    const data = extractStructuredPayload<SettingsPayload>(res);
    if (data) {
      settingsData = data;
      renderSettingsPanel();
      setHtmlIfChanged(
        "overview-quota",
        JSON.stringify([quotaData, settingEnabled("show_codex_quota", true), settingEnabled("show_deepseek_balance", true), t("quotaTitle")]),
        renderQuotaCard(),
      );
    }
  } catch {
    // Settings endpoint is best-effort.
  }
}

async function fetchProviders(): Promise<void> {
  try {
    const res = await app.callServerTool({ name: "codex_app_providers", arguments: { action: "list" } });
    const data = extractStructuredPayload<ProvidersPayload>(res);
    if (data) {
      providersData = data;
      renderProviders();
    }
  } catch {
    // Providers endpoint is best-effort.
  }
}

async function fetchSystem(): Promise<void> {
  systemLoaded = true;
  await Promise.all([
    fetchSettings(),
    fetchHealth(),
    app
      .callServerTool({ name: "codex_app_models", arguments: {} })
      .then((res) => { modelsData = extractStructuredPayload<ModelListPayload>(res); })
      .catch(() => {}),
    app
      .callServerTool({ name: "codex_app_threads", arguments: { action: "list" } })
      .then((res) => { threadsData = extractStructuredPayload<ThreadListPayload>(res); })
      .catch(() => {}),
  ]);
  renderSystem();
  renderProviders();
}

function getModalHost(): HTMLDivElement {
  let host = document.getElementById("provider-modal-host") as HTMLDivElement | null;
  if (!host) {
    host = document.createElement("div");
    host.id = "provider-modal-host";
    document.body.append(host);
  }
  return host;
}

function closeProviderModal(): void {
  const host = document.getElementById("provider-modal-host");
  if (host) host.innerHTML = "";
}

function renderModalTags(): void {
  const editor = document.getElementById("pm-tag-editor");
  const input = document.getElementById("pm-tag-input");
  if (!editor || !input) return;
  editor.querySelectorAll(".tag-pill").forEach((el) => el.remove());
  modalModels.forEach((m, idx) => {
    const pill = document.createElement("span");
    pill.className = "tag-pill";
    pill.innerHTML = `<span>${escapeHtml(m)}</span><button type="button" aria-label="Remove">×</button>`;
    pill.querySelector("button")?.addEventListener("click", () => {
      modalModels.splice(idx, 1);
      renderModalTags();
      renderRemotePicker();
    });
    editor.insertBefore(pill, input);
  });
}

function renderRemotePicker(): void {
  const picker = document.getElementById("pm-remote-picker");
  if (!picker) return;
  if (!remoteFetchedModels.length) {
    picker.hidden = true;
    picker.innerHTML = "";
    return;
  }
  picker.hidden = false;
  const q = remoteModelQuery.trim().toLowerCase();
  const filtered = q
    ? remoteFetchedModels.filter((m) => m.toLowerCase().includes(q))
    : remoteFetchedModels;
  const listEl = document.getElementById("pm-remote-list");
  if (!listEl) {
    picker.innerHTML = `
      <div class="remote-picker-head">
        <input id="pm-remote-search" type="search" value="${escapeHtml(remoteModelQuery)}" placeholder="${escapeHtml(t("searchRemoteModels"))}">
        <span id="pm-remote-count" class="subtle mono" style="font-size:11px;"></span>
        <button id="pm-remote-select-all" class="btn btn-sm" type="button">${escapeHtml(t("selectAllFiltered"))}</button>
        <button id="pm-remote-hide" class="btn btn-sm btn-subtle" type="button">${escapeHtml(t("collapsePicker"))}</button>
      </div>
      <div id="pm-remote-list" class="remote-picker-list"></div>`;
    document.getElementById("pm-remote-search")?.addEventListener("input", (ev) => {
      remoteModelQuery = (ev.target as HTMLInputElement).value;
      renderRemotePicker();
    });
    document.getElementById("pm-remote-select-all")?.addEventListener("click", () => {
      const qNow = remoteModelQuery.trim().toLowerCase();
      const shown = qNow ? remoteFetchedModels.filter((m) => m.toLowerCase().includes(qNow)) : remoteFetchedModels;
      for (const m of shown) {
        if (!modalModels.includes(m)) modalModels.push(m);
      }
      renderModalTags();
      renderRemotePicker();
    });
    document.getElementById("pm-remote-hide")?.addEventListener("click", () => {
      remoteFetchedModels = [];
      remoteModelQuery = "";
      renderRemotePicker();
    });
  }
  const countEl = document.getElementById("pm-remote-count");
  if (countEl) {
    const selectedInRemote = remoteFetchedModels.filter((m) => modalModels.includes(m)).length;
    countEl.textContent = `${t("selectedCount", { n: selectedInRemote })} / ${filtered.length}`;
  }
  const body = document.getElementById("pm-remote-list");
  if (!body) return;
  body.innerHTML = filtered.length
    ? filtered
        .map((m) => {
          const active = modalModels.includes(m);
          return `<button type="button" class="remote-model-opt" data-remote-model="${escapeHtml(m)}" aria-pressed="${active}">
            ${active ? ICONS.check : ""}<span>${escapeHtml(m)}</span>
          </button>`;
        })
        .join("")
    : `<span class="muted" style="font-size:11.5px;">${escapeHtml(t("noMatchingRemoteModels"))}</span>`;
  body.querySelectorAll<HTMLButtonElement>("[data-remote-model]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mid = btn.dataset.remoteModel!;
      const existingIdx = modalModels.indexOf(mid);
      if (existingIdx >= 0) modalModels.splice(existingIdx, 1);
      else modalModels.push(mid);
      renderModalTags();
      renderRemotePicker();
    });
  });
}

function setModalKeyMode(mode: "raw" | "env", presetVal?: string): void {
  modalKeyMode = mode;
  document.getElementById("pm-mode-raw")?.setAttribute("aria-pressed", String(mode === "raw"));
  document.getElementById("pm-mode-env")?.setAttribute("aria-pressed", String(mode === "env"));
  const keyInput = document.getElementById("pm-key") as HTMLInputElement | null;
  const toggleBtn = document.getElementById("pm-toggle-key") as HTMLButtonElement | null;
  if (!keyInput || !toggleBtn) return;
  if (mode === "env") {
    keyInput.type = "text";
    keyInput.placeholder = "env:DEEPSEEK_API_KEY";
    keyInput.value = presetVal ?? (keyInput.value.startsWith("env:") ? keyInput.value : "env:DEEPSEEK_API_KEY");
    toggleBtn.style.display = "none";
  } else {
    keyInput.type = "password";
    keyInput.placeholder = modalHasExistingKey ? t("keyLeaveBlankHint") : "sk-...";
    if (presetVal !== undefined) keyInput.value = presetVal;
    else if (keyInput.value.startsWith("env:")) keyInput.value = "";
    toggleBtn.style.display = "";
    toggleBtn.textContent = t("showKey");
  }
}

function applyModalPreset(presetKey: string): void {
  const presets = providersData?.presets || {};
  const fallback: Record<string, ProviderPreset> = {
    deepseek: { id: "deepseek", name: "DeepSeek 官方", kind: "deepseek", base_url: "https://api.deepseek.com", models: ["deepseek-reasoner", "deepseek-chat"] },
    openrouter: { id: "openrouter", name: "OpenRouter", kind: "relay", base_url: "https://openrouter.ai/api/v1", models: ["deepseek/deepseek-r1", "anthropic/claude-sonnet-4"] },
    custom: { id: "relay", name: "自定义中转站", kind: "relay", base_url: "https://your-relay-domain.com/v1", models: ["gpt-5.4", "claude-sonnet-4"] },
  };
  const p = presets[presetKey] || fallback[presetKey];
  if (!p) return;
  modalKind = p.kind;
  const idEl = document.getElementById("pm-id") as HTMLInputElement | null;
  const nameEl = document.getElementById("pm-name") as HTMLInputElement | null;
  const urlEl = document.getElementById("pm-url") as HTMLInputElement | null;
  const hdrEl = document.getElementById("pm-headers") as HTMLTextAreaElement | null;
  if (idEl && !modalEditingId) idEl.value = p.id;
  if (nameEl) nameEl.value = p.name;
  if (urlEl) urlEl.value = p.base_url;
  if (hdrEl && presetKey === "openrouter" && !hdrEl.value) {
    hdrEl.value = '{"HTTP-Referer": "https://github.com/poliucode/antigravity-codex-mcp"}';
  }
  const toolModeEl = document.getElementById("pm-tool-mode") as HTMLSelectElement | null;
  const maxRoundsEl = document.getElementById("pm-max-rounds") as HTMLInputElement | null;
  if (toolModeEl) toolModeEl.value = "auto";
  if (maxRoundsEl) maxRoundsEl.value = "24";
  modalModels = [...p.models];
  renderModalTags();
  setModalKeyMode(presetKey === "openrouter" ? "env" : "raw", presetKey === "openrouter" ? "env:OPENROUTER_API_KEY" : "");
}

function openProviderModal(editProviderId?: string, presetKey?: string): void {
  const existing = editProviderId ? (providersData?.providers || []).find((p) => p.id === editProviderId) : undefined;
  modalEditingId = existing ? existing.id : null;
  modalHasExistingKey = Boolean(existing?.has_api_key);
  modalKind = existing?.kind === "deepseek" ? "deepseek" : presetKey === "deepseek" ? "deepseek" : "relay";
  remoteFetchedModels = [];
  remoteModelQuery = "";

  const title = existing
    ? t("modalTitleEdit", { name: existing.name })
    : presetKey === "deepseek"
      ? t("modalTitleAddDeepseek")
      : t("modalTitleAdd");

  const host = getModalHost();
  host.innerHTML = `
    <div id="pm-backdrop" class="modal-backdrop">
      <div class="modal-card" role="dialog" aria-modal="true" aria-labelledby="pm-title">
        <div class="modal-head">
          <h3 id="pm-title">${escapeHtml(title)}</h3>
          <button id="pm-close" class="btn btn-sm btn-subtle" type="button">${escapeHtml(t("modalClose"))}</button>
        </div>
        ${
          !existing
            ? `<div class="preset-row">
                <span class="subtle" style="font-size:11.5px;">${escapeHtml(t("modalPresetQuick"))}</span>
                <button class="btn btn-sm" type="button" data-pm-preset="deepseek">${escapeHtml(t("presetDeepseekBtn"))}</button>
                <button class="btn btn-sm" type="button" data-pm-preset="openrouter">${escapeHtml(t("presetOpenRouterBtn"))}</button>
                <button class="btn btn-sm" type="button" data-pm-preset="custom">${escapeHtml(t("presetCustomBtn"))}</button>
              </div>`
            : ""
        }
        <form id="pm-form" class="form-grid">
          <div class="form-row-2">
            <div class="field">
              <label for="pm-id">${escapeHtml(t("fieldProviderId"))}</label>
              <input id="pm-id" class="input mono" placeholder="deepseek" required pattern="[a-z0-9][a-z0-9_-]*" ${existing ? "readonly" : ""}>
            </div>
            <div class="field">
              <label for="pm-name">${escapeHtml(t("fieldDisplayName"))}</label>
              <input id="pm-name" class="input" placeholder="DeepSeek 官方" required>
            </div>
          </div>
          <div class="field">
            <label for="pm-url">${escapeHtml(t("fieldBaseUrl"))}</label>
            <input id="pm-url" class="input mono" placeholder="https://api.deepseek.com" required>
          </div>
          <div class="field">
            <label>
              <span>${escapeHtml(t("fieldKeyMode"))}</span>
              <span class="subtle" style="font-weight:400;">${escapeHtml(existing ? t("keyLeaveBlankHint") : t("fieldKeyHint"))}</span>
            </label>
            <div class="segmented" style="justify-self:start;">
              <button id="pm-mode-raw" class="seg-btn" type="button" aria-pressed="true">${escapeHtml(t("modeRawKey"))}</button>
              <button id="pm-mode-env" class="seg-btn" type="button" aria-pressed="false">${escapeHtml(t("modeEnvVar"))}</button>
            </div>
            <div class="input-group" style="margin-top:4px;">
              <input id="pm-key" class="input mono" type="password" placeholder="sk-..." ${existing ? "" : "required"}>
              <button id="pm-toggle-key" class="btn btn-sm" type="button">${escapeHtml(t("showKey"))}</button>
            </div>
          </div>
          <div class="field">
            <label>
              <span>${escapeHtml(t("fieldModels"))}</span>
              <button id="pm-fetch-models" class="btn btn-sm" type="button">${ICONS.refresh}<span>${escapeHtml(t("fetchModels"))}</span></button>
            </label>
            <div id="pm-tag-editor" class="tag-editor">
              <input id="pm-tag-input" class="tag-input" placeholder="${escapeHtml(t("modelsPlaceholder"))}">
            </div>
            <div id="pm-remote-picker" class="remote-picker" hidden></div>
            <div class="preset-row" style="margin-top:2px;">
              <span class="subtle" style="font-size:11px;">${escapeHtml(t("quickAddModels"))}</span>
              <button class="btn btn-sm" type="button" data-pm-add-model="deepseek-reasoner">+ deepseek-reasoner</button>
              <button class="btn btn-sm" type="button" data-pm-add-model="deepseek-chat">+ deepseek-chat</button>
            </div>
          </div>
          <div class="form-row-2">
            <div class="field">
              <label for="pm-tool-mode">${escapeHtml(t("fieldToolMode"))}</label>
              <select id="pm-tool-mode" class="input">
                <option value="auto">${escapeHtml(t("toolModeAuto"))}</option>
                <option value="write_no_cmd">${escapeHtml(t("toolModeWriteNoCmd"))}</option>
                <option value="read_only">${escapeHtml(t("toolModeReadOnly"))}</option>
                <option value="disabled">${escapeHtml(t("toolModeDisabled"))}</option>
              </select>
            </div>
            <div class="field">
              <label for="pm-max-rounds">${escapeHtml(t("fieldMaxToolRounds"))}</label>
              <input id="pm-max-rounds" class="input mono" type="number" min="1" max="60" value="24">
            </div>
          </div>
          <details style="font-size:12px;">
            <summary class="muted" style="cursor:pointer;user-select:none;">${escapeHtml(t("fieldHeaders"))}</summary>
            <textarea id="pm-headers" class="textarea mono" rows="2" style="margin-top:6px;" placeholder='{"HTTP-Referer": "https://example.com"}'></textarea>
            <label class="check-row">
              <input id="pm-insecure-ssl" type="checkbox">
              <span>${escapeHtml(t("fieldInsecureSsl"))}</span>
            </label>
          </details>
          <div class="modal-foot">
            <button id="pm-test" class="btn" type="button">${ICONS.refresh}<span>${escapeHtml(t("providerTest"))}</span></button>
            <div style="display:flex;gap:8px;">
              <button id="pm-cancel" class="btn btn-subtle" type="button">${escapeHtml(t("modalCancel"))}</button>
              <button class="btn btn-primary" type="submit">${escapeHtml(t("modalSave"))}</button>
            </div>
          </div>
        </form>
      </div>
    </div>`;

  if (existing) {
    (document.getElementById("pm-id") as HTMLInputElement).value = existing.id;
    (document.getElementById("pm-name") as HTMLInputElement).value = existing.name;
    (document.getElementById("pm-url") as HTMLInputElement).value = existing.base_url;
    (document.getElementById("pm-headers") as HTMLTextAreaElement).value =
      existing.headers && Object.keys(existing.headers).length ? JSON.stringify(existing.headers) : "";
    (document.getElementById("pm-insecure-ssl") as HTMLInputElement).checked = Boolean(existing.insecure_skip_verify);
    (document.getElementById("pm-tool-mode") as HTMLSelectElement).value = existing.tool_mode || "auto";
    (document.getElementById("pm-max-rounds") as HTMLInputElement).value = String(existing.max_tool_rounds || 24);
    modalModels = [...existing.models];
    renderModalTags();
    setModalKeyMode(existing.key_mode || "raw", existing.key_mode === "env" ? existing.api_key_masked : "");
  } else {
    applyModalPreset(presetKey || "deepseek");
  }

  document.getElementById("pm-close")?.addEventListener("click", closeProviderModal);
  document.getElementById("pm-cancel")?.addEventListener("click", closeProviderModal);
  document.getElementById("pm-backdrop")?.addEventListener("click", (ev) => {
    if ((ev.target as HTMLElement).id === "pm-backdrop") closeProviderModal();
  });
  host.querySelectorAll<HTMLButtonElement>("[data-pm-preset]").forEach((btn) => {
    btn.addEventListener("click", () => applyModalPreset(btn.dataset.pmPreset!));
  });
  document.getElementById("pm-mode-raw")?.addEventListener("click", () => setModalKeyMode("raw"));
  document.getElementById("pm-mode-env")?.addEventListener("click", () => setModalKeyMode("env"));
  document.getElementById("pm-toggle-key")?.addEventListener("click", () => {
    const keyEl = document.getElementById("pm-key") as HTMLInputElement | null;
    const toggleBtn = document.getElementById("pm-toggle-key");
    if (!keyEl || !toggleBtn) return;
    const show = keyEl.type === "password";
    keyEl.type = show ? "text" : "password";
    toggleBtn.textContent = show ? t("hideKey") : t("showKey");
  });
  document.getElementById("pm-tag-input")?.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter") {
      ev.preventDefault();
      const inp = ev.target as HTMLInputElement;
      const val = inp.value.trim();
      if (val && !modalModels.includes(val)) {
        modalModels.push(val);
        renderModalTags();
        renderRemotePicker();
      }
      inp.value = "";
    }
  });
  host.querySelectorAll<HTMLButtonElement>("[data-pm-add-model]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const m = btn.dataset.pmAddModel!;
      if (!modalModels.includes(m)) {
        modalModels.push(m);
        renderModalTags();
        renderRemotePicker();
      }
    });
  });

  document.getElementById("pm-fetch-models")?.addEventListener("click", async () => {
    const btn = document.getElementById("pm-fetch-models") as HTMLButtonElement | null;
    if (!btn) return;
    btn.disabled = true;
    btn.classList.add("is-spinning");
    btn.innerHTML = `${ICONS.refresh}<span>${escapeHtml(t("fetchingModels"))}</span>`;
    try {
      const draft = readDraft();
      const res = await app.callServerTool({
        name: "codex_app_providers",
        arguments: { action: "fetch_models", provider: draft },
      });
      const payload = extractStructuredPayload<{ ok?: boolean; models?: string[]; count?: number; message?: string }>(res);
      if (payload?.ok && Array.isArray(payload.models) && payload.models.length) {
        remoteFetchedModels = payload.models;
        remoteModelQuery = "";
        renderRemotePicker();
        showToast(t("fetchedModelsCount", { n: payload.models.length }));
      } else {
        showToast(t("fetchModelsFail", { msg: payload?.message || "No models returned" }));
      }
    } catch (err) {
      showToast(t("fetchModelsFail", { msg: String(err) }));
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-spinning");
      btn.innerHTML = `${ICONS.refresh}<span>${escapeHtml(t("fetchModels"))}</span>`;
    }
  });

  const readDraft = () => {
    const pendingTag = (document.getElementById("pm-tag-input") as HTMLInputElement)?.value.trim();
    if (pendingTag && !modalModels.includes(pendingTag)) {
      modalModels.push(pendingTag);
      renderModalTags();
      (document.getElementById("pm-tag-input") as HTMLInputElement).value = "";
    }
    const headersRaw = (document.getElementById("pm-headers") as HTMLTextAreaElement)?.value.trim();
    const roundsRaw = Number((document.getElementById("pm-max-rounds") as HTMLInputElement)?.value || 24);
    const maxRounds = Number.isFinite(roundsRaw) ? Math.max(1, Math.min(60, Math.round(roundsRaw))) : 24;
    return {
      id: (document.getElementById("pm-id") as HTMLInputElement).value.trim(),
      name: (document.getElementById("pm-name") as HTMLInputElement).value.trim(),
      kind: modalKind,
      base_url: (document.getElementById("pm-url") as HTMLInputElement).value.trim(),
      api_key: (document.getElementById("pm-key") as HTMLInputElement).value.trim(),
      models: [...modalModels],
      headers: headersRaw || {},
      insecure_skip_verify: Boolean((document.getElementById("pm-insecure-ssl") as HTMLInputElement)?.checked),
      tool_mode: (document.getElementById("pm-tool-mode") as HTMLSelectElement)?.value || "auto",
      max_tool_rounds: maxRounds,
    };
  };

  document.getElementById("pm-test")?.addEventListener("click", async () => {
    const btn = document.getElementById("pm-test") as HTMLButtonElement | null;
    if (!btn) return;
    btn.disabled = true;
    btn.classList.add("is-spinning");
    btn.innerHTML = `${ICONS.refresh}<span>${escapeHtml(t("providerTesting"))}</span>`;
    try {
      const draft = readDraft();
      const res = await app.callServerTool({
        name: "codex_app_providers",
        arguments: { action: "test", provider: draft },
      });
      const payload = extractStructuredPayload<ProviderTestPayload>(res);
      if (payload?.ok) {
        showToast(t("providerTestOk", { name: draft.name || draft.id, ms: payload.latency_ms || 0 }));
      } else {
        showToast(t("providerTestFail", { msg: payload?.message || "Error" }));
      }
    } catch (err) {
      showToast(t("providerTestFail", { msg: String(err) }));
    } finally {
      btn.disabled = false;
      btn.classList.remove("is-spinning");
      btn.innerHTML = `${ICONS.refresh}<span>${escapeHtml(t("providerTest"))}</span>`;
    }
  });

  document.getElementById("pm-form")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const draft = readDraft();
    if (!draft.models.length) {
      showToast(t("providerNeedModel"));
      return;
    }
    try {
      const res = await app.callServerTool({
        name: "codex_app_providers",
        arguments: { action: "save", provider: draft },
      });
      if ((res as { isError?: boolean })?.isError) {
        const msg = ((res as { content?: { text?: string }[] }).content || []).map((c) => c.text).join(" ");
        showToast(msg || "Save failed");
        return;
      }
      const data = extractStructuredPayload<ProvidersPayload>(res);
      if (data) {
        providersData = data;
        renderProviders();
      }
      closeProviderModal();
      showToast(t("providerSavedToast", { name: draft.name || draft.id }));
      if (systemLoaded) void fetchSystem();
    } catch (err) {
      showToast(String(err));
    }
  });
}

function bindInputEvents(): void {
  document.getElementById("history-search")?.addEventListener("input", (e) => {
    searchQuery = (e.target as HTMLInputElement).value;
    renderTimeline();
  });
  document.getElementById("history-project")?.addEventListener("change", (e) => {
    projectFilter = (e.target as HTMLSelectElement).value;
    renderTimeline();
  });
  document.getElementById("history-provider")?.addEventListener("change", (e) => {
    providerFilter = (e.target as HTMLSelectElement).value as ProviderFilter;
    renderTimeline();
  });
  document.getElementById("history-model")?.addEventListener("change", (e) => {
    modelFilter = (e.target as HTMLSelectElement).value;
    renderTimeline();
  });
  document.getElementById("provider-list")?.addEventListener("change", async (e) => {
    const toggle = (e.target as HTMLElement).closest<HTMLInputElement>("input[data-provider-toggle]");
    if (!toggle) return;
    const pid = toggle.dataset.providerToggle!;
    const enabled = toggle.checked;
    try {
      const res = await app.callServerTool({
        name: "codex_app_providers",
        arguments: { action: "toggle", provider_id: pid, enabled },
      });
      const data = extractStructuredPayload<ProvidersPayload>(res);
      if (data) {
        providersData = data;
        renderProviders();
        const item = data.providers.find((p) => p.id === pid);
        showToast(enabled ? t("providerToggledOn", { name: item?.name || pid }) : t("providerToggledOff", { name: item?.name || pid }));
        if (systemLoaded) void fetchSystem();
      }
    } catch (err) {
      toggle.checked = !enabled;
      showToast(String(err));
    }
  });
  document.getElementById("system-settings")?.addEventListener("change", async (e) => {
    const toggle = (e.target as HTMLElement).closest<HTMLInputElement>("input[data-setting-toggle]");
    if (!toggle) return;
    const key = toggle.dataset.settingToggle!;
    const val = toggle.checked;
    try {
      const res = await app.callServerTool({
        name: "codex_app_settings",
        arguments: { action: "update", values: { [key]: val } },
      });
      const data = extractStructuredPayload<SettingsPayload>(res);
      if (data) {
        settingsData = data;
        renderSettingsPanel();
        setHtmlIfChanged(
          "overview-quota",
          JSON.stringify([quotaData, settingEnabled("show_codex_quota", true), settingEnabled("show_deepseek_balance", true), t("quotaTitle")]),
          renderQuotaCard(),
        );
        showToast(t("settingsSavedToast"));
        if (key === "show_deepseek_balance" && val) {
          void fetchQuota(true);
        }
      }
    } catch (err) {
      toggle.checked = !val;
      showToast(String(err));
    }
  });
}

root.addEventListener(
  "toggle",
  (event) => {
    const details = event.target as HTMLDetailsElement;
    const callId = details.dataset?.callId;
    if (callId) {
      if (details.open) expandedCallIds.add(callId);
      else expandedCallIds.delete(callId);
    }
    const groupId = details.dataset?.groupId;
    if (groupId) {
      if (details.open) expandedGroupIds.add(groupId);
      else expandedGroupIds.delete(groupId);
    }
  },
  true,
);

const busyRefreshIds = new Set<string>();

async function runRefreshAction(
  btnId: string,
  busyLabel: string,
  idleLabel: string,
  targetIds: string[],
  useTopLoader: boolean,
  task: () => Promise<void>,
): Promise<void> {
  if (busyRefreshIds.has(btnId)) return;
  busyRefreshIds.add(btnId);

  const getBtn = () => document.getElementById(btnId) as HTMLButtonElement | null;
  const getTargets = () =>
    targetIds
      .map((id) => {
        const el = document.getElementById(id);
        return (el?.querySelector<HTMLElement>(".fg-shell") || el) as HTMLElement | null;
      })
      .filter((el): el is HTMLElement => Boolean(el));

  const loader = useTopLoader ? document.getElementById("top-loader") : null;
  const startBtn = getBtn();
  if (startBtn) {
    startBtn.disabled = true;
    startBtn.classList.add("is-spinning");
    startBtn.innerHTML = `${ICONS.refresh}<span>${escapeHtml(busyLabel)}</span>`;
  }
  loader?.classList.add("is-active");
  const loadingTargets = getTargets();
  loadingTargets.forEach((el) => el.classList.add("is-reloading"));

  let failed = false;
  try {
    await Promise.all([
      task(),
      new Promise<void>((resolve) => window.setTimeout(resolve, 380)),
    ]);
  } catch {
    failed = true;
  } finally {
    loader?.classList.remove("is-active");
    loadingTargets.forEach((el) => el.classList.remove("is-reloading"));
    getTargets().forEach((el) => el.classList.remove("is-reloading"));
    busyRefreshIds.delete(btnId);
  }

  const endBtn = getBtn();
  if (failed) {
    if (endBtn) {
      endBtn.disabled = false;
      endBtn.classList.remove("is-spinning");
      endBtn.innerHTML = `${ICONS.refresh}<span>${escapeHtml(idleLabel)}</span>`;
    }
    showToast(t("refreshFailed"));
    return;
  }

  pulseReloaded(getTargets());
  if (endBtn) {
    endBtn.disabled = false;
    endBtn.classList.remove("is-spinning");
    endBtn.innerHTML = `<span class="pop-in inline-icon" style="color:var(--fg-ok);">${ICONS.check}</span><span>${escapeHtml(t("updated"))}</span>`;
    window.setTimeout(() => {
      const latestBtn = getBtn();
      if (latestBtn && !busyRefreshIds.has(btnId)) {
        latestBtn.innerHTML = `${ICONS.refresh}<span>${escapeHtml(idleLabel)}</span>`;
      }
    }, 1200);
  }
}

root.addEventListener("click", async (event) => {
  const button = (event.target as HTMLElement).closest("button");
  if (!button) return;

  if (button.hasAttribute("data-toggle-lang")) {
    toggleLang();
    return;
  }
  if (button.dataset.tab) {
    activeTab = button.dataset.tab as Tab;
    renderShell();
    if (activeTab === "system" && !systemLoaded) void fetchSystem();
    return;
  }
  if (button.dataset.metric) {
    chartMetric = button.dataset.metric as ChartMetric;
    renderOverview();
    return;
  }
  if (button.dataset.histView) {
    historyView = button.dataset.histView as HistoryView;
    root.querySelectorAll<HTMLButtonElement>("[data-hist-view]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.histView === historyView));
    });
    renderTimeline();
    return;
  }
  if (button.dataset.filter) {
    typeFilter = button.dataset.filter as TypeFilter;
    root.querySelectorAll<HTMLButtonElement>("[data-filter]").forEach((b) => {
      b.setAttribute("aria-pressed", String(b.dataset.filter === typeFilter));
    });
    renderTimeline();
    return;
  }
  if (button.id === "auto") {
    autoRefresh = !autoRefresh;
    button.setAttribute("aria-pressed", String(autoRefresh));
    button.textContent = autoRefresh ? t("autoOn") : t("autoOff");
    if (autoRefresh && !document.hidden) {
      startTelemetryStream();
    } else {
      stopTelemetryStream();
    }
    return;
  }
  if (button.id === "refresh") {
    const targets =
      activeTab === "overview"
        ? ["orb-hero", "overview-quota", "overview-kpis", "overview-chart"]
        : activeTab === "providers"
          ? ["tab-providers"]
          : activeTab === "timeline"
            ? ["tab-timeline"]
            : ["tab-system"];
    void runRefreshAction("refresh", t("refreshing"), t("refresh"), targets, true, async () => {
      await Promise.all([
        fetchTelemetry(),
        fetchQuota(true),
        fetchProviders(),
        activeTab === "system" ? fetchSystem() : Promise.resolve(),
      ]);
    });
    return;
  }
  if (button.id === "btn-add-deepseek") {
    openProviderModal(undefined, "deepseek");
    return;
  }
  if (button.id === "btn-add-custom") {
    openProviderModal(undefined, "custom");
    return;
  }
  if (button.dataset.providerEdit) {
    openProviderModal(button.dataset.providerEdit);
    return;
  }
  if (button.dataset.providerDelete) {
    const pid = button.dataset.providerDelete;
    const item = providersData?.providers.find((p) => p.id === pid);
    const label = item?.name || pid;
    if (!window.confirm(t("providerDeleteConfirm", { name: label }))) return;
    const res = await app.callServerTool({
      name: "codex_app_providers",
      arguments: { action: "delete", provider_id: pid },
    });
    const data = extractStructuredPayload<ProvidersPayload>(res);
    if (data) {
      providersData = data;
      renderProviders();
      showToast(t("providerDeletedToast", { name: label }));
      if (systemLoaded) void fetchSystem();
    }
    return;
  }
  if (button.dataset.providerTest) {
    const pid = button.dataset.providerTest;
    const item = providersData?.providers.find((p) => p.id === pid);
    button.disabled = true;
    button.classList.add("is-spinning");
    button.innerHTML = `${ICONS.refresh}<span>${escapeHtml(t("providerTesting"))}</span>`;
    try {
      const res = await app.callServerTool({
        name: "codex_app_providers",
        arguments: { action: "test", provider_id: pid },
      });
      const payload = extractStructuredPayload<ProviderTestPayload>(res);
      await fetchProviders();
      if (payload?.ok) {
        showToast(t("providerTestOk", { name: item?.name || pid, ms: payload.latency_ms || 0 }));
      } else {
        showToast(t("providerTestFail", { msg: payload?.message || "Error" }));
      }
    } catch (err) {
      showToast(t("providerTestFail", { msg: String(err) }));
    } finally {
      button.disabled = false;
      button.classList.remove("is-spinning");
      button.innerHTML = `${ICONS.refresh}<span>${escapeHtml(t("providerTest"))}</span>`;
    }
    return;
  }
  if (button.id === "open-settings") {
    activeTab = "system";
    renderShell();
    if (!systemLoaded) void fetchSystem();
    return;
  }
  if (button.id === "refresh-quota") {
    void runRefreshAction("refresh-quota", t("refreshing"), t("quotaRefresh"), ["overview-quota"], false, async () => {
      await fetchQuota(true);
    });
    return;
  }
  if (button.id === "refresh-health") {
    void runRefreshAction("refresh-health", t("healthChecking"), t("healthRefresh"), ["tab-system"], false, async () => {
      await fetchHealth();
    });
    return;
  }
  if (button.id === "clear") {
    if (!window.confirm(t("clearConfirm"))) return;
    await app.callServerTool({ name: "codex_clear_telemetry", arguments: {} });
    showToast(t("clearedToast"));
    await fetchTelemetry();
    return;
  }
  if (button.id === "export-json") {
    const json = JSON.stringify(getFilteredHistory(), null, 2);
    await copyWithFeedback(json, "JSON");
    flashCopyButton(button);
    showToast(t("exportedToast"));
    return;
  }
  if (button.id === "reset") {
    if (!window.confirm(t("resetConfirm"))) return;
    triggerButtonSpin(button);
    await app.callServerTool({ name: "codex_app_threads", arguments: { action: "reset" } });
    showToast(t("resetToast"));
    await fetchSystem();
    return;
  }
  if (button.dataset.cancel) {
    button.disabled = true;
    button.textContent = t("cancelling");
    await app.callServerTool({ name: "codex_cancel_task", arguments: { job_id: button.dataset.cancel } });
    showToast(t("cancelledToast"));
    await fetchTelemetry();
    return;
  }
  if (button.dataset.closeProject) {
    const project = button.dataset.closeProject;
    const res = await app.callServerTool({
      name: "codex_app_threads",
      arguments: { action: "close_project", project },
    });
    const payload = extractStructuredPayload<{ closed_count?: number }>(res);
    showToast(t("closedProjectThreadsToast", { project, n: payload?.closed_count ?? 0 }));
    await fetchSystem();
    return;
  }
  if (button.dataset.closeThread) {
    await app.callServerTool({
      name: "codex_app_threads",
      arguments: { action: "close", thread_id: button.dataset.closeThread },
    });
    showToast(t("closedThreadToast"));
    await fetchSystem();
    return;
  }
  if (button.dataset.copyThread) {
    await copyWithFeedback(button.dataset.copyThread, "Thread ID");
    flashCopyButton(button);
    return;
  }
  if (button.dataset.copyPrompt && snapshot) {
    const rec = snapshot.history.find((r) => r.call_id === button.dataset.copyPrompt);
    if (rec?.prompt_preview) {
      await copyWithFeedback(rec.prompt_preview, "Prompt");
      flashCopyButton(button);
    }
    return;
  }
  if (button.dataset.file) {
    const row = button.closest<HTMLElement>("[data-call-id]");
    const rec = snapshot?.history.find((r) => r.call_id === row?.dataset.callId);
    await openFileInAuxPane(app, rec?.cwd || "", button.dataset.file);
  }
});

onLangChange(() => renderShell());

window.setInterval(() => {
  if (document.hidden) return;
  const now = performance.now();
  document.querySelectorAll<HTMLElement>("[data-clock]").forEach((clock) => {
    const start = activeClocks.get(clock.dataset.clock!);
    if (start !== undefined) clock.textContent = formatDuration(now - start);
  });
  document.querySelectorAll<HTMLElement>("[data-orb-clock]").forEach((el) => {
    const start = activeClocks.get(el.dataset.orbClock!);
    if (start !== undefined) {
      el.textContent = phaseTitle(activeOrbPhase, formatDuration(now - start));
    }
  });
}, 250);

document.addEventListener("visibilitychange", () => {
  if (document.hidden || !autoRefresh) {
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
  orbInstance?.redraw();
};
renderShell();

await app.connect();
applyThemeFromContext(app.getHostContext());
orbInstance?.redraw();
startTelemetryStream();
void fetchProviders();
void fetchHealth();
void fetchSettings().then(() => fetchQuota(settingEnabled("fresh_quota_on_open", true)));
