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


def dump_config(default: bool, patch_paths: list[str]) -> int:
    missing = os.environ.get("STUB_DSH_MISSING_ID")
    module_ids = [module_id for module_id in MODULE_IDS if module_id != missing]
    extra_tool = os.environ.get("STUB_DSH_EXTRA_TOOL")
    if extra_tool:
        module_ids.append(extra_tool)
    disabled: set[str] = set()
    if not default:
        for patch_path in patch_paths:
            lines = Path(patch_path).read_text(encoding="utf-8").splitlines()
            for index, line in enumerate(lines[:-1]):
                if line.startswith("- id: ") and lines[index + 1] == "  disabled: true":
                    disabled.add(line[6:])
    override_id = os.environ.get("STUB_DSH_OVERRIDE_ID")
    override_name = os.environ.get("STUB_DSH_OVERRIDE_NAME")
    for module_id in module_ids:
        if module_id == override_id and override_name is not None:
            name = override_name
        elif module_id == "tool-plugin-manager":
            name = "@deepseek-ai/dsh-plugin-manager/tools"
        elif module_id == "timeout-policy":
            name = "@deepseek-ai/dsh-tool-call-timeout-policy"
        elif module_id == "tool-result-pruner":
            name = "@deepseek-ai/dsh-compaction-tool-result-pruner"
        elif module_id == extra_tool:
            name = os.environ.get(
                "STUB_DSH_EXTRA_TOOL_NAME", f"@deepseek-ai/dsh-{module_id}"
            )
        elif module_id.startswith("tool-"):
            name = f"@deepseek-ai/dsh-{module_id}"
        else:
            name = f"@deepseek-ai/dsh-{module_id}"
        print(f"- id: {module_id}")
        print(f"  name: '{name}'")
        if (
            module_id in disabled or module_id == "tool-plugin-manager"
        ) and module_id != os.environ.get("STUB_DSH_FORCE_ENABLED_ID"):
            print("  disabled: true")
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
