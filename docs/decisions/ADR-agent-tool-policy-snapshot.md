# ADR: Agent run tool policy snapshot

- **Status: ACCEPTED**
- Scope: backend Agent tool policy snapshot in the `feat/tool-policy-snapshot` worktree.
- Constraints: no schema change, migration, dependency, or frontend change.

## Decisions

1. At run creation, `RunService` resolves the caller's selected tool names against the read-only `ToolCatalog`. A missing `selected_tools` argument means **all currently available catalog tools**; an explicit empty sequence means none. The HTTP create-run endpoint currently passes `catalog.names()`, so its effective policy is all tools available in that catalog. There is no user-selectable tool list in the HTTP request in this slice.
2. The immutable snapshot is process-local and belongs to one run. It is removed when the run settles. Snapshots are not persisted. On startup, `reconcile_after_restart()` transitions every previously active run to `interrupted`, with `RUN_INTERRUPTED` and the message “the application restarted while this run was active”. The composition is configured only after reconciliation succeeds; if reconciliation fails, Agent services remain unavailable rather than exposing an active run without its snapshot.
3. `RuntimeStartRequest.tool_names` contains the sorted allowed tool names as descriptive metadata. The current DSH adapter does not consume this field, so it is **not a runtime enforcement boundary**. The enforced check is `ActionDispatcher`, before authorization consumption or handler invocation. DSH's existing convergence patch independently disables its built-in tool modules.
4. Policy denials use the `tool_not_allowed` code. That code is **not** in the frozen desktop contract table (`docs/architecture/DESKTOP_V1_CONTRACTS.md`); its HTTP 400 mapping is **added by this change** (`_ERROR_STATUS` in `api/agent.py`), not pre-existing. The readable `reason` detail remains an enum value, including `tool_not_selected` and `dependency_not_ready`. The Agent session store falls back to the response message for this code, so the user *would* see “本次运行策略不允许使用此工具。” — note that no current UI path can trigger this denial (the front end has no propose/confirm/dispatch caller, and HTTP run creation always selects the whole catalog), so this is the intended message rather than an observed one. No provider settings mapping is used for this code.
5. `ToolPolicyReason` is the canonical source for tool denial reason values used by the catalog, policy dispatcher, tool stubs, and MCP refusal responses.
6. The policy snapshot evaluates tool-level selection and catalog availability only. It does not add a second parameter authorization model; write grants remain scoped to the command fingerprint in `ActionDispatcher`.

## Consequences and known limits

- The policy `source` field is descriptive metadata on the in-memory snapshot; it has no persistence or diagnostic reader today.
- HTTP callers cannot currently select a subset of tools. `tool_not_selected` is available to internal callers/tests but is not reachable through the current run-create request.
- A real uvicorn + DSH drive requires the DSH runtime and credentials. It was not run for this change; backend tests cover API construction, dispatch refusal, recovery, and grants.
- Dispatch checks run activity before policy, and policy before idempotency replay. Therefore a terminal run is refused as inactive before a policy reason can be surfaced.
