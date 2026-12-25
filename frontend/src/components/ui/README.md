# Shared UI foundation

These components are available for the Sprint 2 page refactor. They contain no
learning-state or API logic; consumers must supply real loading, error and saved
states. Installing or changing shared UI files, dependencies, global CSS, routes
or Shell is coordinator-owned, not concurrent page-worker work.

| File | Exports / supported options |
| --- | --- |
| `button.tsx` | Existing `Button`, `asChild`, default / secondary variants. Preserved, not regenerated. |
| `card.tsx` | `Card`, `CardHeader`, `CardTitle`, `CardDescription`, `CardContent`, `CardFooter` |
| `input.tsx` | `Input`; native input props, ref and disabled behavior |
| `textarea.tsx` | `Textarea`; native textarea props, ref and disabled behavior |
| `badge.tsx` | `Badge`, `BadgeProps`; default / secondary / destructive / outline. Variants do not infer business status. |
| `separator.tsx` | `Separator`; decorative by default, horizontal / vertical. Set `decorative={false}` when semantically meaningful. |
| `skeleton.tsx` | `Skeleton`; reduced-motion-aware visual placeholder. Consumers supply accessible loading text; no progress percentage. |
| `alert.tsx` | `Alert`, `AlertTitle`, `AlertDescription`; default / destructive. Consumers choose role and heading level for their context. |

The seven added components originate from official shadcn CLI 4.21.4, using the
existing `default` style. Local adaptations: Badge exports only component/type
for React Fast Refresh, Skeleton uses the existing light surface token and
motion-safe animation, and Alert refs match the rendered HTML elements.
Card, Badge and Alert explicitly use `border-border`, as Tailwind 4 otherwise
uses current text color for an unqualified border. Three additive Tailwind color
aliases reuse existing palette values; legacy
variables and the Desktop Shell remain unchanged.

`components.json`, root/app TypeScript paths and Vite all map `@` to `src`.
The root paths entry also lets the official CLI locate the existing Button and
resolve new files into `src/components/ui`, not a literal `@` directory.
Card/Alert titles are presentation helpers, not automatically page-level headings;
consumers must keep a meaningful heading hierarchy and labels for form fields.

Before resuming page workers, this foundation PR must be independently reviewed
and merged. All workers then start from the same newly verified main SHA; no
worker may patch these shared files independently or base work on the unmerged PR.
