"""Declarative, extensible local settings & feature toggle store for CodexMCP."""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
from typing import Any


SETTING_DEFINITIONS: list[dict[str, Any]] = [
    {
        "key": "show_codex_quota",
        "type": "bool",
        "default": True,
        "group": "quota",
        "label_zh": "显示 Codex 官方额度（5h / 周额度）",
        "label_en": "Show Official Codex Quota (5h / Weekly)",
        "desc_zh": "在概览页顶部展示 OpenAI 官方订阅窗口剩余额度与重置倒计时。",
        "desc_en": "Show official 5-hour and weekly rate-limit gauges on the Overview tab.",
    },
    {
        "key": "show_deepseek_balance",
        "type": "bool",
        "default": True,
        "group": "quota",
        "label_zh": "显示 DeepSeek 官方账户余额",
        "label_en": "Show DeepSeek Official Balance",
        "desc_zh": "通过公开 GET /user/balance 接口在额度区并排展示已启用 DeepSeek 账号余额。",
        "desc_en": "Fetch and display account balance via GET /user/balance alongside Codex quota.",
    },
    {
        "key": "fresh_quota_on_open",
        "type": "bool",
        "default": True,
        "group": "quota",
        "label_zh": "打开面板时实时刷新额度（跳过旧缓存）",
        "label_en": "Always Fetch Live Quota on Open",
        "desc_zh": "每次打开监控大盘时强制请求最新额度，避免先显示历史缓存数字。",
        "desc_en": "Force a live quota refresh whenever opening the dashboard instead of showing cached values.",
    },
    {
        "key": "ephemeral_threads",
        "type": "bool",
        "default": True,
        "group": "session",
        "label_zh": "MCP 默认使用临时会话（Ephemeral）",
        "label_en": "Use Ephemeral MCP Threads by Default",
        "desc_zh": "避免自动任务写入 Codex 桌面端「最近」会话历史，保持侧栏干净（环境变量 CODEX_PERSIST_THREADS 可覆盖）。",
        "desc_en": "Keep MCP calls out of Codex Desktop's Recent history list (CODEX_PERSIST_THREADS overrides).",
    },
    {
        "key": "allow_external_workspace_write",
        "type": "bool",
        "default": True,
        "group": "providers",
        "label_zh": "允许第三方/中转站模型修改工作区代码",
        "label_en": "Allow Third-Party Workspace Write",
        "desc_zh": "开启后，支持 OpenAI 工具调用的 DeepSeek/中转模型可通过 codex_run_task / codex_start_task 修改代码；关闭则强制全量中转站仅只读。",
        "desc_en": "Allow enabled third-party/relay models supporting tool calling to edit files via codex_run_task / codex_start_task.",
    },
    {
        "key": "allow_external_run_command",
        "type": "bool",
        "default": True,
        "group": "providers",
        "label_zh": "允许第三方/中转站模型执行终端命令",
        "label_en": "Allow Third-Party Shell Commands",
        "desc_zh": "关闭后，第三方模型仍可读写与编辑文件，但禁止调用 run_command 执行本机命令。",
        "desc_en": "When disabled, third-party models can still read/edit files but run_command shell execution is blocked.",
    },
    {
        "key": "require_git_for_write",
        "type": "bool",
        "default": False,
        "group": "safety",
        "label_zh": "仅允许在 Git 仓库内执行 workspace-write",
        "label_en": "Require Git Repository for Workspace Write",
        "desc_zh": "开启后，除始终拦截的系统根目录、用户家目录与 Orca Bot Home 外，也禁止对普通非 Git 目录执行 workspace-write（环境变量 CODEX_MCP_REQUIRE_GIT_WRITE 可覆盖）。",
        "desc_en": "When enabled, block workspace-write outside Git repositories in addition to always-guarded roots and Orca bot homes (CODEX_MCP_REQUIRE_GIT_WRITE overrides).",
    },
]

_KNOWN_DEFS: dict[str, dict[str, Any]] = {item["key"]: item for item in SETTING_DEFINITIONS}


class SettingsStore:
    """Thread-safe JSON store for generic boolean/declarative feature toggles."""

    def __init__(self, path: Path | None = None) -> None:
        env_path = os.environ.get("CODEX_SETTINGS_FILE", "").strip()
        self.path = path or (
            Path(env_path) if env_path else (Path.home() / ".gemini" / "config" / "codex-mcp-settings.json")
        )
        self._lock = threading.Lock()
        self._values: dict[str, Any] = {d["key"]: d["default"] for d in SETTING_DEFINITIONS}
        self._load_locked()

    def _load_locked(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        vals = raw.get("values") if isinstance(raw, dict) and isinstance(raw.get("values"), dict) else raw
        if not isinstance(vals, dict):
            return
        for key, spec in _KNOWN_DEFS.items():
            if key in vals and isinstance(vals[key], bool) and spec["type"] == "bool":
                self._values[key] = vals[key]

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"version": 1, "values": self._values}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        tmp.replace(self.path)

    def get_bool(self, key: str, default: bool = False) -> bool:
        with self._lock:
            val = self._values.get(key)
        return bool(val) if isinstance(val, bool) else default

    def get_all(self) -> dict[str, Any]:
        with self._lock:
            return {
                "config_path": str(self.path),
                "values": dict(self._values),
                "definitions": [dict(d) for d in SETTING_DEFINITIONS],
            }

    def update(self, updates: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(updates, dict):
            raise ValueError("Parameter 'values' must be an object.")
        with self._lock:
            for key, val in updates.items():
                spec = _KNOWN_DEFS.get(key)
                if spec is None:
                    raise ValueError(f"Unknown setting key: {key}")
                if spec["type"] == "bool" and not isinstance(val, bool):
                    raise ValueError(f"Setting '{key}' must be a boolean.")
                self._values[key] = val
            self._save_locked()
            return {
                "config_path": str(self.path),
                "values": dict(self._values),
                "definitions": [dict(d) for d in SETTING_DEFINITIONS],
            }
