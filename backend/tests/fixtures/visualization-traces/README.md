# Visualization trace fixtures

These JSON files are desensitized traces for the `VISUALIZATION-CONTRACT`
architecture gate (`backend/tests/test_architecture_gate_visualization_contract.py`).
They replay the delivered visualization contracts without a model, database,
network, browser, or user data.

## Shape

Every `*.json` file is one trace:

```json
{
  "schema": "visualization_trace_v1",
  "id": "stable-trace-id",
  "capability": "openui | svg | vega_lite | mermaid | fallback",
  "provenance": "desensitized source and issue reference",
  "payload": {},
  "expect": {
    "outcome": "accept | reject",
    "classification": "stable expected classification"
  },
  "frontendPin": {
    "path": "frontend/src/...",
    "tokens": ["diagnostic code that must remain in the frontend contract"]
  }
}
```

`frontendPin` is optional. It pins stable diagnostic literals on the frontend
side when the backend replay cannot execute the TypeScript module.

## Replay

- `openui`: `payload.blocks` goes through `normalize_artifact_arguments` and
  `validate_revision_document` (`app.services.agent.openui_catalog` is the props
  owner behind that entry).
- `svg`: `payload.svg` goes through `validate_inline_svg` and
  `render_svg_visualization_html`; accepted traces also verify trusted-shell id
  isolation and ARIA reference preservation.
- `vega_lite`: `payload.spec` goes through `validate_vega_lite_spec`.
- `mermaid`: `payload.source` goes through `validate_mermaid_diagram`.
- `fallback`: `payload.fallbackText` goes through `assess_fallback_completeness`.

A gate failure names the capability, trace id, compact payload, expected
classification, and actual error classification. Keep fixtures synthetic or
desensitized; never commit credentials, model keys, or learner data.
