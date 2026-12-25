# UI style guide

How Octofleet pages look and read. The node page (`/nodes/<id>`) is the reference. Every page you change moves to this style. The components are in `frontend/src/components/ui/`; use them instead of your own boxes.

## Principles

1. **Each fact once.** A count is in the tab, a badge or a row, not in several places.
2. **Sections, not boxes.** A page is a sequence of sections. A line above the title starts a section; there is no frame.
3. **Facts in groups.** Related facts form one column, read from top to bottom. Groups stand side by side only on wide screens.
4. **Lists are tables, all alike.** Small grey header in capitals, compact rows with thin lines, a line under the last row.
5. **Color shows a state.** Green is good, red is bad, amber needs attention. Badges appear only when something needs attention.
6. **Icons, not emojis.** Use lucide icons, and `OsIcon` for operating systems.
7. **Empty is one line.** Leave out a section that can never have data on this node. If data may come later, show one line.
8. **Link by ID, show the name.** Links and URL filters use the UUID of a node, tag, group or job. Old links by name still work: the page changes them to the UUID.
9. **A back link names its target.** It returns to the user's list only if the item is in that list. Otherwise it leads to the item's own place, for example *workstations › Windows › Windows 11 26H2*.

## Components

| Component | Use |
|---|---|
| `Section` (`facts.tsx`) | A topic of a page. Optional icon, and an `action` link on the right. Its line is `border-foreground/25`, stronger than the lines between rows. |
| `FactGroups`, `FactGroup` | Groups of facts, two columns from `xl` on. A group without values is left out. |
| `Facts` | Rows of label and value, see below |
| `StateText` | A state as colored text: `good`, `bad`, `warn` |
| `Table` (`table.tsx`) | Every list. No box, large padding or own header around it. |
| `INLINE_ICON`, `ColorDot` (`inline-icon.tsx`) | An icon in text, a colored dot for a state. In a `Button` or `Badge`, the icon needs no class. |
| `OsIcon` (`os-icon.tsx`) | The Windows logo or the Linux penguin |
| `FormField` (`form-field.tsx`) | A form field: label above, field as wide as its value, one line of help below. The main action is the primary button, **Cancel** is outline. |
| `CopyButton`, `useCopy` (`copy-button.tsx`) | Every **Copy**. Works without HTTPS, too. |
| `HowToLinks` (`how-to-links.tsx`) | [Help links](#help-links) below a text |
| `SearchSelect` + `groupOptions` (`search-select.tsx`) | Every choice of a group, and of nodes or tags in long lists |
| `SearchInput` (`search-input.tsx`), `ListSearch` | Every search field |
| `BusyButton`, `RefreshButton`, `RunningSince` (`busy-button.tsx`) | [Every action that calls the server](#actions-that-call-the-server) |

### Facts

- The label column is 9.5 rem wide. A long value is cut and shown in full in a tooltip. Rows without a value are left out.
- A third value is the hover text of the label, for example the full name of *MSR*.
- With `wrap`, labels and values wrap (label column up to 22 rem). Use it for names that people compare, such as AppLocker rules.
- Rows are `[label, value]` tuples. Turn off ESLint's `react/jsx-key` at the top of such a file.

### Choosing a group or node

- Never use a plain `<select>`: a fleet has hundreds of groups. The label is the path of the group: *Office › Field staff*.
- Say in the placeholder what empty means: *No group - or search groups*.
- For nodes, use `useNodePick()` (`hooks/useNodePick.ts`). The server searches (`/nodes/pick`, 20 at a time). Never load `/nodes`.

### Copying

`copyText` (`lib/clipboard.ts`) works without `navigator.clipboard`, which does not exist over plain HTTP. If the browser refuses, the button says "Copy failed - select the text and press Ctrl+C" and selects the text.

## Values

| Case | Show |
|---|---|
| Unknown value | "-" in muted text, never an invented default |
| Update without a KB | "-", with the update ID as hover text. In a sentence, use its title. |
| Long list in a section | `<details>` with the count in the summary |
| Policy setting | The name and value in words, and where it is set (Group Policy, Intune/MDM, local). Registry name and policy path are hover text. |
| Policy value without a known meaning | The raw value |
| Policy that turns something off | First, above the groups, in red or amber |
| Policy that is in effect but cannot work | First in the *Status* row, in amber and in words. What to do is in the *Note* row. |
| Data that an older agent does not send | No row |

Show one row per switch: the effective state and where it is set. Never add a second row from another source that can disagree.

## Spacing

| Between | Space |
|---|---|
| Sections | `space-y-14` on the content, `pt-6` above the title |
| Groups | `gap-y-9`, `gap-x-10` |
| Group title and rows | `mb-1.5` |
| Blocks in a section | `mt-10`, with a heading in the group-title style |
| Rows | `py-1.5`, `text-sm` |

## Page of one object

- **Breadcrumb:** one line at every width from 360 px on. The last name is cut first and shows in full on hover. After that, the crumbs farthest away are hidden.
- **First line:** name, favorite star, state, badges.
- **Second line:** facts. For a node: operating system, agent version, last report. For a group: static or dynamic, members, subgroups, created.
- **At most four actions:** frequent ones as small outline buttons, the others in the **⋯** menu, destructive ones last and in red.

### Tabs

- Use the `line` variant in one row, with an icon on each tab. Leave out a tab that can never have content.
- The label has the count. It is colored when something needs attention, for example red for a critical finding.
- The count loads again after an action of the page, when the window gets the focus, and every 60 seconds while the page is visible (`useLiveReload`).
- Old tabs still work as links: `useTabParam` with a `retired` map.

### Views in a tab

- A filter by state or severity is a second row of `line` tabs with counts. A tab is colored only if it has entries. The filter is in the URL.
- Long or rarely used parts are views in the same style, for example *Available and installed*, *History*, *Update client*. They have their own URL parameter, which is removed when another page tab opens. Never name a view like a page tab.
- The server filters and pages large lists. Only a small, limited list (update history, at most 2,000 entries) is searched in the browser, the newest 50 rows first.
- What does not count, such as old kernels, is a section of its own after the list.

## List pages

- **Top:** title, one line of explanation, and the main action on the right.
- **States** are tabs with counts, not tiles. *Failed* is red when there is one.
- **One filter row:** search, type, time. All filters are in the URL.
- **Rows** open the object's page. There is no side panel that repeats it.
- **States in rows** are colored text with an icon (`JobStateText`). Types are in words.
- **Rows that open in place** load their content when opened, and again when the state changes.
- **Filtered by one object:** the title says so (*Jobs on srv-01*), and the columns show this object's state.
- **Tasks:** list only what someone must act on. States such as offline nodes are one line above, with a link.
- **Actions on many nodes** say how many and ask for confirmation.

### Search fields

- `SearchInput` has a magnifier on the left and an **x** on the right. The **x** or Escape empties the field and shows the whole list.
- For a text field in the URL, use `useUrlText` (`hooks/useUrlText.ts`): the URL follows after 300 ms, or at once on Enter. Never bind the field to the URL value, or typed keys get lost.
- Do not filter a server search again in the browser.

## Overview pages

The page **Vulnerabilities** (`/vulnerabilities`) is the reference.

- **Header:** title, one sentence, at most two small outline actions.
- **Summary first:** a `Section` with `FactGroups`. A number that filters the list is a link. No tiles and no *Overview* tab.
- **Tabs** below, as on other pages.
- **Rows open the object** on the right tab (`?tab=...`). A row without its own page opens in place.
- **Filters, open row and tab are in the URL,** so *Back* returns to them.
- **A count says what it counts:** *Nodes with update*, not *Offered on*. The hover text of the header says what is counted and why the rest is not. Such headers have a dotted underline.
- **Show counts, not lists.** If an update can affect 10,000 nodes, show the number and load the names on request.

### Tables with many columns

Example: **Query Engine**, the result of *Node overview*.

- The table scrolls inside its frame, never the page. The header and the host name stay visible.
- Dates, numbers and yes or no follow the user's language. An empty value is `-`.
- The host name links to the node.

## Settings

### One table for many items

Example: **Settings → Retention**.

- One row per item, with the settings and what is in effect.
- Edit in the row. Each row has its own **Save**, active only after a change. A first action such as **Activate** is the primary button.
- Help is one line above the table and the hover text of the headers.
- What needs attention is one colored line in the first cell.
- Without the permission, the fields are disabled and there is no **Save**.

### Settings for the fleet, a group or a node

Example: **Settings → Device notifications**.

| Column | Content |
|---|---|
| *Setting* | The name, with the explanation as hover text |
| This level | The control. Empty means *Inherit*, on the fleet *Default*. |
| *In effect* | The value in words |
| *Set by* | *This node*, *Group <name>*, *Fleet default* or *Built-in default*, with a link |

- A level starts with one line: the state in effect and where it comes from. The switch *Own settings for this group/node* opens the table. Turning it off removes the settings after a confirmation. *Show settings* opens it read-only.
- Setting a value never copies the inherited ones.
- One **Save** per level, with *Unsaved changes* next to it.
- One line above the table says what the setting does not do. A combination that needs attention is one amber line, not a dialog.
- The settings of a group are on the group's page (`#<section>`), those of a node in a view on the matching tab. The settings page lists the groups that have their own.

## Colors and themes

Octofleet has a light and a dark theme. Use the tokens, never fixed colors:

| Use | Token |
|---|---|
| Page | `bg-background`, set on `body` |
| Menu, dialog, popover | `bg-popover`, `bg-card` |
| Hover, selected part, code | `bg-muted` |
| Lines | `border-border` |
| Text | `text-foreground`, `text-muted-foreground` |
| States | `StateText`, or `text-green-600 dark:text-green-400` and similar |
| Tooltips in charts | `chartTooltip` (`lib/chart-theme.ts`) |

The tokens are oklch colors: write `var(--x)`, never `hsl(var(--x))`. The light-mode fallback in `globals.css` is only for old pages.

**Disabled buttons** are grey, without an accent color or hover. The shared `Button` does this. A `<button>` of your own needs `disabled:cursor-not-allowed disabled:bg-muted disabled:text-muted-foreground disabled:hover:bg-muted`. If the reason is not obvious, say it next to the button.

## Messages

| Case | Use |
|---|---|
| Question before an action | `useConfirm()` (`confirm-dialog.tsx`), with `{dialog}` once in the page |
| Question that needs a text | `await prompt({ title, label, maxLength })`. `null` means cancelled. |
| Result of the page's own action | `toast.success`, `toast.error`, with the server's reason. *Saved* stays 4 seconds. |
| Result of a job | `jobToast` (`lib/job-toast.tsx`). Starts with the node's name and links to the node and the job. Stays 20 seconds, warnings and errors until closed. |

Never use `window.confirm`, `alert` or `prompt` of the browser.

**Dialogs:**

- The title names the action and the object: *Delete the maintenance window "Patch Tuesday"?*. The text says what follows, in one or two sentences.
- The button names the action (**Delete**), not **OK**. If it cannot be undone, set `tone: "danger"`.
- **Cancel** has the focus. Enter, Escape and a click outside cancel.

## Actions that call the server

Every button that calls the server shows that it works, and what came of it.

| Case | Use |
|---|---|
| Button | `BusyButton` with `onAction` instead of `onClick`: disabled with a spinner until the promise ends |
| Text action in a sentence | `BusyTextButton` |
| Button of your own | `useBusy()`, and set `aria-busy` |
| Refresh | `RefreshButton`: the data stays on the screen, then *Updated 14:03:22*. Return `false` if it failed. |
| Long work on the server | `RunningSince`: *Scanning... 0:42*, counted from the server's start time. Before that: *Scan requested - waiting to start...* |
| End of long work | `useRunEnds`: a toast with the result, also if someone else started it |
| Polling | `usePollWhile(active, reload)`: 2 seconds, then slower up to 30. Not while the tab is hidden or nothing runs. |

- A failed call ends in a toast with the server's reason.
- Buttons that do not follow this yet are counted per file in `frontend/busy-allowlist.json`. The count may only go down.

**A running job** shows on the button that starts it, for example *Installing...* with *Open job*. The state comes from the server, so it is right after a reload and for other users. Rows it works on say *Installing* in muted text. The node page uses `useOpenUpdateJobs` every 30 seconds.

## Texts

- Short, in sentence case. Explain a section in one sentence if its purpose is not obvious.
- Every text goes through `t("...")` in English, German and Spanish, see [CONTRIBUTING](../CONTRIBUTING.md).
- German: *der Agent, des Agenten, dem/den Agenten, die Agenten*, never *Agents*. In compounds: *Agent-Version*, *Linux-Agent*.

### Help links

Links that belong to an error or result are on their own line below it: *How to: Self-signed DC certificate · LDAPS certificate on the DC (docs)*. *How to:* and *(docs)* appear once. A label does not break. A link that is part of a sentence stays there.

## Checks

| Command | Fails on |
|---|---|
| `npm run check:clipboard` | `navigator.clipboard` outside `lib/clipboard.ts` |
| `npm run check:group-pickers` | A dropdown that lists groups or nodes |
| `npm run check:busy` | A button that calls the server without `BusyButton` |
| `npm run lint:popups` | Popups of the browser |
| `npm run check:de-terms` | *Agents* and *den/dem Agent* in `de.json` |
