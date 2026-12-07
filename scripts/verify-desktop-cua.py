#!/usr/bin/env python3
"""Drive the shipped Windows portable build through its accessibility tree.

What this proves, and why it is a separate lane
-----------------------------------------------
`docs/DESKTOP_VERIFICATION.md` has three lanes. The WebKitWebDriver lane runs the
release binary on Linux; the browser lane runs the HTTP transport. Neither can
say anything about the artifact the user actually double-clicks: the portable
`zhifan-desktop.exe`, its bundled `.portable-python`, and WebView2. This script
drives that artifact through `cua-driver`, which reads the WebView2 UIA tree —
the DOM's own `id`, visible text and `enabled` state — so every verdict below is
a read of the real control, never a screenshot guess.

The ten steps are one user journey (`docs/PRODUCT_DEFINITION.md`: 组织 → 理解 →
训练 → 复习), with 8–10 as the #442 tail (close, reopen, come back):

  1  launch the portable package, window title
  2  configure and enable a provider (the UI says enabled, not "查看中")
  3  import one markdown file: unit count, title = material name (#414)
  4  a model explains the unit: interactive_html citing the material, the
     「转为可交互演示」 demo on screen and actually driven, the unit's knowledge
     map opened, and the measured latency
  5  a practice pack: one answer right, one wrong
  6  review queue: both answers land on the unit's one card. A wrong answer files
     a learning observation on it and (when it starts the window) rates it Again,
     so the card is due immediately; a right answer leaves no schedule at all. No
     answer in the pack gets a card of its own, and the pack answer spends none of
     today's review quota (`release_review_attempts` is written by the review
     paths only), so the card is expected on the queue page
  7  close through the app's own control; process and WebView2 children gone
  8  reopen: the card, its due_at and its review_count are byte-identical, and the
     queue still offers it while nothing has been reviewed today
  9  review once: open the card from the queue page, answer it, and the submission
     is filed on that same card — either it counts and advances the plan, or the
     three-minute window keeps the plan as it is; both are asserted, not skipped
  10 reopen again: the card, its history and today's counted reviews did not grow,
     and the queue no longer offers it once it was counted

Where the card identity comes from
----------------------------------
There is one card-identity rule and this script does not restate it:
``app.services.release_projection_service.practice_card_id`` returns
``release:<learning_unit_id>`` (or ``release:objective:<objective_version_id>``),
and every answer path — the pack included — files its attempt on that card since
#577, whose `m0577_pack_card_release_identity` step merged the retired
``pack-card-<pack>-q-<n>`` rows into it (history rows kept, only ``card_id``
re-pointed; ``docs/DECISIONS.md``). Consequences for this file:

* Steps 6/8/9/10 take the card from what the app wrote, never from a name this
  file builds: step 6 establishes it from the submission receipt's ``cardId``
  (written in the answer's transaction) and proves it against ``fsrs_cards.id``,
  ``fsrs_review_history``, ``release_review_attempts`` and
  ``learning_observations``; 8/9/10 use that id and re-read ``fsrs_cards``. Every
  read is filtered by rowid watermarks taken before step 5 answered, so a frozen
  historical ``pack-card-*`` id cannot pass for this run's identity.
* One unit has one card, so several pack items advance one plan: inside the
  three-minute window the first rating is the plan's, later answers are recorded
  but do not rate again. That is the model's intent (#577, `docs/DECISIONS.md`),
  not a regression, and step 6 reports it rather than failing on it.

Same-day reviews, and what one run can and cannot cover
-------------------------------------------------------
`release_review_attempts` is written by the review paths only
(`_rate_answered_card`, `record_due_recall_in_connection`), never by a pack
answer, so a pack answer does not spend the day's review quota: the card it
schedules is on today's queue, and step 9 can open it there. Once a review is
counted, `reviewed_release_targets_since` puts that target in the excluded set,
and both `_select_today_reviews` and the write guard
`review_card_eligible_in_connection` use it — so the same day offers exactly one
review of that card, and step 10 asserts the consequence after a restart instead
of trying a second review. A *cross-day* review (tomorrow's queue asking for the
card again) is outside a single run: that stays a gap in this lane, not a check.

Re-run this lane when the card identity rule moves (``practice_card_id``, a new
migration that re-points ``fsrs_cards.id``, ``fsrs_card_id_aliases``) or when the
pack answering path changes what it writes (``study_thread_practice_pack``:
receipt ``result_json``, observations, ``release_review_attempts``). Step 6 reads
those writes directly, so a change there shows up as a red step 6, not as a silent
pass.

Limits this script states instead of hiding
-------------------------------------------
* `launch_app` has no environment parameter, so `ZHIFAN_IPC_DATA_DIR` cannot be
  set: the run writes the package's own `data/`, the real `~/.zhifan`
  (config + DPAPI secrets + window state) and
  `%LOCALAPPDATA%\\com.zhifan.desktop` (WebView profile, diagnostics log). All
  three are printed before anything starts; `--confirm-data-dir` is required.
* Input goes through UIA ValuePattern (background) first. Typing keystrokes into
  a Tauri window cannot be delivered in the background, so the only place that
  falls back to foreground input says so, borrows the foreground for the length
  of that one call, and the driver restores the previous foreground afterwards.
* Step 4 does not cover Agent-produced openui blocks. In this build the runtime
  reports `no_runtime` (`DSH probe failed (TimeoutExpired)`: the 3 s probe limit
  against a `--dump-default-config` that takes over a minute), so the coach and
  the openui card path cannot run at all. The demo asserted here is the shipped
  explainer's own interactive version, which is a real iframe shell with a range
  input, plus the unit's knowledge map. The demo's payload does not follow the
  slider — that is #435, and it is why this step is expected to be red.
* No product code path is used by hand: no direct DB writes, no test-only
  endpoints. The SQLite file is opened `mode=ro` only, to check what the app
  itself recorded.

Usage
-----
    K=$(python3 -c "import json;print(json.load(open('$HOME/.pi/agent/models.json'))\
        ['providers']['magpie']['apiKey'])")
    bash scripts/backend-python.sh ../scripts/verify-desktop-cua.py \
        --package /mnt/d/WorkSpace/zhifan-release/<便携包目录> \
        --api-key "$K" \
        --confirm-data-dir \
        [--steps 4] [--evidence-dir /tmp/run425]

`--package` is the portable directory holding `zhifan-desktop.exe`. `--steps`
takes a comma list (`1,2,3`) and re-runs only those, adopting the window that is
already open; without it the script runs 1-7 in order and closes the app itself.
`--evidence-dir` moves the evidence root (`<root>/<run-id>/evidence/*.uia.txt`
plus `summary.json`); the default stays under the repo's ignored `.logs/`.
`--provider-name` exists so a deliberate failure injection writes its own row
instead of overwriting the configured one. Exit code is 0 only when every step
that ran is green.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, unquote

SESSION = "zhifan-cua-425"
DRIVER_TIMEOUT = 180.0

# One provider row is reused across runs so repeated verification does not grow
# the user's provider list. ASCII on purpose: a non-ASCII provider name hits a
# separate write/report mismatch (see the run report), and this step is about
# "is the configured provider the enabled one".
PROVIDER_NAME = "cua verify gateway"
DEFAULT_BASE_URL = "http://192.168.208.1:3425/v1"
DEFAULT_MODEL = "auto/deepseek-v4.1-flash"

MATERIAL_SECTIONS = [
    (
        "瑞利散射",
        "太阳光进入大气层后，会与空气分子发生弹性散射。散射强度与波长的四次方成反比，"
        "因此波长较短的蓝光被散射的强度约为红光的十倍。这就是天空呈现蓝色的主要原因。",
    ),
    (
        "日出与日落为什么发红",
        "当太阳位于地平线附近时，阳光要穿过更厚的大气层。蓝光在途中被大量散射掉，"
        "剩下的主要是波长较长的红光与橙光，于是日出与日落呈现暖色调。",
    ),
    (
        "一个常见误解",
        "有人以为是海洋把天空映成蓝色，但实验观测显示，在内陆沙漠上空晴天同样是蓝色，"
        "因此海洋反射不是原因。",
    ),
]


# --------------------------------------------------------------------------
# driver
# --------------------------------------------------------------------------


class CuaError(RuntimeError):
    def __init__(self, message: str, *, payload: dict | None = None):
        super().__init__(message)
        self.payload = payload or {}


def _parse_payload(text: str) -> dict | None:
    """The driver may print a notice before its JSON; take the longest parsed run."""
    start = text.find("{")
    if start < 0:
        return None
    for end in range(text.rfind("}"), start, -1):
        try:
            return json.loads(text[start : end + 1])
        except json.JSONDecodeError:
            continue
    return None


@dataclass
class Cua:
    driver: str
    session: str = SESSION

    def call(self, tool: str, args: dict | None = None, *, timeout: float = DRIVER_TIMEOUT) -> dict:
        payload = json.dumps(args or {})
        try:
            done = subprocess.run(
                [self.driver, "call", tool],
                input=payload,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:  # pragma: no cover - machine problem
            raise CuaError(f"{tool}: driver timed out after {timeout}s") from exc
        body = _parse_payload(done.stdout)
        if body is None:
            raise CuaError(
                f"{tool}: no JSON payload (exit {done.returncode}): "
                f"{(done.stderr or done.stdout).strip()[:400]}"
            )
        if body.get("isError") is True:
            raise CuaError(
                f"{tool}: {body.get('error') or body.get('message') or 'tool error'}", payload=body
            )
        return body

    # -- reads ------------------------------------------------------------

    def windows(self, pid: int | None = None) -> list[dict]:
        args = {"pid": pid} if pid else {}
        return self.call("list_windows", args, timeout=60).get("windows") or []

    def window(self, pid: int, *, title: str | None = None) -> dict | None:
        for entry in self.windows(pid):
            if entry.get("minimized"):
                continue
            if title is None or title in (entry.get("title") or ""):
                if (entry.get("bounds") or {}).get("width", 0) > 200:
                    return entry
        return None

    def state(self, pid: int, window_id: int, *, query: str | None = None, max_elements: int = 400) -> str:
        args = {
            "pid": pid,
            "window_id": window_id,
            "session": self.session,
            "max_elements": max_elements,
            "max_depth": 40,
        }
        if query:
            args["query"] = query
        body = self.call("get_window_state", args)
        return body.get("tree_markdown") or ""


@dataclass
class StepResult:
    number: str
    title: str
    ok: bool
    seconds: float
    detail: list[str] = field(default_factory=list)


class Context:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.cua = Cua(os.environ.get("ZHIFAN_CUA_DRIVER") or "cua-driver")
        self.package = Path(args.package).resolve()
        self.exe_windows_path = _windows_path(self.package / "zhifan-desktop.exe")
        self.data_root = self.package / "data"
        self.db_path = self.data_root / "index" / "zhifan.sqlite3"
        self.run_id = datetime.now().strftime("%Y%m%d-%H%M%S")
        # Anchor evidence at the repository, not at the caller's cwd: the helper
        # `scripts/backend-python.sh` runs python from `backend/`.
        repo_root = Path(__file__).resolve().parent.parent
        root = (
            Path(args.evidence_dir).expanduser().resolve()
            if getattr(args, "evidence_dir", None)
            else repo_root / ".logs" / "verify-desktop-cua"
        )
        self.evidence = root / self.run_id / "evidence"
        self.pid: int | None = None
        self.window_id: int | None = None
        self.provider_name = args.provider_name
        self.foreground_seconds: float = 0.0
        self.foreground_notes: list[str] = []
        self.background_steps: list[str] = []
        self.material_stem: str | None = None
        self.thread_url: str | None = None
        self.answers: list[dict] = []
        self.pack_seq = 0
        #: Snapshot taken before step 5's answers, so "what this run wrote" is not
        #: polluted by earlier runs on the same package data root.
        self.cards_before: set[str] = set()
        self.card_rows_before: dict[str, dict] = {}
        self.receipts_before: int | None = None
        self.attempts_before: int | None = None
        self.history_before: int | None = None
        #: The one card the pack answered this run (one target, one card: #577).
        #: #442 needs it across restarts.
        self.practice_cards: list[str] = []
        #: What step 9 leaves behind for step 10 to compare against.
        self.continuation: dict | None = None
        self.latency_seconds: float | None = None
        # What later steps actually need from an earlier one. Step 4 can fail on
        # the openui demo while the thread and the explainer it produced are
        # still usable by step 5, so a step's PASS/FAIL is not its gate.
        self.gate: dict[str, bool] = {}

    @property
    def session(self) -> str:
        return self.cua.session

    # -- evidence ---------------------------------------------------------

    def save(self, name: str, text: str) -> None:
        self.evidence.mkdir(parents=True, exist_ok=True)
        (self.evidence / name).write_text(text, encoding="utf-8")

    def record_foreground(self, label: str, seconds: float) -> None:
        self.foreground_seconds += seconds
        self.foreground_notes.append(f"{label} 用了 {seconds:.1f}s")

    # -- window helpers ---------------------------------------------------

    def text(self, query: str | None = None, *, max_elements: int = 400) -> str:
        assert self.pid is not None and self.window_id is not None
        return self.cua.state(self.pid, self.window_id, query=query, max_elements=max_elements)

    def ensure_visible(self) -> str:
        """Bring the window back if something minimized it.

        Restoring a minimized window needs activation, so this is the only
        place that takes the foreground on purpose; the cost is measured.
        Returns 'already-visible' or 'restored'.
        """
        assert self.pid is not None
        live = self.cua.window(self.pid)
        if live is not None:
            if self.window_id is None:
                self.window_id = live["window_id"]
            return "already-visible"
        started = time.monotonic()
        target = next(
            (w for w in self.cua.windows(self.pid) if (w.get("bounds") or {}).get("width", 0) > 0),
            None,
        )
        if target is None:
            raise CuaError(f"pid {self.pid} has no window to restore")
        self.cua.call("bring_to_front", {"pid": self.pid, "window_id": target["window_id"], "session": self.session})
        self.window_id = target["window_id"]
        self.record_foreground("恢复被最小化的窗口", time.monotonic() - started)
        return "restored"

    def act(self, steps: list[dict], *, foreground: bool = False, observe: bool = False) -> dict:
        self.ensure_visible()
        args: dict = {
            "pid": self.pid,
            "window_id": self.window_id,
            "session": self.session,
            "foreground_fallback": True,
            "steps": steps,
        }
        if foreground:
            args["delivery_mode"] = "foreground"
        if observe:
            args["observe"] = {}
        started = time.monotonic()
        try:
            result = self.cua.call("run_steps", args)
        finally:
            if foreground:
                self.record_foreground("前台投递", time.monotonic() - started)
        if result.get("ok") is False:
            failed = next((step for step in result.get("steps", []) if step.get("ok") is False), {})
            raise CuaError(
                f"步骤 {failed.get('index')} 失败（{failed.get('phase') or '?'}）：{failed.get('message') or '无详情'}",
                payload=result,
            )
        return result

    def return_to_workspace(self) -> None:
        """Leave the settings layout, which renders neither the sidebar nor its entries."""
        tree = self.text()
        if "设置分类" not in tree and "返回工作台" not in tree:
            return
        if "返回工作台" in tree:
            self.click("返回工作台", role="Hyperlink")
        else:
            self.click("开始新学习", role="Hyperlink")
        self.wait_for(lambda: "desktop-navigation" in self.text(), timeout=30, what="工作台侧栏")

    def click(self, name: str, *, role: str | None = None, nth: int = 0) -> None:
        target = {"name": name, "nth": nth}
        if role:
            target["role"] = role
        self.act([{"click": target}])

    def set_value(self, name: str, value: str, *, role: str = "Edit") -> None:
        """Background write through UIA ValuePattern: no keystrokes, no focus steal."""
        self.act([{"set_value": {"role": role, "name": name, "value": value}}])

    def type_foreground(self, text: str) -> None:
        """Last resort for controls that refuse ValuePattern; restores the foreground."""
        self.act([{"type_text": {"text": text}}], foreground=True)

    def wait_for(self, predicate, *, timeout: float, interval: float = 1.0, what: str = "") -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                if predicate():
                    return True
            except CuaError:
                pass
            time.sleep(interval)
        if what:
            print(f"    … 等待 {what} 超时（{timeout:.0f}s）", flush=True)
        return False

    def text_until(self, needle: str, *, timeout: float, query: str | None = None) -> str:
        box: dict[str, str] = {}
        self.wait_for(
            lambda: bool(box.setdefault("tree", self.text(query))) and needle in box["tree"],
            timeout=timeout,
            what=needle,
        )
        return box.get("tree", "")


# --------------------------------------------------------------------------
# host helpers
# --------------------------------------------------------------------------


def _windows_path(value: Path) -> str:
    text = str(value)
    match = re.match(r"^/mnt/([a-zA-Z])/(.*)$", text)
    if not match:
        return text
    return f"{match.group(1).upper()}:\\{match.group(2).replace('/', chr(92))}"


def _pwsh(script: str, *, timeout: float = 120.0) -> str:
    """PowerShell 7 only: the 5.1 shim turns stderr into terminating errors here."""
    shell = shutil.which("pwsh.exe") or "/mnt/c/Program Files/PowerShell/7/pwsh.exe"
    # A Chinese Windows console answers in GBK, so a strict UTF-8 decode raises on
    # a byte like 0xce instead of reporting what the helper did.
    done = subprocess.run(
        [shell, "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
    )
    if done.returncode != 0:
        raise CuaError(f"pwsh failed: {(done.stderr or done.stdout).strip()[:300]}")
    return done.stdout


def windows_temp_dir() -> Path:
    raw = _pwsh('[IO.Path]::GetTempPath()').strip()
    match = re.match(r"^([A-Za-z]):\\(.*)$", raw)
    if not match:
        raise CuaError(f"cannot map Windows temp path {raw!r}")
    return Path(f"/mnt/{match.group(1).lower()}/{match.group(2).replace(chr(92), '/')}")


def webview_pids() -> set[int]:
    """WebView2 processes that belong to this app's profile, whichever host spawned them."""
    out = _pwsh(
        "Get-CimInstance Win32_Process -Filter \"Name='msedgewebview2.exe'\" | "
        "Where-Object { $_.CommandLine -like '*com.zhifan.desktop*' } | "
        "ForEach-Object { $_.ProcessId }"
    )
    return {int(line) for line in out.split() if line.strip().isdigit()}


def process_alive(pid: int) -> bool:
    out = _pwsh(f"if (Get-Process -Id {pid} -ErrorAction SilentlyContinue) {{ 'alive' }} else {{ 'gone' }}")
    return "alive" in out


def db_query(path: Path, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    if not path.exists():
        return []
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return list(conn.execute(sql, params))
    finally:
        conn.close()


def _rowid_watermark(path: Path, table: str) -> int:
    """Highest rowid in ``table`` now; anything above it is written after this call.

    The package data root is not isolated (see the module docstring), so every
    earlier run leaves its own receipts, attempts and reviews in the same file.
    A rowid watermark separates "this run wrote it" from "it was already there"
    without depending on clock skew between the app and this script.
    """
    rows = db_query(path, f"select coalesce(max(rowid), 0) as watermark from {table}")
    return int(rows[0]["watermark"]) if rows else 0


def _rows_since(path: Path, table: str, columns: str, watermark: int) -> list[dict]:
    rows = db_query(
        path, f"select {columns} from {table} where rowid > ? order by rowid", (watermark,)
    )
    return [dict(row) for row in rows]


def mask(secret: str | None) -> str:
    if not secret:
        return "(空)"
    return f"{secret[:3]}…{len(secret)} 字符"


# --------------------------------------------------------------------------
# steps
# --------------------------------------------------------------------------

TITLE_NEEDLE = "知返"


def _launch(ctx: Context) -> tuple[bool, list[str]]:
    """Launch the portable package and wait for a laid-out window.

    Split out of step 1 because #442 needs to launch the *same* data root a
    second and third time: "close it and come back" is the product promise, and
    only a real second launch can show it.
    """
    detail: list[str] = []
    launch = ctx.cua.call("launch_app", {"path": ctx.exe_windows_path, "session": ctx.session}, timeout=150)
    pid = launch.get("pid")
    if pid is None:
        return False, ["launch_app 没有返回 pid"]
    # The window is listed before it has laid out, so wait for a real geometry.
    if not ctx.wait_for(lambda: ctx.cua.window(pid) is not None, timeout=150, interval=2.0, what="可用窗口"):
        return False, [f"pid {pid} 在 150s 内没有出现可用窗口"]
    ctx.pid = pid
    live = ctx.cua.window(pid)
    if live is None:
        return False, [f"pid {pid} 的窗口在读取瞬间不可用（可能被最小化）"]
    ctx.window_id = live["window_id"]
    # The window exists before the app shell renders: a first launch shows
    # 「正在准备本地学习空间…」 for a while (cold start also runs migrations), and
    # reading the tree then makes step 1 fail on a working app. Wait for the shell.
    if not ctx.wait_for(
        lambda: "desktop-navigation" in (ctx.text() or ""), timeout=90, interval=2.0,
        what="应用外壳渲染",
    ):
        return False, detail + ["90s 内没有渲染出应用外壳（一直停在准备中）"]
    tree = ctx.text()
    ctx.save("01-window.uia.txt", tree)
    title_ok = TITLE_NEEDLE in (live.get("title") or "")
    dom_ok = "desktop-navigation" in tree
    page_ok = "开始新学习" in tree or "今日" in tree
    detail += [
        f"pid={pid} window={ctx.window_id} title={live.get('title')!r}",
        f"几何 {live['bounds']['width']}x{live['bounds']['height']}",
        f"窗口标题含「{TITLE_NEEDLE}」={title_ok}",
        f"UIA 上出现 DOM id desktop-navigation={dom_ok}",
        f"首页控件可见={page_ok}",
    ]
    return title_ok and dom_ok and page_ok, detail


def step1_launch(ctx: Context) -> tuple[bool, list[str]]:
    return _launch(ctx)


def step2_provider(ctx: Context) -> tuple[bool, list[str]]:
    detail: list[str] = []
    secret = ctx.args.api_key
    ctx.click("设置", role="Hyperlink")
    ctx.click("AI 与模型", role="Hyperlink")
    if not ctx.wait_for(lambda: "AI 服务状态" in ctx.text("AI 服务状态"), timeout=25, what="AI 与模型面板"):
        return False, ["设置里没有出现「AI 服务状态」"]

    known = ctx.text()
    escaped = re.escape(ctx.provider_name)
    card_hit = re.search(rf'Button "{escaped}(?: · 默认)?"', known)
    if card_hit:
        # Click the saved row so the form below is that provider, not whatever
        # row happened to be selected (editing another row would rename it).
        card = f"{ctx.provider_name} · 默认" if f"{ctx.provider_name} · 默认" in known else ctx.provider_name
        ctx.click(card, role="Button")
        if not ctx.wait_for(
            lambda: f"编辑 {ctx.provider_name}" in ctx.text(f"编辑 {ctx.provider_name}"),
            timeout=20,
            what="该服务商的编辑表单",
        ):
            return False, [f"点了服务商卡片，但编辑表单不是「{ctx.provider_name}」"]
        detail.append(f"复用已有服务商行「{ctx.provider_name}」")
    else:
        ctx.click("自定义服务商", role="Button")
        if not ctx.wait_for(lambda: "provider-new-name" in ctx.text("provider-new-name"), timeout=15, what="新建服务商表单"):
            return False, ["点「自定义服务商」后没有出现新建表单"]
        detail.append("新建一个服务商行")

    ctx.set_value("名称", ctx.provider_name)
    ctx.set_value("服务地址", ctx.args.base_url)
    ctx.set_value("补充模型名称", ctx.args.model)
    ctx.click("添加", role="Button")
    ctx.set_value("API 密钥", secret)
    detail.append(f"密钥已写入 UIA 值（{mask(secret)}），全程没有敲键")
    tree = ctx.text_until("模型列表", timeout=45) or ctx.text()
    ctx.save("02-provider-probe.uia.txt", tree)
    probe = _probe_line(tree)
    detail.append(f"连通性探测：{probe}")
    if _probe_failed(probe):
        # Saving a provider whose own probe failed would point the app at a
        # secret it cannot use, so the run stops here and keeps the old row.
        detail.append("探测失败 → 不保存，保留原来的已启用服务商")
        return False, detail

    # The primary action differs by state: an existing row that is not active
    # offers 「启用并保存」(save and make it the one runs use), a new row offers
    # 「保存配置」. Both must be accepted, and the first is what activates.
    primary = "启用并保存" if "启用并保存" in ctx.text() else "保存配置"
    detail.append(f"主按钮={primary}")
    ctx.click(primary, role="Button")
    saved = ctx.wait_for(
        lambda: ("配置已保存。" in ctx.text("配置已保存。")) or ("已配置" in ctx.text("未配置")),
        timeout=30,
        what="保存回执",
    )
    detail.append(f"保存回执出现={saved}")
    time.sleep(3)
    # Re-open the tab so the list is read again: a fresh row only shows up there.
    ctx.click("通用", role="Hyperlink")
    ctx.click("AI 与模型", role="Hyperlink")
    listed = ctx.wait_for(lambda: ctx.provider_name in ctx.text(ctx.provider_name), timeout=30, what="服务商卡片")
    detail.append(f"左列出现服务商卡片={listed}")
    if not listed:
        return False, detail

    card = f"{ctx.provider_name} · 默认"
    ctx.click(card if card in ctx.text() else ctx.provider_name, role="Button")
    time.sleep(2)
    tree = ctx.text()
    if "启用并保存" in tree:
        ctx.click("启用并保存", role="Button")
        time.sleep(3)
    elif "设为默认并启用" in tree:
        ctx.click("设为默认并启用", role="Button")
        time.sleep(3)

    ctx.click("通用", role="Hyperlink")
    ctx.click("AI 与模型", role="Hyperlink")
    ctx.wait_for(lambda: f"{ctx.provider_name} · 默认" in ctx.text(ctx.provider_name), timeout=30)
    ctx.click(f"{ctx.provider_name} · 默认", role="Button", nth=0)
    time.sleep(2)
    tree = ctx.text()
    ctx.save("02-provider-enabled.uia.txt", tree)
    enabled_badge = "当前默认" in tree
    context_line = "当前启用：教练、出题与 OpenUI 都走这个服务商。" in tree
    viewing_notice = "查看中 · 未启用" in tree
    key_masked = "已保存 ••••••••" in tree
    detail += [
        f"「当前默认」徽章={enabled_badge}",
        f"「当前启用：…」（而非查看中）={context_line}",
        f"「查看中 · 未启用」已消失={not viewing_notice}",
        f"密钥回显为掩码={key_masked}",
        f"探测显示地址可达={('模型列表可访问' in tree) or ('已就绪' in tree)}",
    ]
    ok = enabled_badge and context_line and not viewing_notice and key_masked
    return ok, detail


def _probe_failed(line: str) -> bool:
    return any(
        marker in line
        for marker in (
            "连接测试失败",
            "密钥验证未通过",
            "无法连接到该地址",
            "未找到对应接口",
            "HTTP 401",
            "HTTP 403",
        )
    )


def _probe_line(tree: str) -> str:
    for line in tree.splitlines():
        for marker in ("模型列表可访问", "已就绪", "连接测试失败", "密钥验证未通过", "无法连接到该地址", "未找到对应接口"):
            if marker in line:
                return line.strip().strip("- [0-9]Text ").strip('"')[:160]
    return "（未读到探测结论）"


def step3_import(ctx: Context) -> tuple[bool, list[str]]:
    detail: list[str] = []
    ctx.return_to_workspace()
    ctx.click("导入或新建", role="Button")
    if not ctx.wait_for(lambda: "导入资料或新建学习" in ctx.text("导入资料或新建学习"), timeout=20, what="导入弹窗"):
        return False, ["没有出现导入弹窗"]

    target = windows_temp_dir() / "zhifan-cua-425" / ctx.run_id
    target.mkdir(parents=True, exist_ok=True)
    stem = f"cua425-{ctx.run_id}"
    material = target / f"{stem}.md"
    body = [f"# {MATERIAL_SECTIONS[0][0]}", ""]
    for heading, paragraph in MATERIAL_SECTIONS:
        body += [f"## {heading}", "", paragraph, ""]
    material.write_text("\n".join(body), encoding="utf-8")
    ctx.material_stem = stem
    detail.append(f"资料写到 {material}")

    ctx.click("选择文件", role="Button")
    dialog = _wait_dialog(ctx, timeout=20)
    if dialog is None:
        return False, detail + ["点了「选择文件」但没有出现系统文件对话框"]
    windows_path = _windows_path(material)
    token = _dialog_filename_token(ctx, dialog["window_id"])
    if token is None:
        _dismiss_dialogs(ctx)
        return False, detail + ["文件对话框里没有读到「文件名(N):」输入框"]
    # Background first: UIA ValuePattern on the file-name field.
    try:
        ctx.cua.call(
            "run_steps",
            {
                "pid": ctx.pid,
                "window_id": dialog["window_id"],
                "session": ctx.session,
                "steps": [{"set_value": {"element_token": token, "value": windows_path}}],
            },
        )
    except CuaError as exc:
        detail.append(f"ValuePattern 被拒绝：{exc}")
    filled = ctx.wait_for(
        lambda: Path(windows_path).name in (_dialog_field(ctx, dialog["window_id"]) or ""),
        timeout=5,
        interval=0.5,
    )
    if filled:
        ctx.background_steps.append("3 系统文件对话框填路径（UIA ValuePattern，后台）")
        detail.append("路径用 ValuePattern 写入（后台）")
        confirmed = _confirm_open(ctx, dialog["window_id"])
    else:
        # The combo's edit does not accept ValuePattern, and typing with
        # SendInput needs the dialog in front — which steals the user's window.
        # The dialog is plain Win32 though: WM_SETTEXT into its Edit plus
        # WM_COMMAND(IDOK), both posted, fill and submit it without activating
        # anything. Measured: filename landed, dialog closed, foreground 0 s.
        detail.append("ValuePattern 未写入 → 用 Win32 后台消息填路径（WM_SETTEXT + IDOK）")
        submitted = _fill_dialog_background(ctx, windows_path)
        detail.append(f"后台填表结果={submitted!r}")
        # The helper both fills and submits, so the dialog being gone IS the
        # success signal; reading the field afterwards would read a closed window.
        if "SUBMITTED" in submitted:
            filled = ctx.wait_for(
                lambda: all(
                    (window.get("title") or "") != "打开"
                    for window in ctx.cua.windows(ctx.pid)
                ),
                timeout=20,
                interval=1.0,
                what="文件对话框关闭",
            )
            if filled:
                ctx.background_steps.append("3 系统文件对话框填路径（Win32 后台消息）")
                detail.append("路径用 Win32 后台消息写入并提交（全程后台）")
        else:
            filled = Path(windows_path).name in (_dialog_field(ctx, dialog["window_id"]) or "")
        if not filled:
            detail.append("后台填表没写进去，退回前台打字（会借 1–3 秒前台）")
            filled = _fill_dialog_foreground(ctx, dialog, windows_path, detail)
        confirmed = _confirm_open(ctx, dialog["window_id"])
    left = ctx.wait_for(
        lambda: all((w.get("title") or "").strip() != "打开" for w in ctx.cua.windows(ctx.pid)),
        timeout=10,
        interval=1.0,
        what="文件对话框关闭",
    )
    detail.append(f"文件对话框已关闭={left}")
    _dismiss_dialogs(ctx)
    detail.append(f"确认方式：{confirmed}")
    picked = ctx.wait_for(lambda: stem in ctx.text(stem), timeout=30, what="文件名回填")
    detail.append(f"弹窗里显示已选文件={picked}")
    # #445 renamed this button: 「导入并开始」promised a chapter split that the
    # button does not do, so it is now 「导入资料」. Accept both, newest first, so
    # this script still runs against a package built before or after that fix.
    submitted = False
    for label in ("导入资料", "导入并开始"):
        try:
            ctx.click(label, role="Button")
            submitted = True
            detail.append(f"提交导入：「{label}」")
            break
        except CuaError:
            continue
    if not submitted:
        return False, detail + ["导入按钮不在（新文案「导入资料」与旧文案「导入并开始」都找不到）"]
    landed = ctx.wait_for(lambda: "学习地图" in (_live_title(ctx) or ""), timeout=180, what="导入完成")
    tree = ctx.text()
    ctx.save("03-after-import.uia.txt", tree)
    title_from_name = f"{stem}" in tree and f"{stem}.md" in tree
    parsed = "已解析" in tree
    detail += [
        f"对话框选中文件={picked}",
        f"进入学习地图={landed}",
        f"标题取资料名（{stem}）={title_from_name}",
        f"解析状态「已解析」={parsed}",
    ]
    if not (landed and title_from_name):
        return False, detail

    # On-demand units: the count is 0 until 组织教学, so both facts are checked.
    before = re.search(r"(\d+) 个学习单元", tree)
    detail.append(f"组织教学前：{before.group(0) if before else '（未读到计数）'}")
    # Two buttons carry this name (the outline panel and the empty state); the
    # content-area one is the last in the tree and is the one that writes units.
    matches = len(re.findall('Button "组织教学"', ctx.text("组织教学")))
    ctx.click("组织教学", role="Button", nth=max(0, matches - 1))
    generating = ctx.wait_for(
        lambda: "正在创建并保存规则学习单元" in ctx.text("正在创建并保存规则学习单元"),
        timeout=20,
        interval=1.0,
    )
    detail.append(f"组织教学按钮匹配数={matches}，出现「正在创建并保存…」={generating}")
    unit_ok = ctx.wait_for(
        lambda: re.search(r"1 个学习单元", ctx.text("个学习单元")) is not None,
        timeout=150,
        what="1 个学习单元",
    )
    tree = ctx.text("学习单元")
    ctx.save("03-units.uia.txt", tree)
    count = re.search(r"(\d+) 个学习单元 · (\d+) 个核心要点", tree)
    detail.append(f"组织教学后：{count.group(0) if count else '（未读到计数）'}")
    ok = unit_ok and count is not None and count.group(1) == "1"
    return ok, detail


def _wait_dialog(ctx: Context, *, timeout: float) -> dict | None:
    box: dict[str, dict] = {}
    ctx.wait_for(
        lambda: bool(
            box.setdefault(
                "dialog",
                next(
                    (
                        w
                        for w in ctx.cua.windows(ctx.pid)
                        if (w.get("title") or "").strip() in {"打开", "Open"}
                    ),
                    None,
                ),
            )
        ),
        timeout=timeout,
        what="系统文件对话框",
    )
    return box.get("dialog")


def _dialog_filename_token(ctx: Context, window_id: int) -> str | None:
    body = ctx.cua.call(
        "get_window_state",
        {
            "pid": ctx.pid,
            "window_id": window_id,
            "session": ctx.session,
            "max_elements": 200,
            "query": "文件名",
        },
    )
    tree = body.get("tree_markdown") or ""
    snapshot = body.get("snapshot_id") or ""
    match = re.search(r'\[(\d+)\] Edit "文件名', tree)
    if not match or not snapshot:
        return None
    return f"{snapshot}:{match.group(1)}"


def _confirm_open(ctx: Context, window_id: int) -> str:
    """Confirm the native dialog with Return, not the 打开 button.

    The dialog exposes a Button named 打开 that is the combo's drop-down arrow
    (`id=DropDown`), so a name lookup presses the wrong control and nothing
    happens. Return is the dialog's own default accelerator.
    """
    def still_open() -> bool:
        return any((w.get("title") or "").strip() == "打开" for w in ctx.cua.windows(ctx.pid))

    try:
        ctx.cua.call(
            "run_steps",
            {
                "pid": ctx.pid,
                "window_id": window_id,
                "session": ctx.session,
                "steps": [{"press_key": {"key": "Return"}}],
            },
        )
    except CuaError:
        pass
    if ctx.wait_for(lambda: not still_open(), timeout=6, interval=1.0):
        return "Return（后台）"
    started = time.monotonic()
    ctx.cua.call("bring_to_front", {"pid": ctx.pid, "window_id": window_id, "session": ctx.session})
    ctx.cua.call(
        "run_steps",
        {
            "pid": ctx.pid,
            "window_id": window_id,
            "session": ctx.session,
            "delivery_mode": "foreground",
            "steps": [{"press_key": {"key": "Return"}}],
        },
    )
    ctx.record_foreground("对话框里按 Return", time.monotonic() - started)
    ctx.wait_for(lambda: not still_open(), timeout=8, interval=1.0)
    return "Return（前台）" if not still_open() else "无法确认"


def _fill_dialog_background(ctx: Context, windows_path: str) -> str:
    """Fill and submit the native file dialog with posted Win32 messages."""
    # PowerShell refuses to run a .ps1 from a UNC path (\\wsl.localhost\...), so the
    # helper is copied to a Windows temp dir first — the same reason material
    # files are staged there.
    source = Path(__file__).resolve().parent / "win-dialog-open.ps1"
    staged = windows_temp_dir() / "win-dialog-open.ps1"
    shutil.copyfile(source, staged)
    windows_script = _windows_path(staged)
    try:
        return _pwsh(f"& '{windows_script}' -Path '{windows_path}'")
    except Exception as exc:  # noqa: BLE001 - fall back to keystrokes
        return f"failed: {exc}"


def _fill_dialog_foreground(
    ctx: Context, dialog: dict, windows_path: str, detail: list[str]
) -> bool:
    """Keystroke fallback: activates the dialog, so the seconds are recorded."""
    started = time.monotonic()
    ctx.cua.call(
        "bring_to_front",
        {"pid": ctx.pid, "window_id": dialog["window_id"], "session": ctx.session},
    )
    ctx.record_foreground("激活系统文件对话框", time.monotonic() - started)
    for attempt in range(1, 4):
        steps = [{"click": {"role": "Edit", "name": "文件名(N):"}}]
        if attempt > 1:
            steps.append({"press_key": {"key": "Control+a"}})
        steps.append({"type_text": {"text": windows_path}})
        ctx.cua.call(
            "run_steps",
            {
                "pid": ctx.pid,
                "window_id": dialog["window_id"],
                "session": ctx.session,
                "delivery_mode": "foreground",
                "steps": steps,
            },
        )
        echo = ctx.wait_for(
            lambda: Path(windows_path).name in (_dialog_field(ctx, dialog["window_id"]) or ""),
            timeout=8,
            interval=0.5,
        )
        detail.append(f"第 {attempt} 次打字回显={_dialog_field(ctx, dialog['window_id'])!r}")
        if echo:
            return True
    return False


def _dialog_field(ctx: Context, window_id: int) -> str | None:
    body = ctx.cua.call(
        "get_window_state",
        {
            "pid": ctx.pid,
            "window_id": window_id,
            "session": ctx.session,
            "max_elements": 200,
            "query": "文件名",
        },
    )
    tree = body.get("tree_markdown") or ""
    match = re.search(r'Edit "文件名\(N\):" \[value="([^"]*)"', tree)
    if match:
        return match.group(1)
    return "" if 'Edit "文件名' in tree else None


def _dismiss_dialogs(ctx: Context) -> None:
    """Leave no native dialog behind: it is modal for the app window."""
    for entry in ctx.cua.windows(ctx.pid):
        if (entry.get("title") or "").strip() not in {"打开", "另存为", "Open", "Save As"}:
            continue
        try:
            ctx.cua.call(
                "run_steps",
                {
                    "pid": ctx.pid,
                    "window_id": entry["window_id"],
                    "session": ctx.session,
                    "steps": [{"click": {"role": "Button", "name": "取消"}}],
                },
            )
        except CuaError:
            try:
                ctx.cua.call(
                    "run_steps",
                    {
                        "pid": ctx.pid,
                        "window_id": entry["window_id"],
                        "session": ctx.session,
                        "steps": [{"press_key": {"key": "Escape"}}],
                    },
                )
            except CuaError:
                continue
        time.sleep(1)


def _live_title(ctx: Context) -> str:
    live = ctx.cua.window(ctx.pid) if ctx.pid else None
    return (live or {}).get("title") or ""


def _demo_facts(html: str) -> tuple[str | None, int, int, int]:
    """Read the demo the artifact actually ships: shape, participants, messages, states.

    The template embeds the model's declarative demo as ``"demo": {...}`` inside a
    JS object literal, so it is read by brace-matching with string awareness
    instead of a regex that would stop at the first nested object.
    """
    marker = html.find('"demo":')
    if marker < 0:
        return (None, 0, 0, 0)
    start = html.find("{", marker)
    if start < 0:
        return (None, 0, 0, 0)
    depth, in_string, escaped = 0, False, False
    for index in range(start, len(html)):
        char = html[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    demo = json.loads(html[start : index + 1])
                except ValueError:
                    return (None, 0, 0, 0)
                if not isinstance(demo, dict):
                    return (None, 0, 0, 0)
                return (
                    demo.get("shape"),
                    len(demo.get("participants") or []),
                    len(demo.get("messages") or []),
                    len(demo.get("states") or []),
                )
    return (None, 0, 0, 0)


def step4_model(ctx: Context) -> tuple[bool, list[str]]:
    detail: list[str] = []
    tree = ctx.text("学习单元")
    if "开始学习" not in tree:
        ctx.click("选择学习单元 1", role="Button")
        time.sleep(2)
    ctx.click("开始学习", role="Button")
    if not ctx.wait_for(lambda: "/threads/" in ctx.text("/threads/"), timeout=90, what="学习工作台"):
        return False, ["没有进入学习线程"]
    url = re.search(r"http://tauri\.localhost/threads/([\w-]+)", ctx.text("/threads/"))
    ctx.thread_url = url.group(0) if url else None
    detail.append(f"线程 {ctx.thread_url}")

    # 4a: interactive_html produced by a real model, citing the material.
    started = time.monotonic()
    ctx.click("生成本节讲解", role="Button")

    def arrived() -> bool:  # noqa: E306
        # The query must return every row a marker lives in: a projection that
        # only matches "步骤" hides the 上一步/下一步 buttons.
        current = ctx.text("上一步|下一步|原文 p|正在生成讲解")
        return ("上一步" in current and "下一步" in current) or "原文 p." in current

    # A mechanism demo is a long structured answer: measured 3-4 minutes on the
    # real provider, so 180s timed out on a call that then succeeded.
    got = ctx.wait_for(arrived, timeout=300, interval=2.0, what="讲解出现在屏幕上")
    ctx.latency_seconds = time.monotonic() - started
    tree = ctx.text()
    ctx.save("04a-explainer.uia.txt", tree)
    interactive = "上一步" in tree and "下一步" in tree
    cited = "[原文 p." in tree
    material_bound = "已绑定资料" in tree
    detail += [
        f"讲解出现={got}，耗时 {ctx.latency_seconds:.1f}s（从点「生成本节讲解」到可交互内容在屏上）",
        f"可交互控件（上一步/下一步）在 UIA 上可读={interactive}",
        f"引用材料原句（[原文 p.N]）={cited}",
        f"教练绑定的是资料而不是空选择={material_bound}",
    ]
    explainer_ok = got and interactive and cited and material_bound

    # 4b: the interactive demo the user actually gets.
    # 4b: the interactive demo the user actually gets. After #435/#447 an
    # explanation about a mechanism arrives *already* interactive — the manual
    # 「转为可交互演示」 button only shows when this unit's explanation was a static
    # card, so its absence is the expected case now, not a failure.
    manual = "转为可交互演示" in ctx.text("转为可交互演示")
    demo_click = time.monotonic()
    if "在工作区单独打开" in ctx.text("在工作区单独打开"):
        # #435 之后讲解本身就是可交互产物，入口是「在工作区单独打开」，不是再点一次转换。
        detail.append("演示入口：在工作区单独打开")
        ctx.click("在工作区单独打开", role="Button")
    elif manual:
        ctx.click("转为可交互演示", role="Button")

    def demo_on_screen() -> bool:
        current = ctx.text("步骤|记录当前步骤到笔记")
        return "记录当前步骤到笔记" in current and "Slider" in current

    demo_rendered = ctx.wait_for(
        demo_on_screen,
        timeout=300,
        interval=2.0,
        what="可交互演示",
    )
    demo_seconds = time.monotonic() - demo_click
    ctx.save("04b-demo.uia.txt", ctx.text())
    slider_before = _slider_label(ctx)
    operated = _drive_slider(ctx, slider_before) if demo_rendered else None
    ctx.save("04b-demo-driven.uia.txt", ctx.text())

    # What shape did the app actually store? A mechanism demo is the product
    # promise (#435): participants, timed messages, per-step state. Read it from
    # the artifact row instead of guessing from pixels.
    shape, messages, participants, html_len, state_count = None, 0, 0, 0, 0
    rows = db_query(
        ctx.db_path,
        "select document_json from artifacts where renderer_kind = 'interactive_html' "
        "order by created_at desc limit 1",
    )
    if rows:
        try:
            stored = json.loads(rows[0]["document_json"] or "{}")
        except ValueError:
            stored = {}
        if isinstance(stored, dict):
            # The stored document keeps the shape as a flat field and the demo as
            # rendered HTML; the participants/messages live inside that HTML, so
            # they are counted from the markup the app actually ships.
            html_text = stored.get("html") or ""
            html_len = len(html_text)
            parsed_shape, participants, messages, state_count = _demo_facts(html_text)
            shape = parsed_shape or stored.get("demoShape")

    diagram_ok, map_detail = _open_knowledge_map(ctx)
    detail += [
        f"演示形态 stored demoShape={shape!r}"
        f"（html {html_len} B, participants={participants}, messages={messages}, states={state_count}）",
        f"需要手动点「转为可交互演示」={manual}（讲解直接可交互时为 False，是 #435 之后的正常情况）",
        f"演示上屏耗时 {demo_seconds:.1f}s，Slider 与「记录当前步骤到笔记」都在 UIA 上={demo_rendered}",
        f"拖动滑杆前步骤标签={slider_before!r}，驱动结果={operated}",
        f"知识导图={map_detail}",
    ]
    # A mechanism demo must carry ≥2 messages and at least one state snapshot
    # per participant; steps-only is the degraded path and is reported as such.
    mechanism_ok = shape == "mechanism" and messages >= 2 and participants >= 2 and state_count >= 1
    if not mechanism_ok:
        detail.append(
            f"演示是分步形态（shape={shape!r}）：模型答不出机制契约时会这样降级，"
            "讲解本身仍然可用（#444/#447 的退路）"
        )
    agent_ready = "Agent 暂不可用" not in ctx.text()
    detail.append(f"Agent 运行时就绪={agent_ready}（未就绪时 openui 卡片路径不在本轮覆盖范围）")
    demo_rendered = bool(demo_rendered and operated and diagram_ok)
    ok = explainer_ok and demo_rendered and mechanism_ok
    return ok, detail


def _slider_label(ctx: Context) -> str | None:
    tree = ctx.text("步骤")
    match = re.search(r'Text "(\d+) / (\d+)"', tree)
    return match.group(0) if match else None


def _drive_slider(ctx: Context, before: str | None) -> bool:
    """Move the demo's range input and require the step label to follow."""
    tree = ctx.text("步骤")
    match = re.search(r'\[(\d+)\] Slider "步骤"', tree)
    if not match:
        return False
    ok = False
    try:
        ctx.act([{"set_value": {"role": "Slider", "name": "步骤", "value": "2"}}])
        ok = ctx.wait_for(lambda: _slider_label(ctx) not in (None, before), timeout=10, interval=1.0)
    except CuaError as exc:
        print(f"   Slider set_value 被拒绝：{exc}", flush=True)
    if not ok:
        try:
            ctx.act([{"press_key": {"key": "Right"}}])
            ok = ctx.wait_for(lambda: _slider_label(ctx) not in (None, before), timeout=10, interval=1.0)
        except CuaError:
            ok = False
    return ok


def _open_knowledge_map(ctx: Context) -> tuple[bool, str]:
    """Open 导图 and prove the canvas renders nodes that respond to a click."""
    try:
        ctx.click("导图", role="Button")
    except CuaError as exc:
        return False, f"「导图」打不开：{exc}"
    visible = ctx.wait_for(
        lambda: "知识导图画布" in ctx.text("知识导图画布"), timeout=40, interval=1.0, what="知识导图画布"
    )
    if not visible:
        return False, "导图打开后没有读到「知识导图画布」"
    tree = ctx.text()
    node_titles = re.findall(r'aria-label|"([^"]*)，(?:打开|已|未|学习中)', tree)
    ctx.save("04c-knowledge-map.uia.txt", tree)
    zoomed = False
    try:
        ctx.click("放大导图", role="Button")
        zoomed = ctx.wait_for(lambda: "知识导图画布" in ctx.text("知识导图画布"), timeout=10, interval=1.0)
    except CuaError:
        zoomed = False
    try:
        ctx.click("关闭导图", role="Button")
    except CuaError:
        pass
    return True, f"画布可见={visible}，节点按钮含标题={bool(node_titles)}，放大可点={zoomed}"


def step5_practice(ctx: Context) -> tuple[bool, list[str]]:
    detail: list[str] = []
    # Everything this step is about to write gets a watermark first: step 6 has to
    # tell this run's facts apart from the ones earlier runs left in the same
    # package data root (launch_app cannot isolate it).
    before_rows = db_query(
        ctx.db_path,
        "select id, learning_unit_id, objective_version_id, state, due_at, review_count,"
        " last_review_at, created_at from fsrs_cards",
    )
    ctx.cards_before = {row["id"] for row in before_rows}
    ctx.card_rows_before = {row["id"]: dict(row) for row in before_rows}
    ctx.receipts_before = _rowid_watermark(ctx.db_path, "study_thread_receipts")
    ctx.attempts_before = _rowid_watermark(ctx.db_path, "answer_attempts")
    ctx.history_before = _rowid_watermark(ctx.db_path, "fsrs_review_history")
    ctx.click("2. 巩固测验", role="TabItem")
    time.sleep(2)
    log: list[str] = []
    for attempt in range(1, 4):
        if _pack_items(ctx.text()):
            break
        if "生成本节练习" in ctx.text():
            ctx.click("生成本节练习", role="Button")
        ctx.wait_for(
            lambda: bool(_pack_items(ctx.text())) or ("生成练习失败" in ctx.text("生成练习失败")),
            timeout=120,
            interval=3.0,
            what="题包",
        )
        tree = ctx.text()
        log.append(f"第 {attempt} 次生成：{'成功' if _pack_items(tree) else '失败（界面保留旧题并提示可重试）'}")
    ctx.save("05-practice-pack.uia.txt", ctx.text())
    detail += log
    if not _pack_items(ctx.text()):
        return False, detail + ["没有拿到题包"]

    # Which option is right is only known after submitting, so the pick rotates
    # (first / last / second). Two packs are allowed: one right and one wrong is
    # a sample of both branches, and a pack can be unlucky on every guess.
    pack_no = 0
    while pack_no < 2:
        pack_no += 1
        items = _pack_items(ctx.text())
        detail.append(f"第 {pack_no} 组：{len(items)} 题")
        picks = [0, -1, 1] if pack_no % 2 else [-1, 0, 1]
        for index, options in enumerate(items, start=1):
            if _have_both_verdicts(ctx):
                break
            if not options:
                continue
            choice = picks[(index - 1) % len(picks)]
            label = options[choice] if len(options) > 1 else options[0]
            if options[0] in {"正确", "错误"}:
                label = options[0] if choice == 0 else options[1]
            _answer(ctx, pack_no, index, label, detail)
        if _have_both_verdicts(ctx) or pack_no >= 2:
            break
        before = {label for group in _pack_items(ctx.text()) for label in group}
        if "换一组练习" not in ctx.text():
            break
        ctx.click("换一组练习", role="Button")
        ctx.wait_for(
            lambda: {
                label for group in _pack_items(ctx.text()) for label in group
            }
            != before,
            timeout=180,
            interval=3.0,
            what="新一组题包",
        )

    verdicts = {answer["verdict"] for answer in ctx.answers}
    ok = verdicts == {"correct", "wrong"}
    return ok, detail + [
        f"作答结果={[(a['pack'], a['index'], a['verdict']) for a in ctx.answers]}"
    ]


def _answer(ctx: Context, pack: int, index: int, label: str, detail: list[str]) -> None:
    ctx.click(label, role="Button")
    ctx.wait_for(
        lambda: any(
            marker in ctx.text("回答正确|参考答案|排入下次复查")
            for marker in ("回答正确", "参考答案：")
        ),
        timeout=60,
        what="作答回执",
    )
    time.sleep(1)
    receipt = ctx.text("回答正确|参考答案|排入下次复查")
    verdict = "correct" if ("回答正确" in receipt and "参考答案：" not in receipt) else "wrong"
    queued = "已按服务端回执排入下次复查。" in receipt
    ctx.answers.append(
        {"pack": pack, "index": index, "label": label, "verdict": verdict, "queued": queued}
    )
    detail.append(f"第 {pack} 组第 {index} 题选「{label}」→ {verdict}，复查回执={queued}")
    ctx.save(f"05-answer-{pack}-{index}.uia.txt", receipt)


def _pack_items(tree: str) -> list[list[str]]:
    """Option labels of each pack item, in order, read from the UIA list rows."""
    items: list[list[str]] = []
    current: list[str] | None = None
    for raw in tree.splitlines():
        line = raw.strip()
        if 'ListItem "' in line:
            current = []
            items.append(current)
            continue
        name = re.search(r'Button "([^"]+)"', line)
        if name and current is not None:
            label = name.group(1)
            if re.match(r"^[A-D][.．]", label) or label in {"正确", "错误"}:
                current.append(label)
    return [group for group in items if group]


def _have_both_verdicts(ctx: Context) -> bool:
    return {answer["verdict"] for answer in ctx.answers} == {"correct", "wrong"}


def _card_forms(card_id: str) -> tuple[str, ...]:
    """The card id as a UIA link can carry it.

    ``dueReviewPath`` percent-encodes the id (``release:unit-1`` becomes
    ``release%3Aunit-1``), and UIA reports the href it was given, so either form
    may show up in the tree. Both name the same card; matching only one of them
    would report a queued card as missing.
    """
    encoded = quote(card_id, safe="")
    return (card_id,) if encoded == card_id else (card_id, encoded)


def _tree_has(tree: str, card_id: str) -> bool:
    return any(form in tree for form in _card_forms(card_id))


def _queue_cards(tree: str) -> set[str]:
    """Card ids behind the 今日到期卡 links, decoded from their hrefs."""
    return {unquote(raw) for raw in re.findall(r"/review/due/([^\s\"'<>\\,)]+)", tree)}


def _parse_moment(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _practice_submissions(ctx: Context) -> list[dict]:
    """What the app stored for each pack item this run's step 5 submitted.

    ``study_thread_receipts.result_json`` is written in the answer's own
    transaction, and the ``cardId`` in it is
    ``release_projection_service.practice_card_id`` — the one card-identity rule
    (#577) — not an id this script spells. Only rows above step 5's watermark are
    read, so a frozen historical ``pack-card-*`` id cannot pass for this run's
    identity (that is what #590 fixed here).
    """
    if ctx.receipts_before is None:
        return []
    submissions: list[dict] = []
    for row in _rows_since(
        ctx.db_path,
        "study_thread_receipts",
        "command, idempotency_key, result_json, created_at",
        ctx.receipts_before,
    ):
        if row["command"] != "submit_practice_pack_item":
            continue
        try:
            payload = json.loads(row["result_json"])
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict):
            continue
        submissions.append(
            {
                "idempotency_key": row["idempotency_key"],
                "card_id": payload.get("cardId"),
                "unit_id": payload.get("unitId"),
                "question_id": payload.get("questionId"),
                "result": payload.get("result"),
                "observation_id": payload.get("observationId"),
            }
        )
    return submissions


def _pack_observations(ctx: Context, submissions: list[dict]) -> dict[str, dict]:
    """The learning observations this run's pack answers wrote, by dedupe key."""
    keys = [f"pack:{item['idempotency_key']}" for item in submissions]
    if not keys:
        return {}
    marks = ",".join("?" for _ in keys)
    rows = db_query(
        ctx.db_path,
        "select id, dedupe_key, resource_kind, resource_id"
        f" from learning_observations where dedupe_key in ({marks})",
        tuple(keys),
    )
    return {row["dedupe_key"]: dict(row) for row in rows}


def _release_attempts(ctx: Context, attempt_ids: list[str]) -> dict[str, dict]:
    if not attempt_ids:
        return {}
    marks = ",".join("?" for _ in attempt_ids)
    rows = db_query(
        ctx.db_path,
        "select attempt_id, card_id, counts_toward_daily_limit from release_review_attempts"
        f" where attempt_id in ({marks})",
        tuple(attempt_ids),
    )
    return {row["attempt_id"]: dict(row) for row in rows}


def _counted_reviews(ctx: Context, card_id: str, now: datetime) -> list[dict]:
    """This card's counted reviews since local midnight, oldest first.

    ``release_review_attempts`` is written by the *review* paths only
    (``_rate_answered_card`` and ``record_due_recall_in_connection``); a pack
    answer is learning and files nothing there, so it does not spend the day's
    review quota. A row with ``counts_toward_daily_limit = 1`` is what
    ``reviewed_release_targets_since`` counts, and that set is what keeps a target
    off the rest of today's queue (``_select_today_reviews``) and what
    ``review_card_eligible_in_connection`` re-checks before the next submission.
    """
    midnight = now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    rows = db_query(
        ctx.db_path,
        "select r.attempt_id, r.counts_toward_daily_limit, a.created_at, a.rowid as attempt_rowid"
        " from release_review_attempts r join answer_attempts a on a.id = r.attempt_id"
        " where r.card_id = ? and a.created_at >= ? order by a.rowid",
        (card_id, midnight.isoformat()),
    )
    return [dict(row) for row in rows]


def _counted_today(ctx: Context, card_id: str, now: datetime) -> list[dict]:
    return [row for row in _counted_reviews(ctx, card_id, now) if row["counts_toward_daily_limit"] == 1]


def _card_history(ctx: Context, card_id: str) -> list[dict]:
    """Every FSRS rating the card has committed, oldest first."""
    rows = db_query(
        ctx.db_path,
        "select id, rating, reviewed_at, attempt_id from fsrs_review_history"
        " where card_id = ? order by reviewed_at, id",
        (card_id,),
    )
    return [dict(row) for row in rows]


def _reviewed_today(ctx: Context, card_id: str, now: datetime) -> int:
    return len(_counted_today(ctx, card_id, now))


def _queue_verdict(ctx: Context, card_id: str, tree: str, now: datetime) -> tuple[bool, list[str]]:
    """今天这张卡该不该在今日到期卡上，按产品自己的两条规则读，不猜。

    1. 今日到期卡只放已经到期的卡（``due_at <= now``）；
    2. 同一个目标当天已经计过一次复习的（``release_review_attempts`` 里
       ``counts_toward_daily_limit=1``），服务端当天不再要求复查，会主动排除；
    3. 页上只有 5 条，按 due_at 排，排到第 5 条之后的卡不出现也不等于没排期。

    「答错题当场就要求复查」不是这个产品的行为：同日不再复查是每日额度规则，
    所以这一步的方向是双向的——出现在页上必须有出现的原因，不在页上也必须有不
    在的原因。
    """
    rows = db_query(ctx.db_path, "select due_at from fsrs_cards where id = ?", (card_id,))
    if not rows:
        return False, [f"{card_id} 不在 fsrs_cards 里，队列判据不成立"]
    due = _parse_moment(rows[0]["due_at"])
    queued = _queue_cards(tree)
    in_queue = _tree_has(tree, card_id) or card_id in queued
    page_capped = len(queued) >= 5
    reviewed_today = _reviewed_today(ctx, card_id, now)
    notes = [
        f"今日到期卡链接={sorted(queued)}（一页 5 条，按 due_at 排）；这张卡在页上={in_queue}；页已满={page_capped}",
        f"due_at={'空' if due is None else due.isoformat()}（现在 {now.isoformat()}）；今天已计过复习={reviewed_today}",
    ]
    due_now = due is not None and due <= now
    if due_now:
        if reviewed_today >= 1 and in_queue:
            notes.append(
                f"FAIL: 这张卡今天已经计过 {reviewed_today} 次复习，服务端本该把它排除在今日队列外，却出现在页上"
            )
            return False, notes
        if reviewed_today == 0 and not in_queue and not page_capped:
            notes.append("FAIL: 卡已到期、今天还没计过复习，却不在今日到期卡上（也不是页满导致的）")
            return False, notes
        if reviewed_today >= 1:
            notes.append(
                f"卡已到期，但今天已计过 {reviewed_today} 次复习，服务端当天不再要求复查（每日额度规则）"
            )
        return True, notes
    if in_queue:
        notes.append("FAIL: 卡还没到期，却出现在今日到期卡上")
        return False, notes
    notes.append("卡还没到期，不在今日到期卡上是对的")
    return True, notes


def step6_review_queue(ctx: Context) -> tuple[bool, list[str]]:
    """一正一误都落在同一张卡上，各自的可见后果分开核对。

    The retired expectation was one card per item: the wrong item got its own
    ``pack-card-<pack>-q-<n>`` card and the check compared "the wrong card is
    queued" with "the right card is not". #577 gave the pack the unit's single
    card (``release_projection_service.practice_card_id``), so there is one card
    and the comparison moves to what each answer left on it. Every fact below is
    read from what the app wrote — the submission receipt, ``fsrs_cards``,
    ``fsrs_review_history``, ``release_review_attempts`` and
    ``learning_observations`` — never from an id this script spells.

    答错题写 observation（`practice` / questionId），答对题什么也不写；两者都不写
    `release_review_attempts`，因为题包作答是学习而不是复查，不占当天的复查额度。
    """
    detail: list[str] = []
    if ctx.receipts_before is None:
        return False, ["FAIL: 第 5 步没有留下作答前的快照（回执、作答、复习历史的水位），无法把本次写入与历史数据分开"]
    if not _have_both_verdicts(ctx):
        return False, ["FAIL: 本次界面作答不是「一正一误」，无法比较两种作答的后果"]

    submissions = _practice_submissions(ctx)
    if not submissions:
        return False, ["FAIL: 本次没有读到任何题包作答回执（study_thread_receipts），卡片身份无从核对"]
    detail.append(
        "本次作答回执="
        + str(
            [
                (item["question_id"], item["result"], item["card_id"])
                for item in submissions
            ]
        )[:400]
    )

    card_ids = {item["card_id"] for item in submissions if item["card_id"]}
    unit_ids = {item["unit_id"] for item in submissions if item["unit_id"]}
    if not card_ids or not unit_ids:
        return False, detail + ["FAIL: 作答回执没有同时报出 cardId 与 unitId，卡片身份无从核对"]
    if len(card_ids) != 1 or len(unit_ids) != 1:
        return False, detail + [
            f"回执报出的卡={sorted(card_ids)}、单元={sorted(unit_ids)}",
            "FAIL: 新模型下同一单元的多道题包题共用一张卡（#577），这里却分成了多张",
        ]
    card_id = next(iter(card_ids))
    unit_id = next(iter(unit_ids))

    rows = db_query(
        ctx.db_path,
        "select id, learning_unit_id, objective_version_id, state, due_at, review_count,"
        " last_review_at, created_at from fsrs_cards where id = ?",
        (card_id,),
    )
    if not rows:
        return False, detail + [f"FAIL: 回执报出的卡 {card_id} 不在 fsrs_cards 里，这一步的判据不成立"]
    card = dict(rows[0])
    before = ctx.card_rows_before.get(card_id)

    all_ids = {row["id"] for row in db_query(ctx.db_path, "select id from fsrs_cards")}
    fresh_ids = sorted(all_ids - ctx.cards_before)
    per_item_cards = [other for other in fresh_ids if other != card_id]
    ctx.practice_cards = [card_id]
    detail += [
        f"这张卡={card}",
        f"本次新建 fsrs_cards={fresh_ids}（按题另建的卡={per_item_cards}）",
        f"作答前的卡={before}",
    ]

    now = datetime.now(timezone.utc)
    if card["learning_unit_id"] != unit_id:
        return False, detail + [
            f"FAIL: 卡归属的单元={card['learning_unit_id']}，回执报的单元={unit_id}：卡与作答对不上"
        ]
    if per_item_cards:
        return False, detail + ["FAIL: 题包按题另建了卡，一张卡的模型没有成立"]

    attempts = _rows_since(
        ctx.db_path,
        "answer_attempts",
        "id, question_id, result, created_at",
        ctx.attempts_before or 0,
    )
    attempt_of: dict[str, dict] = {}
    for attempt in attempts:
        attempt_of[attempt["question_id"]] = attempt
    attempts_of_run = [attempt["id"] for attempt in attempts]
    filed = _release_attempts(ctx, attempts_of_run)
    observations = _pack_observations(ctx, submissions)
    history = _rows_since(
        ctx.db_path,
        "fsrs_review_history",
        "card_id, rating, reviewed_at, attempt_id",
        ctx.history_before or 0,
    )
    on_card = [row for row in history if row["card_id"] == card_id]
    elsewhere = sorted({row["card_id"] for row in history} - {card_id})

    # 每一条作答自己的可见后果，逐条读，不按“同一张卡所以都一样”糊过去。
    problems: list[str] = []
    wrong_items = [item for item in submissions if item["result"] == "wrong"]
    right_items = [item for item in submissions if item["result"] == "correct"]
    wrong_attempts: set[str] = set()
    for item in submissions:
        attempt = attempt_of.get(item["question_id"])
        if attempt is None:
            problems.append(f"题 {item['question_id']} 在本次作答里找不到 attempt 行")
            continue
        observation = observations.get(f"pack:{item['idempotency_key']}")
        filed_row = filed.get(attempt["id"])
        ratings = [row for row in on_card if row["attempt_id"] == attempt["id"]]
        # 题包作答是学习，不是复查：两个路径都不写 release_review_attempts，
        # 所以它不占今天的复查额度，那张卡当天仍在今日到期卡上（见 _counted_reviews）。
        if filed_row is not None:
            problems.append(
                f"题 {item['question_id']} 在 release_review_attempts 里留了行："
                "题包作答是学习，不该占用当天的复查额度"
            )
        if item["result"] == "wrong":
            wrong_attempts.add(attempt["id"])
            if observation is None:
                problems.append(f"答错的题 {item['question_id']} 没有 learning_observations 行")
            elif observation["resource_kind"] != "practice" or observation["resource_id"] != item["question_id"]:
                problems.append(
                    f"答错的题 {item['question_id']} 的观察记在"
                    f" {observation['resource_kind']}/{observation['resource_id']} 上，不是这道题"
                )
            elif item["observation_id"] and item["observation_id"] != observation["id"]:
                problems.append(
                    f"答错的题 {item['question_id']} 回执报的观察 {item['observation_id']}"
                    f" 与库里的 {observation['id']} 不是同一条"
                )
        elif item["result"] == "correct":
            # 题包里答对不排期：不写观察、不写 release_review_attempt、不推进卡。
            if observation is not None:
                problems.append(f"答对的题 {item['question_id']} 写了 learning_observations，答对不该写")
            if ratings:
                problems.append(f"答对的题 {item['question_id']} 推进了卡：rating={[r['rating'] for r in ratings]}")
        else:
            problems.append(f"题 {item['question_id']} 的判定是 {item['result']!r}，既不是 correct 也不是 wrong")

    if not wrong_items or not right_items:
        problems.append(f"本次没有「一正一误」（答错 {len(wrong_items)} 题，答对 {len(right_items)} 题）")

    # 卡上的推进只能来自本次答错的作答，且每推进一次必有一条复习历史。
    rc_before = int(before["review_count"]) if before else 0
    delta = int(card["review_count"]) - rc_before
    foreign = sorted({row["attempt_id"] for row in on_card} - wrong_attempts)
    ratings = [int(row["rating"]) for row in on_card]
    if elsewhere:
        problems.append(f"本次复习历史落在了别的卡上={elsewhere}")
    if delta != len(on_card):
        problems.append(f"review_count 增加 {delta}，但本次这张卡新增复习历史 {len(on_card)} 行，两者对不上")
    if foreign:
        problems.append(f"这张卡的新复习历史来自本次答错的作答之外：{foreign}")
    if any(rating not in (1, 2, 3) for rating in ratings):
        problems.append(f"题包推进的评级出现了 4（Easy）：{ratings}")

    due = _parse_moment(card["due_at"])
    due_note = "due_at 为空" if due is None else f"due_at={due.isoformat()}（现在 {now.isoformat()}）"
    if card["state"] != "review" or due is None:
        problems.append(f"这张卡没有进入复习状态：state={card['state']}，{due_note}")
    elif ratings and ratings[-1] == 1 and due > now:
        problems.append(f"最后一次评级是 1（Again），卡却不是立即到期：{due_note}")
    elif ratings and ratings[-1] in (2, 3) and due <= now:
        problems.append(f"最后一次评级是 {ratings[-1]}，卡却立即到期：{due_note}")

    ctx.click("开始新学习", role="Hyperlink")
    # The queue rows are links, so a projection on the section heading would
    # filter them out. Read the whole window and wait for the queue to settle.
    ctx.wait_for(
        lambda: "/review/due/" in (ctx.text() or "") or "复查" in (ctx.text() or ""),
        timeout=45,
        interval=2.0,
        what="今日复习区",
    )
    tree = ctx.text() or ""
    ctx.save("06-review-queue.uia.txt", tree)
    queue_ok, queue_notes = _queue_verdict(ctx, card_id, tree, now)
    if not queue_ok:
        problems += [line.removeprefix("FAIL: ") for line in queue_notes if line.startswith("FAIL")]

    detail += [
        f"卡的状态：state={card['state']}，{due_note}，review_count {rc_before}→{card['review_count']}，本次新增评级={ratings}",
        f"答错的作答={[item['question_id'] for item in wrong_items]}（只写 observation，不占复查额度）",
        f"答对的作答不排期={[item['question_id'] for item in right_items]}（无观察、无评级）",
        *queue_notes,
        f"learning_observations={sorted(observations)}",
    ]
    if not on_card:
        detail.append(
            "注意：本次没有推进这张卡（三分钟窗口内复用同一张卡已有的计划，卡上的 due_at 来自上次）"
        )
    if problems:
        return False, detail + [f"FAIL: {problem}" for problem in problems]
    return True, detail


def step7_close(ctx: Context) -> tuple[bool, list[str]]:
    detail: list[str] = []
    assert ctx.pid is not None
    webview_before = webview_pids()
    detail.append(f"关闭前 WebView2 进程={sorted(webview_before)}")
    # A native dialog is modal for the app window: the app's own close control
    # would be swallowed, so leave nothing open first.
    _dismiss_dialogs(ctx)
    if "关闭弹窗" in ctx.text():
        ctx.click("关闭弹窗", role="Button")
        time.sleep(1)
    ctx.click("关闭", role="Button")
    gone = ctx.wait_for(lambda: not process_alive(ctx.pid), timeout=40, what="主进程退出")
    leftover: set[int] = set()
    if gone:
        ctx.wait_for(lambda: not (webview_pids() & webview_before), timeout=30, what="WebView2 退出")
        leftover = webview_pids() & webview_before
    ok = gone and not leftover
    detail += [f"主进程退出={gone}", f"残留 WebView2 进程={sorted(leftover)}"]
    return ok, detail


# --------------------------------------------------------------------------
# #442 — 跨重启继续学：错题真的入队，回来还能接着做
# --------------------------------------------------------------------------


def _card_rows(ctx: Context, card_ids: list[str]) -> list[dict]:
    if not card_ids:
        return []
    marks = ",".join("?" for _ in card_ids)
    rows = db_query(
        ctx.db_path,
        f"select id, due_at, review_count, state from fsrs_cards where id in ({marks}) order by id",
        tuple(sorted(card_ids)),
    )
    return [dict(row) for row in rows]


def _count(ctx: Context, sql: str) -> int:
    return int(db_query(ctx.db_path, sql)[0]["c"])


def step8_restart_keeps_the_card(ctx: Context) -> tuple[bool, list[str]]:
    """A: 答错的题留下的是这张卡 —— 用应用自己的控件退出再打开，卡还在、时间没变。"""
    detail: list[str] = []
    if not ctx.practice_cards:
        return False, ["第 6 步没有记下这张卡（题包作答落的那张），无法验证跨重启"]
    before = _card_rows(ctx, ctx.practice_cards)
    ctx.save("08-before-restart.cards.json", json.dumps(before, ensure_ascii=False, indent=2))
    detail.append(f"关闭前的卡={before}")

    if ctx.pid is not None and process_alive(ctx.pid):
        closed, closed_detail = step7_close(ctx)
        detail += [f"关闭：{line}" for line in closed_detail]
        if not closed:
            return False, detail + ["没能用应用自己的控件关闭，后面的重开不算数"]
    else:
        detail.append("第 7 步已经用应用自己的控件关掉，直接重开")
        ctx.pid = None

    ok, launch_detail = _launch(ctx)
    detail += [f"重开：{line}" for line in launch_detail]
    if not ok:
        return False, detail
    ctx.save("08-after-restart.window.uia.txt", ctx.text())

    ctx.click("开始新学习", role="Hyperlink")
    ctx.wait_for(
        lambda: "/review/due/" in (ctx.text() or "") or "复查" in (ctx.text() or ""),
        timeout=45,
        interval=3.0,
        what="重开后的今日复习区",
    )
    tree = ctx.text() or ""
    ctx.save("08-after-restart.today.uia.txt", tree)
    after = _card_rows(ctx, ctx.practice_cards)
    ctx.save("08-after-restart.cards.json", json.dumps(after, ensure_ascii=False, indent=2))
    # 「还在」指卡行与计划没变；「要不要今天复查」是每日额度规则，由
    # ``_queue_verdict`` 双向判定，不把「页上看不见」当成卡丢了。
    same = before == after and bool(after)
    queue_ok, queue_notes = (
        _queue_verdict(ctx, after[0]["id"], tree, datetime.now(UTC)) if after else (False, ["重开后的卡没读到"])
    )
    detail += [
        f"重开后 pid={ctx.pid} window={ctx.window_id}",
        f"重开后的卡={after}",
        f"due_at / review_count 一字未变={before == after}",
        *queue_notes,
    ]
    return same and queue_ok, detail


def _click_review_link(ctx: Context, card_id: str) -> tuple[bool, str]:
    """Click the one review link whose href is this card.

    The links carry the unit title as their name, so several rows share a name
    from earlier runs; the href is the only unique part, and ``nth`` is how a
    name target is disambiguated. A card id can appear raw or percent-encoded
    in that href, so both forms are matched (see ``_card_forms``).
    """
    forms = _card_forms(card_id)
    lines = (ctx.text() or "").splitlines()
    name: str | None = None
    for line in lines:
        if "Hyperlink " in line and any(form in line for form in forms):
            match = re.search(r'Hyperlink "([^"]*)"', line)
            name = match.group(1) if match else None
            break
    if name is None:
        return False, "今日到期卡里没有这张卡的复查链接"
    nth = 0
    for line in lines:
        if f'Hyperlink "{name}"' not in line:
            continue
        if any(form in line for form in forms):
            break
        nth += 1
    ctx.click(name, role="Hyperlink", nth=nth)
    return True, f"点了复查链接「{name}」第 {nth} 个"


def _review_page_ready(ctx: Context) -> bool:
    tree = ctx.text() or ""
    return "/review/due/" in tree or "回到这个线程" in tree or "下次复查" in tree


def step9_review_once_today(ctx: Context) -> tuple[bool, list[str]]:
    """B: 回来还能接着做 —— 从今日到期卡进复查页，一次提交落在这张卡上。

    #590 之后这一步的口径是「同日只复查一次」，两半都在本次运行里可测：

    * 题包作答是学习，不写 ``release_review_attempts``，所以那张卡当天仍然出现在今日
      到期卡上（第 6 步已断言），复查入口就是产品自己的那条链接；
    * 提交复查会写一条 ``release_review_attempts``；一旦它计入
      （``counts_toward_daily_limit=1``），``_select_today_reviews`` 与
      ``review_card_eligible_in_connection`` 当天不再派这张卡 —— 这一半由第 10 步在
      重启后断言。跨日复查（第二天再要求这张卡）不在单次运行内，是这条 lane 的缺口；
    * 三分钟窗口内重复作答不推进计划（``_starts_scope_window``）。这时断言的另一半是
      「没推进 ⇒ 没计入 ⇒ 卡仍在队列里」，两种分支都从应用写下的行读，不把窗口当通过，
      也不把窗口当失败。
    """
    detail: list[str] = []
    if not ctx.practice_cards:
        return False, ["FAIL: 第 6 步没有记下这张卡，无法验证回来还能接着做"]
    if ctx.attempts_before is None:
        return False, ["FAIL: 第 5 步没有留下作答水位，无法把本次复查与更早的作答分开"]
    card = ctx.practice_cards[0]
    now = datetime.now(timezone.utc)
    before = _card_rows(ctx, [card])
    if not before:
        return False, [f"FAIL: {card} 不在 fsrs_cards 里，复查无从进入"]
    history_before = _card_history(ctx, card)
    counted_before = _counted_today(ctx, card, now)
    threads_before = _count(ctx, "select count(*) c from study_threads")
    attempts_before = _count(ctx, "select count(*) c from answer_attempts")
    detail += [
        f"进入前：卡={before}，历史 {len(history_before)} 行，今天已计过复习 {len(counted_before)} 次，"
        f"threads={threads_before} answer_attempts={attempts_before}",
        "题包作答不占复查额度，所以这张卡今天仍应在队列里（第 6 步已核对过队列）",
    ]

    clicked, note = _click_review_link(ctx, card)
    detail.append(note)
    if not clicked:
        queued = _queue_cards(ctx.text() or "")
        return False, detail + [
            f"FAIL: 今日到期卡没有给出这张卡的复查入口（页上链接={sorted(queued)}，"
            f"due_at={dict(before[0]).get('due_at')}，今天已计过复习={len(counted_before)} 次）；"
            "题包作答不占额度，同日应有一条入口，缺了就是产品侧的问题"
        ]

    entered = ctx.wait_for(lambda: _review_page_ready(ctx), timeout=45, interval=2.0, what="复查页")
    ctx.save("09-review-page.uia.txt", ctx.text())
    detail.append(f"进入复查页={entered}")
    if not entered:
        return False, detail + ["FAIL: 点了复查链接但没进到复查页"]

    # 原来的作答记录：复查页要能看到上次答的是什么、对不对。
    tree = ctx.text() or ""
    shows_previous = any(
        marker in tree for marker in ("上次作答", "你的作答", "上次回答", "回答错误", "参考答案")
    )
    detail.append(f"页面上能看到原来的作答记录={shows_previous}")

    items = _pack_items(ctx.text())
    if not items:
        # 这张卡没有可直接作答的原题：产品给的路径是「生成换境题」，跟着它走，
        # 不是把「没有题」当成通过。
        ctx.save("09-before-variant.uia.txt", ctx.text())
        if "生成换境题" in ctx.text("生成换境题"):
            detail.append("复查页没有原题，按产品给的路径点「生成换境题」")
            ctx.click("生成换境题", role="Button")
            ctx.wait_for(
                lambda: bool(_pack_items(ctx.text())),
                timeout=240,
                interval=3.0,
                what="换境题",
            )
            items = _pack_items(ctx.text())
            ctx.save("09-variant.uia.txt", ctx.text())
    if not items:
        ctx.save("09-no-question.uia.txt", ctx.text())
        return False, detail + ["FAIL: 复查页上没有可作答的题，也没有「生成换境题」"]
    _answer(ctx, 99, 1, items[0][0], detail)

    after = _card_rows(ctx, [card])
    history_after = _card_history(ctx, card)
    counted_after = _counted_today(ctx, card, now)
    threads_after = _count(ctx, "select count(*) c from study_threads")
    attempts_after = _count(ctx, "select count(*) c from answer_attempts")
    run_attempts = _rows_since(
        ctx.db_path, "answer_attempts", "id, question_id, result, created_at", ctx.attempts_before
    )
    filed = _release_attempts(ctx, [row["id"] for row in run_attempts])
    latest = run_attempts[-1] if run_attempts else None
    filed_row = filed.get(latest["id"]) if latest else None

    new_history = history_after[len(history_before):]
    advanced = len(history_after) > len(history_before)
    depth = int(after[0]["review_count"]) - int(before[0]["review_count"]) if after else 0
    in_run_counted = [
        row for row in counted_after if row["attempt_rowid"] > (ctx.attempts_before or 0)
    ]
    detail += [
        f"作答后：卡={after}，历史 {len(history_after)} 行（本次新增 {len(new_history)} 行 {[r['rating'] for r in new_history]}）",
        f"本次复查的 release_review_attempts 行={filed_row}",
        f"threads {threads_before}→{threads_after}，answer_attempts {attempts_before}→{attempts_after}",
        f"今天这张卡的 counted 复习={len(counted_after)}（本次运行写入 {len(in_run_counted)} 条）",
    ]

    problems: list[str] = []
    if not shows_previous:
        problems.append("复查页上看不到原来的作答记录")
    if attempts_after != attempts_before + 1:
        problems.append(f"这次复查没有恰好新增一条作答：{attempts_before}→{attempts_after}")
    if threads_after != threads_before:
        problems.append(f"这次复查多建了线程：{threads_before}→{threads_after}")
    if filed_row is None:
        problems.append("这次复查没有写 release_review_attempts（复查的作答要挂在卡上）")
    elif filed_row["card_id"] != card:
        problems.append(f"这次复查挂在 {filed_row['card_id']} 上，不是这张卡")
    flagged = bool(filed_row and filed_row["counts_toward_daily_limit"] == 1)
    # 计入 ⇔ 推进 ⇔ 多一条复习历史 ⇔ review_count 加一，四个信号必须同向。
    for label, sign in (
        ("计入当天复查额度", flagged),
        ("推进了计划（新复习历史）", advanced),
        ("review_count 加一", depth == 1),
        ("占用了今天的复查计数", bool(in_run_counted)),
    ):
        if sign != flagged:
            problems.append(f"「计入额度 / 推进」不一致：{label}={sign}，counted={flagged}")
    if flagged and len(in_run_counted) > 1:
        problems.append(f"本次运行给这张卡写了 {len(in_run_counted)} 条 counted 复查，同日只应有一条")
    due_after = _parse_moment(after[0]["due_at"]) if after else None
    if new_history and due_after is not None:
        rating = int(new_history[-1]["rating"])
        if rating == 1 and due_after > now:
            problems.append(f"复查评级是 1（Again），卡却不是立即到期：due_at={due_after.isoformat()}")
        elif rating in (2, 3) and due_after <= now:
            problems.append(f"复查评级是 {rating}，卡却立即到期：due_at={due_after.isoformat()}")
    if not advanced:
        detail.append(
            "注意：这次复查落在三分钟窗口内，按产品规则不推进计划（不加历史行、不占额度，"
            "卡仍在队列里）；第 10 步断言的就是这一种同日边界"
        )

    ctx.continuation = {
        "card": card,
        "due_at": after[0]["due_at"] if after else None,
        "review_count": after[0]["review_count"] if after else None,
        "history": len(history_after),
        "counted": len(counted_after),
        "advanced": advanced,
        "threads": threads_after,
        "attempts": attempts_after,
    }
    if problems:
        return False, detail + [f"FAIL: {problem}" for problem in problems]
    return True, detail


def step10_restart_does_not_duplicate(ctx: Context) -> tuple[bool, list[str]]:
    """同日的「不重复推进」：再退出重开，卡只按那一次推进，没有第二条 counted 复查。

    #590 把这一步从「跨重启不产生重复线程」改成同日可测的形式：本次运行对这张卡只写了
    一条 counted 复查（第 9 步），重启后 ``fsrs_cards`` 的 ``review_count`` / ``due_at``、
    复习历史行数、当天 counted 行数都不许再长；队列也不再派这张卡（计过就不派，
    ``_select_today_reviews`` + 写守卫共用同一条规则）。
    """
    detail: list[str] = []
    if not ctx.continuation:
        return False, ["FAIL: 第 9 步没有留下复查后的状态，无法验证同日不重复推进"]
    card = ctx.continuation["card"]
    now = datetime.now(timezone.utc)
    before = _card_rows(ctx, [card])
    history_before = _card_history(ctx, card)
    counted_before = _counted_today(ctx, card, now)
    threads_before = _count(ctx, "select count(*) c from study_threads")
    attempts_before = _count(ctx, "select count(*) c from answer_attempts")
    detail.append(
        f"关闭前：卡={before}，历史 {len(history_before)} 行，今天 counted 复习 {len(counted_before)} 条，"
        f"threads={threads_before} answer_attempts={attempts_before}"
    )

    closed, closed_detail = step7_close(ctx)
    detail += [f"关闭：{line}" for line in closed_detail]
    if not closed:
        return False, detail + ["FAIL: 没能用应用自己的控件关闭"]
    ok, launch_detail = _launch(ctx)
    detail += [f"重开：{line}" for line in launch_detail]
    if not ok:
        return False, detail + ["FAIL: 重开失败"]

    ctx.click("开始新学习", role="Hyperlink")
    ctx.wait_for(
        lambda: "/review/due/" in (ctx.text() or "") or "复查" in (ctx.text() or ""),
        timeout=45,
        interval=3.0,
        what="重开后的今日复习区",
    )
    tree = ctx.text() or ""
    ctx.save("10-after-second-restart.today.uia.txt", tree)
    after = _card_rows(ctx, [card])
    history_after = _card_history(ctx, card)
    counted_after = _counted_today(ctx, card, now)
    threads_after = _count(ctx, "select count(*) c from study_threads")
    attempts_after = _count(ctx, "select count(*) c from answer_attempts")
    queue_ok, queue_notes = _queue_verdict(ctx, card, tree, now)
    detail += [
        f"重开后：卡={after}，历史 {len(history_after)} 行，今天 counted 复习 {len(counted_after)} 条，"
        f"threads={threads_after} answer_attempts={attempts_after}",
        f"卡没有变={before == after}；历史没有多={len(history_after) == len(history_before)}；"
        f"counted 没有多={len(counted_after) == len(counted_before)}；"
        f"线程没有多={threads_after == threads_before}；作答没有多={attempts_after == attempts_before}",
        *queue_notes,
    ]
    problems: list[str] = []
    if not after:
        problems.append("重开后在库里读不到这张卡")
    elif before != after:
        problems.append(f"重开后卡变了：{before} → {after}")
    if len(history_after) != len(history_before):
        problems.append(f"重开后的复习历史行数变了：{len(history_before)} → {len(history_after)}")
    if len(counted_after) != len(counted_before):
        problems.append(f"重开后今天的 counted 复查多了：{len(counted_before)} → {len(counted_after)}")
    if threads_after != threads_before:
        problems.append(f"重开后线程数变了：{threads_before} → {threads_after}")
    if attempts_after != attempts_before:
        problems.append(f"重开后作答数变了：{attempts_before} → {attempts_after}")
    if not queue_ok:
        problems += [line.removeprefix("FAIL: ") for line in queue_notes if line.startswith("FAIL")]
    if problems:
        return False, detail + [f"FAIL: {problem}" for problem in problems]
    return True, detail


STEPS = [
    ("1", "启动便携包并核对窗口", step1_launch, ()),
    ("2", "配置并启用服务商", step2_provider, ("1",)),
    ("3", "导入 md：单元数与标题", step3_import, ("1",)),
    ("4", "讲解 + 演示 + 延迟", step4_model, ("3",)),
    ("5", "练习题包：一正一误", step5_practice, ("4",)),
    ("6", "复习队列：答错的排队", step6_review_queue, ("5",)),
    ("7", "用应用自己的关闭控件退出", step7_close, ()),
    ("8", "跨重启：答错题的那张卡还在、计划没变（关闭再打开）", step8_restart_keeps_the_card, ("6", "7")),
    ("9", "同日只复查一次：从今日到期卡进复查页，一次提交落在这张卡上", step9_review_once_today, ("8",)),
    ("10", "再退出重开：同日不重复推进（卡、复习历史、counted 复查都不许多）", step10_restart_does_not_duplicate, ("9",)),
]


# --------------------------------------------------------------------------
# preflight + main
# --------------------------------------------------------------------------


def preflight(args: argparse.Namespace) -> Context:
    ctx = Context(args)
    print("== 这次运行会写到的位置（launch_app 没有 env 参数，无法隔离）", flush=True)
    print(f"  ① 便携包数据根  {ctx.data_root}", flush=True)
    print(f"  ② 真实 ~/.zhifan  (config.json / secrets.json / agent-providers / window-state.json)", flush=True)
    print("  ③ %LOCALAPPDATA%\\com.zhifan.desktop  (WebView 配置、诊断日志)", flush=True)
    if not args.confirm_data_dir:
        raise SystemExit("BLOCKED: 需要 --confirm-data-dir 才会写上面这些位置")
    if not (ctx.package / "zhifan-desktop.exe").exists():
        raise SystemExit(f"BLOCKED: {ctx.package} 里没有 zhifan-desktop.exe")
    if not args.api_key:
        raise SystemExit("BLOCKED: 需要 --api-key（真实服务商密钥）")

    leftovers = [w for w in ctx.cua.windows() if (w.get("app_name") or "").lower().endswith("zhifan-desktop.exe")]
    if leftovers:
        only = ",".join(getattr(args, "selection", []))
        if only and "1" not in getattr(args, "selection", []):
            # Re-running one step is exactly the case where the app should stay
            # open: adopt the window that is already there.
            adopter = next(w for w in leftovers if not w.get("minimized"))
            ctx.pid = adopter["pid"]
            ctx.window_id = adopter["window_id"]
            print(f"== 复用正在运行的窗口 pid={ctx.pid}（--only {only}）", flush=True)
        else:
            if not getattr(args, "close_existing", False):
                raise SystemExit(
                    "BLOCKED: 已有知返窗口在运行（pid "
                    + ", ".join(str(w.get("pid")) for w in leftovers)
                    + "）；加 --close-existing 自动关掉，或手动关，否则量的是上一轮的状态"
                )
            # A run that failed mid-way leaves the app open, and re-running by hand
            # then means killing it every time. `--close-existing` does it here.
            for window in leftovers:
                pid = window.get("pid")
                print(f"== --close-existing：结束上一轮的 pid={pid}", flush=True)
                _pwsh(
                    "Get-Process | Where-Object { $_.ProcessName -like '*zhifan*' } "
                    "| Stop-Process -Force; 'closed'"
                )
                break
    ctx.evidence.mkdir(parents=True, exist_ok=True)
    print(f"== 证据目录 {ctx.evidence}", flush=True)
    print(f"== 密钥 {mask(args.api_key)}（只在 UIA 赋值那一刻出现，不写进任何文件）", flush=True)
    print("== 输入策略：先用 UIA ValuePattern（后台）；只有 Tauri 拒绝后台输入的控件才借前台，"
          "借的秒数记在结尾", flush=True)
    return ctx


def _left_usable_state(ctx: Context, number: str) -> bool:
    """A step may fail yet still leave the state its successor needs."""
    if number == "1":
        return ctx.pid is not None and ctx.window_id is not None
    if number == "2":
        return "当前默认" in ctx.text("当前默认")
    if number == "3":
        return ctx.material_stem is not None
    if number == "4":
        return ctx.thread_url is not None
    if number == "5":
        return bool(ctx.answers)
    return False


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="知返 Windows 便携包：10 步真实桌面验收（UIA，不看像素；8-10 步验跨重启继续学）")
    parser.add_argument("--package", required=True, help="便携包目录（含 zhifan-desktop.exe）")
    parser.add_argument("--api-key", required=True, help="真实服务商密钥（不打印、不落盘）")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument(
        "--provider-name",
        default=PROVIDER_NAME,
        help="服务商显示名（失败注入时换一个名字，就不会覆盖已配置好的那一条）",
    )
    parser.add_argument("--confirm-data-dir", action="store_true", help="确认会写真实数据目录")
    parser.add_argument(
        "--steps",
        default=None,
        help="只跑这些步骤，逗号分隔（例如 1,2,3）；不给就是 1-7 全跑。不做未列出的前置步骤",
    )
    parser.add_argument("--only", default=None, help="--steps 的单步简写")
    parser.add_argument("--keep-open", action="store_true", help="跑完不关窗口（调试用）")
    parser.add_argument(
        "--close-existing",
        action="store_true",
        help="开跑前关掉上一轮残留的知返窗口（失败重现时不用手动 kill）",
    )
    parser.add_argument(
        "--evidence-dir",
        default=None,
        help="证据根目录；默认 <repo>/.logs/verify-desktop-cua（每次运行再建一个 run 子目录）",
    )
    args = parser.parse_args(argv)

    selection = [part.strip() for part in (args.steps or args.only or "").split(",") if part.strip()]
    args.selection = selection
    ctx = preflight(args)
    results: list[StepResult] = []
    started = time.monotonic()
    failed: list[StepResult] = []

    for number, title, run, needs in STEPS:
        if args.selection and number not in args.selection:
            continue
        print(f"\n== 步骤 {number}：{title}", flush=True)
        blocked = [need for need in needs if not ctx.gate.get(need, False)]
        if blocked and not args.selection:
            ok, detail = False, [
                f"前置步骤 {'、'.join(blocked)} 没有留下可继续的状态（见该步的 FAIL 明细）"
            ]
            seconds = 0.0
            for line in detail:
                print(f"   {line}", flush=True)
            print(f"   FAIL  step {number}  {seconds:.1f}s", flush=True)
            result = StepResult(number, title, ok, seconds, detail)
            results.append(result)
            failed.append(result)
            continue
        mark = time.monotonic()
        try:
            ok, detail = run(ctx)
        except CuaError as exc:
            ok, detail = False, [f"驱动层错误：{exc}"]
        except Exception as exc:  # noqa: BLE001 - a step failure must not lose the run
            ok, detail = False, [f"{type(exc).__name__}: {exc}"]
        seconds = time.monotonic() - mark
        for line in detail:
            print(f"   {line}", flush=True)
        print(f"   {'PASS' if ok else 'FAIL'}  step {number}  {seconds:.1f}s", flush=True)
        ctx.gate[number] = ok or _left_usable_state(ctx, number)
        result = StepResult(number, title, ok, seconds, detail)
        results.append(result)
        if not ok:
            failed.append(result)
            if number == "7" and not args.keep_open:
                pass
    total = time.monotonic() - started

    print("\n== 汇总", flush=True)
    for result in results:
        print(f"   step {result.number}  {'PASS' if result.ok else 'FAIL'}  {result.seconds:6.1f}s  {result.title}", flush=True)
    print(f"   总耗时 {total:.1f}s", flush=True)
    print(
        "   前台占用："
        + (f"{ctx.foreground_seconds:.1f}s（{'; '.join(ctx.foreground_notes)}）" if ctx.foreground_seconds else "0s（全程后台）"),
        flush=True,
    )
    if ctx.latency_seconds is not None:
        print(f"   「要讲解」→ 演示上屏延迟 {ctx.latency_seconds:.1f}s", flush=True)
    if ctx.background_steps:
        print("   后台完成的关键动作：" + "；".join(ctx.background_steps), flush=True)

    # Close in every outcome: a failed run must not leave the app on someone's desktop.
    if not args.selection and ctx.pid is not None and process_alive(ctx.pid) and not args.keep_open:
        try:
            step7_close(ctx)
        except Exception:  # noqa: BLE001 - best effort
            pass

    (ctx.evidence / "summary.json").write_text(
        json.dumps(
            {
                "package": str(ctx.package),
                "steps": [
                    {"step": r.number, "title": r.title, "ok": r.ok, "seconds": round(r.seconds, 2)}
                    for r in results
                ],
                "total_seconds": round(total, 2),
                "explain_latency_seconds": ctx.latency_seconds,
                "foreground_seconds": round(ctx.foreground_seconds, 2),
                "answers": ctx.answers,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
