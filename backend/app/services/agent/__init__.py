"""Agent runtime contract and helpers (Desktop V1, W2).

Layering inside this package (no import cycles):

    runtime_adapter      pure contract: states, event types, DTOs, Protocol
    agent_store          persistence port + records (W1 supplies the SQLite one)
    memory_store         deterministic in-memory implementation (tests only)
    fake_runtime         deterministic scripted runtime (tests only)
    run_events           event append/coalesce/paging
    run_service          the single owner of the run state machine
    authorization        authorizationRef issue/validate/consume
    action_dispatcher    fixed-order validation, then the domain service call
    tools/               the tool layer: one module per tool domain, plus the
                         catalog that only concatenates them (contracts §8)
    conversation_service conversation/message reads
    usage_service        ProviderProfile snapshot + call accounting
    run_timing           read-only per-run timing projection (adds no fact)
    wiring               composition root used by ``app/api/agent.py``

No module here imports ``app.api``; the API module imports ``wiring``.
"""
