# Fork notes: `pale-tithe` branch

A local fork of [neuralinitiative/claude-dnd-skill](https://github.com/neuralinitiative/claude-dnd-skill) (AGPL-3.0-or-later) for one table: **The Pale Tithe** (`~/proj/notes/Projects/Personal/roleplay/`). It replaces the old patch layers that were applied to the plugin cache at every session start.

- **Remotes:** `origin` = [quave/claude-dnd-skill](https://github.com/quave/claude-dnd-skill) (the GitHub fork; added 2026-12-10; its `main` equals upstream `main`; `pale-tithe` first pushed 2026-12-11 and tracks `origin/pale-tithe`). `upstream` = neuralinitiative/claude-dnd-skill (merge from its release tags).
- **Branch:** `pale-tithe`. `main` is untouched upstream. `companion-log-per-turn` keeps the fork's earlier companion log, written every turn, which upstream's checkpoint-written log (#108) replaced.
- **Specs for planned work:** [docs/pale-tithe/](docs/pale-tithe/) (terminal skin: `terminal-skin.md`).

## History of the branch

| Commit (subject) | What it holds |
|---|---|
| base `d50bfec` | Upstream v2.6.0 plus one test fix: exactly what the plugin cache ran as "2.4.0". The plugin manifests still said 2.4.0 after later releases (upstream fixed that in `279a2c3`). The `v2.4.0` tag is a different, older tree, so the patches do not apply there. |
| `local: autorun_wait …` | No `.token` file in localhost mode; it was edited in the cache on 2026-11-23, outside any patch |
| `local: supplemental SRD data …` | `data/dnd5e_supplemental.json` as rebuilt by `build_supplemental.py` on 2026-11-05 |
| `layer 1` … `layer 4` | `roleplay/.display-patches/display.patch`, then `display-patch/journal-tabs.patch`, `kokoro-tts.patch` and `chrome-filter.patch`. The unpatched `orig-kokoro/tts.py` edits (Gemini model fallback, disk cache) are their own commit before layer 3. The result is byte-identical to `display-patch/orig-assemblyai/` (what layers 1–4 produce). |
| `Merge upstream v2.7.0` | One conflict, in `tts.py` (see below) |
| `layer 5` | `display-patch/assemblyai-tts.patch` (AssemblyAI TTS), applied after the merge with no offsets |
| `fix: layer 5 lock file …` | `encoding=` on the usage lock file; the encoding scan exempts `opener.open` |
| `feat(display): terminal skin …`, `feat(terminal): rename top to party …` | The terminal skin ([spec](docs/pale-tithe/terminal-skin.md)) |
| `Merge upstream main (v2.7.0+2 …)` | 2026-12-11, upstream `main` at `2d05100` (no new tag): opt-in companion subagents (`agents/companion.md`, `SKILL-companions.md`, `templates/companion.md`, SKILL.md +12 lines) and a CI action bump. No conflicts, no display code; tests 396 passed, 4 skipped. |
| `Merge upstream v2.9.0 into pale-tithe` | 2026-12-17. v2.9.0 holds the reviewed versions of nine fork features (#93, #95–#97, #99, #100, #103, #105, #107): upstream's code won and the fork's copies were dropped (see below). Tests 503 passed, 4 skipped, 26 failed, all 26 in four new upstream test files that cannot run against fork code (below). |
| `Merge upstream main (v2.9.0+17, 4006b29)` | 2026-12-18. No new tag. Thirteen upstream PRs: feed reconnect and catch-up (#94), phone rolls reach the turn loop and can wait for the next message (#106), cold archive (#104), players' notes on the phone (#113), homebrew spells (#114), quest and faction cards (#115), the story above the phone's Move input (#116), the desktop reading column (#117), max HP at combat start (#119), the repeated-lines directive (#120), readied reactions (#121), two CI test fixes. Where the fork held an older copy of the same feature (#94, #106, #113, #115), upstream's reviewed version replaced it. Conflicts only in `dnd-display-app.py` and `index.html` (below). |

`data/dnd5e_srd_2024.json` is a build output (`scripts/build_srd.py`) that upstream does not track. It is copied in from the old install and ignored through `.git/info/exclude`.

### Decisions in the v2.7.0 merge
- **TTS clip cache** (superseded on 2026-12-19: the cache is upstream's now, see the v2.10.0 merge below): both sides added one. The fork kept its own (covers Kokoro, the Gemini model fallback and AssemblyAI; it lives in `<runtime>/tts-cache` and was already filled). Upstream's Gemini-only `cache_dir/cache_key/cache_get/cache_put` block was dropped, because it reused the name `cache_get` with a different signature. `tests/test_tts_cache.py` is rewritten for the fork's API, with the same promises plus Kokoro cases.
- **Layer 4 stays** (until v2.9.0, which dropped it): upstream 2.7.0 still filters lines matching `Professional\b|Sonnet|…`, which once ate a real DM line. `tests/test_display_text.py::test_escape_residue_is_still_dropped` is skipped with that reason.

### Decisions in the v2.9.0 merge
- **Upstream won:** `autorun_wait.py` (#96), `--remove-player` in `push_stats.py` and `/stats` (#107), the sheet's name-then-slug lookup (#97), and in `index.html` the narration-block finish (#95), speed unit (#97), type-speed memory (#105), clock icon (#99) and the Obsidian markdown renderer (#103). Layer 4's `return False` in `_is_chrome()` is gone, because #93 narrowed the filter, and `test_escape_residue_is_still_dropped` runs again.
- **Fork kept:** all of `tts.py` (backends, model list, cache, `_to_l16_24k`), with one change: the Gemini key now goes in an unredirected `x-goog-api-key` header, as in #100. `_ttsPlayBlock`'s overlap guard still returns `false` for the Auto Narrate queue. The journal panel's IIFE moved below `_escHtml`, so upstream's markdown tests can slice the renderer.
- **The 26 failing tests** are new upstream files that slice `index.html` or load `tts.py` and trip on fork code:
  - `test_tts_key_header` (3) and one `test_tts_wav_response` test pass with `DND_TTS_BACKEND=gemini`; the default backend here is Kokoro.
  - The other 4 `test_tts_wav_response` tests call `_as_pcm`. The fork's `_to_l16_24k` does that job, but resamples where `_as_pcm` refuses.
  - `test_character_sheet` speed (4): `openSheet` calls the fork's `_fillSheet`, which is outside the slice. They pass when the slice includes it.
  - `test_narration_block_finish` (10): the slice needs `_ttsVoiceLists`. With a stub, 9 pass; the tenth expects "later block wins", where the fork's Auto Narrate queues.
- **Upstream bug seen in v2.9.0 (#107):** in `/stats`, `_effect_end` reuses the name `removed`, so ending an effect broadcasts `players_removed: [<effect>]`. The page ignores it (no card has that name), but it is worth an upstream fix.

### Decisions in the 4006b29 merge (2026-12-18)
- **Upstream won, app:** the locked, atomic `_queue_append` and `_roll_lines` (#106); `_append_log` now broadcasts under its lock, so the fork's own `_broadcast` calls in `/chunk` and the dice route are gone, and a phone roll is queued by upstream's code after its pending-request check. The fork keeps only its `_game_log` lines there.
- **Upstream won, page:** quest and faction cards (#115; the fork's older `_fq*` helpers and `_fqResolvedOpen` were removed, and the phone's live panel keeps the Resolved fold open across rebuilds), desktop layout (#117), feed reconnect and catch-up (#94; the fork's older `_wipeFeedNow` was removed), phone story feed (#116), held rolls (#106), and the notes loader (#113). Three of those auto-merged cleanly but left both copies of a function: `_wipeFeedNow`, the `_fq*` helpers and `_loadPhoneNotes`, where the later (fork) copy would have won. A duplicate-name scan found them; repeat it after every merge.
- **Fork kept, page:** the four-view Notes pane (Notes, Events, Prices, Maps) and the legacy `/journal*` routes; `maxlength="5000"` (F6); the `#cp-body` SRD click handler; the Auto Narrate queue; the `phone-compact` block (X10). Upstream's `<style id="journal-notes">` is renamed `journal-notes-tab`, because the fork's `<div id="journal-notes">` has the same id.
- **Notes:** upstream's `/journal/notes/<character>` route and `%%` stripping are in. On 2026-12-18 the campaign moved its notes to `journal/sylvaren-ashmoor-notes.md`, so the phone (bound as `Sylvaren Ashmoor`) reads them through upstream's route. The legacy `/journal` serves the TV Journal panel and the terminal skin's `notes.md`, which ask for no character: it still prefers a top-level `*notes*.md`, and with none it serves the newest `journal/*-notes.md` through `_serve_journal_file` (`_journal_from_folder`: no link followed, `%% … %%` stripped, `_journal_access_ok`, title `Sylvaren Ashmoor's notes`). `_loadPhoneNotes` still falls back to `/journal` on a 404, so a phone bound to no character shows those notes too.
- **Made upstream's tests reach fork code** (no test file changed):
  - `const _TTS_VOICES_MALE` / `_FEMALE` are again the first statements of the TTS section, because the tests slice from there. The voice lists come from a hoisted `_ttsVoices()`, and the backend constants follow it.
  - The Auto Narrate pump skips a block only when `isConnected === false`. Upstream's test DOM has no `isConnected`, so `!isConnected` skipped every block.
  - `_ttsPlayBlock` reads headers through `_ttsHeader()`, because the tests' fake `/tts` response has no `headers`.
  - These three fix 32 `test_feed_reconnect` tests and all of `test_narration_block_finish`, including the one the v2.9.0 notes expected to fail.
- **Known failures after this merge:** 27, counting subtests. Each also fails on the pre-merge `pale-tithe` page run with the same test files:
  - `test_tts_key_header` (3), `test_tts_wav_response` (5) and `test_character_sheet` speed (2): as in v2.9.0.
  - `test_desktop_layout` (11 subtests): under the terminal skin (5), the skin draws its own panels, so the clock and sidebar boxes the test measures do not exist. On the phone (6), the status strip shows the date and time, which upstream's phone hides.
  - `test_phone_story_feed` (1, the "New ↓" pill's spacing): X10 hides the idle turn status the test measures against.

### Decisions in the v2.10.0 merge (2026-12-19)
The merge itself had no textual conflict. What follows reconciles the code, so that every upstream test passes unmodified.
- **`tts.py` is upstream's file plus the fork's backends** (it was the fork's file with upstream's fixes patched in). The fork's code sits in two sections marked `Fork`: the backend switch with the voices, and the Kokoro and AssemblyAI backends with `synthesize_info`. Outside them the difference from upstream is a few lines (imports, `DEFAULT_CACHE_MB = 200`, `key_source`, `key_missing`, `TtsError`'s fields, a dispatch at the top of `synthesize_strict`, the CLI's messages).
  - **Kept as it was:** `DND_TTS_BACKEND` with `kokoro` as the default, the Kokoro call, AssemblyAI (key variable and key file, the daily cap, the usage count, `status()`, its error reasons), the voice lists, the `## Pronunciation` table, and every `X-TTS-Reason` that `/tts` gives for the two.
  - **Gemini is upstream's path:** one model (`GEMINI_TTS_MODEL`), `_as_pcm`. The fallback list (`GEMINI_TTS_MODELS`, `DND_TTS_MODELS`), the style prompt (`STYLE_PROMPT`, `style_for`), the per-model quota cooldown and `last_model` are gone. A Gemini 429 is now 502 `upstream` like any other Gemini failure, and the page falls back to the browser voice as before.
  - **The cache is upstream's** (`cache_dir`, `cache_key`, `cache_get`, `cache_put`) for all three backends. The key is `cache_key(voice, text as sent, model)` with `kokoro` or `assemblyai/<model id>` in the model's place, so backends, voices and pronunciation edits stay apart. The default bound stays 200 MB (`DND_TTS_CACHE_MB`, now read on each call; `0` turns the cache off). The clips move from `<runtime>/tts-cache` to upstream's `~/.cache/claude-dnd/tts` (`DND_TTS_CACHE_DIR` still moves them); nothing reads the old `<runtime>/tts-cache` folder any more, so it can be deleted by hand (no code removes it). Two writers of one clip each use a temp file of their own (upstream's shares one name per clip), and a key echoed in a Gemini error body is masked, as in the fork's former code. `tts-usage.json` stays where it was: the runtime folder, or beside the cache when `DND_TTS_CACHE_DIR` is set.
  - **Tests:** `tests/test_tts_cache.py` is upstream's again. `tests/conftest.py` sets the Gemini backend for the suite, whatever the shell exports (upstream's tests import `tts.py` without choosing one), and gives it a temporary clip cache. `tests/test_tts_fork_backends.py` pins the fork's behaviour (63 of its tests passed on the old `tts.py` too; the other 10 are the cache and Gemini changes above). The campaign repo's older `test_assemblyai_tts.py` (see Tests below) was written against the former `tts.py`; where it calls the old cache functions or the Gemini model list it needs the new names, and this file covers the same ground.
- **Sheet speed tests (`test_character_sheet`, 7 with subtests): structure, not behaviour.** The fork showed speeds as upstream does, but its sheet union had moved the renderer out of `openSheet()` into `_fillSheet()`, and upstream's test runs `openSheet()` alone. `openSheet(name)` is upstream's function again (it renders the whole sheet), with one fork line: `_fillSheet(name, el)` sets `openSheet.into` to render into the phone's Sheet tab without opening the modal. A party card's click calls `_openSheetWithFile(name)`: the modal, then the character file. `tests/test_fork_sheet_union.py` covers both.
- **The "New" pill's spacing (`test_phone_story_feed`, 1): deliberate, kept, hidden another way.** The compact phone area (`phone-compact`) hid the idle "Your move" hint with `display: none`, and upstream's test measures the pill's room from that element. The hint is now collapsed in place (no height, `visibility: hidden`, a negative margin for the gap it would add; the same for the empty queue), and the pill's top margin is worked out for this block's 4px gap. The phone looks the same, but for one pixel: the sections under the feed were 3px below it and are now the 4px of one gap. `tests/test_fork_phone_compact.py`.
- **Terminal skin (`test_desktop_layout`, 5 subtests): deliberate, kept.** Upstream's tests hold every skin in `window._SKINS` to one desktop geometry (corner clock, party sidebar, one reading width); Terminal replaces all three with its panels. It is now registered in `window._SKINS_OWN_LAYOUT`, and `window._allSkins()` feeds the Style menus, so upstream's list is upstream's again and the menu is unchanged. One of the five was a real fault: a finished block's play-button line ended a few pixels under the log's edge; the log now follows it. `tests/test_fork_terminal_skin.py` checks the skin itself, and found that below 1500 px the log panel ran 8 px past the right edge (fixed, see `docs/pale-tithe/terminal-skin.md`).
- **`test_desktop_layout::test_the_phone_view_is_unchanged` carries one changed assertion, from upstream proposal #131 (`feat/phone-status-strip`).** Upstream's guard said the phone shows no time of day; the fork's phone status strip shows date · time · season on purpose. The assertion now checks that the desktop clock's `#wc-time` line is not visible on the phone. Drop this local change when #131 merges upstream.

## Tests
```sh
cd ~/proj/claude-dnd-skill
uv run --no-project --python /opt/homebrew/bin/python3 --with pytest --with flask --with flask-cors --with pyyaml \
  python -m pytest tests/ -q                       # 2026-12-19 (v2.10.0 merge, with Chrome): 973 passed, 8 skipped
# layer 5's own tests still live in the campaign repo; point them here:
DND_DISPLAY_DIR=$PWD/skills/dnd/display uv run --no-project --python /opt/homebrew/bin/python3 \
  --with pytest --with flask --with flask-cors --with pyyaml python -B -m pytest -p no:cacheprovider \
  ~/proj/notes/Projects/Personal/roleplay/campaigns/the-pale-tithe/display-patch/tests/test_assemblyai_tts.py -q   # 70 passed, 3 StartUi failures
```
The 3 `StartUi` failures are in the test, not the code: it runs `start_ui.sh` with a temporary `HOME`, and since the cutover the script finds the plugin at `$HOME/proj/claude-dnd-skill`. Passing `DND_SKILL_DIR` in the test would fix it.

**Keep the tests off the live table.** Run them with a scratch `DND_CAMPAIGN_ROOT`, `DND_RUNTIME_DIR` and `HOME` (`tests/conftest.py` already gives the suite its own clip cache and the Gemini backend, whatever the shell exports) (keep `UV_CACHE_DIR` at the real cache) and skip `tests/test_send_stdin_socket.py`, which talks to port 5001. The `env` call needs `PATH="…"` quoted, because the inherited `PATH` has a space in it.

## Smoke test without touching a live table
Port 5001 is hardcoded in the app, `send.py`, `push_stats.py` and `autorun_wait.py`. `start-display.sh` runs `pkill -9 -f dnd-display-app.py`, which kills a live display. So a smoke test runs the app in-process on another port, against a scratch copy of the campaign, and uses `curl` instead of the client scripts:

```python
# run_app.py: DND_CAMPAIGN_ROOT=<scratch root> DND_RUNTIME_DIR=<scratch root>/.runtime \
#             DND_TTS_CACHE_DIR=<scratch root>/tts-cache python3 run_app.py
# DND_TTS_CACHE_DIR matters: the default clip cache, ~/.cache/claude-dnd/tts, is the live table's,
# and a scratch run with a small DND_TTS_CACHE_MB would evict its clips (AssemblyAI bills them again).
import importlib.util, os, sys
D = os.path.expanduser("~/proj/claude-dnd-skill/skills/dnd/display")
sys.path.insert(0, D)
spec = importlib.util.spec_from_file_location("dndapp_smoke", os.path.join(D, "dnd-display-app.py"))
m = importlib.util.module_from_spec(spec)
sys.modules["dndapp_smoke"] = m          # Flask finds templates/ via the module's file
spec.loader.exec_module(m)
if m._audio:
    m._audio.set_broadcast(m._broadcast)
m.app.run(host="127.0.0.1", port=5051, threaded=True, debug=False)
```
Run on 2026-12-10 after the merge, all OK:
- `GET /` (Kokoro meta present) and every `/journal*` and `/character/*` route
- `POST /stats`; `/chunk` for narration, player echo and NPC (an NPC line containing "Professional" survived)
- the game log in `transcripts/current.md`
- `/player-input/stage` (needs an `X-DND-Device` header), which fires at once in solo mode → `.input_queue` gets `[Everybody]: …`
- `/player-input/dice` → queue
- `/tts` through local Kokoro: a miss, then a hit

Run on 2026-12-18 for the 4006b29 merge, against a copy of the campaign and of the live `stats.json` and `text_log.json`. The merged tree ran on 5051 and the pre-merge `pale-tithe` (from `git archive`) on 5052, with the same requests to both:
- every `/journal*` route returned the same bytes; `/journal/notes/<character>` is 404 on this campaign (see Notes above)
- `/chunk` narration, player echo and NPC, `/player-input/stage`, `/player-input/dice`, `/player-input` and `submit-now` left the same game log and queue on both
- `/tts` with Kokoro down returned 503 `kokoro down` on both
- headless Chrome screenshots, side by side, of the desktop in all three skins and the phone's Move (vellum and terminal), Roll, Sheet, Notes, Events, Prices and Maps: no page errors on either side. The only changes were upstream's: the Move feed opens at the newest line, Roll has "Send with my next message", and Sheet has the quest and faction cards.

## Cutover (done 2026-12-10, 12:38)
Steps 1–4 are done. The user chose to cut over during the end of session 25; the DM session paused for it. The live display (AssemblyAI backend) now runs from this clone. The old patched cache is backed up at `~/proj/claude-dnd-skill-cache-backup-2026-12-10/`; the old `cache/neural-initiative/dm/2.4.0/` folder is also still on disk. **Rollback:** reinstall `dm` from the GitHub marketplace, copy the backup over its cache folder, then point the paths back at it: `S` in AGENTS.md, `SKILL_DIR` in `tools/start_ui.sh` and `SKILL` in `tools/sync_phone.py`; also remove the early `exit` in `apply_display_patches.sh`. Then run `start_ui.sh`. Don't use `git checkout` there: those files also hold other agents' uncommitted work. Step 5 is still open.

1. No listener or display running: check with `ps aux | grep -E 'autorun_wait|dnd-display-app'`.
2. Reinstall the plugin from this clone. Its marketplace is also named `neural-initiative`, so remove the GitHub one first:
   `claude plugin uninstall dm@neural-initiative`, `claude plugin marketplace remove neural-initiative`, `claude plugin marketplace add ~/proj/claude-dnd-skill`, `claude plugin install dm@neural-initiative`, then restart Claude Code. The skill text then comes from this branch (v2.7.0 + layers).
3. In the roleplay repo, point `S` (AGENTS.md) and `SKILL_DIR` (`tools/start_ui.sh`) at `~/proj/claude-dnd-skill/skills/dnd`. Drop "re-apply display patches" from the session start. `display-patch/tests/test_assemblyai_tts.py` moves into `tests/` here (its `REF_TTS` baseline then comes from git, `layer 4` commit).
4. `bash tools/start_ui.sh`, `sync_phone.py`, one `send.py` line, the listener and Kokoro: the real end-to-end check.
5. After one clean session, move `roleplay/.display-patches/`, `display-patch/` and `tools/apply_display_patches.sh` to `archive/`.

## Updating from upstream
`git fetch upstream --tags && git merge vX.Y.Z` on `pale-tithe`, resolve, run the tests, smoke-test on 5051, then cut over between sessions.

Commit identity: this clone sets `user.email` to the GitHub noreply address `598298+quave@users.noreply.github.com`. The earlier commits were rewritten to it on 2026-12-10, before any push.
