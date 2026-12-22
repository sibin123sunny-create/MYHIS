# Ḥayāh — Design System

<!-- doc-map:start -->
> **Document map** – the same block is at the top of every project document (change it with
> `scripts/sync_doc_map.py`). Start each session with `handoff.md` (newest section last), then `CLAUDE.md`.
>
> | Document | Holds | Update it when |
> |---|---|---|
> | [handoff.md](handoff.md) | Session handover: current state (§02), next step (§06), one dated section per session | At the end of every part / session |
> | [CLAUDE.md](CLAUDE.md) | Project guide: what is built, conventions, gotchas, standing user instructions, next work for OpenCode | A module, rule, convention or instruction changes |
> | [AGENTS.md](AGENTS.md) | Rules for every coding agent and the review checklist | A working rule changes |
> | [GEMINI.md](GEMINI.md) | Start page for Antigravity / Gemini agents | Pointers or rules for other agents change |
> | [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | Plan of every phase with numbered rules, and the decisions taken | Before building (the plan) and after (built note, decisions) |
> | [vision.md](vision.md) | Target module catalogue (Saudi-aligned) with the % built per module | A module's status changes |
> | [README.md](README.md) | Overview, module table, install / run / backup / production checklist | Modules or setup change |
> | [ARCHITECTURE.md](ARCHITECTURE.md) | Stack, layers, module files, flows, security, deployment | A module file, layer, flow or security pattern is added |
> | [DATABASE.md](DATABASE.md) | Data model: every table and column, ownership, privacy | The schema changes (keep the table count) |
> | [API.md](API.md) | Every route (catalogue §15), sign-in / privileges, JSON and error conventions | A route is added, changed or removed |
> | [DESIGN.md](DESIGN.md) | UI tokens, components, states and UX rules | A UI pattern or rule changes |
> | [TESTING.md](TESTING.md) | Test strategy, test count, how and when to run the suites | Tests are added (count) or test rules change |
> | [Daily Update.md](Daily%20Development/Daily%20Update.md) | Daily log, one heading per day | Every working day / push |
>
> **After a change, update in this order:** code + tests → `API.md` / `DATABASE.md` → `CLAUDE.md` (and `AGENTS.md` / `GEMINI.md` for rules) → `IMPLEMENTATION_PLAN.md` / `vision.md` → `README.md` / `ARCHITECTURE.md` if the shape changed → `TESTING.md` count → `handoff.md` section → `Daily Update.md`.
<!-- doc-map:end -->

Single source of truth for the visual design and UX of Ḥayāh. Product scope and module behaviour live in
`CLAUDE.md` (there is no separate PRD). The tokens below match what `hms/static/style.css` already uses. Where the
stylesheet has drifted (one-off sizes, radii and colours), this document is the rule, and new work should move
toward it.

---

## 1. Who we design for

| User | Context | What they need from the screen |
|---|---|---|
| Front office / cashier | Queue at the desk, phone ringing, keyboard-heavy | Fast search, few clicks, clear totals, printable receipts |
| Nurse | Moving between patients, often on a shared PC or tablet | Large targets, today's work list, unmistakable alerts |
| Doctor | Short consultations, interrupted often | Patient context at a glance, quick entry, safety checks before saving |
| Lab / radiology / pharmacy | Worklists, repetitive actions in sequence | Dense tables, status at a glance, batch actions |
| Store / purchase / admin | Long forms, approvals, masters | Predictable forms, clear document status, audit trail |

The application is used for hours at a time, on ordinary office monitors (1366×768 to 1920×1080), under hospital
lighting, sometimes with gloves or in a hurry. Design for **speed, legibility and the prevention of errors**,
not for first impressions.

---

## 2. Design principles

1. **Patient safety outranks everything.** Allergy, critical-result, interaction and identity information is
   never hidden, never only a colour, and never something you can dismiss without seeing it.
2. **The patient is always identifiable.** Any screen about one patient shows name, MRN, age/sex and active
   alerts at the top, in the same place every time.
3. **Status is information.** Every clinical and financial record has a lifecycle (ordered → collected →
   authorised; draft → approved → posted). Show it as a badge with the same words and colours everywhere.
4. **Dense but calm.** Show many rows and fields without visual noise: thin lines, no shadows, no gradients,
   colour only where it means something.
5. **One way to do a thing.** A table, a filter bar, a form and a confirmation always look and behave the same,
   whatever the module.
6. **Make the safe action the easy one.** The primary button does the expected thing. Destructive and
   irreversible actions are secondary, ask for a reason and are written down (audit).
7. **Paper still matters.** Slips, wristbands, requisitions, prescriptions, invoices and reports are first-class
   outputs with their own layout rules (§13).

What we avoid: hero sections, illustrations, decorative icons, card-inside-card layouts, gradient buttons, big
rounded "friendly" shapes, marketing copy, emoji, animations that delay work.

---

## 3. Colour

### 3.1 Tokens

All colour comes from these tokens. Never write a hex value in a template or component rule.

| Token | Light | Dark | Use |
|---|---|---|---|
| `--bg` | `#f4f6f8` | `#11161b` | Page background, hover fill on cards |
| `--card` | `#ffffff` | `#1a2128` | Cards, inputs, sidebar, dialogs |
| `--ink` | `#1d2733` | `#e5eaef` | Body text |
| `--muted` | `#66727f` | `#93a0ad` | Secondary text, labels, table headers |
| `--line` | `#e2e7ec` | `#2b343d` | Borders, dividers |
| `--brand` | `#0f766e` | `#2bb3a6` | Primary actions, links, selected states, focus ring |
| `--brand-ink` | `#ffffff` | `#062521` | Text on `--brand` |
| `--brand-soft` | `#e6f4f2` | `#133a36` | Selected rows / nav item, light highlights |
| `--danger` / `--danger-soft` | `#b42318` / `#fdecea` | `#ff7b6e` / `#3a1a17` | Errors, allergies, critical results, cancel / delete |
| `--warn` / `--warn-soft` | `#8a5a00` / `#fff6e0` | `#f2c66d` / `#3a2e12` | Attention needed, pending, overdue, abnormal |
| `--ok` / `--ok-soft` | `#1e7b3c` / `#e7f6ec` | `#6fd08f` / `#15301f` | Completed, authorised, paid, success |
| `--info` / `--info-soft` | `#1d4ed8` / `#e8f0fe` | `#8fb2ff` / `#172741` | Neutral notices, scheduled, informational flashes |

### 3.2 Rules

- **Teal is the only brand colour.** It marks what you can act on (primary button, link, selected item). It is
  never used for status.
- **Semantic colours mean exactly one thing.** Red = danger or patient-safety alert or cancelled. Amber = needs
  attention or abnormal. Green = done or normal. Blue = informational or scheduled. Don't use red for decoration
  or green for a button.
- **Soft + strong pairs.** A status surface uses the soft background with the strong colour for text (e.g. badge,
  flash, banner). Strong colour as a full background is reserved for the **allergy banner** and **critical alert**.
- **Never colour alone.** Every coloured state also has a word, a symbol or both (e.g. "H", "HH", "Allergy:",
  "Overdue").
- **Contrast.** Text meets WCAG AA (4.5:1; 3:1 for text ≥ 18.5px bold). Check any new token pair in both themes.
- **Dark mode** follows the system (`prefers-color-scheme`). Every new token must have a dark value. Print is
  always light.

### 3.3 Clinical value flags

| Flag | Meaning | Display |
|---|---|---|
| `H` / `L` | Outside reference range | `--warn` text, bold, flag letter after the value |
| `HH` / `LL` / `C` | Critical | `--danger` text, bold, flag letter, row tinted `--danger-soft` |
| — | Normal | Plain `--ink` |

---

## 4. Typography

- **Family:** system UI stack (`system-ui, -apple-system, "Segoe UI", Roboto, sans-serif`). No web fonts: they
  load slowly on hospital networks and add nothing.
- **Monospace** (`ui-monospace, Consolas, monospace`) for MRNs, bill / order / batch numbers, accession numbers,
  barcodes' human-readable text and codes (ICD-10, item codes).
- **Numbers:** tabular figures (`font-variant-numeric: tabular-nums`) for every quantity, amount, time and
  result value, so columns line up. Amounts are right-aligned.

### Type scale

Use only these sizes. Base is 15px.

| Role | Size | Weight | Notes |
|---|---|---|---|
| Page title (h1) | 1.5rem | 700 | One per page, may carry a count or status badge |
| Section title (h2) | 1.05rem | 600 | Card and form-section headings |
| Sub-heading (h3) | 0.95rem | 600 | Groups inside a card |
| Body | 1rem (15px) | 400 | Default text, inputs, table cells |
| Small | 0.85rem | 400 | Help text, secondary lines in a cell, small buttons |
| Caption / label | 0.78rem | 600 | Table headers (uppercase, +0.03em tracking), badges |
| Figure | 1.8rem | 700 | KPI numbers on dashboards only |

Rules: line-height 1.5 for text, 1.25 for headings. Sentence case for everything (titles, buttons, menu items),
except table headers, which are uppercase captions. Never use text below 0.75rem on screen.

### Wording

- Buttons say what happens: **Save**, **Save & next**, **Mark arrived in bed**, **Authorise**, not "Submit" or "OK".
- Use the hospital's terms consistently: Encounter / Visit, MRN, Admission, Nursing station, Bed, Order, Result,
  Invoice, Pregnancy episode, ANC visit. The same object has the same name in every module.
- Dates: `09 Dec 2026`; date-time: `09 Dec 2026 14:05` (24-hour, or 12-hour `02:05 PM` / `02:05 م` via `time12` in charts/views). Relative times ("12 min ago") only next to the
  absolute time, never instead of it.
- Money: currency code once in the column header or total, two decimals, thousand separators.

### Language and direction (phase 55)

- Each user works in English or Arabic (My account, user menu, sign-in page); in Arabic every page is right-to-left.
  Use logical CSS properties only (`margin-inline-start`, `inset-inline-end`, `text-align: start` …), never left /
  right, so the layout mirrors by itself.
- Codes, numbers and dates stay readable in RTL: `.mono` and `<bdi>` isolate them; digits are Western (0-9) in both
  languages, and Arabic digits typed by a user are stored as 0-9.
- Write every new label in `tr()`; avoid sentence fragments glued to values – pass the value in
  (`tr("Token %(no)s", no=…)`) so Arabic can place it. Singular and plural are separate texts.
- Text passed to a macro or kept in a constant (titles, KPI names, stage names) is shown with `tr()` / `msg()` inside
  the macro and listed for the coverage check; never print a label as a bare `{{ value }}`.
- Odontogram, perio chart, wristband, sample labels and CSSD pack labels stay left-to-right in both languages.

---

## 5. Spacing, shape and elevation

### Spacing scale

Base unit 0.2rem (3px). Use these steps only:

| Step | Value | Typical use |
|---|---|---|
| 1 | 0.2rem | Label-to-hint, icon gap in badges |
| 2 | 0.3rem | Label-to-input |
| 3 | 0.5rem | Button gap, toolbar gap, table cell vertical padding |
| 4 | 0.8rem | Stat-tile gap, list item padding |
| 5 | 1rem | Grid column gap, card inner gap |
| 6 | 1.2rem | Card padding, gap between cards, page-header bottom margin |
| 7 | 1.6rem | Page top padding |
| 8 | 2rem | Page side padding |

### Shape

| Element | Radius |
|---|---|
| Cards, dialogs, stat tiles, banners | 10px (`--radius`) |
| Buttons, inputs, flashes, dropdown panels, slots | 8px |
| Small chips inside tables, checkbox tiles | 6px |
| Badges / pills | 999px |
| Avatars, status dots | 50% |

Do not introduce other radii (4, 9, 12, 14px exist today and should be folded into the table above).

### Elevation

Flat by default: separation comes from `--line` borders and the `--bg` / `--card` contrast. Shadows are used
only for things that float over content: dropdown panels, the popover menu and modal dialogs (one soft shadow,
e.g. `0 8px 24px rgb(0 0 0 / .12)`), plus a dimmed backdrop for modals.

---

## 6. Layout system

### App shell

- **Sidebar** (220px, sticky, full height): logo, module menu for the current module, signed-in user and role,
  sign-out at the bottom. The active item uses `--brand-soft` background with `--brand` text.
- **Content area:** max width 1200px, padding 1.6rem 2rem. Wide worklists (lab, pharmacy, bed board) may opt into
  full width; forms never do.
- **Header bar inside content:** page title on the left, page actions on the right, wrapping under the title on
  narrow screens.

### Page anatomy (top to bottom)

1. Patient banner (only on single-patient screens, §7.6)
2. Safety banners (allergy, critical result) — directly under the patient banner
3. Page header: title + count / status badge, one-line description in `--muted` if needed, actions
4. Flash messages
5. Filter toolbar (lists only)
6. Content: cards, tables, forms
7. Pager / form actions

### Grids

- Forms: 2 columns (`grid`) by default, 3 (`grid three`) for short fields such as vitals; full-width fields span.
- Detail pages: `two-col` (1fr / 1.3fr) — summary left, activity right.
- Dashboards: KPI row (`stats`, auto-fit, min 170px), then 2–3 equal cards.
- Narrow forms (login, single-purpose dialogs): max 560px.

---

## 7. Components

Each component below is the only allowed version of that thing. If a screen needs something different, extend
the component here first.

### 7.1 Buttons

| Variant | Look | Use |
|---|---|---|
| Primary | Teal fill, white text | The one main action of a page, card or dialog (max one per area) |
| Secondary (default) | Card fill, `--line` border | All other actions |
| Ghost | No fill, no border change | Low-emphasis actions in toolbars and table rows |
| Danger | Red text and border, transparent | Cancel invoice, reject, delete, discharge-cancel |
| Warn | Amber soft fill | Actions that need attention but are not destructive (e.g. "Admission orders (3)") |
| Small | 0.85rem, tighter padding | Inside table rows and dense cards |
| Link button | Looks like a link | In-text actions inside sentences |

Rules: buttons are 36px tall (small: 28px); label first, optional count in brackets; never icon-only unless the
icon is universally understood (print, close) **and** has a tooltip and accessible name. Disabled buttons say
why (tooltip or a hint line). After a click on a POST action, the button is disabled until the response returns
to prevent double submissions.

### 7.2 Form fields

- Label above the field (0.9rem, 500). Required fields are marked with `*` after the label; the form says once
  "* required".
- Hint text under the field in `--muted`, 0.85rem. Error text replaces the hint, in `--danger`, starting with what
  to do ("Enter a quantity greater than 0").
- Inputs fill their grid cell; width signals the expected length (short codes, dates, quantities in narrower
  cells).
- Focus: 2px `--brand` outline; never remove it.
- Select vs search: up to ~15 options use a select; more use a searchable dropdown (§7.3).
- Checkbox / radio labels sit to the right of the control on one row.
- Read-only values are shown as text (`kv` list), not disabled inputs.
- Numbers: numeric keyboard (`inputmode`), unit shown after the field (mg, mmHg, kg).

### 7.3 Search and pickers

- **Patient search:** one box accepting name, MRN, phone or ID; results drop down under it showing name, MRN,
  age/sex, last visit; arrow keys + Enter select.
- **Searchable dropdown / multi-select** (chief complaints, services, items): type to filter, checkbox per
  option, selected items shown as removable chips above the list.
- **Picked state:** once chosen, the selection appears in a `--brand-soft` strip with a "Change" link.
- Minimum 2 characters before searching; show "Searching…" while waiting and "No matches for 'xyz'" when empty.

### 7.4 Tables and worklists

- Header row: uppercase caption, `--muted`. Rows separated by `--line`; no zebra striping; hover fill `--bg`.
- First column identifies the row (patient / document number, as a link to the record). Status is a badge
  column. Row actions are the last column, right-aligned, as small buttons (max two visible; the rest in a
  "More" menu).
- Numbers and amounts right-aligned with tabular figures. Dates in a fixed format, never wrapped (`nowrap`).
- Secondary information sits under the main value in small `--muted` text rather than in extra columns.
- Inactive / cancelled rows are dimmed (opacity 0.55) and keep their status badge.
- Wide tables scroll horizontally inside their card; the page itself never scrolls sideways.
- Lists over 50 rows paginate (`pager`); worklists are sorted with the most urgent first (priority, then time).

### 7.5 Status badges

One badge component, pill-shaped, soft background + strong text. Each status maps to one semantic colour for the
whole system:

| Colour | Statuses (examples) |
|---|---|
| Info (blue) | Scheduled, Requested, Ordered, Draft |
| Warn (amber) | Checked in, Pending, Awaiting arrival, Sample collected, Discharge advised, Overdue |
| OK (green) | Completed, Authorised, Paid, Admitted (in bed), Approved, Executed |
| Danger (red) | Cancelled, No-show, Rejected, Critical, Expired |
| Neutral (grey) | Inactive, Closed, Unknown |

New statuses are added to this table, not invented per screen.

### 7.6 Patient banner

Shown on every single-patient screen (chart, nursing, pharmacy dispense, billing for one patient, ADT).

- Line 1: patient name (bold), MRN (mono), age / sex, visit type and number (OP / IP / ER).
- Line 2 (muted): doctor, department or bed location, encounter date, payer.
- Right side: height / weight / BMI where relevant, allergy status chip.
- Sticky at the top of the content area while scrolling long charts.

### 7.7 Safety banners

| Banner | Look | Behaviour |
|---|---|---|
| Allergy | `--danger` solid strip, white text, "Allergy:" prefix, each allergen with severity | Always visible on chart and pharmacy screens; "No known allergies" shows as a green chip instead; "Not recorded" as an amber chip |
| Critical result | `--danger-soft` with `--danger` border-left 4px, bold title | Lists each unacknowledged critical value with an Acknowledge action |
| Interaction / duplicate therapy | Inline in the prescribing form, `--warn-soft` or `--danger-soft` by severity | Blocks save until a reason is entered for Moderate and above |

Safety banners cannot be closed. They go away only when the underlying data changes.

### 7.8 Cards

White surface, 1px `--line`, 10px radius, 1.2rem padding. A card has an optional header (h2 left, small actions
right). Don't nest cards; use an h3 and a divider inside a card instead.

### 7.9 KPI tiles

Figure (1.8rem bold) + label (muted). Optional context line (e.g. "of 18 beds"). A tile that needs attention
takes the warn or danger soft background. Tiles that lead somewhere are links to the filtered list.

### 7.10 Dialogs and popovers

- **Modal dialog** for focused tasks that must be finished or cancelled (admission orders on arrival, cancel with
  reason, override reason). Max width 560px (720px for lists). Title, body, actions bottom-right (primary last).
  Esc and the Close button cancel; clicking the backdrop does not (to avoid losing input).
- **Confirmation** only for irreversible or costly actions. The message names the object and the consequence:
  "Cancel invoice PHM-00231? Stock will be returned. This cannot be undone." Buttons: the verb ("Cancel invoice")
  and "Keep invoice". Never "Are you sure?" with Yes / No.
- **Popover menu** (e.g. Patient band size and copies): anchored to its button, closes on outside click or Esc.

### 7.11 Flash messages

Shown at the top of the content after an action: success (green), error (red), info (blue). One sentence, what
happened and what follows ("3 admission orders wait for the ward nurse."). Success flashes fade after 6 seconds;
errors stay until the next action.

### 7.12 Tabs, steppers and the chart rail

- **Tabs** for sibling views of one object (Bed Master: Hierarchy, Categories, Buildings…). Underline style,
  active tab in `--brand`.
- **Stepper** for ordered entry flows (EMR: Consultation → Orders → Medications → Complete). Shows done /
  current / optional steps; "Save & next" is the primary action, skipping is always a secondary action.
- **Chart rail** (right-hand icon rail in the EMR): icon + short label + count per section; the active section
  uses the selected style. Counts in red only for safety items (unacknowledged critical results).

### 7.13 Tree

For hierarchies (Building → Floor → Station → Unit / Room → Bed): indented rows with a connecting line,
expand / collapse per node, counts on each node, inactive nodes dimmed, actions on hover / focus.

### 7.14 Bed tile

Used on the bed board: bed number, state by colour **and** word (Available green, Occupied blue, Reserved amber,
Blocked grey with reason, Cleaning amber), patient name and days admitted when occupied. Tiles are grouped by
station → unit / room.

---

## 8. Navigation

- **Home** shows only the modules the user has a privilege for, as tiles. Selecting a module opens its first menu
  item (usually its dashboard).
- **Sidebar** lists the menu items of the current module in workflow order, then setup items. Items the user
  cannot use are hidden, not disabled. The Obstetrics module's item is **Antenatal Care**, opening the pregnancy
  episode list before the patient-finder and episode / ANC visit pages.
- **Breadcrumbs** are not used; instead the page header shows "← Back to <list>" when the page is a detail of a
  list.
- **Lists remember filters** for the session; returning from a detail page restores the list as it was.
- **URLs are shareable:** filters, tabs and the selected patient live in the URL, so a link or refresh reopens
  the same view.
- **Keyboard:** `/` focuses the page's search box; Enter in a search box opens the single match; Esc closes
  dialogs and dropdowns.

---

## 9. Forms

- **Structure:** sections with h2 headings separated by a line; the most-used fields first; optional sections
  collapsed when long.
- **Validation:** on submit for the whole form; inline as soon as a field is left only for format errors (date,
  number). On error, scroll to and focus the first invalid field and show a summary flash ("2 fields need
  attention"). Entered values are always kept.
- **Server is the authority:** client checks (allergy, interaction, required fields) speed things up but the
  server repeats them.
- **Actions** sit at the bottom right: primary last ("Save"), then secondary ("Save & next"), "Cancel" as a ghost
  button that goes back without saving. Long forms repeat the actions in a sticky footer.
- **Reasons:** cancel, reject, override and delete actions always ask for a reason in a required textarea or
  reason dropdown; the reason is stored and shown in history.
- **Unsaved changes:** leaving a dirty form asks "Leave without saving?".
- **Snapshots:** fields copied at save time (prices, names, codes) are shown read-only afterwards with the
  original value, never re-read from the master.
- **Defaults:** pre-fill what the system knows (today, the logged-in doctor, the current station, the session's
  store) and let the user change it.

---

## 10. Loading, empty and error states

| State | Rule |
|---|---|
| Page load | Server-rendered pages appear complete; no skeletons needed. |
| Tab check (per-tab sign-in, 21 Dec) | A signed-in page stays hidden for a moment until this tab's key is confirmed (`tab_guard.js`), then appears complete; a tab without a key goes to the sign-in page, which shows one info flash saying the tab signs in on its own – never the signed-in top bar or menus there. |
| In-page fetch (search, picker, check) | Inline "Searching…" / "Checking…" text next to the control after 300ms; no full-page spinners. |
| Button action | Button disabled with its label changed to the progressive form ("Saving…"). |
| Empty list | Inside the card: one muted sentence saying what is missing and, if the user can act, one button. "No patients waiting. New encounter" — not an illustration. |
| Empty after filter | "No results for these filters." + "Clear filters" link. |
| Empty field in a detail view | Em dash "—" in `--muted`. |
| Validation error | Field-level message (§7.2) + summary flash. |
| Blocked action | Explain the rule and the way forward: "This order has a result in progress, so the invoice cannot be cancelled. Ask the lab to reject the sample first." |
| Permission denied | Full page: what was refused and a link back home. No technical details. |
| Server error / 404 | `error.html`: plain message, a reference time, link back; details only in the server log. |
| Offline / timeout | Flash "Could not reach the server. Your entry is still on the page — try again." Never lose typed input. |

---

## 11. Interaction and motion

- Motion exists only to show what changed: 120–180ms ease-out for opening dropdowns / dialogs and for row
  highlight after an update. No motion on page load, no bouncing, no parallax.
- Respect `prefers-reduced-motion`: turn transitions off.
- Hover effects are a hint only; everything must work with keyboard and touch.
- After saving, return the user to where the next task is (the next step, the list with the row highlighted),
  with a success flash.
- Auto-open dialogs only when the user's last action leads straight into them (e.g. arrival → admission orders).
- Live counts (header badges, worklist counts) refresh on page load; if polling is added, do it no faster than
  every 30 seconds and never move rows under the user's cursor.

---

## 12. Responsive behaviour

| Width | Layout |
|---|---|
| ≥ 1200px | Full shell; content max 1200px (worklists may go full width). |
| 860–1199px | Shell stays; three-column grids become two; two-col detail pages stack. |
| < 860px | Sidebar becomes a top bar that wraps; all grids are one column; tables scroll horizontally inside their card; page actions move under the title. |

- Touch targets are at least 40×40px on screens below 860px (nursing tablets).
- Nursing and bed-board screens must be fully usable on a 768px-wide tablet. Billing, purchase and setup
  screens target desktop and only need to remain readable on tablets.
- Never hide clinical information on small screens; wrap or scroll instead.

---

## 13. Print

Printed outputs extend `print_base.html` and follow these rules:

- Always light theme, black text, no backgrounds except thin rules; colour only for allergy / critical marks,
  which also carry words.
- Header: hospital name and address, document title, document number (mono) and date-time printed. Footer:
  printed by, page x of y.
- Patient block identical on every document: name, MRN, age / sex, visit number, doctor, location.
- A4 portrait with 12–15mm margins for slips, reports, invoices and requisitions. Fixed physical sizes for
  labels: wristband adult 254×25mm, infant 152×19mm; MRN as a Code 128 barcode with the readable number under it;
  blood bag label 100×50mm (`=DIN00` Code 128 + boxed check character); CSSD pack label 60×40mm (set barcode as Code
  128, load, expiry, IMPLANTS / INCOMPLETE flags boxed, no patient data).
- Each print is an audited action and needs the `print` privilege.
- Documents handed to the patient are bilingual and fixed, whoever prints them (`{% set patient_print = true %}`:
  English layout and dates, labels as "Arabic · English" via `bi()`, the patient's Arabic name where registered):
  invoice, discharge summary, prescription, consents, wristband, appointment slip, visit / token slip, token screen,
  admission slip, IP bill, dialysis session bill. The ANC record print follows the printing user's language. Internal prints (worklists,
  census, order details, lab reports, ambulance readiness check sheet for now) follow the printing user's language.

---

## 14. Accessibility

Target: **WCAG 2.2 AA**.

- Contrast as in §3.2, checked in light and dark mode.
- Every function works with the keyboard alone; tab order follows the visual order; visible focus everywhere.
- Every input has a programmatic label; hints and errors are linked to the input (`aria-describedby`); invalid
  fields are marked `aria-invalid`.
- Status is never conveyed by colour alone (words, flags, icons with text).
- Dialogs trap focus, return focus to the opening control and are announced as dialogs; flashes are announced
  (polite for success, assertive for errors and safety alerts).
- Tables use real `<th>` headers; icon buttons have accessible names.
- Zoom to 200% without loss of content or sideways page scroll.
- Language is plain; abbreviations are standard clinical ones (MRN, BP, IP, OP) with the full term on first
  use in help text.

---

## 15. Page-level guidance

| Page type | Layout | Must have |
|---|---|---|
| **Module dashboard** (ADT, lab, pharmacy) | KPI row → 2–3 cards of actionable lists (waiting, overdue, today) | Each KPI and list links to the filtered worklist; nothing purely decorative |
| **Worklist** (encounters, lab collection, IP panel, nursing list) | Header with count → filter toolbar (search, date, status, station) → table | Urgent items first; status badge; the next action as the row's primary small button |
| **Patient chart** (EMR) | Patient banner → safety banners → section content → chart rail on the right | Same banner and rail on every section; entry flow uses the stepper |
| **Entry form** (registration, admission, PO) | Header → sectioned form in one card → actions | Defaults filled; required marked; reasons for overrides |
| **Document detail** (invoice, GRN, admission) | Header with number + status badge + actions → `two-col`: details left, lines / history right | Print and lifecycle actions only when allowed for the current status; history of who did what |
| **Master / setup** | Tabs for related masters → list with Active filter → add / edit form beside or below the list | Active flag instead of delete; usage shown before deactivating |
| **Board** (bed board) | Groups by location hierarchy → tiles | Legend for states; counts per group; click tile → admission or bed action |
| **Report / census** | Filter row (date, station) → summary table → event lists → Print | Totals row; printed version matches the screen |
| **Login** | Centered narrow card, logo, two fields, primary button | Clear error on wrong credentials without saying which field was wrong |

---

## 16. Governance

- New UI must use the tokens, scale and components here. If something is missing, add it to this document in the
  same change.
- Before merging UI work, check: light and dark mode, 860px width, keyboard-only use, print (if printable), and
  that every status uses §7.5.
- Behaviours in §7.1 (busy buttons), §7.6 (sticky banner, at ≥ 1200 × 900), §7.11 (success flash fade), §8 (`/` to
  search) and §9 ("Leave without saving?" on a changed POST form; `data-nodirty` opts out) come from
  `static/common.js` on every page; templates hold no inline scripts (CSP `script-src 'self'`).
- Clean-up backlog from the current stylesheet: status and badge colours now use the tokens; left as is on purpose:
  the waiting-room token screen, visit-type colours (OP / IP / ER), white text on solid danger fills, print sheets.
  Still to do: reduce radii to the four in §5; reduce font sizes to the scale in §4.
