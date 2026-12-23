# UI style guide

How Octofleet pages look and read. The node page (`/nodes/<id>`) is the reference; every page that is changed moves to this style. The building blocks are in `frontend/src/components/ui/` – use them instead of hand-made boxes.

Borrowed, on purpose:
- **ConfigMgr Resource Explorer and Intune's property lists:** facts as label–value rows grouped by topic.
- **Intune's device page:** a short action bar with an overflow menu.
- **Puppet's node page:** the node's state up front, not spread over cards.

## Principles

1. **Each fact once.** A count lives in one place (the tab label, a badge or a row), not in a tile, a chip and a tab at the same time.
2. **Sections, not boxes.** A page or tab is a sequence of sections. A section starts with a line above its title; there is no frame around it.
3. **Facts in groups, read top to bottom.** Related facts form a group: *Processor*, *Memory*, one network adapter, *Microsoft Defender*. Each group is one column. Groups sit side by side only on wide screens, never with rows interleaved across columns.
4. **Lists are tables, all alike.** Software, services, events, updates and the nodes list use the same table: header in small grey capitals, compact rows with hairlines, a line under the last row.
5. **Quiet by default.** Colour carries state, not decoration: green good, red bad, amber needs attention. Badges are for the few things that need attention in the header (*Reboot required*, *Failed jobs*), shown only when true.
6. **Icons, not emojis.** lucide icons; OS marks with `OsIcon`.
7. **Empty is one line.** No full-size "No data" boxes. A section that cannot have data on a node (Event log on Linux, Browsers) is left out; one that may have data later shows one line.
8. **Link by ID, show the name.** A link or URL filter to anything that can be renamed - a node (hostname and agent ID), a tag, a group, a job - carries its UUID; the name is the link text. Old links by name keep working: the page resolves them and moves to the UUID URL (node pages do).
9. **A back link names where it leads, and leads where the item is.** The node page's back link returns to the list the user came from (its branch of the Fleet tree, its filters) only when the node is in that list; a node opened another way (by URL, search, a link elsewhere) links to its own place in the tree ("workstations › Windows › Windows 11 26H2") - never to a list it is not in.

## Building blocks

| Component | Use |
|---|---|
| `Section` (`ui/facts.tsx`) | A topic of a page or tab. It has an optional icon, and an `action` link on the right (e.g. "Show all security findings →"). The line above its title is `border-foreground/25`, clearly stronger than the rows' hairlines (`border`). |
| `FactGroups` + `FactGroup` | Groups of facts. `FactGroup` has a small grey title in capitals and leaves itself out when none of its rows has a value. `FactGroups` places groups in two columns from `xl` on. |
| `Facts` | Label–value rows: a fixed label column (9.5 rem), the value right after it, truncated with a tooltip. Rows without a value are left out. A row can carry a hover text for its label as a third value - for an abbreviation (*MSR*) and its full name. With `wrap` (on `FactGroup` too) labels and values wrap in a wider label column (up to 22 rem) instead: for names that are compared in full, such as App Control policies and AppLocker rules - a screenshot has no tooltip. Rows are `[label, value]` tuples; a file that builds them turns off ESLint's `react/jsx-key` at the top (a value is rendered once in its own row, not as a list item). |
| `StateText` | A state as coloured text in a row: `good`, `bad`, `warn`. |
| `Table` (`ui/table.tsx`) | Every list. Do not add boxes, large padding or own header styles around it. |
| `INLINE_ICON`, `ColorDot` (`ui/inline-icon.tsx`) | An icon in running text; a coloured dot for a state (connected, link up). Inside a `Button` or `Badge` the icon goes in without a class. |
| `OsIcon` (`ui/os-icon.tsx`) | The OS mark: the Windows logo in the text colour, the Linux penguin. |
| `FormField` (`ui/form-field.tsx`) | A form field: the label above it, the field as wide as its value (a port short, a URL long), help as one muted line below; the main action as the primary button, *Cancel* as outline. Example: the SQL Server profile and assignment forms (`/deployments/mssql`). |
| `CopyButton`, `useCopy` (`ui/copy-button.tsx`) | Every *Copy*. It says *Copied* for a moment; when the browser refuses, it says "Copy failed - select the text and press Ctrl+C" and selects the text in its box. It copies with `copyText` (`lib/clipboard.ts`): Octofleet is often opened over plain HTTP, where `navigator.clipboard` does not exist, so `copyText` falls back to `execCommand("copy")`. `npm run check:clipboard` (in the lint workflow) fails on `navigator.clipboard` anywhere else. |
| `HowToLinks` (`ui/how-to-links.tsx`) | Help links that belong to a text (an error, a result): one line below it, *How to:* once, short labels separated by ` · `, *(docs)* once (see Texts). |
| `SearchSelect` + `groupOptions` (`search-select.tsx`) | Every choice of a group (and of a node or tag in long lists): type to narrow, the group's path as label (*Office › Field staff*), never a plain `<select>` - a fleet has hundreds of groups. An optional group says what empty means in its placeholder (*No group - or search groups*). A node is chosen the same way with `useNodePick()` (`hooks/useNodePick.ts`): the server searches hostname and node ID (`/nodes/pick`, 20 at a time) - never `/nodes`, the whole fleet. `npm run check:group-pickers` fails on a dropdown that lists groups or nodes. |
| `BusyButton`, `RefreshButton`, `RunningSince` (`ui/busy-button.tsx`) | Every button that calls the server, and the state of work the server runs - see *Actions that call the server*. `npm run check:busy` fails on a button that calls the server without it. |

Long lists inside a section (active connections, health history) are collapsed with `<details>` and show their count in the summary.

A value that is not known is "-" in muted text, never a made-up default: an update without a KB shows "-" in the KB column (its update ID as hover text, the `UPDATE-...` key never in a column or a sentence - texts name it by its title), a driver has no severity.

Policy settings (the Updates tab's *Update client*, LAPS on the Security tab) are shown in the terms admins know: the setting's name, its value in words (never a bare number when the meaning is known) and where it comes from (Group Policy, Intune/MDM, local) in the row; the raw registry or CSP name and the Group Policy path in the label's hover text. What needs action - a policy that turns updates off, and by which origin - comes first, above the groups, in red (bad) or amber (warn). A value without a known meaning is shown raw, never left out. A policy that is in effect but cannot work comes first in its group's *Status* row as an amber (warn) state in words, before the policy's own state - e.g. LAPS: "Managed account disabled · Windows LAPS (Active Directory)" - with what to do in the *Note* row; data an older agent does not send shows no row at all, never "unknown". A section says one thing per switch: the effective state with where it is set (automatic updating "Off - by Local Group Policy"), never a second row about the same switch from another source that can disagree.

A list inside a tab that is filtered by state or severity (the node's *Vulnerabilities*) gets its own row of `line` tabs with the counts below the page's tabs – *By update*, *All CVEs*, *Critical*, *High*, … – and the tab is the filter, kept in the URL. A count tab is coloured only when it has entries (critical red, high amber). Large lists are filtered and paged by the server, not loaded whole. What does not count (older kernels that are not running) is a section of its own after the list, not dimmed rows in it.

A tab whose parts are long or rarely needed gets the same row of `line` tabs as views (a Windows node's Updates tab: *Available and installed*, *History* with its count, *Update client*; a view is never named like a page tab), kept in the URL with their own parameter (`?updates=history`) that is removed when another page tab opens. A long list in such a view gets a search box above it; a list the page already holds and that is bounded (the update history, at most 2000 entries) is searched in the browser, the newest 50 rows first.

## Spacing

| Between | Space |
|---|---|
| Sections of a tab | `space-y-14` on the tab content; the section has `pt-6` above its title, after the line |
| Groups | `gap-y-9`, `gap-x-10` |
| A group title and its rows | `mb-1.5` |
| Sub-blocks inside a section (e.g. *Installed updates* → *Update history*) | `mt-10`, with the sub-heading in the group-title style |
| Rows | `py-1.5`, `text-sm` |

## Page header (a single object, e.g. a node or a group)

- **The breadcrumb** in the top bar is one line at every width (360 px included): a name that does not fit is cut with an ellipsis and shows in full on hover; it never wraps, least of all letter by letter. The object's name gives up its room first, so the crumbs before it stay readable; a crumb without room is hidden together with its arrow, the farthest first.
- **Name and state on one line:** the name, the favourite star, the state (*Online*/*Away*/*Offline*, kept current) and the attention badges.
- **One line of facts below:** for a node, the OS, the agent version and the last report. For a group: static or dynamic, its members, sub-groups and when it was created (instead of count tiles).
- **At most four actions:**
  - the frequent ones as small outline buttons (*Remote ▾*, *Collect inventory*, *Reboot*);
  - everything else in the **⋯** menu;
  - destructive actions in red, last.
- **Tabs:** the `line` variant (underlined), one row, an icon on each tab. The tab label carries the count. The count stays current while the page is open: it loads again when the page's own action that changes it has finished (a scan of the node, an update search, an inventory), when the window regains focus and every 60 s while the page is visible - never while it is hidden (`useLiveReload`). It is coloured when the content needs attention, e.g. *Vulnerabilities* red for a critical finding, amber for a high one. A tab that can never have content on this object is left out. Retired tabs keep working as links (`useTabParam` with a `retired` map).

## List pages (e.g. Jobs)

- **Title and one line** saying what the list shows; the one main action (*New job*) on the right.
- **States as tabs with their counts** (`line` variant), instead of count tiles: the count is in the tab, the tab is the filter. *Failed* is red when there is one.
- **One filter row** below: search, type, time range – kept in the URL.
- **Search fields** are the shared `SearchInput` (`components/ui/search-input.tsx`; `ListSearch` above paged lists uses it): a magnifier on the left and, once something is typed, an **x** on the right that empties the field (Escape does the same) - the browser's own x of `type="search"` is hidden, it is barely visible in dark mode and missing in Firefox. Emptying it shows the whole list again and removes the query from the URL where the list keeps it there. A search the server runs is not filtered again in the browser. A text field kept in the URL (a search, a name filter) uses `useUrlText` (`hooks/useUrlText.ts`): the field keeps its own text and the URL follows 300 ms after the last key (at once on blur or Enter); never bind the field to the value read back from the URL - `router.replace` lands later and the keys typed meanwhile are lost. A URL change from outside (Back, a link) shows in the field when it does not have the focus.
- **The shared table.** The state as coloured text with its icon (`JobStateText`), a type in words with the raw value only as a fallback, the target with its kind's icon. A row opens the object's page; no side panel that repeats it.
- **A row that opens in place** (a job's runs) loads what only the opened row shows when it is opened - a run's *History* (time, level, message; error red, warning amber, the rest muted) - never for every row of the page, and again when the row's state changes. Server texts that are not translated yet (the history's messages) are shown as they come.
- **Filtered by one object** (a node), the title says so (*Jobs on srv-01*) and the columns show that object's own state and result.
- **A list of tasks lists only what someone acts on.** States (critical CVEs, offline nodes) are one line each above it, linking to the page that lists them – as on the Tasks page.
- **Actions that reach many nodes** (a job for all devices) say how many and need a confirmation.

## Fleet pages (many objects, e.g. Vulnerabilities)

A fleet page is an overview; each object has its own page with everything about it. The fleet Vulnerabilities page (`/vulnerabilities`) is the reference.

- **Header:** the title (no emoji), one sentence, at most one or two small outline actions (*Start scan*).
- **Summary first, once:** a `Section` with `FactGroups` for the fleet's numbers (CVEs by severity, affected nodes, last scan); a number that filters a list below is a link to that filter. No tiles, and no *Overview* tab that repeats the other tabs.
- **Line tabs** below, an icon on each; a tab whose list has a count shows it.
- **Rows open the object:** a node row opens the node page on the right tab (`?tab=…`), a CVE row the fleet lookup. A row that has no page of its own (an update) expands in place, with its sub-lists as small headed tables. Filters, the open row and the tab live in the URL, so *Back* returns to them.
- **A count says what it counts.** A column that counts nodes is named for them - *Nodes with update*, not *Offered on*, which reads like a date - and its header's hover text says what is counted and why the rest is not (*the others have stale package lists or no newer version in their repositories*). A value that can surprise next to another one gets its reason as the header's hover text: *By severity* is the distribution's own rating where it has one, so it can say *Medium* next to a CVSS score of 9.1. The fleet summary uses the same words (*Update available: 3 nodes · 2 vulnerable updates*). Headers with hover text are underlined with dots.
- **Counts, not lists, at fleet size:** a list that can name every node (an update on 10,000 nodes) shows a count and pages the names on request.

## Settings tables (e.g. Settings -> Retention)

- **One table, one row per item**, instead of a card per item: the settings and what is in effect side by side, so items can be compared.
- **Edited in the row:** small inputs in their columns, with the unit after them; a *Save* per row, enabled only when the row changed. A first-time action (*Activate*) is the row's primary button.
- **Help as one line** above the table and as the column header's hover text, not as a box.
- **What needs attention** is one coloured line in the first cell (amber: waits for an action; red: a value that cannot be saved, named the way the server checks it).
- Read-only without the permission to change it: the inputs are disabled and the row has no *Save*.

## Scoped settings (fleet default, group, node; e.g. Settings -> Device notifications)

- **One settings table per level**, the same columns on every level: *Setting* (its explanation as the label's hover text, underlined with dots), *this level* (the control), *In effect* (the value in words) and *Set by* (*This node*, *Group <name>* linked to the group, *Fleet default* linked to the settings page, *Built-in default*). The node page shows the node's table like the *Update client* view: on the tab the setting belongs to, as a view of its own (*Updates -> Device notifications*).
- **Inherit is the empty choice** of every control: *Inherit* on a group or node, *Default* on the fleet; a number left empty inherits (its placeholder is the value in effect), a text left empty inherits. Setting a value never copies the inherited ones into the level.
- **One Save per level**, enabled only when the level changed; the page says *Unsaved changes* next to it. Read-only without the permission.
- **What the setting does not do** is one line above the table (*Hidden notifications never hide the deadline*); a combination that needs attention is one amber line (*Users get no restart toast*), not a dialog.
- **Compact until used.** A level starts with one line - the state in effect and where it comes from (*Own settings of this group*, *Inherited from group <name>* linked, *Inherited from the fleet default*) - and, on a group or node, the switch *Own settings for this group/node*. The table opens when the level has its own settings or the switch is turned on (nothing is copied: the inherited values show as the values in effect), and with *Show settings* read-only. Turning the switch off removes the level's own settings after a confirmation. The fleet's table is open while the setting is on in effect.
- **A group's settings are on the group's page** (a section of their own, `#<section>` linkable). The settings page lists the groups that have their own (group, its own settings, changed), each name linking to that section by UUID; an older `?group=<id>` link moves there.

## Colours and themes

Octofleet has a light and a dark theme (*Light*, *Dark*, *System* in the header). Pages use the theme tokens, never fixed dark colours:

| Use | Token |
|---|---|
| Page background | `bg-background` (set on `body`; a page does not paint its own) |
| A raised surface (menu, dialog, popover) | `bg-popover` / `bg-card` |
| A quiet fill (hover, selected segment, code) | `bg-muted` |
| Lines and frames | `border-border` (the default `border`) |
| Text, secondary text | `text-foreground`, `text-muted-foreground` |
| States | `text-green-600 dark:text-green-400` and the like, or `StateText` |
| Chart tooltips | `chartTooltip` from `lib/chart-theme.ts` on every recharts `<Tooltip>` |

The tokens are oklch colours: use them as `var(--x)`, never inside `hsl()`. `globals.css` still carries a fallback for pages written for the dark theme only (the zinc scale turned around in light mode); a restyled page does not rely on it.

## Disabled buttons

A disabled button looks disabled: grey (`bg-muted`, `text-muted-foreground`), no accent colour, no hover, cursor
*not-allowed* - the shared `Button` does it in every variant. A paler primary (`disabled:opacity-50` on a blue or
green button) still reads as "click me" and is not used; a hand-written `<button>` with an accent background takes
`disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted`. When the
reason is not obvious from the form, say it next to the button (e.g. "The fingerprint does not match").

## Toasts (job results)

A popup (toast) can outlive the page it was started on, so the result of a node job names its node: the title starts with the node's name (*srv-01: 3 updates installed*), and the popup links to the node's page on the matching tab (by UUID) and to the job, where the full result stays. Use `jobToast` (`lib/job-toast.tsx`). A result stays 20 s; a warning or an error stays until it is closed. Short confirmations of the page's own actions (*Saved*) keep the default of 4 s and need no links.

## Confirmations and messages

Never a native browser popup (`window.confirm`, `alert`, `prompt`): it says "host:3000 says ...", cannot be styled or themed, has no red button for a destructive action and blocks the page. ESLint refuses them (`no-alert`, `no-restricted-globals`; `npm run lint:popups` runs in CI on the whole frontend).

- **A question before an action** is the app's confirm dialog: `const { confirm, dialog } = useConfirm()` (`components/ui/confirm-dialog.tsx`), `{dialog}` rendered once in the page, `if (!(await confirm({ ... }))) return;`.
  - The **title** names the action and its object: *Delete the maintenance window "Patch Tuesday"?*, *Reject the agent srv-01 (192.0.2.10)?* - never *Are you sure?* or *Delete this item?*. What follows from it (data deleted with the next run, runs the agent already has) is one or two sentences in the body.
  - The confirm button says the action (*Delete*, *Revoke*, *Activate retention*), not *OK*; an action that deletes or cannot be undone has `tone: "danger"` (red).
  - *Cancel* has the focus when it opens: Enter right after the click, Escape, the close button and a click outside all cancel. The action runs only after the confirm button.
- **A result or an error** of the page's own action is a toast (`toast.success`, `toast.error` from `sonner`), with the server's reason as its description when there is one (`apiClient.request` / `richPost` return it in `error`).
- **A question that needs a text** (a reason to block an update, a fingerprint typed to approve) is the same dialog with a field: `const reason = await prompt({ title, label, maxLength })` - required, as long as the server accepts, the confirm button off until the text is valid; `null` when cancelled.

## Actions that call the server

A click that "does nothing" for seconds is clicked again, or leaves the user wondering whether anything happened. Every button that calls the server shows that it works and what came of it:

- **While the call runs** the button is disabled and shows a spinner in place of its icon, with `aria-busy` and `data-busy="true"` (for E2E): `BusyButton` (`components/ui/busy-button.tsx`) with `onAction={save}` instead of `onClick`; the action's promise decides how long. A text action inside a sentence (*Cancel request*) is `BusyTextButton`; a hand-made button keeps its own busy state and sets `aria-busy` itself (`useBusy()`).
- **It never hides an error.** A failed call ends in a toast with the server's reason (`apiClient` toasts its own HTTP errors; `BusyButton` toasts what the action throws).
- **Refresh** is `RefreshButton`: the data stays on screen while it loads again - the reload replaces it only when the answer is there, never a flash to an empty list or a *Loading* line - and then it says *Updated 14:03:22* next to the button. A reload that returns `false` (it failed; the page shows why) leaves the time out.
- **Long work the server runs** (an AD scan, a subnet probe, a reference data sync) shows its state on its row or card with how long it runs so far: *Scanning... 0:42* (`RunningSince`), counted from the server's start time (`running_started_at`, a probe's `started_at`), so it is right after a reload, in another tab and for another user. Requested but not started yet: *Scan requested - waiting to start...* without a time. The button that starts it stays busy (`busy={...}`) until the server says it ended.
- **Its end** is a toast and the row's new result: *DC01 source: scan finished* with its numbers (20 s), or the error, which stays until it is closed (as *Toasts*).
- **Polling only while something runs:** `usePollWhile(active, reload)` (`hooks/usePollWhile.ts`) loads again 2 s after the start, each time 1.5 times later up to 30 s, never while the tab is hidden (once at once when it is shown again) and not at all while nothing runs; it reloads only what can change (the sources, not the whole page). `useRunEnds` sees a run end - started here, in another tab or by someone else - and gives the toast.

Buttons that do not have it yet are listed with the reason in `frontend/busy-allowlist.json` (the count per file); a file may not get more, and a moved button lowers its count.

## A job that is still running

A button that starts a job on a node (*Install updates*, *Search for updates*) shows the job's state from the server, not only from the page that started it: after a reload, in another browser tab and for another user it still shows *Installing...* (disabled, spinner) with an *Open job* link (by job ID) while the node has an unfinished run of that kind, and returns to its normal text when the run ends - read with the page's 30 s interval while the tab is open, never a tighter loop. Rows the run works on say so in muted text (*Installing*), not in a warning colour: nothing needs attention. The node page reads them with one request (`GET /api/v1/patches/open-jobs/{node}`, `useOpenUpdateJobs`).

## Texts

Short and in sentence case. Every text goes through `t("…")` in en, de and es (see CONTRIBUTING.md). Explain a section in one sentence where its purpose is not obvious, as on the Sensors tab.

**Glossary (German).** *Agent* is a weak noun: der Agent, die Agenten, des Agenten, dem/den Agenten (*warte auf den Agenten*, *braucht einen neueren Agenten*) - never the English plural *Agents* and never *des Agents* or *den Agent*. Compounds keep the stem: *Agent-Version*, *Linux-Agent*, *Linux-Agenten*. `npm run check:de-terms` fails on *Agents* and on *den/dem Agent* in `de.json`.
**Help links** that belong to a text (an error, a skipped DC's reason, a test result) go on a line of their own below it, never inline after it, where two links run into each other and read as one: *How to:* once, short labels, separated by ` · `, *(docs)* once at the end - *How to: Self-signed DC certificate · LDAPS certificate on the DC (docs)*. A label never breaks inside: in a narrow column the line wraps between two links. Use `HowToLinks` (`ui/how-to-links.tsx`). A docs link that stands alone already has its own line (*Documentation: Active Directory* under a section's note); a link that is part of a sentence stays in it.
