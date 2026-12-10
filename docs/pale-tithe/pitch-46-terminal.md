### Pitch: **Terminal** (Tokyo Night)

**Use case:** for players who keep the display open next to their editor or terminal and want it to look like one: dark, monospace and keyboard-friendly, with Tokyo Night's neon accents.

**Palette sketch**

| Role | Dark (Tokyo Night "Night") | Light (Tokyo Night "Day", accent deepened) |
|---|---|---|
| Paper | `#1a1b26` | `#e1e2e7` |
| Ink | `#c0caf5` (10.6:1) | `#3760bf` (4.5:1) |
| Accent | `#7aa2f7` (6.8:1 as text; paper on accent fill 6.8:1) | `#2959aa` (5.2:1 both ways; Day's own `#2e7de9` is only 3.1:1) |
| Divider / border | `#3b4261` | `#a8aecb` |

Second accent for prompts, HP and "ok" states: green `#9ece6a` (dark), `#485e30` (light). Muted text: `#737aa2` (Tokyo Night `dark5`, 4.1:1), not `comment` `#565f89` (2.8:1).

**Type direction:** one monospace face for display and body: **Fira Code** (https://fonts.googleapis.com/css2?family=Fira+Code:wght@400;500;600&display=swap), falling back to Menlo. Ligatures on in the chrome, `font-variant-ligatures: none` in narration. Lowercase labels, squared corners. The only "effect" is a soft glow on accent-coloured text and on the focused border, `text-shadow: 0 0 6px color-mix(in srgb, currentColor 55%, transparent)`, and it's off in light mode. Narration prose never glows.

**Reference image:** (screenshot attached)

---

**Token-shaped?** Yes for this pitch: an overlay on the editorial bones (`data-skin="editorial"` + `data-variant="terminal"`), following the Gaslamp pattern. A first token sketch:

```css
:root[data-skin="editorial"][data-variant="terminal"]{
  --e-canvas:#1a1b26; --e-ink:#c0caf5; --e-mut:#737aa2;
  --e-accent:#7aa2f7; --e-accent-ink:#7aa2f7; --e-dice-text:#1a1b26;
  --e-block:#16161e; --e-on-block:#c0caf5; --e-hair:#3b4261; --e-track:#292e42;
  --e-strong:#16161e; --e-on-strong:#c0caf5; --e-hair-strong:#3b4261; --e-track-strong:#292e42;
}
:root[data-skin="editorial"][data-variant="terminal"][data-theme="light"]{
  --e-canvas:#e1e2e7; --e-ink:#3760bf; --e-mut:#5f6796;
  --e-accent:#2959aa; --e-accent-ink:#2959aa; --e-dice-text:#e1e2e7;
  --e-block:#d0d5e3; --e-on-block:#3760bf; --e-hair:#a8aecb; --e-track:#c4c8da;
  --e-strong:#d0d5e3; --e-on-strong:#3760bf; --e-hair-strong:#a8aecb; --e-track-strong:#c4c8da;
}
/* + the same light block under @media (prefers-color-scheme: light) for :not([data-theme]) */
```

**Out of scope here, mentioned for completeness:** in a personal fork I also built a *structural* version of this look for the desktop view: three panes (a file tree of the journal, sheets and maps; the open file; the log with a shell-style prompt), a tmux-style status bar and an `htop`-style party table. That goes past "token-shaped", so I'm not pitching it for the curated set. I'm happy to share it if an opt-in community-pack branch ever wants a layout experiment.
