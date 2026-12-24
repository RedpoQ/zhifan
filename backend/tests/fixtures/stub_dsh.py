"""Minimal local DSH CLI/JSON-RPC stand-in for fail-closed and G4 tests."""

from __future__ import annotations

import json
import os
import runpy
import signal
import sys
import time
from pathlib import Path

MODULE_IDS = (
    "tool-plugin-manager", "plugin-manager", "timer", "hmr", "llm",
    "deepseek-llm-api-extensions", "session", "session-log-deepseek", "typert",
    "typert-loader", "typert-gateway", "remote-access", "session-title",
    "session-title-llm", "user-questions", "agent", "plugin-package-inventory-deepseek",
    "agent-default-model", "jobs", "llm-retry", "config-editor", "settings",
    "authorization", "deepseek-account", "credentials", "llm-pi-ai",
    "session-persistence-jsonl", "attachment-local", "session-query-sqlite",
    "working-directory", "tool-working-directory", "session-projection", "storage",
    "storage-json", "storage-domain", "session-projection-cache", "otel",
    "session-telemetry-otel", "subprocess", "sandbox", "sandbox-policy",
    "bash-sandbox", "pwsh-sandbox", "approval", "permission", "shell-env",
    "tool-bash", "tool-pwsh", "tool-jobs", "fs-observation-policy", "tool-fs",
    "tool-fs-search", "agent-instructions", "skill", "skill-filesystem", "tool-skill",
    "commands", "command-feedback", "goal", "goal-round-driver", "command-goal",
    "plan-mode", "token-meter", "compaction-basic", "command-compact", "subagent",
    "subagent-spawn-in-process", "subagent-fork-in-process", "tool-subagent-control",
    "tool-subagent-list-agents", "tool-subagent", "tool-subagent-fork", "ptc-runtime",
    "workflow-ptc", "tool-workflow", "timeout-policy", "spill-local", "spill-policy",
    "session-checkpoint-policy", "tool-result-pruner", "image-offload", "tool-todo",
    "tool-goal", "repeat-tool-reminder", "web", "web-search-deepseek",
    "web-deepseek-api", "web-fetch-http", "tool-web", "mcp-resources", "tools",
    "system-prompt", "agent-loop", "fs-sandbox", "llm-deepseek",
    "llm-deepseek-account", "sdk-app-startup", "sdk-jsonrpc-server",
    "workspace-dependencies", "skill-office",
)
NEW_MODULE_ADDITIONS = (
    "deepseek-auth", "session-data-persisted", "working-directory-context",
    "agent-preset-registry", "cli-account", "upstream-skills", "agent-team",
    "tool-agent-team", "tool-registry-native", "tool-registry-ptc",
    "action-cards", "creation-recommendations", "plugin-recommendations",
    "office-kit", "tool-document", "connection", "file-upload", "workspace",
    "schedule", "time-context", "tool-schedule", "tool-ask-user", "present",
    "file-reference-local", "deliverable-file-references",
    "cordis-host-runner", "tool-cordis", "mcp-manager",
)
NEW_MODULE_REMOVALS = frozenset((
    "tool-working-directory",
    "tool-subagent-list-agents",
))
NEW_MODULE_IDS = tuple(
    module_id
    for module_id in (*MODULE_IDS, *NEW_MODULE_ADDITIONS)
    if module_id not in NEW_MODULE_REMOVALS
)
MODULE_NAMES = {
    "present": "@deepseek-ai/dsh-tool-present",
}


def _env_ids(name: str) -> list[str]:
    return [item for item in os.environ.get(name, "").split(",") if item]


def dump_config(default: bool, patch_paths: list[str]) -> int:
    missing = os.environ.get("STUB_DSH_MISSING_ID")
    removed = set(_env_ids("STUB_DSH_MISSING_IDS"))
    if missing:
        removed.add(missing)
    roster = (
        NEW_MODULE_IDS
        if os.environ.get("STUB_DSH_ROSTER", "legacy") in {"new", "0.3.0-rc.4"}
        else MODULE_IDS
    )
    module_ids = [module_id for module_id in roster if module_id not in removed]
    extra_tool = os.environ.get("STUB_DSH_EXTRA_TOOL")
    if extra_tool:
        module_ids.append(extra_tool)
    module_ids.extend(item for item in _env_ids("STUB_DSH_EXTRA_IDS") if item not in module_ids)
    disabled_by_default = set(_env_ids("STUB_DSH_DISABLED_IDS"))

    rows: dict[str, dict[str, object]] = {}
    for module_id in module_ids:
        rows[module_id] = {
            "name": f"@deepseek-ai/dsh-{module_id}",
            "disabled": module_id in disabled_by_default,
            "config": {},
        }
    rows["tool-plugin-manager"]["name"] = "@deepseek-ai/dsh-plugin-manager/tools"
    rows["timeout-policy"]["name"] = "@deepseek-ai/dsh-tool-call-timeout-policy"
    rows["tool-result-pruner"]["name"] = "@deepseek-ai/dsh-compaction-tool-result-pruner"
    for module_id, name in MODULE_NAMES.items():
        if module_id in rows:
            rows[module_id]["name"] = name
    if extra_tool:
        rows[extra_tool]["name"] = os.environ.get(
            "STUB_DSH_EXTRA_TOOL_NAME", f"@deepseek-ai/dsh-{extra_tool}"
        )

    if not default:
        for patch_path in patch_paths:
            text = Path(patch_path).read_text(encoding="utf-8")
            try:
                overlay = json.loads(text)
            except ValueError:
                lines = text.splitlines()
                for index, line in enumerate(lines[:-1]):
                    if line.startswith("- id: ") and lines[index + 1] == "  disabled: true":
                        if line[6:] in rows:
                            rows[line[6:]]["disabled"] = True
                continue
            for operation in overlay:
                for inserted in operation.get("insert", []):
                    rows[inserted["id"]] = {
                        "name": inserted["name"],
                        "disabled": inserted.get("disabled", False),
                        "config": inserted.get("config", {}),
                    }
                module_id = operation.get("id")
                if module_id in rows:
                    if "disabled" in operation:
                        rows[module_id]["disabled"] = operation["disabled"]
                    rows[module_id]["config"].update(operation.get("config", {}))

    override_id = os.environ.get("STUB_DSH_OVERRIDE_ID")
    override_name = os.environ.get("STUB_DSH_OVERRIDE_NAME")
    forced = os.environ.get("STUB_DSH_FORCE_ENABLED_ID")
    for module_id, row in rows.items():
        name = override_name if module_id == override_id and override_name is not None else row["name"]
        disabled = bool(row["disabled"]) or module_id == "tool-plugin-manager"
        if module_id == forced:
            disabled = False
        print(f"- id: {module_id}")
        print(f"  name: '{name}'")
        if disabled:
            print("  disabled: true")
        config = row["config"]
        if config:
            print("  config:")
            for key, value in config.items():
                if isinstance(value, bool):
                    print(f"    {key}: {str(value).lower()}")
                elif isinstance(value, list):
                    print(f"    {key}: {json.dumps(value)}")
                else:
                    print(f"    {key}: '{value}'")
    return 0


def main() -> int:
    args = sys.argv[1:]
    call_log = os.environ.get("STUB_DSH_CALL_LOG")
    if call_log:
        with open(call_log, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(" ".join(args) + "\n")
    if "--version" in args or "-V" in args:
        print(os.environ.get("STUB_DSH_VERSION", "0.2.1-rc.5"))
        return 0
    if "--dump-default-config" in args or "--dump-config" in args:
        patch_paths = [args[index + 1] for index, item in enumerate(args[:-1]) if item == "--patch"]
        return dump_config("--dump-default-config" in args, patch_paths)

    mode = os.environ.get("STUB_DSH_MODE", "protocol")
    if mode == "exit-one":
        return 1
    if mode == "hang-init":
        time.sleep(30)
        return 0
    if mode == "hang-ignore-term":
        signal.signal(signal.SIGTERM, lambda _signum, _frame: None)
        os.environ["FAKE_DSH_MODE"] = "hang"
    elif mode == "ignore-term":
        signal.signal(signal.SIGTERM, lambda _signum, _frame: None)
        while True:
            time.sleep(0.1)
    if mode == "init-error":
        request = json.loads(sys.stdin.readline())
        print("not-json", flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32000, "message": "init failed"}}), flush=True)
        time.sleep(0.1)
        return 0

    if mode == "garbage":
        print("not a JSON frame", flush=True)
    fixture = Path(__file__).with_name("fake_dsh_runtime.py")
    namespace = runpy.run_path(str(fixture), run_name="stub_dsh_protocol")
    return namespace["main"](args)


if __name__ == "__main__":
    raise SystemExit(main())
