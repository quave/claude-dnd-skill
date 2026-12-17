# Fork notes: `pale-tithe` branch

A local fork of [neuralinitiative/claude-dnd-skill](https://github.com/neuralinitiative/claude-dnd-skill) (AGPL-3.0-or-later) for one table: **The Pale Tithe** (`~/proj/notes/Projects/Personal/roleplay/`). It replaces the old patch layers that were applied to the plugin cache at every session start.

- **Remotes:** `origin` = [quave/claude-dnd-skill](https://github.com/quave/claude-dnd-skill) (the GitHub fork; added 2026-12-10; its `main` equals upstream `main`; `pale-tithe` first pushed 2026-12-11 and tracks `origin/pale-tithe`). `upstream` = neuralinitiative/claude-dnd-skill (merge from its release tags).
- **Branch:** `pale-tithe`. `main` is untouched upstream.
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

`data/dnd5e_srd_2024.json` is a build output (`scripts/build_srd.py`) that upstream does not track. It is copied in from the old install and ignored through `.git/info/exclude`.

### Decisions in the v2.7.0 merge
- **TTS clip cache:** both sides added one. The fork keeps its own (covers Kokoro, the Gemini model fallback and AssemblyAI; it lives in `<runtime>/tts-cache` and was already filled). Upstream's Gemini-only `cache_dir/cache_key/cache_get/cache_put` block was dropped, because it reused the name `cache_get` with a different signature. `tests/test_tts_cache.py` is rewritten for the fork's API, with the same promises plus Kokoro cases.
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

## Tests
```sh
cd ~/proj/claude-dnd-skill
uv run --no-project --python /opt/homebrew/bin/python3 --with pytest --with flask --with flask-cors --with pyyaml \
  python -m pytest tests/ -q                       # 2026-12-17 (v2.9.0 merge): 503 passed, 4 skipped, 26 known failures
# layer 5's own tests still live in the campaign repo; point them here:
DND_DISPLAY_DIR=$PWD/skills/dnd/display uv run --no-project --python /opt/homebrew/bin/python3 \
  --with pytest --with flask --with flask-cors --with pyyaml python -B -m pytest -p no:cacheprovider \
  ~/proj/notes/Projects/Personal/roleplay/campaigns/the-pale-tithe/display-patch/tests/test_assemblyai_tts.py -q   # 73 passed
```

## Smoke test without touching a live table
Port 5001 is hardcoded in the app, `send.py`, `push_stats.py` and `autorun_wait.py`. `start-display.sh` runs `pkill -9 -f dnd-display-app.py`, which kills a live display. So a smoke test runs the app in-process on another port, against a scratch copy of the campaign, and uses `curl` instead of the client scripts:

```python
# run_app.py: DND_CAMPAIGN_ROOT=<scratch root> DND_RUNTIME_DIR=<scratch root>/.runtime python3 run_app.py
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
