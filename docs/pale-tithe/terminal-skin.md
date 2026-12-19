# Terminal skin: spec

Agreed with the player on 2026-12-10 (a grilling session). **Status: built 2026-12-10** on the `pale-tithe` branch: `skills/dnd/display/static/terminal/terminal.css` and `terminal.js`, plus the hooks in `templates/index.html`. See "As built" at the end for where it differs from this spec. Screenshot: `terminal-skin-screenshot.jpg`.

A third display style, **Terminal**, for the desktop (TV) view of the display app: three panels (a file tree, an open file and a log with a terminal prompt) in Tokyo Night colours with a neon glow. The phone is not part of this first step.

## Scope
- **Desktop only.** `terminal` joins the skin registry (since 2026-12-19 its own list, `window._SKINS_OWN_LAYOUT`; see "Changes after the build") and the desktop Style dropdown (`#skin-select`). The phone's dropdown (`#ph-skin-select`) does not list it. If the phone view (`?view=input` / `?char=`) has `terminal` stored, or gets `?skin=terminal`, it falls back to vellum.
- **The skin may restructure the page** (editorial already does). Under `data-skin="terminal"`, CSS grid and a small amount of JS-built DOM produce the three panels. The skin reuses the page's existing JS: SSE stream and reconnect, typewriter, Kokoro/AssemblyAI TTS and Auto Narrate, journal fetches and markdown renderer, sheet union, dice and the device ID.
- **Code location:** the fork, not a patch. Skin CSS and JS go in their own files (`skills/dnd/display/static/terminal/terminal.css`, `terminal.js`) with small hooks in `templates/index.html`: the skin entry, the `<link>`/`<script>` tags, a stream hook for player echoes and the waiting spinner, and wikilink targets.

## Layout
```
┌ tree ────┬ file ─────────────────────────┬ log ───────────────────────────┐
│ party    │ party - 10:13  19 Hollowmoon …│ ❯ I set the bowl down.         │
│ chars/   │   NAME  LV HP   AC INIT …     │ The lamp gutters. Mother Sloe  │
│ notes.md │                               │ waits, hands folded.       [▶] │
│ …        │                               │ Sloe: "You gave your word."    │
│          │                               │ sylvaren@pale-tithe ~ ❯ _      │
└──────────┴───────────────────────────────┴────────────────────────────────┘
[pale-tithe] party         ● autorun   The Terraces · 19 Hollowmoon · 10:13 · deep winter…
```
- **Columns:** at viewport width ≥ 1500 px, `minmax(0,300px) minmax(600px,1fr) minmax(0,600px)`; below 1500 px, `20% 40% 40%`. Both give 300/600/600 at exactly 1500 px. There are no drag handles and no collapsing.
- **Status bar** (one line, tmux style, bottom): `[pale-tithe]`, the open file's name, the autorun state, then scene · date · time · season (season truncated with an ellipsis).
- **Hidden** under this skin: the background layers, canvases, particles, vignette and frame; the party sidebar (`party` replaces it); the Journal button and panel (the tree replaces them); the corner logo; the scene indicator (it moves to the status bar); the floating settings column (it moves to the `settings` file). DM Help is reachable through `/help`, if the command list grows. Dice come through `/roll`.

## Left panel: file tree
```
~/the-pale-tithe
├─ party
├─ characters/
│  ├─ sylvaren-ashmoor.md
│  ├─ aerith.md
│  ├─ kestrel.md
│  └─ vessa.md
├─ notes.md
├─ factions.md
├─ events.log
├─ prices.md
├─ settings
└─ maps/
   ├─ Module 1/
   ├─ Module 2/
   │  ├─ gate-fight/          (encounter folders, rounds sorted naturally: round-2 before round-10)
   │  └─ module-2-ride-track.svg
   └─ Module 3/
```
| Entry | Source |
|---|---|
| `party` | live stats (SSE / last `/stats` state): the party table, then the quest cards (stats `quests`) |
| `characters/*.md` | one per party member in stats; content = the live stat block + `/character/<name>` (the existing sheet union) |
| `notes.md` | `/journal` |
| `factions.md` | stats `factions` |
| `events.log` | `/journal/events` |
| `prices.md` | `/journal/shops` (already filtered to visited shops, no DM lines) |
| `settings` | today's settings-column controls (see below) |
| `maps/…` | `/journal/maps` list, opened through `/journal/map/<path>` |

The tree shows **no "new" markers**. Folders fold and unfold, and their state is remembered per browser.

## Middle panel: the open file
- **Default: `party`**, an htop-style party table, then the quest cards.
  - **Header:** `party - <time>  <date>  XP <current>/<next>`, plus `round N` in combat.
  - **Columns:** NAME, LV, HP bar `[##########] 59+24` (temp HP as `+N`), AC, INIT, SPD (shown as written: `10.5m`, `fly18m`), SLOTS (`●` used / `○` free, one group per level), `★` Inspiration, COND/CONC.
  - **Combat** (stats have `turn_order`): rows sort by initiative, the active turn gets a glowing `▶`, and enemies from `turn_order` appear as dim rows with no HP.
  - **Keys:** j/k move, Enter opens that character's sheet; a click does the same. Past the last row, j scrolls down to the cards (k scrolls back up first); Space/PageDown and b/PageUp scroll.
  - **Quest cards** (added 2026-12-11; they replace `quests.md`): a `## quests` heading with counts (`3 active · 11 open · 17 resolved`), then a grid of cards (one column on a narrow panel). Each card has a `[status]` tag and a left border in the status colour (threat red, active yellow, open cyan, resolved green, failed red), a title and a body: a quest written `Title: the rest` splits at the first `: `. Order: threats, active, then open, each in the order given. Resolved and failed cards fold under `▸ resolved (n)`, dimmed; the fold is remembered per browser. The cards re-render on every stats push.
- **Markdown files render "glow-style":**
  - monospace, with a line-number gutter (a CSS counter per block: paragraph, list item, heading, table row);
  - headings keep their visible `##` in colour; bold and italics are colour, not weight;
  - tables are drawn with box characters (`┌─┬─┐`);
  - frontmatter and `^block-ids` are dropped, as in today's renderer.
- **Wikilinks:** a link whose target is a file in the tree opens it at that heading or block:
  - `[[Sylvaren's notes#…]]` → `notes.md`
  - `[[events#^id]]` → `events.log` at that line
  - `[[aerith|…]]` → `characters/aerith.md`

  Any other target (npcs, world, state…) stays plain cyan text, and its target is never shown. This needs the renderer to keep the target in a `data-target` attribute; today `span.wl` keeps only the label.
- **Maps:** fit to the panel; wheel zoom, drag to pan, `0` resets, ↗ opens `/journal/map/<path>` in a new tab.
- **Auto-refresh:**
  - **When:** after every stats push and every narration block (debounced ~1.5 s), plus a 30 s poll.
  - **How:** the open file re-renders and keeps its scroll position; `events.log` sticks to its newest line.
  - **Maps:** a map that wasn't in the previous listing opens on its own **only if** the middle panel shows `party` or a map (the newest by mtime). It never pulls the player out of a sheet or notes.

## Right panel: log and input
- **Shell-transcript log:**
  - player echoes (`/chunk` with `player`) → `❯ <text>` (prompt green);
  - DM narration → plain text (fg);
  - NPC lines → `Name: <text>` (name in cyan);
  - dice → `❯ /roll 1d20+6 Insight`, then a result line `[14]+6 = 20`;
  - XP, award and tutor blocks → dim lines.
- **Typewriter and TTS:** the typewriter stays. Each narration or NPC block gets a dim `[▶]` at its end, and Auto Narrate works as today (same `_ttsPlayBlock` path).
- **Echo: no local echo.** Enter clears the input, and the `❯` line appears only when the DM echoes it with `send.py --player`. Until the next DM chunk or player echo arrives, the bottom of the log shows `⠋ waiting for the DM…` (braille spinner).
- **Prompt:** `sylvaren@pale-tithe ~ ❯ ` (the first player's first name, lower-cased).
  - Enter sends; Shift+Enter adds a newline; ↑/↓ recall history (the last 100, per browser).
- **Commands:**
  - plain text → `POST /player-input/stage {character: "Everybody", text}` with the page's `X-DND-Device` header. In solo mode it fires at once (the listener sees `[Everybody]: …`).
  - `/roll NdM[+K] [label] [adv|dis]` → `POST /player-input/dice` as the player's character (the result reaches the DM loop through the queue).
  - `/dm <text>` → stages `DM: <text>` (out of character).
  - `/open <path>` opens a tree file; Tab completes paths over the tree.
- **DM dice requests** (`send.py --dice-request`, unused at this table): printed as a log line, with `/roll <spec> <label>` pre-filled in the input.

## Keyboard
- The input has focus by default. **Esc** leaves it; **Tab** then cycles tree → file → log, and the focused panel's border glows.
- **Tree:** j/k or ↑/↓ move, Enter opens, h/l fold and unfold.
- **File and log:** j/k scroll, g/G jump to top and bottom.
- **i**, or any printable key, returns to the input; the printable key is typed into it.
- There is **no Ctrl+P** picker. The mouse works everywhere.

## Settings file
`settings` renders today's controls as a config file. Enter, a click or ←/→ changes a value:
```
style         = terminal     # vellum | editorial | terminal
theme         = dark         # dark | light | auto
auto_narrate  = off
voice         = af_kore
type_speed    = normal
text_size     = 100%
narration     = 500w         # DM word target (/narration-pref)
sfx           = off
onscreen_dice = off
```
`style` is always present, so the player can leave the skin from inside it. `?skin=vellum` also works.

## Look
- **Dark: Tokyo Night "Night".**
  - Backgrounds: `#1a1b26`, panels `#16161e`, highlight `#292e42`, borders `#3b4261`.
  - Text: fg `#c0caf5`, dim `#a9b1d6`, comment `#565f89`.
  - Accents: blue `#7aa2f7`, cyan `#7dcfff`, magenta `#bb9af7`, green `#9ece6a`, orange `#ff9e64`, yellow `#e0af68`, red `#f7768e`, teal `#73daca`.
- **Glow on accents only** (`text-shadow: 0 0 6px color-mix(in srgb, currentColor 55%, transparent)`, a matching `box-shadow` on borders):
  - prompt, headings, speaker names and `❯`;
  - the focused panel's border;
  - HP bars, `▶` and `★`;
  - the status bar.

  Narration and other body text have **no glow**.
- **HP colours:** green over 50%, orange at 25–50%, red below 25%.
- **Light theme:** Tokyo Night Day (bg `#e1e2e7`, fg `#3760bf`, blue `#2e7de9`, cyan `#007197`, magenta `#9854f1`, green `#587539`, orange `#b15c00`, red `#f52a65`, yellow `#8c6c3e`), with **no glow**. `auto` follows the system, as today.
- **Font: Fira Code everywhere** (Google Fonts, then the local install, then Menlo).
  - Ligatures on in the chrome, `font-variant-ligatures: none` in prose.
  - Narration uses line-height 1.6, and the existing A−/A+ text size applies.

## Verification
- **Run it:** in the fork, using the smoke recipe on port 5051 against a scratch campaign copy, with SSE driven by `curl /chunk` and `/stats` (including a `turn_order` for combat mode).
- **Check it visually in Chrome:** 1920×1080 and 1280×800, dark and light; one shot each with `party`, a sheet, a map and events.
- **Check the flows:** prompt → stage → queue line; DM echo → `❯` line and the spinner clears; `/roll` → queue; auto-open of a new map (copy a round file into the scratch `maps/`); Tab and Esc keys.
- **Check nothing else changed:** vellum and editorial, and the phone view.

## As built (2026-12-10)
Checked in Chrome against a scratch copy of the campaign on port 5051:
- **Views:** 1728 px wide (the ≥1500 px layout, `300px 796px 600px`) and a 1280 px iframe (20/40/40); dark and light; `party` in and out of combat; a sheet; `events.log` with an anchor jump; a map; settings.
- **Prompt flow:** stage → `[Everybody]: …` in the queue, the spinner, then the DM echo clears it.
- **Unchanged:** vellum on the desktop, and the phone view (falls back to vellum; Terminal is not in its picker).
- **Tests:** the upstream suite passes (396 passed, 4 skipped).

Differences from the spec above:
- **Tables:** HTML tables with 1 px borders in the border colour, not box-drawing characters, so long cells wrap. They look the same at a glance.
- **Contrast:** dim text in dark mode uses Tokyo Night `dark5` `#737aa2` (4.1:1), not `comment` `#565f89` (2.8:1). In light mode the Day accents are deepened (blue `#2959aa`, green `#485e30`, magenta `#7847bd`, orange `#965027`, red `#c64343`, teal `#387068`, comment `#5f6796`). Glow stays off in light mode.
- **Narration badges:** upstream 2.5.0's icon badges are hidden in this skin.
- **Tree:** on a browser's first visit, `characters/`, `maps/` and the newest module folder are open. The open/closed state is then remembered.
- **Narrow screens:** below ~1500 px the party table is wider than the middle panel and scrolls sideways on its own; the quest cards below it wrap to the panel.
- **Prompt player:** the prompt user and `/roll` use the first character with real HP, so a stub card never becomes the player.
- **Extra keys:** Enter in a text pane returns to the prompt; command aliases `/r`, `/o`, `/ooc`, `/h`.
- **Live display:** the running display picks up the new `index.html` only after a restart (`start_ui.sh`). Flask caches templates.

## Changes after the build
- **2026-12-11: `top` → `party`, quests as cards.** The tree's first entry and the default view are now `party`; the quest list moved from `quests.md` (removed from the tree) into cards under the party table. A browser that had `top` or `quests.md` open lands on `party`. A stored file that no longer exists now falls back to `party` with the title and status bar updated (before, the old title stayed). Checked on 5051 against a scratch copy: dark and light at 1728 px, dark in a 1280 px iframe (middle panel 502 px: the table scrolls sideways, cards in one column), the resolved fold, and j/k past the last row.
- **2026-12-19: own skin list, column and scroll fixes (v2.10.0 merge).** Upstream's desktop-layout tests hold every skin in `window._SKINS` to its clock, sidebar and reading column, which this skin replaces. Terminal is now listed in `window._SKINS_OWN_LAYOUT`; `window._allSkins()` gives both lists to the Style menus, the first-paint script and the `settings` file. Below 1500 px the columns are `minmax(0,2fr) minmax(0,4fr) minmax(0,4fr)`: the same 20/40/40 of what the gaps leave, where percentages of the full width had pushed the log 8 px past the right edge. The log follows a finished block's `[▶]` line, which used to end a few pixels under the log's edge. `tests/test_fork_terminal_skin.py`.
