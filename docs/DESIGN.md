---
name: DocIntel
description: "Dark, neutral, dense tool UI for checking answers against their sources. Near-black canvas, off-white text, one lavender accent for the logo, primary actions, focus and links. Evidence yellow marks citations and cited text and nothing else."

colors:
  bg: "#08090a"
  surface: "#0f1011"
  raised: "#18191a"
  text: "#f7f8f8"
  muted: "#9c9da1"
  control: "#6b6c72"
  divider: "#26272b"
  accent: "#5e6ad2"
  accent-hover: "#4f5bc4"
  on-accent: "#ffffff"
  info: "#8f9bff"
  evidence: "#f2c94c"
  danger: "#ff8f85"
  success: "#27a644"

typography:
  display:  { fontFamily: Inter Variable, fontSize: 48px, fontWeight: 600, lineHeight: 52px, letterSpacing: -1.2px }
  display-sm: { fontFamily: Inter Variable, fontSize: 34px, fontWeight: 600, lineHeight: 40px, letterSpacing: -0.8px }
  heading:  { fontFamily: Inter Variable, fontSize: 28px, fontWeight: 600, lineHeight: 34px, letterSpacing: -0.5px }
  title:    { fontFamily: Inter Variable, fontSize: 18px, fontWeight: 600, lineHeight: 26px }
  section:  { fontFamily: Inter Variable, fontSize: 15px, fontWeight: 600, lineHeight: 22px }
  reading:  { fontFamily: Inter Variable, fontSize: 16px, fontWeight: 400, lineHeight: 27px }
  body:     { fontFamily: Inter Variable, fontSize: 14px, fontWeight: 400, lineHeight: 22px }
  small:    { fontFamily: Inter Variable, fontSize: 13px, fontWeight: 400, lineHeight: 20px }
  caption:  { fontFamily: Inter Variable, fontSize: 12px, fontWeight: 400, lineHeight: 16px }
  data:     { fontFamily: IBM Plex Mono, fontSize: 13px, fontWeight: 400, fontVariantNumeric: tabular-nums }

rounded:
  sm: 4px
  md: 8px
  lg: 12px

spacing:
  xxs: 4px
  xs: 8px
  sm: 12px
  md: 16px
  lg: 24px
  xl: 32px
  xxl: 48px
  section: 72px
  section-mobile: 48px
---

# DocIntel design

The single source for DocIntel's visual style. Tokens are implemented once in
`frontend/src/index.css` (`@theme`) and used through Tailwind classes (`bg-surface`, `text-muted`,
`border-control`, `text-evidence`...). Components never contain hex values.

## Hard rules

1. **Dark only.** `color-scheme: dark`, no theme toggle, no light styles.
2. **Evidence yellow is only for evidence.** `evidence` (#f2c94c) marks citation markers and
   highlighted source text, nothing else: never the logo, buttons, links, focus, charts or
   decoration.
3. **Neutral text.** Text is off-white (#f7f8f8) and grey (#9c9da1), never tinted blue. Surfaces
   are neutral greys.
4. **Accessible.** WCAG AA text contrast (4.5:1, 3:1 for large text). Control borders and focus
   indicators at least 3:1. Visible focus on every control. Continuous animation only under
   `motion-safe:`.

## Colour

| Token | Value | Use | Contrast on bg / surface / raised |
|---|---|---|---|
| bg | #08090a | Page canvas. Near-black, not pure black. | – |
| surface | #0f1011 | Sidebar, panels, table heads, the two landing bands, example frames. | – |
| raised | #18191a | Hover, selected nav item, question bubble. | – |
| text | #f7f8f8 | Body text and headings. | 18.7 / 17.9 / 16.6 |
| muted | #9c9da1 | Secondary text, labels, metadata. | 7.4 / 7.0 / 6.5 |
| control | #6b6c72 | Borders of inputs and buttons. | 3.8 / 3.6 / 3.4 |
| divider | #26272b | Decorative rules and table lines. Never the only edge of a control. | 1.3 |
| accent | #5e6ad2 | Logo, primary button fill. | 4.2 as a boundary |
| accent-hover | #4f5bc4 | Primary button hover. | – |
| on-accent | #ffffff | Text on accent (4.70) and accent-hover (5.79). | – |
| info | #8f9bff | Focus ring, links, the indexing indicator, selection. | 7.9 / 7.5 / 7.0 |
| evidence | #f2c94c | Citations and cited text only (see Hard rules). bg text on it: 12.6. | 12.6 / 12.0 / 11.1 |
| danger | #ff8f85 | Errors, failed status, destructive buttons. | 9.0 / 8.6 / 8.0 |
| success | #27a644 | Ready status, "in context". | 6.3 / 6.0 / 5.6 |

Status colour never carries meaning alone: every status also has a text label or an icon with a
text alternative.

## Typography

- **Inter Variable** for all UI text and all headings, one family throughout. Self-hosted
  (`@fontsource-variable/inter`).
- **IBM Plex Mono** only for data, through the `data` utility: sizes, pages, scores, ranks,
  latency, dates, hashes. Self-hosted (`@fontsource/ibm-plex-mono`).
- Weights: 400 body, 500 labels and buttons, 600 headings. No 700+.
- Negative tracking only on display sizes (landing). App headings use `tracking-tight` at most.
- `display`, `display-sm` and `heading` are `@theme` text tokens that carry size, line height,
  tracking and weight: use the `text-display`, `text-display-sm` and `text-heading` classes.
- Limits inside sentences ("5 MB", "50 pages") are body text in Inter, not `data`.

| Token | Size / line | Use |
|---|---|---|
| display | 48 / 52, 600, −1.2px | Landing hero (`text-display-sm`, 34 / 40, −0.8px, under 640px). Exactly two lines from 1280px. |
| heading | 28 / 34, 600, −0.5px | Landing section headings and auth page titles. |
| title | 18 / 26, 600 | App page headers (`PageHeader`). |
| section | 15 / 22, 600 | Section headings inside app pages. |
| reading | 16 / 27 | Answers, source passages, landing copy. |
| body | 14 / 22 | Default UI text. |
| small | 13 / 20 | Labels, hints, metadata. |
| caption | 12 / 16 | Table heads, badges. |

## Spacing and layout

- 4px base. Steps 4, 8, 12, 16, 24, 32, 48, 72 (Tailwind 1, 2, 3, 4, 6, 8, 12, 18).
- App pages: 16px inner padding on mobile, 32px from `sm`. Content max width 64rem on every app
  page, Playground included. Landing: max width 72rem; sections have 72px vertical padding on
  desktop, 48px on mobile.
- Dense tool UI: tables over card grids, left-aligned text, no cards inside cards.
- Landing order and backgrounds: hero (`bg`); "How it works" (band); "When the answer isn't
  there" (`bg`, text left and the refusal example right from lg); "See how each stage ranks
  passages" (band, the example table full width); "What the evaluation measures" (`bg`, three
  columns); "Good to know" (`bg`, privacy and files in two columns, `divider` above); the final
  call to action (`bg`, centred, `divider` above). A band is `surface`, full width, with a 1px
  `divider` line at its top and bottom; there are exactly two, never adjacent. Each section change
  uses either a band or a divider, never both. Each section has its own layout, so the page never
  repeats heading + icon + text.
- Landing previews show the product with its own components on example data (the citation
  answer, the refusal, the Playground `ComparisonTable`), never screenshots or stock images. All
  share `components/ExampleFrame`: an "Example" caption with an optional hint, then a `surface`
  panel with a 1px `divider` border and `lg` radius. No glows or gradients. A frame on a `surface`
  band uses `tone="bg"` (the ranking example), so the frame stands out from the band and the
  expanded row's `surface` panel stands out from the frame. The others stay `surface` on `bg`. They fetch nothing and
  work signed out; any control in them really works.
- Breakpoints: Tailwind defaults. The sidebar appears from `md` (768px); the chat source panel
  docks from 1024px.
- Chat: the conversation and the question box share one reading column of about 70ch. The
  question box sits on a solid `bg` background below the conversation. Questions are right-aligned
  `raised` blocks; answers are full width with no box, at reading size (16px/1.7). The docked
  source panel is 400px wide on `surface`.

## Shape and depth

| Token | Value | Use |
|---|---|---|
| sm | 4px | Chips, badges, citation markers. |
| md | 8px | Buttons, inputs, menus. |
| lg | 12px | Panels, the example frame, dialogs. |

Depth comes from the surface ladder (bg → surface → raised) and 1px borders, not shadows. No
gradients, glows, glass blur or spotlight effects. No pill-shaped buttons.

## Components

- **Buttons** (`btn`, 8px radius, 14px/500, 6px × 14px padding): `btn` surface fill with a
  `control` border; `btn-primary` accent fill with white text; `btn-danger` danger fill with bg
  text; `btn-ghost` transparent, muted text, raised on hover. Disabled: 55% opacity.
- **Fields** (`field`): bg fill, `control` border, 8px radius.
- **Focus**: 2px `info` outline, 2px offset, on every control.
- **Logo**: a citation marker `[■]` in `accent`, always next to the visible name "DocIntel"
  (`components/Wordmark.tsx`); the same mark is the favicon. Sizes: `md` (20px mark, 16px name)
  in the app shell; `lg` (28px mark, 20px name) in the landing header and on the auth pages,
  where it links to "/".
- **Page header** (`components/PageHeader.tsx`): title 18px, optional one-line muted description,
  actions on the right.
- **Tables**: caption/small head in muted, `divider` row rules, numbers in `data`.
- **Citation marker**: `[n]` in `data`, evidence text; the open one has an evidence background
  with bg text.
- **Evidence passage**: 2px evidence left border, reading size.
- **Dialogs**: `components/ConfirmDialog` (native `<dialog>`).
- **Icons**: lucide-react, 16px in UI, only where they help scanning.

## Motion

Feedback only, under 200 ms (hover colour, panel toggle). Continuous indicators such as the
indexing spinner run only under `motion-safe:`.

## Content

No invented stats, testimonials, customer logos or features. Example content is labelled
"Example". Filenames and document text are shown as plain text.
