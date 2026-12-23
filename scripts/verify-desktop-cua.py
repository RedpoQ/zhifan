#!/usr/bin/env python3
"""SUPERSEDED entry point. Keeps only the queue verdicts, which nothing here drives.

What changed
------------
This file used to drive the shipped Windows portable package through
``cua-driver``'s UIA tree — ten steps over the learning journey, 2299 lines of
window handling, dialog filling, provider setup and screenshot bookkeeping. The
host is no longer a Tauri window: it is a MyGo app whose page is driven over
MyGo's automation socket, so the UIA lane, the portable-package assumptions and
the provider setup it carried are gone.

Run this instead (from WSL, repository checked out in WSL):

    bash desktop/scripts/verify-windows.sh                 # every journey
    bash desktop/scripts/verify-windows.sh shell business  # named journeys

or from Windows:

    pwsh -ExecutionPolicy Bypass -File desktop/scripts/verify-windows.ps1

The driver, the checks it records and the evidence it keeps are described in
``.claude/skills/verify-zhifan-desktop/SKILL.md``; capability boundaries, the
three tiers and the nightly policy are in ``docs/DESKTOP_VERIFICATION.md``.

Why the verdicts below are still here
-------------------------------------
#590 rewrote two decisions that are pure functions of the database and the page:
which link forms name a card, and whether today's queue may show it. `#600`
proved them with a throwaway script, so ``backend/tests/test_verify_desktop_cua_script.py``
now pins them. Those rules are product rules, not WebDriver rules — they are
what the next driver of the review journey has to reuse:

* a card id is matched in the raw *and* percent-encoded form ``dueReviewPath``
  produces (``release:unit-1`` -> ``release%3Aunit-1``); matching one form only
  reports a queued card as missing;
* today's queue is judged in both directions — due and not yet counted today
  must be on the page, counted today must be off it — and a full page makes a
  card invisible, never unqueued.

Deleting them with the rest of the lane would delete the only executable owner
of those two rules, and ``backend/tests/`` is out of reach for a change that
retires this file. So the functions stay, verbatim, and ``main`` refuses to
drive anything: exit code 2 means "superseded".
"""

from __future__ import annotations

import re
import sqlite3
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, unquote

REPLACEMENT_WSL = "desktop/scripts/verify-windows.sh"
REPLACEMENT_WINDOWS = "desktop/scripts/verify-windows.ps1"
REPO_ROOT = Path(__file__).resolve().parent.parent


def db_query(path: Path, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
    """Read-only query against the staged data root; never writes, never creates."""
    if not path.exists():
        return []
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return list(conn.execute(sql, params))
    finally:
        conn.close()


def _parse_moment(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


# --- card identity is matched in both forms -------------------------------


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


# --- today's queue, judged in both directions -----------------------------


def _counted_reviews(ctx, card_id: str, now: datetime) -> list[dict]:
    """This card's counted reviews since local midnight, oldest first.

    ``release_review_attempts`` is written by the *review* paths only
    (``_rate_answered_card`` and ``record_due_recall_in_connection``); a pack
    answer is learning and files nothing there, so it does not spend the day's
    review quota. A row with ``counts_toward_daily_limit = 1`` is what
    ``reviewed_release_targets_since`` counts, and that set is what keeps a target
    off the rest of today's queue (``select_today_reviews_in_connection``) and what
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


def _counted_today(ctx, card_id: str, now: datetime) -> list[dict]:
    return [
        row
        for row in _counted_reviews(ctx, card_id, now)
        if row["counts_toward_daily_limit"] == 1
    ]


def _reviewed_today(ctx, card_id: str, now: datetime) -> int:
    return len(_counted_today(ctx, card_id, now))


def _queue_verdict(
    ctx, card_id: str, tree: str, now: datetime
) -> tuple[bool, list[str]]:
    """今天这张卡该不该在今日到期卡上，按产品自己的两条规则读，不猜。

    1. 今日到期卡只放已经到期的卡（``due_at <= now``）；
    2. 同一个目标当天已经计过一次复习的（``release_review_attempts`` 里
       ``counts_toward_daily_limit=1``），服务端当天不再要求复查，会主动排除；
    3. 页上只有 5 条，按 due_at 排，排到第 5 条之后的卡不出现也不等于没排期。

    「答错题当场就要求复查」不是这个产品的行为：同日不再复查是每日额度规则，
    所以这一步的方向是双向的——出现在页上必须有出现的原因，不在页上也必须有不
    在的原因。
    """
    rows = db_query(
        ctx.db_path, "select due_at from fsrs_cards where id = ?", (card_id,)
    )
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
            notes.append(
                "FAIL: 卡已到期、今天还没计过复习，却不在今日到期卡上（也不是页满导致的）"
            )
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


def main(argv: list[str]) -> int:
    print("SUPERSEDED: scripts/verify-desktop-cua.py 不再是桌面验证入口。")
    print()
    print("WebDriver / msedgedriver / cua-driver 通道已随 Tauri 宿主一起退役；")
    print("现在的驱动是 mygo-automation（NDJSON over socket），入口：")
    print(f"  WSL:     bash {REPLACEMENT_WSL} [shell|business|release|parallel|all]")
    print(f"  Windows: pwsh -ExecutionPolicy Bypass -File {REPLACEMENT_WINDOWS}")
    print()
    missing = [
        rel
        for rel in (REPLACEMENT_WSL, REPLACEMENT_WINDOWS)
        if not (REPO_ROOT / rel).is_file()
    ]
    if missing:
        print("缺少驱动文件（仓库不完整或入口已再次移动）：" + ", ".join(missing))
    else:
        print(f"两处入口都在：{REPLACEMENT_WSL} / {REPLACEMENT_WINDOWS}")
    print()
    print("这个文件只保留复核队列判据（_queue_verdict 等纯函数），不再驱动任何东西。")
    if len(argv) > 1:
        print()
        print("本次传入的参数没有被执行：" + " ".join(argv[1:]))
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
