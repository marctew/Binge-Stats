# Design Uniformity spec

The shared look and feel for Marc's self-hosted web apps, taken from Binge Stats (v0.1, November 2026). Every new app follows this spec. Existing apps move to it when they're next given UI work.

The goal is that any two apps look like one family. They share:
- the same neutrals;
- the same status colours;
- the same glyphs;
- the same layout shell;
- the same way of writing.

The accent colour says which category an app belongs to (section 3.3). The app icon and name tell apps apart within a category.

> **For Claude Code:** read this file before building or changing any UI. Use the files in this folder rather than re-creating them. Section 17 is the checklist.

---

## 1. Principles

1. **Quiet chrome, loud data.** Neutrals do the structure, and colour is saved for meaning: the accent says "this is the app / this is active", and status colours say "OK / in progress / look at this / broken". Never use colour for decoration.
2. **Dark first, light equal.** Dark is the default. Light is a first-class theme, not an afterthought, and every screen is checked in both.
3. **One way to do each thing.** One button style per role, one badge per status, one empty-state pattern. Pages build from the shared components. Don't create page-specific one-offs.
4. **Phone width is a real target.** Everything works at 375px, with no sideways scroll on the page itself.
5. **Calm motion.** Hovers fade in 150ms and nothing bounces. Live data updates in place without flashing.
6. **Plain words.** UK English, sentence case, and say what happened. See section 15.

## 2. What's in this folder

| Path | What it is | Use it when |
|---|---|---|
| `DESIGN-SPEC.md` | This document | Always |
| `PWA-ICONS.md` | Home screen icons, `manifest.json` and full-screen behaviour on phones | Every app, with section 10 |
| `preview.html` | Every token, component and glyph on one page, with switches for theme and accent | Open it in a browser to see the system or check a change. Click a glyph to copy its SVG. |
| `css/uniform.css` | The whole system as plain CSS: tokens, base, layout, components | Apps with no build step (e.g. Vital Signs: Flask + vanilla JS) |
| `css/tailwind.preset.js` + `css/tailwind-components.css` | The same system for Tailwind (standalone CLI, no Node) | Apps built like Binge Stats |
| `css/accents.css` | The accent families, one per category (section 3.3) | Any app that isn't in Media |
| `glyphs/svg/*.svg` | One file per glyph | Copying one in, or for docs |
| `glyphs/icons.svg` | All glyphs as a sprite: `<svg class="icon"><use href="/static/icons.svg#home"/></svg>` | Vanilla apps |
| `glyphs/glyphs.json` | Name → SVG body, grouped | Tooling, and the preview |
| `templates/macros/icons.html` | Jinja `icon(name, cls)` macro, the same call as Binge Stats | Jinja apps |
| `templates/macros/ui.html` | Jinja components: page_header, stat_tile, empty_state, tabs, badge, progress, banner, kebab, confirm_button, field | Jinja apps |
| `templates/base.html` + `partials/` | The app shell: sidebar, top bar, bottom nav, toasts, theme head and theme switch | Starting a new app |
| `js/icons.js`, `js/toast.js`, `js/chart-palette.js` | Glyph strings, toasts, and chart colours for vanilla JS | Apps without Jinja, Alpine or htmx |
| `brand/` | Each app's icon (Binge Stats, The Back Room, Encore, PodBridge, claude-ops, Muddy Paws, Docket), the app-icon template and a teal example (Vital Signs uses it) | Making an app icon |
| `tools/du_sync.py` | The updater: runs on each app's host and keeps its copy of these files on the current release (section 18) | Installing an app's updates |
| `tools/du_flask.py` + `templates/partials/design_card.html` + `js/design-card.js` | The Settings card for the updater (7.14) | Every Flask app |
| `tools/du_web.py` | Sign-in safety: the client's address, lockout, CSRF, safe `next=`, security headers (`APP-STANDARD.md` 4) | Every Flask app with a login |
| `tools/du_notify.py` | Pushes to a phone through ntfy (`APP-STANDARD.md` 15) | Apps that send them |
| `tools/du_mqtt.py` | Showing an app in Home Assistant over MQTT (`APP-STANDARD.md` 16) | Apps with entities there |
| `tools/du_auth.py` + `templates/partials/sso_button.html` + `sso_card.html` | Sign in with Pocket ID: the login button and the Settings card (`APP-STANDARD.md` 14) | Apps that take single sign-on |
| `tools/release.py` + `tools/try_first.json` | Signs a release, sends it to the apps that go first, then to the rest (18.1) | Publishing a change, on Marc's PC |
| `tools/du_lint.py` | Checks an app against this spec: colours, copied parts, headers, phone width, a clean install (18.3) | After changing an app |
| `tools/check_css.py` + `tools/css_known.json` | Contrast, and `uniform.css` against its Tailwind twin (18.3) | After changing either |
| `tools/check_parts.mjs` | The shared parts in a real browser: phone widths, both themes, the sign-in page, Undo (needs node and playwright) | After changing the CSS or `js/toast.js` |
| `tools/check_release.py`, `tools/check_du_lint.py` | Checks for those two tools | After changing either |
| `tools/check_du_sync.py` | Checks for the updater against fake releases (Linux, as root) | After changing the updater |
| `tools/check_du_auth.py` | Checks for `du_auth.py` against a fake Pocket ID | After changing `du_auth.py` |
| `tools/pocketid_app.py` + `tools/pocketid_inbox.py` | Setting an app up in Pocket ID (its client, group and secret), and receiving the secret sealed on the app's LXC (`APP-STANDARD.md` 14) | Run on 707 and the app's LXC, copied by hand; not by the updater |
| `tools/check_pocketid_app.py` | Checks for both against a fake of Pocket ID's admin API | After changing either |

The plain CSS and the Tailwind version use **the same class names**. Markup written for one works with the other.

## 3. Colour

All colours are CSS custom properties holding space-separated **R G B** triples, so any of them can take an alpha: `rgb(var(--accent) / 0.15)`, or `bg-accent/15` in Tailwind. The theme is set by `<html data-theme="dark|light">`.

### 3.1 Tokens

| Token | Dark | Light | Used for |
|---|---|---|---|
| `--bg` | `#090b11` | `#f5f6fa` | Page background |
| `--surface` | `#11141d` | `#ffffff` | Cards, sidebar, menus |
| `--surface-2` | `#191d29` | `#f0f2f7` | Inputs, hovers, wells, image placeholders |
| `--border` | `#272c3b` | `#dee2eb` | Every hairline (1px) |
| `--text` | `#e8ebf2` | `#141721` | Body text, values |
| `--muted` | `#929aaf` | `#5f677d` | Secondary text, labels, idle nav, table headers |
| `--faint` | `#7d869c` | `#646c81` | Hints, placeholders, idle icons, counts in brackets |
| `--accent` | `#8b5cf6` | `#7c3aed` | Primary buttons, active nav, focus rings, links on hover |
| `--accent-2` | `#ec4899` | `#db2777` | Gradient partner only (never on its own) |
| `--on-accent` | `#ffffff` | `#ffffff` | Text on a filled accent button |
| `--success` | `#34d399` | `#046c4e` | Done, online, running, OK |
| `--info` | `#38bdf8` | `#036196` | In progress, neutral information, "streaming" |
| `--warning` | `#fb923c` | `#a03a08` | Degraded, needs a look, paused |
| `--danger` | `#f87171` | `#b41818` | Failed, offline, destructive actions |

In Binge Stats these status colours are called `play`, `stream` and `transcode`. The Tailwind preset keeps those as aliases, so Binge doesn't need to change.

### 3.2 How alpha is used

Keep to these steps so tints look the same everywhere:

| Alpha | For |
|---|---|
| `/10` | Banner background |
| `/15` | Badge and stat-icon tint, active nav background |
| `/20` | Active tab or segment, a toast's error background, the primary button's glow |
| `/25` | Badge inner ring |
| `/30` | Banner border, input focus ring |
| `/60` | Surface glass (sidebar), focus-visible ring on buttons, ghost button fill |
| `/90` | Primary button hover, bottom nav glass |

### 3.3 Accent families: one per category

The accent says what kind of app this is. Apps are grouped into the same five categories as the Home Links page, and every app in a category uses that category's family. Apps in the same category are told apart by their icon and name (section 10), never by a different accent.

Each app only overrides `--accent`, `--accent-2` and `--on-accent`. Neutrals and status colours **never** change per app.

| Category | Family | Class | Dark | Light | Button text |
|---|---|---|---|---|---|
| Media | Violet → pink (default) | none | `#8b5cf6` → `#ec4899` | `#7c3aed` → `#db2777` | white (4.2 / 5.7) |
| Downloads | Blue → indigo | `accent-blue` | `#3b82f6` → `#6366f1` | `#2563eb` → `#4f46e5` | white (3.7 / 5.2) |
| Infrastructure | Graphite (slate) | `accent-graphite` | `#cbd5e1` → `#64748b` | `#334155` → `#64748b` | **dark** in dark theme (13.2), white in light (10.4) |
| Home | Teal → cyan | `accent-teal` | `#14b8a6` → `#06b6d4` | `#0f766e` → `#0e7490` | **dark** in dark theme (7.9), white in light (5.5) |
| Files and tools | Fuchsia → purple | `accent-fuchsia` | `#d946ef` → `#a855f7` | `#a21caf` → `#7e22ce` | **dark** in dark theme (5.7), white in light (6.3) |

The numbers in brackets are contrast ratios for the button text, checked in each theme. To apply a family, load `css/accents.css` and put its class on `<html>`.

**Which category an app is in:** pick by what you do there, not what it touches. An app that fetches media is Downloads; one you watch, browse or read stats in is Media.

| Category | Custom apps |
|---|---|
| Media | Binge Stats, The Back Room, PodBridge, Pinnarr, Headroom, Pitwall |
| Downloads | Encore, iPlayer Downloader |
| Infrastructure | claude-ops, SafeHarbour, DoorMan |
| Home | HomeForm, Vital Signs |
| Files and tools | Patchbay, Aviary, Quiz |

Vital Signs is Home: it's a screen and device app, already built teal. It moves from Media to Home on the Home Links page.

**Notes on the two quieter families:**
- **Graphite** sits close to `--text`, so its active nav and selected states read through the tint background and the accent glyph rather than the hue. Check active versus hover in both themes.
- **Fuchsia** is 34° of hue from Media's violet. They're distinct as buttons, but check them side by side in `preview.html` before using one next to the other.

**Don't use** green, amber, orange, red or sky as an accent. They would be read as success, warning, danger or info. That's why the Home Links colours for Media (amber), Infrastructure (orange) and Home (green) change to the families above. If a new family is ever needed:
- check white or dark button text reaches at least 3.5:1, and 4.5:1 is better;
- check the accent shows against `--surface` in both themes (at least 3:1);
- check it's at least 30° of hue from every other family and status colour;
- add it to `accents.css`, `preview.html` and this table.

### 3.4 Gradient

The brand gradient runs `accent → accent-2`. Use it in exactly these places:
- the second word of the app name;
- progress fills;
- the avatar fallback;
- the app icon.

Don't put it on buttons, backgrounds or headings.

## 4. Typography

- **Font stack:** `Inter, ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`. Inter isn't bundled; it's used if it's installed, and Segoe UI or San Francisco otherwise. To make it exact everywhere, self-host the Inter woff2 as a pinned asset. Never load it from Google Fonts at runtime.
- **Weights:** only 400 (body), 500 (labels, buttons, nav, emphasis) and 600 (titles, values). No bold (700) and no light weights.
- **Numbers:** anything that updates or lines up uses tabular figures (`.tabular` / `tabular-nums`). That covers values, times, sizes, percentages and table columns.

| Role | Size / line | Weight | Extras |
|---|---|---|---|
| Page title (`.h1`) | 24/32 on phones, 30/36 from 640px | 600 | `letter-spacing: -0.025em` |
| Section title (`.h2`) | 16/24 | 600 | |
| Card title (`.h3`) | 14/20 | 600 | |
| Body | 14/20 | 400 | The base size. Pages are 14px, not 16px. |
| Secondary | 14/20 | 400 | `--muted` |
| Label / eyebrow (`.label`, `.eyebrow`) | 12/16 | 500 | Caps, `letter-spacing: 0.025em`, `--muted` |
| Small / hint (`.small`, `.hint`) | 12/16 | 400 | `--faint` for hints |
| Stat value (`.stat-value`) | 20/28 on phones, 30/36 from 640px | 600 | Tabular, no wrap |
| Bottom nav label | 11px | 500 | |
| Fine print (file names under a title) | 11px | 400 | `--faint`, truncated with a title attribute |

## 5. Spacing, shape and depth

- **Spacing:** a 4px grid, mostly 8, 12, 16 and 24.
  - Card padding is 16px on phones and 20px from 640px.
  - Gaps are 12px between cards and tiles (16px on desktop), and 24px between page sections.
- **Radius:** a fixed set.

| Radius | For |
|---|---|
| 8px (`--r-sm`) | Thumbnails, tab pills, segments, drag handles |
| 12px (`--r-md`) | Buttons, inputs, menus, nav links, icon tiles |
| 16px (`--r-lg`) | Cards, banners, empty states, toasts |
| Full | Badges, avatars, progress bars |

- **Borders:** every card and input has a 1px `--border` hairline. A dashed border means "a group of things, not a thing", like Binge's "Other items" rows.
- **Depth:**
  - Shadows only on things that float: menus, toasts, a card being dragged, and the primary button's soft accent glow. Cards themselves have no shadow.
  - Thumbnails get `shadow-poster`.
  - Bars that sit over content (the sidebar, top bar and bottom nav) are glass: `--surface` or `--bg` at 60–90% with an 8px backdrop blur.

## 6. Layout shell

Use `templates/base.html`, which works with either CSS.

| | Phone (< 1024px) | Desktop (≥ 1024px) |
|---|---|---|
| Navigation | Sticky top bar (icon + name, one action on the right), plus a fixed bottom nav | 256px fixed sidebar: icon + name, nav links, Collapse (6.1), then the footer (sign out, theme switch, version). Collapsed, a 72px rail of icons |
| Bottom nav | Up to 5 items. With more, the 5th is **More**, a menu holding the rest (6.2). Respects `safe-area-inset-bottom`. | Hidden |
| Content | 16px gutters (24px from 640px), 112px bottom padding so the nav never covers content | Max 1280px wide, centred, 32px gutters, 40px top padding |

### 6.1 Collapsing the sidebar

On desktop the sidebar can be collapsed to a **72px rail of icons**, giving the page the width back. Every app with a
sidebar offers it.

- **The button:** `partials/sidebar_toggle.html`, in the sidebar just above the footer: « Collapse (the glyph
  `chevron-left`, turned round to point right when collapsed, reading Expand). Load `js/sidebar.js` (plain script,
  `defer`) on every page with the sidebar.
- **Collapsed:** the brand shows its icon only; each nav link shows its glyph only, with its name as the `title`
  tooltip, so **every nav link carries `title="<name>"`**; the footer's Sign out is its glyph; the theme switch stacks
  its three buttons; the version line hides (it's on About).
- **Remembered** per browser (localStorage `sidebar`), and applied before the first paint by
  `partials/theme_head.html`, so a page never draws wide and then snaps narrow.
- **Phones** (under 1024px) have no sidebar, so nothing changes there.
- `js/sidebar.js` fires a window `resize` when it toggles, so charts and self-sizing grids redraw for the new width.
- Tailwind apps (Binge Stats) build their own shell, so they take the same rules into it rather than these classes.

- **Breakpoints:** `sm` 640px (tighter to roomier spacing) and `lg` 1024px (sidebar layout) are the layout breakpoints. `md` (768px) and `xl` (1280px) are allowed only to add grid columns or show an extra table column as space allows. Don't use them to change the shell or a component's look.
- **Page header** (`page_header`): the title and an optional one-line subtitle on the left, with actions on the right. Actions wrap under the title on phones.
- **Tiles:** 2 per row on phones and 4 from 1024px.
- **Order on a page:**
  1. page header;
  2. banners, which are for page-level problems only;
  3. what needs you, with the button that deals with it (`needs`, 7.18). Nothing needs you: leave it out;
  4. at-a-glance tiles;
  5. the main list or chart;
  6. secondary sections.
- **Sub-pages:** use the `tabs` strip, which scrolls sideways on phones and never wraps.

### 6.2 More in the bottom nav

With more than five nav items, the phone's bottom nav shows the first four and a fifth item, **More**, holding the
rest. `templates/base.html` renders it; an app with its own shell uses the same markup:

```html
<details class="menu-wrap nav-more" data-du-menu>
  <summary class="active?"><svg class="icon">…more…</svg>More</summary>
  <div class="menu">
    <a href="…" class="menu-item active?"><svg class="icon icon-sm">…</svg>Label</a>
  </div>
</details>
```

- **Styles are in `uniform.css`** (`.nav-more`): the summary looks like the other bar items (glyph over an 11px
  label, muted, no disclosure triangle, no tap highlight), and turns the accent colour while open or when the current
  page is one of the items inside it (`active` on the summary). The menu opens **upwards**, above the bar, 8px in from
  the right, and its items are rows (15px, 12px × 14px), so it never opens off the bottom of a phone screen.
- **Glyph:** `more`.
- **Closing:** `data-du-menu` with `js/confirm.js` loaded closes it on a tap outside it, or Escape (7.8).
- Apps don't add their own `.nav-more` rules: take `uniform.css`.

## 7. Components

Everything below is in `uniform.css` and `tailwind-components.css`. The Jinja macros live in `templates/macros/ui.html`. Use these; don't restyle them per page.

### 7.1 Buttons

| Class | When |
|---|---|
| `btn-primary` | The one main action in a view. At most one per card or form. |
| `btn-ghost` | Everything else: secondary actions, "Save and test", links that act like buttons |
| `btn-danger` | Destructive and irreversible actions only, and always with a confirm |
| `btn-icon` | An icon on its own (36px, or 44px on touch screens). Always has an `aria-label` and a `title`. |

- **Labels:** a verb phrase in sentence case ("Add display", "Sync now", "Save"), with no full stop and no "Click here".
- **Icons:** go on the left at 16px, and only when the icon adds recognition. Not every button needs one.
- **Busy state:** a disabled button at 50% while its request runs. Re-enable it when the request finishes.

### 7.2 Forms

- **Layout:** the label goes above (`.label`: caps, 12px, muted), the input full width, the hint below (`.hint`, faint). Use the `field` macro.
- **Secrets:** never show a saved secret. Use a password input with the placeholder "Saved – leave blank to keep", and leave it blank to keep the saved one.
- **Checkboxes:** a checkbox with a sentence label, plus a hint saying exactly what it does and doesn't do. Switches that change anything outside the app are **off by default**.
- **On/off switch:** `<label class="du-switch"><input type="checkbox" role="switch"><span>…</span></label>`, for turning something on or off. Use one where flipping it is the whole action; in a form with a **Save** button, use a checkbox.
- **Files:** `<input class="input" type="file">`; the browser's button is drawn in the app's style.
- **Errors:** come back as a flash or toast with the reason and what to do ("The URL should start with http:// or https://"). Never just "Invalid input".
- **Saving:** settings pages save per card with a **Save** button. Add **Save and test** where a connection can be tested.

### 7.3 Badges

Badges are a small pill for state or category. **Status badges keep the same meaning in every app:**

| Badge | Meaning | Examples |
|---|---|---|
| `badge-success` | Good, done, online | Online, Direct play, Done |
| `badge-info` | In progress, informational | Syncing, Direct stream, a quality like 1080p |
| `badge-warning` | Needs a look, degraded, paused | Slow, Paused, Transcode, Below cutoff |
| `badge-danger` | Broken, offline, failed | Offline, Failed |
| `badge-accent` | New, or belongs to this app | New |
| `badge-muted` | A neutral tag or source | Sonarr, Queued, Normal |

Keep the text to one or two words. Add a dot or glyph only when the badge stands alone.

### 7.4 Cards and rows

- **`.card`:** the basic surface, with a 1px border, 16px radius and no shadow.
- **List rows inside a card:** separated by hairlines (`.divide`, or `divide-y divide-border`), with 12–16px vertical padding.
- **Rows that are cards themselves**, like Binge's download jobs: 12px apart.
- **Group rows** (`.card-dashed`) stand for many hidden things. Show a count, a total and the glyph `stack`.

### 7.5 Stat tiles (`stat_tile`)

- **Contents:** an eyebrow label, a big tabular value, one sub-line (context, never a second number to compare), and an optional glyph in a 15% tint of its tone.
- **Phones:** the sub-line wraps, so it's never cut off. In `.grid-tiles` under 480px the glyph hides, because two tiles across leave no room for it beside the value.
- **Tones:** pick the tone by meaning. `accent` is the default; use success, info, warning or danger only when the number is a status.

### 7.6 Tables

- **A table or rows?** A table is for comparing numbers down a column. A list of things you open or act on is `du-rows` (7.18), which fits a phone without scrolling sideways.
- **Header cells:** caps 12px muted (`.th` / `.table th`).
- **Body cells:** 14px, with hairlines between rows and a faint hover.
- **Width:** always wrap the table in `.scroll-x` (`overflow-x-auto`) so it scrolls inside its card on phones, with `scroll-fade` (7.17) so a cut-off column fades rather than stopping dead.
- **Alignment:** numbers align right and use tabular figures.
- **Missing values:** shown as "–" (an en dash), never "null", "None" or blank.

### 7.7 Tabs and segmented controls

- **`tabs`:** navigation between sub-pages, as links. The active tab has an accent tint at 20%.
- **`segmented`:** a choice of 2–4 options on the same page (theme, period). Use icons or short words, with `role="radiogroup"` and `aria-checked`.

### 7.8 Menus

- **Trigger:** `kebab` (the glyph `more`) opens a `menu` of `menu-item`s, each with a 16px glyph and a verb ("Move to top", "Rename").
- **Destructive items:** go last, with the `danger` class.
- **Closing:** a menu closes on choosing an item, on clicking outside and on Escape.
- **Without Alpine:** `<details class="menu-wrap" data-du-menu><summary class="btn-icon" aria-label="More">…</summary><div class="menu">…</div></details>`, with `js/confirm.js` loaded. Nothing else to write: it opens below its button, or above when there's no room (clear of the bottom nav), floats over cards and tables that would clip it, stays with its button as the page scrolls, and only one is open at a time.
- **A button at the left of its row:** `class="menu left"`, so the menu lines up with its left edge and opens to the right.
- **Asking first from a menu:** put `data-confirm` on the item's form as usual (7.10). The menu closes and the question shows beside the menu's button.
- **Live pages:** pause live polling while a menu is open, so the menu isn't wiped out (see 8.3).

### 7.9 Progress

- **Shape:** a 6px track (8px for the main item on a card) with the brand-gradient fill, animated over 1s linear. Live progress glides between updates rather than jumping.
- **Labels:** put the percentage on the right and "done in 22 mins" below it.

### 7.10 Feedback: banners, toasts and flashes

| Kind | For | Placement |
|---|---|---|
| **Banner** | A page-level problem that persists: a service down or a setting missing. Danger or warning. Always says what to check. | Top of `<main>`, above everything |
| **Toast** | The result of an action you just took ("Moved. It's High priority now…", "Can't reach the Pi in the garage") | Bottom centre on phones, above the bottom nav. Bottom right on desktop. Fades out after about 4.5 s, or 10 s with Undo. |
| **Flash** | The result of a full-page form post | Top of `<main>`, success or danger tint |

**Undo instead of asking.** When the server can really put something back exactly as it was (a move to Trash, an archive, a tag), do it straight away and show a toast with **Undo**, rather than asking first. Never fake it by waiting before the server is told. The toast stays for 10 seconds, and as long as the pointer or the keyboard is on it; the thing can still be put back from its own page afterwards. Use `toast(message, "ok", { action: "Undo", onAction })` in `js/toast.js`, or `undo_url` with `partials/toast.html`. Anything that can't be put back still asks first, as below, and so does anything that reaches other people or a real device.

There are no modal alerts, and never `window.confirm()`. A destructive action that can't be undone asks first with the `confirm_button` macro: an inline popover by the button with the question, **Cancel** and a danger button naming the action ("Delete this channel? Nothing more is sent to it." / Cancel / Delete channel). It closes on Cancel, Escape or a click outside. The popover floats over the page, **above the button** (below it only when there's no room above), and follows it as the page scrolls. So a scrolling table or card never clips it, gains a scrollbar or jumps to make room. `js/confirm.js` places it (`duPlace(pop, button)`), for the macro too, so Alpine apps load `js/confirm.js` as well. Use a modal only for a confirm that needs a lot of reading, and keep it rare. Apps without Alpine put `data-confirm="Question?"` on the form (or on one button) and load `js/confirm.js` (`data-confirm-tone="plain"` for a question about something that isn't destructive, such as a restart: the yes is then the main button, not red), which shows the same popover; the danger button repeats the submit button's label unless `data-confirm-yes` says otherwise. In a click handler, `if (!(await duConfirm(button, question, yes))) return;` does the same.

**Copy buttons.** `<button type="button" data-copy>Copy</button>` beside a read-only field copies it and says **Copied** (`js/confirm.js`). It works over plain `http` at home, where browsers don't offer `navigator.clipboard`, and under a strict Content-Security-Policy, which blocks `onclick`. If the browser refuses, the text is left selected and the button says so. Put `data-shown-once` on a secret shown straight after a form made it: a reload then goes back to the page instead of sending the form again.

### 7.11 Empty states (`empty_state`)

Every list and every chart has one. It has:
- a 32px glyph in a 64px rounded well;
- a title that says what's missing ("No displays yet");
- one line saying how things get there ("Install the agent on a Pi and it shows up here within a few seconds").

Never show a bare "No data".

### 7.12 Images, thumbnails and avatars

- **Thumbnails:** 2:3 posters, 1:1 squares or 16:9 art, with an 8px radius and a `surface-2` placeholder showing a faint glyph. The image fades in over the placeholder, and if it fails, the placeholder stays.
- **Avatars:** round, with the initial on the brand gradient at 60%, and the photo over it when there is one.
- **Proxying:** images from other services go through the app's own proxy, so tokens never reach the browser.

### 7.13 Drag to reorder

- **Handle:** a `drag-handle` with the glyph `grip`, on the left edge. Only the handle starts a drag, so scrolling on a phone still works (with a 150ms touch delay).
- **Library:** SortableJS, pinned.
- **While dragging:** the dragged item is at 40% opacity (ghost), with an accent ring while chosen.
- **After the drop:** the item stays where it was dropped (`is-busy` at 60% until confirmed). On an error it snaps back and a toast says why.

### 7.14 Design updater card

Every app's Settings page has a **Design system** card (`templates/partials/design_card.html`, driven by `js/design-card.js` and `du_flask.init_design`). It shows:
- the installed version and its date, and a status badge: Up to date, Update available, Waiting, Rolled back, Check failed, or Not checking (no check for three days);
- when it last checked, and the updater's last message in plain words ("v1.3 is out, but … has uncommitted changes");
- an **Automatic updates** checkbox, on by default;
- **Check now**, which installs a new release even with automatic updates off, and **Roll back to v…**, which asks first in an inline popover and turns automatic updates off.

The app never updates itself: the buttons only leave a flag file for the host's updater (section 18). Apps with their own markup can use `design-card.js` with their own classes through `data-badge`.

### 7.15 Sidebar footer, version and About

Every app's sidebar ends the same way, as Binge Stats does, so these sit in exactly the same place everywhere (`templates/partials/sidebar_foot.html`):
1. **Sign out**, a full-width nav link with the `logout` glyph. Always "Sign out", never "Log out". Leave it out only when the app has no login.
2. **The theme switch** (13).
3. **The version line**, faint 12px text linking to the About page: `v1.0.0 · b81afd5 · About`. That's the app's own version, then the short SHA of the running checkout.

The footer is 24px below the nav, with a hairline and 16px above Sign out. **Nothing else goes in it.** App-specific controls (The Back Room's index status, Rescan and player choice) sit above it in the sidebar, so the three never move.

**Version:** each app sets `__version__` in its package (`MAJOR.MINOR.PATCH`) and passes it to `du_flask.init_design(..., version=__version__)`. That also gives templates `app_version`, `app_sha()` (read from `.git` on each render, so an update shows without a restart) and `runtime_facts()`.

**About** (`/about`, behind the login, `templates/partials/about.html`), three cards side by side on desktop:
- **The app:** icon, name with the gradient half, `v1.0.0 · b81afd5`, then Python, SQLite and anything the app depends on (Plex server, worker state, MQTT broker).
- **Your data:** counts and sizes, then a hint line saying where it all lives.
- **Built with:** the stack and credits, with links, plus any small print ("Not affiliated with Plex Inc.").

A **GitHub** button sits in the page header when the repo is public or the user can reach it.

### 7.16 Maps

From Muddy Paws (`paws/static/gmaps.js`, `map.js`). Maps are Google Maps (the Maps JavaScript API), drawn by one small loader shared by every page with a map.

- **Shape:** a full-bleed map in a card with no padding (`.map-card`, `overflow: hidden`), 60vh tall between 320 and 640px, on `surface-2` while it loads. Anything else about the map (a note, a list of who's on it) sits below it in the same card.
- **Only on pages that have one.** The loader adds Google's script when a page makes its first map, and the server sends that page Google's CSP allowlist (`MAP_CSP` in `paws/web.py`, from Google's CSP guide, applied by `pages.map_page`). Every other page keeps the app's usual CSP, which loads nothing from anywhere. A page whose map has no key yet is sent without it.
- **Keys:** the element carries `data-key` (the browser key, restricted on Google's side to the Maps JavaScript API and the app's hostname) and `data-map-id`. Any other Google key stays on the server (`APP-STANDARD.md` 11).
- **Theme:** `colorScheme` is `DARK` or `LIGHT` from `data-theme` when the map is created, with `backgroundColor` set to `surface-2`. Google only reads it at creation, which is fine because the theme switch reloads the page (13).
- **Controls:** no Street View, map type or clickable points of interest; full screen on; `gestureHandling: "greedy"` so one finger pans on a phone.
- **Markers:** each person, dog or device is drawn in its chart palette slot (11), so it's the same colour on the map as on every chart. A person is a 32px round marker with their initial in white (36px for you); a dog has 10px corners instead. Both have a 2px white ring and a soft shadow, which suit both themes. A faint circle in the same colour (12% fill, 50% stroke) shows a fix's accuracy. Markers glide to a new position over 1s (12), or jump with reduced motion.
- **Map unavailable:** beside the map is a hidden `[data-map-failed]` empty state (7.11) with the glyph `alert`, titled "Map unavailable", and one line saying what to check ("Google Maps didn't load. Check the connection, or that the browser key allows this address."). It replaces the map when the script fails to load, and when Google refuses the key afterwards (Google calls `window.gm_authFailure`). Anything that works without the map (a list, a form) stays.
- **No key yet:** an empty state in place of the card ("No map yet"), telling an admin where to add the keys and anyone else that an admin does it.
- **A sketch where only the shape matters.** Lists of routes don't load a map for each card: `geo.sketch` turns the line into an SVG path (a 240 × 120 viewBox, 2:1), drawn as a 3px round-capped `--accent` stroke on `surface-2`. It costs no map loads and works without Google.

### 7.17 Scroll fade

From Binge Stats (its dashboard's "Airing this week" row). A row that scrolls sideways never cuts a card off hard at its edge: the edge fades out, so it reads as "there's more this way" rather than a mistake.

- **Where:** every sideways scroller that can hide content past an edge: card rows (day cards, posters, sessions), tab strips (6), and wide tables in `.scroll-x` when they're wider than their card on a phone. Add the class `scroll-fade` beside whatever makes it scroll (`.scroll-x`, or `overflow-x-auto` in Tailwind).
- **What it does:** a 48px mask gradient on the side that has more to scroll. At the start only the right edge fades; part way, both; at the end the right fade goes and the last item shows in full. It eases in and out over 0.2s (none with reduced motion).
- **How:** `js/scroll-fade.js` sets `data-fade-l` and `data-fade-r` from the scroll position, on load, scroll and resize, after an htmx swap and when a row's size changes. A page that changes a row some other way calls `duScrollFade()`. Without the script nothing fades, which is the old look, not a broken one.
- **Not** a gradient overlay in a colour: the mask fades the content itself, so it works on any background, in both themes, with no extra elements.

### 7.18 Lists, filters and what needs you

From DU 2.0. Class names start `du-`, because apps already had a `.chip`, a `.tl` and a `.card-head` of their own. **When an app takes one of these, delete its own version in the same change.** All of them are on `preview.html`. The CSS is the same block of text in `uniform.css` and `tailwind-components.css`, and `check_css.py` fails if the two differ.

| Part | Class | For |
|---|---|---|
| Needs you | `du-needs` (warning), `du-needs-danger`, `du-needs-success`, `du-needs-quiet`; the `needs` macro | What to act on, first on the page, with its button. At most three; more than that is a list. Quiet is for a nudge that isn't a problem; success for good news with something to do, such as a film that's ready |
| Filter chips | `du-chips` > `du-chip`; the `chips` macro | Filters with counts. A link with `aria-current="true"`, or a button with `aria-pressed`. One row that scrolls sideways, with `scroll-fade` |
| Radio chips | `label.du-chip` > `input type="radio"`, `span` | One of a few in a form, where a drop-down would hide the choices. It's a real radio, so it posts and works from the keyboard. In a `fieldset` with a `legend` |
| Rows | `du-rows` > `du-row` > `du-row-lead`, `du-row-main` (`du-row-title`, `du-row-sub`), `du-row-end` | Lists of things. The lead takes a `tone-*`. The title is one line, with `title` holding the full text; the sub-line wraps |
| Card head | `du-card-head` | A card's title and its action, above rows |
| Bulk bar | `du-bulkbar` | "3 picked" and what to do with them. Only there while something's ticked. Sits above the bottom nav |
| Timeline | `ol.du-timeline` > `li` > `time`, `div` | What happened, in order |
| Bars | `du-bar` > label, `du-bar-track` > `i`, value | A few shares side by side. More than about eight is a chart (11) |
| Names and values | `dl.du-kv`; the `kv` macro | Details. A missing value is – |
| Columns | `du-stack`, `du-cols-2`, `du-cols-3`, `du-cols-main` | One column on phones, side by side from 1024px. `main` is two thirds and one third |
| Settings | `du-settings` | One column of cards, up to 720px wide |
| Sign-in page | `body.du-signin` > `main.card`, with `du-signin-brand` | Pages outside the shell: sign in, first set-up |
| Nav count | `du-nav-count`, `du-nav-count-danger` | How many are waiting, inside a nav item, in the sidebar and the bottom nav alike. Empty or `hidden` shows nothing. Give it an `aria-label` that says what it counts |
| Quiet count | `du-nav-count-quiet` | How many there are, with nothing to do about it: a library's 412 albums. The accent one is for things that are waiting |
| Folding card | `details.card.du-fold` > `summary` (title, `du-fold-end`), `card-pad` | A section most people skip, or one that's long. The end of its heading can say what's inside ("22:00 to 07:00"). Never hide something that needs attention in one |
| Text | `du-truncate`, `du-mono` | One line cut with … (put the full text in `title`); code, IDs and paths |
| Top bar name | `topbar-brand`, with `brand` | The icon and name in the phone's top bar |

`sr-only` and `text-success`, `text-info`, `text-warning` and `text-danger` are in `uniform.css` too, under Tailwind's names.

## 8. States and live data

### 8.1 Interaction states

| State | Look |
|---|---|
| Hover | `surface-2` background or one step brighter text, over 150ms |
| Focus | Keyboard focus only (`:focus-visible`): a 2px accent ring at 60%. Inputs: an accent border at 70% plus a 2px ring at 30%. |
| Active / selected | Accent tint (15–20%), with the glyph in the accent colour |
| Disabled | 50% opacity, no pointer |
| Busy | 60% opacity, no pointer (`is-busy`) |

### 8.2 Loading

- **First load:** render from the server, so pages aren't empty while they load.
- **Waits over about a second:** a one-line "Reading … for the first time…" in a card. Use the glyph `buffer` spinning only for something actively being worked on.
- **No skeleton screens.**

### 8.3 Live pages

- **Updating:** htmx `hx-trigger="every 2s [!document.hidden]"`, or 3s for heavier pages, swapping the inner HTML of one container.
- **Pausing:** stop polling while the tab is hidden, and while the user is dragging or has a menu open.
- **Optimistic moves:** show the change at once, then poll faster (every 0.5s) until the server's read confirms it. Ignore older snapshots in the meantime, so nothing jumps back.
- **Stale data:** say so: "Last read 3m ago: is the worker running?" in the warning colour.

## 9. Glyphs

There are 82 glyphs in `glyphs/`. Binge Stats' set is the core; the rest were added for other apps in the same hand.

### 9.1 Drawing rules: every glyph, no exceptions

- 24 × 24 viewBox, drawn inside about 2–22.
- **Stroke 1.8**, `stroke-linecap="round"`, `stroke-linejoin="round"`, `fill="none"`, `stroke="currentColor"`.
- Filled shapes only for:
  - play and pause (solid), which read better filled;
  - dots of about 1.2–1.3 radius (grip, more);
  - brand marks.
- Corners on rectangles: rx 2 (rx 1.5 for small squares).
- One idea per glyph, with no text, no gradients and no second colour.
- Colour comes from `currentColor`:
  - `--muted` when idle;
  - `--text` on hover;
  - `--accent` when active;
  - a status colour only inside a matching tint (a stat icon, a banner).

### 9.2 Sizes

| Size | Where |
|---|---|
| 16px | Inside buttons, menu items, badges, the theme switch |
| 20px | Nav, list rows, stat tiles, banners (the default) |
| 32px | Empty states |
| 24px | Glyph previews only |

### 9.3 The set

| Group | Glyphs |
|---|---|
| Navigation | `home` `grid` `activity` `history` `chart` `bulb` `users` `user` `stack` `bell` `settings` `menu` `more` `logout` |
| Actions | `plus` `pencil` `trash` `x` `check` `search` `filter` `refresh` `upload` `download` `send` `copy` `link` `external` `eye` `lock` `power` `grip` `to-top` `to-bottom` `star` `tag` `undo` |
| Files and views | `folder` `file` `file-text` `archive` `move` `list` `cube` (a 3D model) |
| Direction | `chevron-up` `chevron-down` `chevron-left` `chevron-right` |
| Status | `info` `alert` `check-circle` `bolt` `buffer` `clock` `calendar` |
| Media and playback | `play` `pause` `stop` `previous` `next` `shuffle` `repeat` `volume` `mute` `tv` `film` `image` `music` |
| Devices and network | `device` `monitor` `server` `chip` `lan` `wan` `door` `headset` (a VR headset) `headphones` `mic` |
| Maps and outdoors | `map` `route` `pin` `paw` |
| Weather | `sun` `cloud` `rain` `wind` `thermometer` |
| Theme | `sun` `moon` `monitor` |
| App-specific, don't reuse | `plex` (the Plex mark), `home-assistant` |

### 9.4 Fixed meanings

Use the same glyph for the same idea in every app:

| Idea | Glyph | Idea | Glyph |
|---|---|---|---|
| Home / overview | `home` | Settings | `settings` |
| Dashboard of many things | `grid` | Live now / activity | `activity` |
| Past events / log | `history` | Stats / graphs | `chart` |
| Insights / ideas | `bulb` | People | `users` / `user` |
| Libraries, groups, "other items", More | `stack` | Notifications / alerts setup | `bell` |
| A row's own actions | `more` (⋮) | Mobile menu | `menu` (☰) |
| Add | `plus` | Edit | `pencil` |
| Delete | `trash` | Close / remove from list | `x` |
| Sync, re-read, retry | `refresh` | Test-send a notification | `send` |
| Open in another app | `external` | Copy to clipboard | `copy` |
| Problem / warning | `alert` | Done / OK | `check` / `check-circle` |
| Working on it (spins) | `buffer` | Fast, hardware, power-user | `bolt` |
| Screen / display / client device | `monitor` / `device` | Server / host | `server` |
| On the local network | `lan` | Over the internet | `wan` |
| A way in from outside (port forwards, access) | `door` | | |
| Turn on or off, restart | `power` | Secret / locked setting | `lock` |
| Reorder by dragging | `grip` | Send to top / bottom | `to-top` / `to-bottom` |
| A map view | `map` | A planned or saved route | `route` |
| A place or position | `pin` | Dogs / pets | `paw` |
| Undo the last change | `undo` | Move to another folder | `move` |
| A folder / a file | `folder` / `file` | A text document / an archive (zip) | `file-text` / `archive` |
| List view (beside `grid` for grid view) | `list` | A 3D model (3MF, STL) | `cube` |
| A voice in your ear, a voice radio | `headphones` | A microphone, talking to the app | `mic` |

### 9.5 Adding a glyph

1. Draw it to 9.1. Start from the nearest existing glyph so it matches in weight.
2. Name it in lower kebab-case after the idea, not the picture (`external`, not `arrow-box`).
3. Add it to **all** the outputs:
   - `glyphs/svg/<name>.svg`;
   - the `icons.svg` sprite;
   - `glyphs.json` (in a group);
   - `templates/macros/icons.html`;
   - `js/icons.js`.
4. Add it to the table above, and to 9.4 if it carries a fixed meaning.
5. Check it in `preview.html` in both themes, next to its neighbours.

## 10. App identity

- **App icon:** start from `brand/app-icon-template.svg`.
  - A 64 × 64 tile with a 16px radius and a diagonal gradient in the app's accent family.
  - One white glyph on the inner 36 × 36, filled with rounded corners.
  - Depth from opacity steps (0.7, 0.85, 1), never from extra colours.
  - It's the favicon, the sidebar logo (32px) and the top bar logo (28px).
- **Name:** two words. The first is in `--text` and the second has the brand gradient ("Binge **Stats**"), at semibold with tight tracking.
- **Tab title:** "Page · App name".
- **`theme-color` meta:** matches `--bg` for the current theme.
- **Home screen:** the touch icons, `manifest.json` and full-screen tags are in `PWA-ICONS.md`. They're made from the app icon with a square tile.

## 11. Charts

These are Apache ECharts with one shared theme, from Binge Stats' `static/js/charts.js`. The colours are in `js/chart-palette.js`.

- **Categorical palette:** 8 slots, in a fixed order, validated against the card surfaces in both themes.
  - **Colour follows the entity, not its rank.** Give each series a stable slot from the server, so the same person or device is the same colour on every chart.
  - "Other" is always `OTHER` grey and comes last.
- **Sequential** (heatmaps): one hue, blue, with low values fading toward the surface.
- **Bars:** at most 24px thick, with 4px rounded ends, and a 2px surface-coloured gap between stacked segments.
- **Axes and grid:** solid hairline gridlines in `--border`, axis text in `--muted` at 11–12px, and no axis lines where the gridlines do the job.
- **Legend:** only with two or more series.
- **Tooltip:** every chart has a hover tooltip, using the app's number formats (section 15).
- **Empty state:** every chart has one (7.11), drawn in place of the chart, not as an empty axis.
- **Theme switching:** charts read the tokens at render time, and redraw when the theme flips (the "system" preference reloads the page).

## 12. Motion

| Movement | Timing |
|---|---|
| Hover and colour changes | 150ms `cubic-bezier(0.4, 0, 0.2, 1)` |
| Toasts, menus and popovers fading | 150–300ms opacity only, no slide or scale |
| Progress and live values | 1s linear (or the poll interval), so they glide between updates |
| Drag and reorder | 150ms (SortableJS `animation: 150`) |

- **Spinners:** only `buffer`, only while something is actively working.
- **Reduced motion:** with `prefers-reduced-motion`, everything is instant (`uniform.css` does this).

## 13. Themes

- **Three preferences:** Dark (the default), Light and System. They're stored per user if the app has logins, otherwise in `localStorage` under "theme". The control is the sun / moon / monitor segmented control in the sidebar footer.
- **Setting the theme:** `data-theme` is set before first paint by the inline script in `partials/theme_head.html`, so the wrong theme never flashes. "System" follows the OS and reloads when the OS flips, so charts redraw. It doesn't reload for the flip Chrome makes when it previews a print (it previews in the light scheme), which would shut the print dialog.
- **With no inline scripts:** set `theme_js` to the address of `js/theme.js` for every template (`"js/theme.js" = "<app>/static/design/theme.js"` in `[files]`, 18.1). `theme_head.html` and `theme_switch.html` then load it instead of their own inline scripts, so the Content-Security-Policy is `script-src 'self'` with no hashes to keep in step. It's loaded without `defer`, before the stylesheets, so nothing flashes. An app that isn't Jinja loads the file itself; its top says how. Not setting it changes nothing.
- **Checking both:** every screen is checked in both themes. The usual traps:
  - images or maps that only suit one theme. Binge darkens OpenStreetMap tiles in dark mode with a CSS filter; Google maps take the theme as their colour scheme (7.16).
  - hard-coded `white` or `black`, or any hex. Use tokens. The only exceptions are:
    - text on a filled accent (`--on-accent`) or danger button;
    - the app icon;
    - another service's brand mark used as that service's sign-in button (Binge's Plex-gold button);
    - HTML bars that mirror the chart palette (11);
    - map backgrounds behind themed tiles;
    - the thin white rings round posters and map markers, the white initial on a marker, and the white knob of a switch, which suit both themes;
    - white text and icons on a dark scrim over artwork (a thumbnail's duration label, a ☆ over a poster), since the artwork is the same in both themes.
- **Print, where it matters:** print forces light tokens (Binge's Wrapped).

## 14. Scrollbars

Scrollbars are thin, rounded and quiet until hovered, and they follow the theme. The styles are in both CSS files.
- **Chromium and Safari:** a 12px bar with a 6px thumb inset by a transparent border, at `--faint` 35%, rising to `--muted` on hover and `--accent` while dragging.
- **Firefox:** `scrollbar-width: thin` plus the same colours.
- **Sideways strips** (tabs, carousels): an 8px bar.

## 15. Writing

- **UK English:** colour, organise, centre, licence (the noun). Use £, metric units and dates as 4 Nov 2026.
- **Case:** sentence case everywhere: titles, buttons, menu items, labels. Labels and buttons have no full stop. Hints and messages are full sentences with one.
- **Voice:** plain and direct, and say what happened and what's next.
  - "Saved. The displays pick it up on their next poll."
  - "Can't reach Sonarr: check the URL and API key."
  - Avoid "Oops!", "Successfully", "Please", exclamation marks and blaming the user.
- **Errors** say what failed and where to look. They don't give a stack trace, an HTTP code on its own, or "Something went wrong" (unless that's genuinely all that's known, and then say what to try).
- **Switches** say exactly what they do and don't do: "It only changes the order; nothing is ever deleted or paused."
- **Formats:**

| Thing | Format |
|---|---|
| Counts | 1,284 (en-GB grouping) |
| Sizes | 560 MB, 1.4 GB, 1.8 TB. Binary units, labelled MB/GB/TB as people expect. One decimal from GB up. |
| Speeds | 108.4 MB/s, with Mbit/s small beside it where bandwidth matters |
| Durations (ETA) | "45 secs", "22 mins", "1h 02m", "6h 22m", "1d 6h" |
| Elapsed / watch time | "59s", "20m 00s", "3h 20m", "1d 17h"; in tight columns "41h 40m" |
| Relative time | "just now", "3m ago", "2h ago", "1d ago". Past a week, show the date. |
| Dates | 4 Nov 2026. Day names only within the week ("Tuesday"). |
| Times | 24-hour, 21:04, in the user's time zone (stored in UTC). |
| Percentages | Whole numbers (62%), with one decimal only when it matters (99.8% uptime) |
| Missing | – (an en dash) |

## 16. Accessibility and phones

- **No zoom on focus:** iOS zooms into any text field under 16px when it's tapped. `uniform.css` and `tailwind-components.css` make every typed field (input, select, textarea) 16px on `pointer: coarse`, with `!important` so no app style can undo it. Never use `maximum-scale=1` or `user-scalable=no` instead: that blocks pinch zoom.
- **Day and time boxes:** iOS gives these a width and height of their own, so side by side on a phone they overlap. `.input` turns that off in both CSS files. Don't fix it again in an app.
- **Touch targets:** at least 44px on touch devices. `btn-icon` grows on `pointer: coarse`, and the bottom nav items are full height.
- **Contrast:**
  - body, muted, faint and status text pass AA (4.5:1) on every background in both themes, and so do status badges;
  - `--faint` is still only for hints, placeholders and decoration, never essential text;
  - accent button text is checked per family (3.3).
- **Labels:** every icon-only control has `aria-label` and `title`, and decorative glyphs have `aria-hidden="true"` (the macros do this).
- **Colour is never the only signal:** a badge always has a word, and a status dot has a label.
- **Width:**
  - no horizontal scroll at 375px;
  - tables and tab strips scroll inside their own box;
  - long names truncate with `title` holding the full text.
- **Safe areas:** use `viewport-fit=cover`, pad the top bar with `env(safe-area-inset-top)` and the bottom nav with `env(safe-area-inset-bottom)` (`PWA-ICONS.md` 3).
- **Page height on phones:** `uniform.css` sizes pages with `dvh`, plus the status bar as a home-screen app; a full-height page uses `html.full-height` and `js/fit-screen.js`. Never `overflow: hidden` on `html` or `body` (`PWA-ICONS.md` 3.1).

## 17. Building a new app: checklist

1. **Shell:** copy `templates/base.html` and `partials/`. Set the app name parts, the nav (at most 5 for phones, or use More) and the accent family for the app's category (3.3).
2. **CSS:** plain apps link `css/uniform.css` (+ `accents.css`). Tailwind apps use the preset and start `input.css` with `tailwind-components.css`. Build with the standalone CLI.
3. **Glyphs:** use `templates/macros/icons.html` (Jinja), or `glyphs/icons.svg` / `js/icons.js` (vanilla). Use the fixed meanings in 9.4.
4. **Icon:** make one from `brand/app-icon-template.svg` in the app's accent family, then the home screen icons and manifest from it (`PWA-ICONS.md`, checklist in its section 8).
5. **Pages:** build only from the components in section 7. Every list and chart gets an empty state, every action gives toast feedback, and every page-level problem gets a banner.
6. **Assets:**
   - Front-end libraries (htmx, Alpine, ECharts, SortableJS) are pinned by version and sha256 and fetched at build time.
   - No CDNs at runtime. **The one exception is Google Maps**, which can only be loaded from Google; it's allowed on pages with a map, and only those pages' CSP lets Google in (7.16).
   - Images from other services go through the app's own proxy.
7. **Check it:**
   - both themes;
   - 375px and 1280px wide;
   - keyboard focus visible;
   - each empty state;
   - an error path, with its toast or banner;
   - the words against section 15.
8. **Updates:** add the Design system card (7.14) to Settings, write the app's `/etc/design-uniformity/<app>.toml` on its host and run `du_sync.py install` (section 18).
9. **Gaps:** if something isn't covered here, build it from the tokens and components, then add it to this spec and to `preview.html`, so the next app gets it too.

## 18. Changing the system

This folder is the source of truth.
- **A change made in one app** goes back here first: tokens, a component or a glyph. The other apps then pick it up.
- **Tokens:** never fork them per app. Only the accent family differs.
- **Versions:** keep a dated line at the top of this file for each change, and note which apps have picked it up.

### 18.1 How changes reach the apps

This folder is the git repo `github.com/marctew/design-uniformity` (public: there's nothing secret in a design system).
- **Releases:** on Marc's PC, `python tools/release.py 1.37` writes `version.json` and `MANIFEST.sha256`, shows what changed, signs the manifest (18.2), tags `v1.37` and pushes. Nothing reaches an app yet. GitHub's **Prepare a release** workflow can do the first part; then `git pull` and `python tools/release.py sign 1.37`. Answered no, or hit the wrong key at the question? Run the same command again.
- **Two apps go first:** `python tools/release.py next 1.37` points the `next` tag at it. Docket and Headroom have `channel = "next"`, so they take it that night, or straight away with **Check now**. To try it on any other app, pin that app (`channel = "v1.37"`).
- **Going live:** `python tools/release.py promote 1.37` checks those two over the LAN: `/healthz`, that a wrong password is refused rather than crashing (one try on each), and that the design files they serve are v1.37's. If they are, it points the `stable` tag at it. An app busy at the time takes new Python on its next restart, so give them a night when a release changes `du_*.py`. GitHub caches tag downloads for a minute or so, so a Check now straight after promoting can still say "Up to date"; try again a minute later. Every app on `stable` picks it up in its nightly check (02:30 plus up to 2 hours, spread out), or straight away with **Check now**.

On each app's host, `du_sync.py` (installed in `/opt/design-uniformity`, run as root by systemd):
1. downloads the release's tarball from GitHub, checks the manifest's signature (18.2) and every file against the manifest, and refuses a version older than one the app has already had, unless it's a roll back or a version pinned by hand;
2. stops if the app's repo has uncommitted changes, or is behind its branch on GitHub (deploy those commits first: its own deploy doesn't pull, and committing on top would leave it diverged), and says so on the card;
3. backs up the app's current copies, then copies the new files to where the app's config says;
4. **commits and pushes them to the app's own repo**, so the app's `git pull` and builds never fight the change, and its published image gets it in its next release;
5. runs the app's deploy command (its own update script or a restart) and waits for its health URL. If only documents changed (`*.md` and `tools/check_*`), it skips this and leaves the app running;
6. if the app doesn't come back healthy, puts the old copies back, commits that, and deploys again.

Each app has `/etc/design-uniformity/<app>.toml` on its host:

```toml
app = "The Back Room"
repo = "/opt/hmm-browser"              # the app's git working copy
state_dir = "/var/lib/hmm-browser/design"  # status.json, prefs.json and the Check now flags
channel = "stable"                     # "next" for the apps that go first, or a tag like "v1.1" to pin
deploy = "scripts/update.sh --if-idle" # optional; the app's own deploy (APP-STANDARD.md 6)
health = "http://127.0.0.1:8765/healthz" # anything below 500 counts as up
# state_owner = "claude"               # the user the app runs as, by name (Docker: whoever has the container's uid)
# push = false                         # commit only

[files]                                # release path = where it goes in the repo; a trailing / copies a folder
"css/uniform.css" = "backroom/static/design/uniform.css"
"js/design-card.js" = "backroom/static/design/design-card.js"
"tools/du_flask.py" = "backroom/du_flask.py"
```

`APP-STANDARD.md` 7 has a standard app's whole config.

**A new shared file** isn't picked up until an app's config names it. In this order: publish the release that has it, add its `[files]` line on the app's host, then use it in the app. A line for a file the current release hasn't got stops that app's updates.

`du_sync.py install <config>` writes the units: `du-sync-<app>.timer` (nightly) and `du-sync-<app>.path` (runs as soon as the card leaves a flag). `du_sync.py status <config>` prints where it stands. The updater's own record of the versions, its lock and its backup are in `/var/lib/design-uniformity/<app>/`, which only root can read: the app's user can write to `state_dir`, so nothing there is trusted. Design files in an app are never edited there: change them here, release, promote.

**claude-ops** controls the Proxmox host, so it never takes the JavaScript automatically: its copy is updated by hand.

**Holding and sending from Control Room** (DU 2.6). Put Control Room's address in `/etc/design-uniformity/control` on an app's host, by hand, owned by root:

```
http://<control room>:8800
```

then run `sudo python3 du_sync.py install /etc/design-uniformity/<app>.toml` once more, for the timer that asks. From then on:
- **Every five minutes, and after every run, the updater reports** which release the app is on, how the last run went and why, which commit it's on, and whether that's behind GitHub or has uncommitted changes. Control Room shows it on Design versions.
- **Hold:** the nightly update waits. **Check now** and **Roll back** on the app itself still work.
- **Send now:** the app updates at its next report, held or not, as if Check now had been pressed.
- **That's all it can do.** The answer is two yes-or-noes. It can't choose a release, a file or a command, and signatures (18.2) are checked as always. No answer, or one that makes no sense, counts as no hold, so Control Room being down never stops an update.
- Without the file, nothing is sent anywhere.

### 18.2 Signed releases

The updater runs as root on every app's host, so whoever can publish a release can run code there. A signature means getting into the GitHub account isn't enough.

- **The private key** is only on Marc's PC, with a passphrase. Make it once, in PowerShell: `ssh-keygen -t ed25519 -f "$env:USERPROFILE\.ssh\design-uniformity" -C design-uniformity` (`~` doesn't work there). Keep a copy, and its passphrase, in Vaultwarden.
- **The public key** is on each app's host in `/etc/design-uniformity/allowed_signers`, owned by root. `python tools/release.py signers` prints the line. It's put there by hand and no release can change it.
- **What gets refused:** with the key there, a release whose signature is wrong is always refused. An unsigned one is refused only when `/etc/design-uniformity/require_signature` exists too. Without the key, signatures aren't checked.

Setting a host up:
1. Put the line in `allowed_signers`: `sudo install -m 644 -o root -g root allowed_signers /etc/design-uniformity/`.
2. Wait until the version Roll back would use is signed as well, so two signed releases have been in.
3. `sudo python3 /opt/design-uniformity/du_sync.py verify /etc/design-uniformity/<app>.toml` checks both and says **Ready**.
4. `sudo touch /etc/design-uniformity/require_signature`.

**If the key is lost or stolen:** make a new one, then replace the line in `allowed_signers` by hand on every host, all in one go when it's stolen. Never send a new key out in a release. Versions signed with the old key are then refused, so Roll back stops working until two releases have been signed with the new one; to roll back before that, remove `allowed_signers` and `require_signature` on that host, roll back, and put them back.

### 18.3 Checks

`.github/workflows/checks.yml` runs every `tools/check_*` that checks this repo, on every push.

- **`check_css.py`:** 4.5:1 contrast for text, badges and buttons on every background, both themes and every accent; and the same tokens and classes in `uniform.css` and `tailwind-components.css`. What fails today is listed in `css_known.json`, which may only get shorter. After fixing one, run it with `--write` and read the diff.
- **`du_lint.py <app's checkout>`:** colour names that don't exist, stray hex colours, shared parts copied or changed in the app, a script that would run twice (`APP-STANDARD.md` 2), a page link made in a background job with no request to make it with, and an app's own ntfy or MQTT code. `--start` also installs the app from scratch in a temp folder and starts it with no data, then checks its response headers and that pages fit a 375px phone; `--url` checks a running one. Mark a colour that's meant to be there with a `du-ok` comment saying why. Keep its results out of this repo: it's public.

| Date | Change | Apps up to date |
|---|---|---|
| 2026-11-04 | First version, from Binge Stats | Binge Stats (source) |
| 2026-11-04 | Accents are now one per category. Added graphite (Infrastructure) and fuchsia (Files and tools). | Binge Stats (no change needed) |
| 2026-11-04 | Added the updater (`tools/du_sync.py`), the Design system card (7.14) and releases from GitHub (18.1). Added `.row`, `.row-between` and the plain-CSS helpers to the Tailwind entry. | – |
| 2026-11-04 | Added `confirm_button` and the `.confirm` popover (7.10), which replace `window.confirm()`. `md` and `xl` are allowed for grid and table columns only (6). Listed the allowed hard-coded colours (13). | Binge Stats |
| 2026-11-04 | Added `js/confirm.js` (7.10), the inline confirm for plain forms, and the `image` glyph. | Vital Signs |
| 2026-11-04 | The Tailwind entry makes `[hidden]` always win, as uniform.css does, so a hidden banner stays hidden. | Binge Stats |
| 2026-11-04 | The sidebar footer and About page (7.15), from Binge Stats: `partials/sidebar_foot.html`, `partials/about.html`, and `du_flask` now provides `app_version`, `app_sha()` and `runtime_facts()`. | The Back Room, Vital Signs, PodBridge |
| 2026-11-04 | `duConfirm(button, question, yes)` in `js/confirm.js`: the inline confirm for click handlers, in place of `window.confirm()`. The `star`, `tag` and `headset` glyphs, and The Back Room's icon. | The Back Room |
| 2026-11-04 | The Design system card sends a CSRF token (`data-csrf`, as `X-CSRF-Token`) for apps that check one on every POST. White text on a dark scrim over artwork is an allowed hard-coded colour (13). | PodBridge |
| 2026-11-04 | Added `APP-STANDARD.md`: how every app is built, run and deployed, with The Back Room as the reference app. The 18.1 example now uses `/healthz` and `scripts/update.sh`. | The Back Room |
| 2026-11-05 | `APP-STANDARD.md`: every app is done, and claude-ops is recorded as the second exception (FastMCP and Docker, the look inlined by hand, no updater). Encore, PodBridge and claude-ops icons added to `brand/`. | claude-ops |
| 2026-11-05 | The `map`, `route`, `pin` and `paw` glyphs, in a new Maps and outdoors group (9.3, 9.4). The 9.3 table now also lists `star`, `tag`, `image` and `headset`. | – |
| 2026-11-05 | From Muddy Paws: the map component (7.16) and Google Maps as the one stated exception to no CDNs at runtime (17.6). Map markers' white ring and initial are allowed hard-coded colours (13). `APP-STANDARD.md` gains apps with more than one person (9), ingest endpoints with their own tokens (10) and secrets an admin enters in Settings (11). Docs only. | Muddy Paws (source) |
| 2026-11-06 | The outside API's shared code, lifted from Binge Stats' pilot: `tools/du_api.py`, `templates/display/base.html`, the API tokens and Webhooks cards for Settings, and `tools/check_api.py`. `API-STANDARD.md` draft 3. Apps that adopt the API add six lines to their updater config (API-STANDARD 12). | Binge Stats (source) |
| 2026-11-06 | Four weather glyphs (9.3), for Muddy Paws' weather: `cloud`, `rain`, `wind`, `thermometer`, in a new Weather group with `sun`. | Muddy Paws (source) |
| 2026-11-06 | Inline confirms (7.10) float above the button, over the page, instead of opening inside it, so a confirm in a scrolling table no longer clips or scrolls the table. The popover's text wraps even inside a `nowrap` cell. `js/confirm.js` gains `duPlace()`, which the `confirm_button` macro and `design-card.js` use. | Muddy Paws (source) |
| 2026-11-06 | The scroll fade (7.17), from Binge Stats: `scroll-fade` in both CSS files and `js/scroll-fade.js`, so a sideways row fades at the edge where there's more to scroll instead of cutting a card off. | Binge Stats (source) |
| 2026-11-06 | `API-STANDARD.md`: Encore has the API (14), with what it found (20). Through the tunnel, Cloudflare's Browser Integrity Check blocks API readers until the app's hostname has a Configuration Rule turning it off for `/api/v1/` and `/display/` (4); Encore and Binge Stats have one. `tools/check_api.py` looks headers up case-insensitively, since Cloudflare sends them in lower case. | Encore (source) |
| 2026-11-06 | Added `PWA-ICONS.md`: home screen icons, `manifest.json` and full-screen tags. The top bar in `uniform.css` pads for `safe-area-inset-top`. | – |
| 2026-11-06 | Muddy Paws and Docket icons added to `brand/`. Vital Signs now uses the teal example icon. | Muddy Paws, Docket, Vital Signs |
| 2026-11-08 | The sidebar collapses to a rail of icons (6.1): `partials/sidebar_toggle.html`, `js/sidebar.js`, and `theme_head.html` restores it before first paint. Nav links carry a `title`. Opt-in: an app gets it by adding the partial and the script. | HomeForm (first), Docket, PodBridge, Vital Signs, Muddy Paws, Box Office, The Back Room, Encore; Binge Stats in its own shell; claude-ops by hand |
| 2026-11-08 | Collapsed, the sidebar footer's theme switch drops its side margins, so its three buttons fit inside the box in the 72px rail. | Every plain-CSS app with the collapsing sidebar; claude-ops by hand |
| 2026-11-09 | More in the phone's bottom nav (6.2), from HomeForm and Muddy Paws: `.nav-more` in `uniform.css` (sits in the bar like the other items, opens upwards, rows inside), and `templates/base.html` renders it as `<details class="menu-wrap nav-more">` with the `more` glyph and a close-on-outside-tap / Escape script, in place of the Alpine menu. The shell's nav glyphs carry `icon h-5 w-5`, so they're sized with plain `uniform.css` as well as Tailwind. Apps can delete their own `.nav-more` rules once they take this release. | – |
| 2026-11-09 | Caching static files, from HomeForm: `APP-STANDARD.md` 12 (pages `no-store`, static `no-cache`, every static link versioned with `?v=<mtime>`) and 13 (the tunnel checklist: a Cloudflare Cache Rule with `browser_ttl: respect_origin` per app hostname, beside the Browser Integrity Check rule), since the zone's 4-hour Browser Cache TTL overrode `no-cache` and phones kept old CSS. `du_flask.init_design` now adds `?v=` to every `url_for('static', ...)` link; `version_static=False` turns it off. | HomeForm (source) |
| 2026-11-09 | No answer may sit in a shared cache, from Encore: Cloudflare kept Encore's signed-in JSON (no `Cache-Control`) and served it to anyone with no cookie. `APP-STANDARD.md` 12: every answer that isn't a static file is `no-store`, or `private, max-age=…` for what a browser may keep, never `public` and never missing, set for every response in `after_request` rather than for `text/html` only. 13: a shared Cache Rule keeps Cloudflare's edge cache off everything but `/static/` on the app hostnames. `du_api.image_response` now answers `private, max-age=86400` (was `public`), and `ApiCore.error` answers `no-store`; `API-STANDARD.md` 6 and 10 say so, and `check_api.py` checks status, errors and images for it. Apps fix their own `after_request` now; they get the `du_api` change on the next update. | Encore (source), Binge Stats, Docket, Muddy Paws, PodBridge, HomeForm, Box Office; claude-ops by hand |
| 2026-11-09 | Page height on phones (`PWA-ICONS.md` 3.1), from HomeForm: `body` and `.shell` use `100dvh` (Safari's `100vh` made short pages scroll), plus `env(safe-area-inset-top)` in `display-mode: standalone`, since a home-screen app with the black-translucent status bar is told the screen is short by the status bar and the fixed bottom nav floated above the bottom edge. New `js/fit-screen.js` and `html.full-height` / `.fill` in `uniform.css` for a page exactly the screen's height whose list scrolls inside it. Never `overflow: hidden` on `html` or `body`. Apps get the CSS on update; a full-height page opts in. | HomeForm (source) |
| 2026-11-13 | Glyph size with plain CSS, from Layer Lapse: the `icon()` macro's default class is Tailwind's `h-5 w-5`, which plain `uniform.css` didn't define, so `banner()`, `empty_state()`, `stat_tile()` and the `kebab()` button drew their glyph at the full size of their box. `uniform.css` now sizes `.h-5.w-5` like `.icon` (20px). `preview.html` uses the macros' own class for those samples. Apps can delete any local `.h-5.w-5` rule once they take this release. | Layer Lapse (source) |
| 2026-12-02 | Printing with the theme on System, from SafeHarbour: Chrome previews a print in the light scheme, so on a dark OS the preview flipped `prefers-color-scheme`, `theme_head.html` reloaded the page and the print dialog shut at once (every page, every app on System). It now ignores the flip while printing and only reloads when the scheme differs from the one the page was drawn in. The inline script changes, so apps that hash it for their CSP must hash the new text. | SafeHarbour (source) |
| 2026-12-07 | The `door` glyph (9.3, 9.4: a way in from outside), and DoorMan's icon in `brand/`, for DoorMan (port forwarding, Infrastructure). | DoorMan (source) |
| 2026-12-07 | `du_sync.py`, from DoorMan: the "Couldn't push to GitHub" warning cleared only when a later run pushed the commit itself, so after a stuck commit was pushed by hand it stayed on the Design system card for good. It now clears whenever nothing is waiting to be pushed. An update also stops as blocked if the app's checkout is behind its branch on GitHub, rather than committing on top and leaving it diverged (DoorMan's first run was refused for that). `check_du_sync.py` covers both. Apps get it on the next update. | DoorMan (source) |
| 2026-12-08 | Sign in with Pocket ID (`APP-STANDARD.md` 14), from HomeForm's pilot: `tools/du_auth.py` (an OpenID Connect client on Authlib: `/auth/sso`, `/auth/sso/link`, `/auth/callback`), `templates/partials/sso_button.html` for the login page and `sso_card.html` for Settings, and `tools/check_du_auth.py`. Optional per app and per person; an app takes it with three `[files]` lines, a Pocket ID client and four lines in its env file. Pocket ID itself is LXC 707 (`POCKET-ID-LXC.md`). | HomeForm (source) |
| 2026-12-08 | Setting an app up in Pocket ID, from Muddy Paws: `tools/pocketid_app.py` on 707 makes an app's client (its own client ID, both callback and logout URLs, PKCE, only its group) and group from one command, shows the plan before `--apply`, is safe to run again, and `list` shows who can use what. Its secret goes to the app sealed (`seal`, and `tools/pocketid_inbox.py` on the app's LXC), so nobody sees it and no copy is kept. Groups: `household` for most apps, `homelab` for admin tools, and Marc is asked every time (`APP-STANDARD.md` 14). Nothing for apps to change. | Muddy Paws (source) |
| 2026-12-08 | The tunnel's Cache Rules are shared, from The Back Room: the `marctew.co.uk` zone is at its 10 Cache Rules, so `APP-STANDARD.md` 13 no longer gives each app its own browser-cache rule. A new app's hostname goes into the set of both shared rules, "Apps: browsers keep each app's own Cache-Control" (`respect_origin`) and "Apps: never keep anything but /static/ in Cloudflare's cache". Docs only. | The Back Room, Vital Signs, DoorMan, Pocket ID (already in the shared rules) |
| 2026-12-08 | `du_api.py`'s bad-token lockout trusted `CF-Connecting-IP` from anyone, so a LAN client could send a new made-up one with each try, get a fresh counter and dodge the lockout. It now trusts the header only when `remote_addr` is the tunnel's connector (`DU_TUNNEL_PEER`, default 192.168.4.122, or `init_api(..., tunnel_peer=)`), else uses `remote_addr`; requests from the connector are keyed as before, and `API_PUBLIC=0` still refuses any request carrying the header. `APP-STANDARD.md` 4 gives the rule for every app's own lockout (`<APP>_TUNNEL_PEER`), and `check_du_api.py` covers it. Apps get `du_api.py` on the next update; their own `auth.py` needs the fix by hand (`COMPLIANCE.md`). | Encore, Steve, Vital Signs (their own lockouts already follow the rule) |
| 2026-12-14 | No zoom on focus (16), from Box Office: iOS zooms into any text field under 16px when it's tapped, and ours were 14px. `uniform.css` and `tailwind-components.css` make every input, select and textarea 16px on `pointer: coarse`, with `!important` so no app style can undo it. Never `maximum-scale` or `user-scalable=no`, which block pinch zoom. Control Room, Exit Lane and Beat Mapper had design files copied by hand (about v1.22) and no updater: each now has `/etc/design-uniformity/<app>.toml` and the nightly sync. | Every app with the updater (20), Control Room, Exit Lane and Beat Mapper included; claude-ops by hand |
| 2026-12-15 | `APP-STANDARD.md` 4, the client's address for every lockout, from the sweep that found seven apps missed on 8 Dec (`COMPLIANCE.md` v1.32 and v1.26): the test also sends made-up `X-Forwarded-For`; the app's own `<APP>_TUNNEL_PEER` goes to `init_api(..., tunnel_peer=)` so one setting moves every lockout; checks that only refuse a request carrying the header stay as they are; an ASGI server compares the real socket peer, with `ProxyHeadersMiddleware` inside the lockout and uvicorn's `proxy_headers` off. Wording only: no design file changes. | FileBox, Load In (the rest: `COMPLIANCE.md` v1.35) |
| 2026-12-27 | The `headphones` and `mic` glyphs (9.3, 9.4), from Pitwall's Windows app. `headset` is a VR headset, so it isn't for sound. | – |
| 2026-12-27 | Safer releases. They're signed on Marc's PC and the updater checks the signature (18.2). Docket and Headroom take each one first, on the `next` tag, and `release.py promote` checks them before moving `stable` (18.1). A release that only changes documents no longer restarts an app. The updater refuses to go back a version by accident, and keeps its own record in a folder only root can read. Every push runs the checks, with new ones for contrast and for the two CSS files, and `du_lint.py` checks an app (18.3). The Tailwind entry's About icon used `--r-sm`, which it doesn't define, so its corners were square; now 8px, as in `uniform.css`. | – |
| 2026-12-27 | **DU 2.0.** Hints and status text you can read: `--faint` changes in both themes, and `--success`, `--info`, `--warning` and `--danger` in light, so all of them reach 4.5:1 everywhere they're used (3.1). New parts for lists, filters, timelines, settings, sign-in and what needs you (7.18), all prefixed `du-` so no app changes until it takes them. What needs you comes before the tiles (6). Undo in place of asking first, where the server can really put it back (7.10), in `js/toast.js` and `partials/toast.html`. Rows rather than a table for things you open (7.6). A stat tile's small line wraps, and its glyph hides on phones (7.5). `needs`, `chips` and `kv` macros. | – |
| 2026-12-27 | `du_web.py`: one copy of the sign-in safety code that each app had its own version of (`APP-STANDARD.md` 4 and 9). Client address, lockout, CSRF, safe `next=`, the home-network check and security headers. Apps move over one at a time, Headroom first. How to add a new shared file (18.1). | – |
| 2026-12-28 | **DU 2.2**, from taking 2.x through every app. A write token can be limited to some actions, for an app that only adds things to another (`API-STANDARD.md` 3 and 12); an app takes it when it's ready. Copy on the API tokens and Webhooks cards works over plain `http` and under a strict Content-Security-Policy, with `data-copy` for any other page (7.10), and reloading after making a token no longer makes another. Long paths and addresses wrap in About, hints, banners and page headers. `.du-row-title` works on a link, and a form's hidden CSRF field no longer adds a gap at the top of a `.stack`. | Every app with the updater |
| 2026-12-28 | **DU 2.3**: things several apps had each written for themselves. `data-du-menu` on a `<details>` menu closes it, opens it upwards near the bottom, floats it over what would clip it, and asks a question from one beside its button (7.8, in `js/confirm.js`). `du-switch`, a styled file picker (7.2), `du-nav-count`, `du-truncate`, `du-mono` and `du-needs-success` (7.18), and `data-confirm-tone="plain"` (7.10). Names and values keep their gap in a `.stack`, and the current tab has `aria-current`. `release.py` can be run again after a no. | – |
| 2026-12-28 | **DU 2.4**: one copy of two things many apps had each written. `du_notify.py` sends pushes through ntfy and `du_mqtt.py` shows an app in Home Assistant (`APP-STANDARD.md` 15 and 16). Both need their own line in an app's `[files]` (18.1). Apps move over a few at a time. `du_lint.py` also finds scripts that run twice, page links made in a background job, and an app's own ntfy or MQTT code (18.3). Nothing about how apps look has changed. | – |
| 2026-12-28 | **DU 2.5**: `du_mqtt.py` passes on every change of status. One that came while an app was still saving the last was missed, so its Settings could say "Connecting" when it was connected. Only an app that gives `on_status` is affected. | – |
| 2026-12-28 | **DU 2.6**: Control Room can hold an app's design updates or send one now, and shows why one is waiting (18.1). New parts: playback glyphs (9.3), radio chips, a folding card and a quieter count (7.18), and menus that open from the left (7.8). `js/theme.js` does the theme with no inline script (13). `du_web.py` works in apps without Flask, and display pages may be framed with nothing to set (`API-STANDARD.md` 9). A token can be limited to an app's own inbound items (`API-STANDARD.md` 3). `du_lint.py` accepts a script loaded by its plain address (`APP-STANDARD.md` 2). An app that sets nothing new looks and works as before, except that its display pages may be framed. | – |
| 2026-12-29 | Day and time boxes keep to their column on an iPhone (16), from Good Shape: iOS gives them a minimum width and height of their own, so two side by side overlapped and ran out of the card. `.input` now turns that off in `uniform.css` and `tailwind-components.css`. | Good Shape (has the same rule of its own until the next release) |
