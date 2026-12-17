# Explainer legacy frozen bytes

Exact copies of the frozen explainer template bytes that shipped before #885
(base commit `842bfd98`). Tests load these real bytes to prove that cached rows
carrying the previous hashes still pass the trust gate and the read projection.

| File | Source | SHA-256 |
| --- | --- | --- |
| `generic_script_9ba9acaf.js` | `GENERIC_EXECUTABLE_SCRIPT` at `842bfd98` | `9ba9acafdd237f8a15ab84091e8472796e79f7c09df0c54ae40ad4a56b6c8514` |
| `demo_script_722c6c4d.js` | `EXECUTABLE_SCRIPT` at `842bfd98` | `722c6c4de458b98e60c6f5c1bf7460018e3f7ba21abe997aa9e1aeef87ca52b8` |
| `style_8672b2a5.css` | `trusted_style()` at `842bfd98` | `8672b2a587ddeb91abf5389e5de2e334ac9383a743aa6087cdba2ee05361581e` |

Do not edit these files: they are the on-disk evidence behind
`GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256`, `TRUSTED_LEGACY_EXECUTABLE_SCRIPT_SHA256`
and `TRUSTED_STYLE_PREVIOUS_SHA256`.
