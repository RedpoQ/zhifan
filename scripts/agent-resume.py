#!/usr/bin/env python3
"""Preview recovery for Herdr agents, or resume one explicitly selected terminal."""

import argparse
import json
import os
import re
import subprocess
import sys

DEFAULT_MODEL = "magpie/opencode-go/hungerg-free"
ERROR_LINE = re.compile(
    r"(?:^|[│⚠✗✘❌])\s*(?:error\b|server_error\b|fatal\b|traceback\b|"
    r"[\w.-]+ API error\b|HTTP\s+(?:[45]\d\d)\b|429\s+Codex:|Codex: The usage limit)",
    re.IGNORECASE,
)
QUOTA_ERROR = re.compile(
    r"(?:\b429\b|\busage limit (?:has been reached|exceeded)\b|\brate limit(?:ed| exceeded)?\b)",
    re.IGNORECASE,
)


def hc(binary, *args):
    result = subprocess.run([binary, *args, "--json"], capture_output=True, timeout=75)
    if result.returncode:
        raise ValueError(f"hc {args[0]} 失败（退出 {result.returncode}）")
    return json.loads(result.stdout.decode("utf-8-sig"))


def state(info):
    status = info.get("status")
    return status.get("state") if isinstance(status, dict) else status


def current_error(info, screen):
    status = info.get("status")
    message = status.get("msg", "") if isinstance(status, dict) else ""
    if ERROR_LINE.match(message):
        return message
    return next((line for line in reversed(screen.splitlines()) if ERROR_LINE.search(line)), "")


def field(value):
    return " ".join(value.split()) if isinstance(value, str) else ""


def resume_message(info):
    labels = info.get("labels", {})
    status = info.get("status")
    task = (
        field(labels.get("resume.task"))
        or field(status.get("title") if isinstance(status, dict) else "")
        or field(info.get("title"))
        or field(info.get("name"))
        or info["address"]
    )
    done = field(labels.get("resume.done")) or "缺少进度记录，请先从原会话和 worktree 核对已完成的改动及验证"
    todo = field(labels.get("resume.todo")) or "按原任务包核对剩余验收项"
    return (
        f"继续任务「{task}」。已完成（待核对）[{done}]。剩余 [{todo}]。"
        "先汇报已完成和剩余事项，再从断点继续，保留原授权范围和已有证据。"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hc", default=os.environ.get("HC_BIN", "hc"), help="Herdr CLI path")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--terminal", metavar="ADDRESS", help="preview only this terminal")
    target.add_argument("--send", metavar="ADDRESS", help="resume one terminal once its model is available")
    args = parser.parse_args()
    selected = args.send or args.terminal

    if selected and not re.fullmatch(r"(?:[\w.-]+/)?t[0-9a-z]+", selected):
        parser.error("use a terminal address such as t7 or wsl/t7")

    try:
        rows = hc(args.hc, "ls", "--all")["terminals"]
        errors = [row for row in rows if state(row) == "error" and (not selected or row["address"] == selected)]
        if not errors:
            print("未发现状态为 error 的目标终端。")
            return int(bool(args.send))

        failures = 0
        for row in errors:
            address = row["address"]
            try:
                info = hc(args.hc, "get", address)
                if info["state"] != "live" or state(info) != "error":
                    raise ValueError("终端已退出或状态已变化，先用 hc get 核对当前任务")
                screen = hc(args.hc, "read", address, "--lines", "0")["text"]
                error = current_error(info, screen)
                if not QUOTA_ERROR.search(error):
                    print(f"BLOCKED: {address} 最新可见错误未识别为额度 429。运行 hc read {address} 核对后处理。")
                    failures += 1
                    continue

                model = field(info.get("labels", {}).get("resume.model")) or DEFAULT_MODEL
                print(f"{address} 额度 429（可恢复）。切换到任务包指定的备用模型 {model}，或等当前额度恢复。")
                message = resume_message(info)
                print(f"续跑指令：{message}")
                if not args.send:
                    print(f"预览。模型可用后运行 agent-resume.py --send {address}。")
                    continue

                latest = hc(args.hc, "get", address)
                if any(latest.get(key) != info.get(key) for key in ("state", "status", "turn", "status_ms")):
                    raise ValueError("终端状态已变化。重新预览后核对任务进度")
                result = hc(args.hc, "send", address, message)
                if result.get("started") is not True:
                    raise ValueError(f"已尝试投递，尚未确认开始。先运行 hc read {address} 核对")
                print(f"PASS: {address} 已开始续跑。")
            except (KeyError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
                print(f"BLOCKED: {address} 恢复未确认（{exc}）。先运行 hc get {address}。", file=sys.stderr)
                failures += 1
        return int(bool(args.send and failures))
    except (KeyError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"BLOCKED: 无法读取 Herdr 终端（{exc}）。检查 --hc 指向的 Core 后重试。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
