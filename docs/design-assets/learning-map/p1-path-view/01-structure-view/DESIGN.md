---
name: Intellectual Pathfinding
colors:
  surface: '#f9f9ff'
  surface-dim: '#d3daef'
  surface-bright: '#f9f9ff'
  surface-container-lowest: '#ffffff'
  surface-container-low: '#f1f3ff'
  surface-container: '#e9edff'
  surface-container-high: '#e1e8fd'
  surface-container-highest: '#dce2f7'
  on-surface: '#141b2b'
  on-surface-variant: '#444655'
  inverse-surface: '#293040'
  inverse-on-surface: '#edf0ff'
  outline: '#747686'
  outline-variant: '#c4c5d7'
  surface-tint: '#2c50da'
  primary: '#002899'
  on-primary: '#ffffff'
  primary-container: '#0f3cc9'
  on-primary-container: '#afbcff'
  inverse-primary: '#b9c3ff'
  secondary: '#585e6c'
  on-secondary: '#ffffff'
  secondary-container: '#dce2f3'
  on-secondary-container: '#5e6473'
  tertiary: '#6b1800'
  on-tertiary: '#ffffff'
  tertiary-container: '#932500'
  on-tertiary-container: '#ffaa92'
  error: '#ba1a1a'
  on-error: '#ffffff'
  error-container: '#ffdad6'
  on-error-container: '#93000a'
  primary-fixed: '#dde1ff'
  primary-fixed-dim: '#b9c3ff'
  on-primary-fixed: '#001256'
  on-primary-fixed-variant: '#0034bf'
  secondary-fixed: '#dce2f3'
  secondary-fixed-dim: '#c0c6d7'
  on-secondary-fixed: '#151c28'
  on-secondary-fixed-variant: '#404754'
  tertiary-fixed: '#ffdbd1'
  tertiary-fixed-dim: '#ffb5a0'
  on-tertiary-fixed: '#3b0900'
  on-tertiary-fixed-variant: '#872100'
  background: '#f9f9ff'
  on-background: '#141b2b'
  surface-variant: '#dce2f7'
  app-bg: '#F6F8FC'
  panel-bg: '#FFFFFF'
  border-default: '#D8E0EE'
  border-soft: '#E5EAF3'
  success-bg: '#DCFCE7'
  success-text: '#166534'
  info-bg: '#DBEAFE'
  info-text: '#1D4ED8'
  review-bg: '#FFEDD5'
  review-text: '#C2410C'
  warning-bg: '#FEF3C7'
  warning-text: '#B45309'
  path-line: '#CBD5E1'
typography:
  display-lg:
    fontFamily: Inter
    fontSize: 32px
    fontWeight: '700'
    lineHeight: '1.2'
  headline-md:
    fontFamily: Inter
    fontSize: 20px
    fontWeight: '600'
    lineHeight: '1.4'
  section-title:
    fontFamily: Inter
    fontSize: 17px
    fontWeight: '600'
    lineHeight: '1.5'
  body-main:
    fontFamily: Inter
    fontSize: 15px
    fontWeight: '400'
    lineHeight: '1.6'
  body-sm:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: '400'
    lineHeight: '1.5'
  label-caps:
    fontFamily: Inter
    fontSize: 12px
    fontWeight: '600'
    lineHeight: '1'
    letterSpacing: 0.02em
  button-text:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: '600'
    lineHeight: '1'
rounded:
  sm: 0.25rem
  DEFAULT: 0.5rem
  md: 0.75rem
  lg: 1rem
  xl: 1.5rem
  full: 9999px
spacing:
  sidebar-width: 240px
  detail-panel-width: 360px
  gutter: 24px
  stack-sm: 8px
  stack-md: 16px
  stack-lg: 24px
  container-padding: 32px
---

## Brand & Style

The design system is engineered for **ZhiFan (知返)**, an active learning space that prioritizes cognitive clarity over visual noise. The brand personality is **restrained, clean, and lightweight**, designed to evoke a sense of "quiet focus." It avoids the heavy, tech-centric aesthetics common in AI tools, opting instead for a **Modern Web App** feel inspired by the functional elegance of Apple, Notion, and Linear.

### Visual Narrative
- **The "Map" Metaphor:** Unlike a chaotic "knowledge hairball" (graph), the UI utilizes a structured, linear path. It feels like a reliable guide—directional and organized.
- **Modern Minimalism:** Heavy use of white space, subtle borders, and precise typography ensures that the user's attention is focused entirely on the learning material.
- **Tactile Softness:** While the layout is structured and grid-based, rounded corners and soft background tints prevent the interface from feeling institutional or cold.

## Colors

The palette is anchored by **Primary Blue (#0F3CC9)**, representing action and progress, and **App Background (#F6F8FC)**, which provides a low-contrast canvas to reduce eye strain during long study sessions.

- **Semantic States:** Statuses (Success, Info, Review, Warning) use highly legible, accessible color pairings. These are reserved for progress indicators and tags, ensuring they stand out without cluttering the hierarchy.
- **Structure Colors:** Neutral grays are used strictly for secondary text and borders to maintain a "blueprint" feel.
- **The Path:** Connecting lines between learning units use a muted slate color to indicate a sequence without demanding visual priority.

## Typography

The system utilizes **Inter** as the primary typeface for its exceptional legibility and neutral character. For localized Chinese environments, it falls back to **PingFang SC** and **Microsoft YaHei**, maintaining a consistent weight and rhythm.

- **Hierarchy:** We use a strict weight-based hierarchy. Bold weights (600-700) are used for "Landmarks" (Titles, Unit Names), while regular weights (400) are for content consumption.
- **Labels:** Small text is kept readable through increased letter spacing and semi-bold weights to ensure status tags are glanceable.

## Layout & Spacing

The system follows a **Three-Column Fixed-Fluid-Fixed** layout model:
1.  **Sidebar (Left):** 240px. Fixed navigation.
2.  **Learning Map (Center):** Fluid. The primary workspace where the learning path unfolds.
3.  **Detail Panel (Right):** 360px. A fixed-width contextual drawer that provides deep-dive information without losing the user's place in the map.

**Breakpoints:**
- **Desktop (1440px+):** Full three-column view.
- **Tablet/Small Laptop:** The Detail Panel transitions into an overlay or a bottom sheet to preserve the map's readability.
- **Mobile:** Single column stack. The path becomes a vertical timeline.

## Elevation & Depth

This design system avoids heavy shadows and skeuomorphism, relying instead on **Tonal Layers** and **Soft Ambient Shadows**.

- **Level 0 (App Background):** The base layer (#F6F8FC).
- **Level 1 (Cards/Panels):** Pure white surfaces (#FFFFFF) with a very soft, diffused shadow: `0 12px 30px rgba(15, 23, 42, 0.04)`.
- **Level 2 (Active States/Popovers):** Slightly more pronounced shadows to indicate temporary elevation.
- **Outlines:** Low-contrast borders (`#D8E0EE`) are used to define shapes where shadows would be too aggressive, maintaining a "paper-like" structural quality.

## Shapes

The shape language is **Rounded**, leaning towards a friendly yet professional aesthetic.

- **Large Containers (Cards):** 20px radius. Used for the main learning unit containers and the right detail panel to soften the structured layout.
- **Standard Components:** 16px radius. Used for nested sections and secondary cards.
- **Interactive Elements (Buttons):** 10px radius. A tighter radius provides a more "clickable" and precise feel for actions.
- **Status Tags:** Pill-shaped (999px) to clearly differentiate metadata from interactive buttons.

## Components

### Learning Unit Cards
The core node of the design system.
- **Background:** White with a 1px border (#D8E0EE).
- **Layout:** Horizontal layout on desktop. Left section for unit ID/Title, middle for core concepts/summary, right for status and primary action.
- **Interactive:** Hover state includes a subtle border color shift to Primary Blue.

### Buttons
- **Primary:** Solid Primary Blue with white text. 10px roundedness.
- **Secondary:** Soft Blue background (#E8EEFF) with Primary Blue text.
- **Ghost:** No background, border-only or text-only, used for secondary actions like "View Source."

### Tags & Chips
- **Status Tags:** Background color matches the semantic state (e.g., Success Background) with dark semantic text.
- **Concept Chips:** Light gray background, small text, used for "Core Concepts."

### Path Lines
- **Visuals:** 2px solid or dashed lines connecting the nodes. 
- **Feedback:** As a unit is completed, the path line color transitions from Slate to Success Green or Primary Blue to visualize progress.