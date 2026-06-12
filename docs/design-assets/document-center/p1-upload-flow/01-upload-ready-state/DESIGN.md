---
name: Zhifan Active Learning
colors:
  surface: '#faf8ff'
  surface-dim: '#d9d9e5'
  surface-bright: '#faf8ff'
  surface-container-lowest: '#ffffff'
  surface-container-low: '#f3f2fe'
  surface-container: '#ededf9'
  surface-container-high: '#e8e7f3'
  surface-container-highest: '#e2e1ed'
  on-surface: '#1a1b23'
  on-surface-variant: '#434655'
  inverse-surface: '#2e3039'
  inverse-on-surface: '#f0f0fb'
  outline: '#747686'
  outline-variant: '#c4c5d7'
  surface-tint: '#2151da'
  primary: '#0037b0'
  on-primary: '#ffffff'
  primary-container: '#1d4ed8'
  on-primary-container: '#cad3ff'
  inverse-primary: '#b7c4ff'
  secondary: '#575e72'
  on-secondary: '#ffffff'
  secondary-container: '#dbe2fa'
  on-secondary-container: '#5d6478'
  tertiary: '#7f2500'
  on-tertiary: '#ffffff'
  tertiary-container: '#a73400'
  on-tertiary-container: '#ffc9b7'
  error: '#ba1a1a'
  on-error: '#ffffff'
  error-container: '#ffdad6'
  on-error-container: '#93000a'
  primary-fixed: '#dce1ff'
  primary-fixed-dim: '#b7c4ff'
  on-primary-fixed: '#001551'
  on-primary-fixed-variant: '#0039b5'
  secondary-fixed: '#dbe2fa'
  secondary-fixed-dim: '#bfc6dd'
  on-secondary-fixed: '#141b2c'
  on-secondary-fixed-variant: '#3f4759'
  tertiary-fixed: '#ffdbcf'
  tertiary-fixed-dim: '#ffb59c'
  on-tertiary-fixed: '#390c00'
  on-tertiary-fixed-variant: '#832700'
  background: '#faf8ff'
  on-background: '#1a1b23'
  surface-variant: '#e2e1ed'
typography:
  display-lg:
    fontFamily: Hanken Grotesk
    fontSize: 40px
    fontWeight: '600'
    lineHeight: 48px
    letterSpacing: -0.02em
  headline-md:
    fontFamily: Hanken Grotesk
    fontSize: 24px
    fontWeight: '600'
    lineHeight: 32px
    letterSpacing: -0.01em
  headline-sm:
    fontFamily: Hanken Grotesk
    fontSize: 18px
    fontWeight: '600'
    lineHeight: 24px
  body-lg:
    fontFamily: Inter
    fontSize: 16px
    fontWeight: '400'
    lineHeight: 26px
  body-md:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: '400'
    lineHeight: 22px
  label-md:
    fontFamily: Geist
    fontSize: 12px
    fontWeight: '500'
    lineHeight: 16px
    letterSpacing: 0.02em
  headline-md-mobile:
    fontFamily: Hanken Grotesk
    fontSize: 20px
    fontWeight: '600'
    lineHeight: 28px
rounded:
  sm: 0.25rem
  DEFAULT: 0.5rem
  md: 0.75rem
  lg: 1rem
  xl: 1.5rem
  full: 9999px
spacing:
  base: 4px
  unit-1: 0.25rem
  unit-2: 0.5rem
  unit-4: 1rem
  unit-6: 1.5rem
  unit-8: 2rem
  unit-12: 3rem
  container-max: 1200px
  gutter: 24px
---

## Brand & Style
The design system focuses on cognitive clarity and intentionality. It adopts a **Refined Minimalist** aesthetic, drawing inspiration from the functional elegance of tools like Linear and Notion. The interface acts as a silent canvas for active learning, removing visual noise to prioritize deep work and knowledge retention.

The emotional response should be one of "calm focus"—an organized, breathable space that feels institutional yet contemporary. We avoid the clutter of traditional dashboards in favor of a structured, utility-first layout that rewards precision.

## Colors
The palette is rooted in a "Grey-Blue" spectrum to provide a cool, intellectual atmosphere. 

- **Background:** A very light off-white with a hint of blue (`#F8FAFC`) to reduce eye strain compared to pure white.
- **Surfaces:** Pure white (`#FFFFFF`) is reserved for interactive cards and primary content areas to create a clear "layer" above the background.
- **Primary:** A deep, authoritative blue (`#1D4ED8`) for calls to action.
- **Navigation Active:** A pale violet-blue (`#E0E7FF`) that provides high legibility for active states without high-contrast fatigue.
- **Semantic States:** Low-saturation tints are used for background fills (Success, Error, Processing) with high-contrast text overlays to maintain a soft, non-alarming UI.

## Typography
The typographic system utilizes a trio of contemporary sans-serifs to distinguish between hierarchy and utility.

1. **Hanken Grotesk (Headlines):** Sharp and contemporary, used for structural headers and page titles.
2. **Inter (Body):** The workhorse for learning content, chosen for its exceptional readability at scale.
3. **Geist (Labels/Utility):** A technical, monospaced-leaning sans-serif used for metadata, status labels, and button text to provide a "tool-like" feel.

Whitespace is treated as a typographic element; line heights are generous to prevent information density from becoming overwhelming.

## Layout & Spacing
The layout follows a **Fixed-Fluid Hybrid** model. Content is centered within a 1200px max-width container on desktop, while sidebar and navigation elements remain fluid.

- **Rhythm:** An 8px grid system governs all spacing.
- **Margins:** Page margins are 24px (Mobile) and 48px (Desktop) to ensure the content "breathes" away from the edges of the viewport.
- **Layout Model:** Use a 12-column grid for complex dashboards, but prioritize a single-column "focus mode" for core learning activities. Elements should use `unit-6` (24px) for most grouping and `unit-12` (48px) for section breaks.

## Elevation & Depth
This design system avoids heavy shadows. Depth is communicated primarily through **Tonal Layering** and **Subtle Outlines**.

- **Level 0 (Background):** `#F8FAFC`.
- **Level 1 (Cards/Surfaces):** White background with a 1px border of `#E2E8F0`. 
- **Shadows:** Use a single "Ambient" shadow for floating elements (like modals or active cards): `0 4px 12px rgba(0, 0, 0, 0.03)`. It should be barely perceptible, serving only to separate the element from the light grey background.
- **Interactivity:** On hover, a card should not rise; instead, its border color should darken slightly to `#CBD5E1`.

## Shapes
The shape language is "Soft-Modern." We use a standard `0.5rem` (8px) radius for most UI components.

- **Standard (8px):** Buttons, Input fields, Small cards.
- **Large (16px):** Main content containers, Modals.
- **Full (Pill):** Status badges and tags.

The consistency of rounded corners across all elements creates a cohesive, approachable environment that softens the "technical" nature of the learning system.

## Components
- **Buttons:** Primary buttons use white text on the Deep Blue background. Secondary buttons use a transparent background with a light border. Labels are always in `label-md` (Geist).
- **Cards:** Pure white, 1px border, 8px corner radius. No shadow unless the card is "Active" or being dragged.
- **Input Fields:** Minimalist design with a subtle `#F1F5F9` fill that turns white on focus. The focus state uses a 1px `primary_color` stroke.
- **Navigation:** Vertical sidebar with icons. The active state uses the pale violet-blue background with a small vertical blue bar on the leading edge.
- **Status Chips:** Small, pill-shaped badges. Example: "Completed" uses `#DCF1E3` background with a dark green text. No borders on chips.
- **Progress Bars:** Thin (4px), using a light grey track and a Primary Blue fill for the progress indicator.