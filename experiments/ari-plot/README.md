# Can a restricted AST interpreter replace `new Function` in ari-plot?

Experiment on top of `ari-plot` 0.1.0 (MIT, upstream commit `67afa0e`). It asks
one question: if the product must run under a CSP without `unsafe-eval`, can a
plain AST interpreter evaluate the same expression language with the same
numbers, the same failure modes and acceptable cost?

Nothing here is wired into the product. No dependency was added, three.js is not
used, no port is bound, and no browser is involved.

## Verdict

**Yes for the JavaScript evaluation path, with two caveats that need product
decisions, not more interpreter work.**

- `toJs` is the only place the package compiles a string. Every other target
  (GLSL, LaTeX) is text emitted for something else. Replacing `toJs` removes the
  package's only `new Function`.
- Across the corpus below the interpreter is **bit-identical** to the compiled
  closure (32,000/32,000 sampled comparisons, `Object.is`, so `-0`, `NaN` and
  missing parameters match too).
- Cost is **≈10–15×** a compiled closure (≈24 ns per visited node): 60,000 curve
  probes go from ≈2 ms to ≈22 ms, a 96×96 surface from 0.12 ms to ≈1.0 ms.
- Caveat 1: the implicit curve/surface path never used `new Function`; it uses
  GLSL. A CPU interpreter for it is only a *model* of that target. The model
  matches the emitted GLSL within 2e-5 relative, but real GPU float behaviour
  was not executed here.
- Caveat 2: both paths are still stack-limited on pathological input. The
  interpreter turns that into a typed `ResourceLimitError` (fast, catchable)
  instead of a raw `RangeError` after up to ~770 ms, but it does not make the
  input safe. A static AST depth check is the missing piece.

## What is in here

| Path | Role |
| --- | --- |
| `reference/` | byte-identical snapshot of 10 upstream modules + MIT license (`PROVENANCE.md`, `SHA256SUMS`) |
| `src/interpreter.ts` | the restricted interpreter: `js` and `glsl` numeric modes, no string-to-code path |
| `src/document.ts` | `interpreterScopeOf`, the drop-in for upstream `scopeOf` (definition order and cycles still come from upstream) |
| `src/field.ts` | CPU replay of the implicit-field pipeline: marching squares, ray marching, `Bindings.difference` semantics |
| `test/` | differential, limits, geometry and no-codegen tests |
| `scripts/bench.ts` | every number quoted below |
| `scripts/sync-reference.sh` | re-verify (or `--write` re-copy) the snapshot against the read-only upstream |
| `scripts/ts-resolve.mjs` | resolve hook for upstream's extensionless imports; no source rewriting |
| `run.sh` | typecheck + both test modes + bench, teed into `<repo>/.logs/` |

## How it was verified

1. **Semantics.** Compare against the real `toJs` on the upstream test battery,
   on edge inputs (`-0`, `±Infinity`, `NaN`, `1e308`, `1e-320`, poles), on
   parameters (missing, updated, shadowing), on user functions (arity mismatch,
   unknown calls, 64-expansion recursion), on 4,000 generated ASTs, and on whole
   parsed documents (explicit, polar, parametric, implicit, function, point,
   view, geometry statements). Comparison is `Object.is`, not epsilon.
2. **GLSL field model.** Compare `mode: 'glsl'` against the *emitted GLSL code*
   evaluated in float64, and against analytic geometry. Check the `ipow`/`spow`
   decision follows textual inlining exactly (`x^2` in a body vs `x^n` with a
   uniform), which is a semantic fork in the upstream emitters.
3. **Cost.** Time the same workloads the package actually runs: 60k-probe curve
   sampling, 96×96 surface grid, 96×96 implicit field, 40 ray-marched implicit
   surface rays, slider-style replot.
4. **Limits.** Composition blow-up, recursive definitions, deep nesting, wide
   trees, per-evaluation node budget, and generic `Error`/`RangeError` handling.
5. **No codegen at all.** The same suite is run twice; the second time with
   `--disallow-code-generation-from-strings`. There the reference compiler
   throws, the interpreter tests still pass, and a static scan of `src/` rejects
   `new Function`, `eval(`, dynamic `import(`, `require(`, `WebAssembly`,
   `node:vm`.

## Results

Latest logged run: `.logs/ari-plot-20261124T111648Z.log` (Node v24.22.3, WSL2).
Absolute times vary between runs; ratios are stable to ~±20%.

### Maths and numeric error

| Check | Result |
| --- | --- |
| Random differential, 4,000 expressions × 8 points | 32,000 / 32,000 bit-identical |
| Upstream `toJs` battery + edge cases + documents | all bit-identical |
| derivative ASTs vs central differences (18 expressions, 2 variables) | worst relative error < 1e-5 |
| `glsl` mode vs emitted GLSL code in float64 | worst relative error < 2e-5 |
| implicit 2D contour, circle r=1, 96×96 grid (cell 0.03125) | 244 segments, max radial error 2.4e-4, mean 1.7e-4 (chord sagitta h²/8 = 1.2e-4) |
| same contour through float32 `glsl` mode | identical segment count, max radial error 2.4e-4, max segment shift 0 at this resolution |
| implicit 3D ray march vs analytic sphere intersection, 40 rays | max error 1.4e-10 (js), 1.9e-5 (glsl) |
| torus / gyroid iso-surfaces, residual \|F\|/\|∇F\| at the hit point | < 1e-4 |
| non-finite field values (`sqrt x - y`) | NaN cells pruned, no bogus segments |

So the CPU model's error is dominated by the contour grid, not by the
interpreter: float32 shows up only at ~1e-5 in the ray-march depth, and the
2D radial error is the same in both modes.

### Cost

| Workload | compiled (`new Function`) | interpreter |
| --- | --- | --- |
| 60,000 curve probes (`sin(x)cos(x) + x² - a x + k`, 15 nodes) | ≈2 ms | ≈22 ms (**10–15×**, ≈24 ns/node) |
| slider replot: 2 curves × 60,000 probes | ≈2 ms | 23.7 ms |
| explicit surface, 9,409 points | 0.13 ms | 1.0 ms |
| parametric surface, 9,409 points × 3 components | 0.6 ms | 3.0 ms |
| implicit 2D field, 9,409 samples | – | 1.6 ms (js) / 1.9 ms (glsl) |
| implicit 3D, 40 rays × 128 steps | – | 0.4 ms (js) / 0.3 ms (glsl) |

Default per-evaluation budget is 200,000 nodes; the largest expression measured
on realistic documents used 15 nodes. So a 4-order-of-magnitude margin exists before
the budget can interfere. A slider drag at these numbers is ~23 ms per change
for two curves: usable, but it eats most of a 30 fps budget, which is the one
cost that needs a product decision (sample coarser, cache, or accept it).

### Depth, nodes, recursion

| Case | reference (`new Function`) | interpreter |
| --- | --- | --- |
| `f(x) = f(x)` / mutual recursion | NaN at 64 inline expansions, 65 nodes | NaN at 64 expansions, 65 nodes, no throw |
| `f_n = f_{n-1}(f_{n-1}(x))`, n=8 (513 inlined nodes) | 257, 4.4 ms | 257, 0.1 ms |
| … n=10 (2,049 nodes) | 1,025, 45.4 ms | `ResourceLimit(stack)` in 2 ms |
| … n=12 (8,193 nodes) | `RangeError` after 770 ms | `ResourceLimit(stack)` in 1.3 ms |
| left-deep `(((x+1)+1)+…`, 5,000 | `RangeError` (fails from 3,000) | ok |
| same, 10,000 | `RangeError` | `ResourceLimit(stack)` |
| balanced wide tree, 262,143 nodes | 131,072 | 131,072 when allowed; default budget refuses in 2.4 ms |

Read this as: the *inlining semantics* match (depth 64 → NaN, 65 nodes,
identical values). The *resource* behaviour differs and is better in one way and
worse in another. Better: the compiler has no guard at all and spends 770 ms
before a raw `RangeError`; the interpreter refuses in milliseconds with a typed
error. Worse: the interpreter's own recursion limit for that pathological
doubling chain is lower (level 8 passes, level 10 aborts), because each
re-evaluated argument costs several JS frames. Neither is acceptable for untrusted input: a static AST depth
check (iterative, one pass) belongs before evaluation, and the node budget must
stay.

## Limitations (not solved here)

1. **GPU float is not GPU.** `mode: 'glsl'` is an IEEE-754 float32 model of the
   emitted shader, verified against that code in float64 and against analytic
   surfaces. Real hardware `pow`/`sin` are not correctly rounded, GLSL leaves
   `x/0` undefined, and `mod(e, 2.0) == 0.0` on a float can differ at the last
   bit. If implicit fields were moved to the CPU, this model would need its own
   acceptance test, not this experiment's verdict.
2. **Stack depth is still a hazard.** Node budget bounds total work, not
   recursion depth. Deeply nested input can exhaust the JS stack before the
   budget; `ResourceLimitError(kind: 'stack')` makes it catchable, not safe.
3. **Interpreter cost is real.** ~10–15× on curve sampling is fine for a
   document-level replot and marginal for a 60 fps slider drag.
4. **Scope is only the evaluation path.** Rendering, hit testing, labels, hover
   readouts, the React/editor surfaces and the prompt export were not touched;
   the experiment cannot say anything about them.
5. **Only the vendored snapshot was tested.** Upstream `ari-plot` at `67afa0e`.
   Later upstream changes to the emitters would need re-verification; the hash
   manifest makes that mechanical.
6. **No product integration was attempted** (see the task boundary): no CSP
   change, no Artifact interface change, no Coaching merge, no push. `run.sh`
   binds no port and starts no server.

## Reproduce

```sh
# everything: hashes, typecheck, tests with the compiler, tests without codegen, bench
./experiments/ari-plot/run.sh

# individual pieces
node --experimental-transform-types --disable-warning=ExperimentalWarning \
  --import ./experiments/ari-plot/scripts/ts-resolve.mjs \
  --test experiments/ari-plot/test/*.test.ts

node --experimental-transform-types --disable-warning=ExperimentalWarning \
  --disallow-code-generation-from-strings \
  --import ./experiments/ari-plot/scripts/ts-resolve.mjs \
  --test experiments/ari-plot/test/*.test.ts

frontend/node_modules/typescript/bin/tsc -p experiments/ari-plot/tsconfig.json
```

`--experimental-transform-types` is required only because the *upstream* files
use TypeScript parameter properties; the experiment's own code is strip-only
compatible. Typecheck uses the repo's existing TypeScript install; no dependency
was added.

## If this were adopted

Minimum change set, still out of scope for this experiment:

1. Route `Bindings.function` through `interpret(expr, variables, scope)` instead
   of `toJs`; keep `toGlsl` for fields.
2. Add a static AST depth/node count check at parse time (reject before
   evaluating, not after).
3. Map `ResourceLimitError` into the existing per-statement error path so a bad
   line degrades like a syntax error instead of taking the plot down.
4. Keep `scopeOf` semantics: parameter evaluation order and overrides are
   unchanged (verified here), only the evaluator swaps.
