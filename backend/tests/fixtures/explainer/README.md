# Explainer legacy frozen bytes

Exact copies of the frozen explainer template bytes that shipped in earlier
releases (base commit `842bfd98` for the #885-era files; `f2eba9c3^` for the
pre-#435 paging-only script). Tests load these real bytes to prove that cached
rows carrying the previous hashes still pass the trust gate and the read
projection.

| File | Source | SHA-256 |
| --- | --- | --- |
| `generic_script_9ba9acaf.js` | `GENERIC_EXECUTABLE_SCRIPT` at `842bfd98` | `9ba9acafdd237f8a15ab84091e8472796e79f7c09df0c54ae40ad4a56b6c8514` |
| `generic_script_240856d0.js` | `GENERIC_EXECUTABLE_SCRIPT` at `04d9a908` (#885 base) | `240856d04e854a40d3a50436700e0e1c8b4b1aec6dcd7a65657c03cb808055b1` |
| `demo_script_722c6c4d.js` | `EXECUTABLE_SCRIPT` at `842bfd98` | `722c6c4de458b98e60c6f5c1bf7460018e3f7ba21abe997aa9e1aeef87ca52b8` |
| `style_8672b2a5.css` | `trusted_style()` at `842bfd98` | `8672b2a587ddeb91abf5389e5de2e334ac9383a743aa6087cdba2ee05361581e` |
| `paging_only_script_3e224cdb.js` | `_EXECUTABLE_SCRIPT` at `f2eba9c3^` (pre-#435 paging-only script) | `3e224cdb40877dea36e201d4721f5d01e3099f41b78457362aae51e88b01037f` |

Do not edit these files: they are the on-disk evidence behind
`GENERIC_EXECUTABLE_SCRIPT_LEGACY_SHA256`, `TRUSTED_LEGACY_EXECUTABLE_SCRIPT_SHA256`
and `TRUSTED_STYLE_PREVIOUS_SHA256`.
