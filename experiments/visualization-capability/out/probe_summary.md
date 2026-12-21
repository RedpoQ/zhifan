# Visualization capability probe — raw summary

Evidence levels: L1/L2 only (deterministic local checks and synthetic fixtures). L3 real model calls and L4 human learning effects: NOT RUN.

- Frozen sample: 20 items, sha256 `2ff5d222e136a34384c974576b49eda68b927fa6f497deda6bfae350950cf915`
- Probe denominator: 20
- Plan valid: 20/20
- Payload valid: 20/20
- Degraded: 0/20
- Render passed: 20/20
- Geometry correct: 20/20
- OpenUI fallback ok: 20/20
- OpenUI graphic ok: 20/20
- OpenUI graphic geometry correct: 17/20
- Total response tokens est: 4785
- Median local pipeline latency ms: 4.915

## Probe rows

| id | layer | shape | plan | payload | degrade | reason | render | geom | tokens est | local ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| net_tcp_handshake | 流程/机制 | process | PASS | PASS | no | - | PASS | PASS | 231 | 4.964 |
| net_dns_recursive | 流程/机制 | process | PASS | PASS | no | - | PASS | PASS | 260 | 5.082 |
| db_commit_rollback | 流程/机制 | process | PASS | PASS | no | - | PASS | PASS | 222 | 4.974 |
| tcp_handshake_demo_contract | 流程/机制 | mechanism | PASS | PASS | no | - | PASS | PASS | 252 | 2.215 |
| db_bplus_index | 结构/层级 | svg | PASS | PASS | no | - | PASS | PASS | 791 | 1.421 |
| lang_morpheme_split | 结构/层级 | svg | PASS | PASS | no | - | PASS | PASS | 425 | 1.033 |
| algo_bfs | 结构/层级 | svg | PASS | PASS | no | - | PASS | PASS | 475 | 1.073 |
| math_exp_vs_quadratic | 参数关系 | relation | PASS | PASS | no | - | PASS | PASS | 185 | 6.202 |
| relation_quadratic_clip | 参数关系 | relation | PASS | PASS | no | - | PASS | PASS | 170 | 5.561 |
| physics_projectile | 参数关系 | relation | PASS | PASS | no | - | PASS | PASS | 169 | 5.696 |
| quadratic_param_demo | 参数关系 | param | PASS | PASS | no | - | PASS | PASS | 180 | 2.732 |
| trace_binary_search_legacy | 算法追踪 | trace | PASS | PASS | no | - | PASS | PASS | 205 | 4.915 |
| algo_bubble_pass | 算法追踪 | trace | PASS | PASS | no | - | PASS | PASS | 217 | 4.911 |
| trace_swap_only | 算法追踪 | trace | PASS | PASS | no | - | PASS | PASS | 215 | 4.906 |
| pure_definition_bst | 纯定义 | steps | PASS | PASS | no | - | PASS | PASS | 87 | 0.03 |
| human_civilization_compare | 纯定义 | steps | PASS | PASS | no | - | PASS | PASS | 111 | 0.028 |
| eval_deep_05_base_rate | 纯定义 | steps | PASS | PASS | no | - | PASS | PASS | 114 | 0.026 |
| math_complex_vector | 几何/向量 | vector | PASS | PASS | no | - | PASS | PASS | 159 | 5.105 |
| geo_quadrant_vector | 几何/向量 | vector | PASS | PASS | no | - | PASS | PASS | 158 | 4.998 |
| vector_deg_negative | 几何/向量 | vector | PASS | PASS | no | - | PASS | PASS | 159 | 5.036 |

## Prototype 1 — free inline SVG vs constrained template

| strategy | denom | full pass | canonical | adversarial pass | adversarial degraded | adversarial protocol err | render | geometry | degraded | protocol error | tokens est | median local ms |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| constrained_template | 8 | 2 | 2/2 | 0/6 | 3 | 3 | 5 | 2 | 3 | 3 | 1661 | 2.01 |
| free_inline_svg | 8 | 2 | 2/2 | 0/6 | 3 | 0 | 8 | 2 | 3 | 0 | 3128 | 1.255 |

## Prototype 2 — text alternative policies (forced-degrade scenario)

| policy | all denom | visual/forced denom | coverage all samples (forced degrade) | coverage all samples (no degrade) | coverage on forced degrade | extra calls | extra tokens est | mean completeness recall | unknown completeness |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| always_required | 20 | 17 | 1.0 | 1.0 | 1.0 | 0 | 214 | 1.0 | 0 |
| on_degrade_extracted | 20 | 17 | 0.85 | 0.0 | 1.0 | 0 | 0 | 0.8392 | 0 |
| on_degrade_second_call | 20 | 17 | 0.85 | 0.0 | 1.0 | 17 | 182 | 1.0 | 0 |

## Prototype 3 — OpenUI graphic channel vs SVG channel

| channel | denom | validation pass | geometry correct | degraded | missing primitive | tokens est |
| --- | --- | --- | --- | --- | --- | --- |
| svg_channel | 20 | 20 | 20 | 0 | 0 | 4785 |
| openui_graphic | 20 | 20 | 17 | 0 | 3 | 2389 |

## Negative gap cases

| case | expected | observed | degraded | reason / protocol | passed |
| --- | --- | --- | --- | --- | --- |
| svg_script_tag | svg:rejected degrade to text | steps | True | svg:rejected | PASS |
| svg_event_attr | svg:rejected degrade to text | steps | True | svg:rejected | PASS |
| svg_style_attr | svg:rejected degrade to text | steps | True | svg:rejected | PASS |
| svg_href_attr | svg:rejected degrade to text | steps | True | svg:rejected | PASS |
| svg_url_token | svg:rejected degrade to text | steps | True | svg:rejected | PASS |
| svg_comment | svg:rejected degrade to text | steps | True | svg:rejected | PASS |
| svg_missing_viewbox | svg:rejected degrade to text | steps | True | svg:rejected | PASS |
| svg_foreign_object | svg:rejected degrade to text | steps | True | svg:rejected | PASS |
| plan_missing_genre | INVALID_MODEL_RESPONSE (no write, no degrade) | INVALID_MODEL_RESPONSE | False | INVALID_MODEL_RESPONSE | PASS |
| plan_needed_true_only_steps | INVALID_MODEL_RESPONSE (no write, no degrade) | INVALID_MODEL_RESPONSE | False | INVALID_MODEL_RESPONSE | PASS |
| plan_needed_false_with_svg | INVALID_MODEL_RESPONSE (no write, no degrade) | INVALID_MODEL_RESPONSE | False | INVALID_MODEL_RESPONSE | PASS |
| plan_unknown_field | INVALID_MODEL_RESPONSE (no write, no degrade) | INVALID_MODEL_RESPONSE | False | INVALID_MODEL_RESPONSE | PASS |
| svg_and_scene_both | INVALID_MODEL_RESPONSE (no write, no degrade) | INVALID_MODEL_RESPONSE | False | INVALID_MODEL_RESPONSE | PASS |
| mechanism_too_few_participants | mechanism:<code> degrade to steps | steps | True | mechanism:participants | PASS |
| param_missing_family | param:<code> degrade to steps | steps | True | param:family | PASS |
| openui_unknown_component | unknown component -> degraded placeholder, rest kept | ok | None | unknown-component | PASS |
| openui_dangling_edge | dangling edge dropped with warning | ok | None | invalid-prop | PASS |
| openui_plot_out_of_domain | out-of-domain plot point dropped with warning | ok | None | invalid-prop | PASS |
| openui_duplicate_diagram_node | duplicate node id drops diagram component | ok | None | invalid-prop | PASS |
| openui_empty_document | empty document rejected | fail | None | invalid-document | PASS |

## Real model call plan (NOT RUN)

```json
{
  "status": "NOT RUN",
  "evidenceLevel": "L3",
  "authorizationRequired": true,
  "decision": "user accepted recommendation: first batch is the 2-arm comparison; OpenUI arm only if needed later",
  "samples": 20,
  "arms": [
    {
      "id": "free_inline_svg",
      "callsPerSample": 1,
      "samples": 20
    },
    {
      "id": "constrained_template",
      "callsPerSample": 1,
      "samples": 20
    }
  ],
  "plannedCalls": 40,
  "maxCalls": 48,
  "estimatedInputTokens": 72000,
  "estimatedOutputTokens": 12000,
  "fullPlan": {
    "arms": [
      {
        "id": "free_inline_svg",
        "callsPerSample": 1,
        "samples": 20
      },
      {
        "id": "constrained_template",
        "callsPerSample": 1,
        "samples": 20
      },
      {
        "id": "openui_graphic",
        "callsPerSample": 1,
        "samples": 20
      }
    ],
    "plannedCalls": 60,
    "maxCalls": 72
  },
  "budgetUsd": null,
  "budgetStatus": "NOT SET — requires explicit user authorization",
  "provider": null,
  "commandStyle": "scripts/run_coach_evals.py --plan (same plan fields); a future live sender must be supplied explicitly",
  "requiredAuthorizationFlags": [
    "--allow-real-model-cost",
    "--provider-profile <id>",
    "--max-calls <n>",
    "--budget-usd <n>",
    "--statement '<who authorized this spend>'",
    "--sender <module:attr>"
  ],
  "notes": [
    "No real provider was called by this probe.",
    "Token estimates are local character/4 estimates, not provider tokenizer counts.",
    "L3 real-model teaching behavior and L4 human learning effect remain NOT RUN."
  ]
}
```
