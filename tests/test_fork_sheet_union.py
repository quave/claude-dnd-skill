"""The sheet union: one structured sheet, on the TV with the character file.

WHY
===
Fork feature. Upstream's sheet modal shows the pushed stats; this fork also
appends the character's file below them, and the phone's Sheet tab puts the
same structured sheet above the file. Upstream's own test runs `openSheet()`
alone, so `openSheet()` stays upstream's function (it renders the whole
sheet) and the fork's two additions sit beside it:

  * `_fillSheet(name, el)` renders that sheet into another element, without
    opening the modal;
  * `_openSheetWithFile(name)` is what a click on a party card calls: the
    modal, then the character file.

Run through node on a DOM shim that records what the functions build.
"""
from __future__ import annotations

import json
import pathlib
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
HTML = ROOT / "skills" / "dnd" / "display" / "templates" / "index.html"
NODE = shutil.which("node")

_FUNCS = ("function openSheet(name)", "function _fillSheet(name, content)",
          "function _openSheetWithFile(name)", "async function _appendCharacterFile(name, content)")

_SHIM = """
function _el(tag) {
  return { tag, className: '', textContent: '', innerHTML: '', id: '', src: '',
           alt: '', style: {}, dataset: {}, children: [], scrollTop: 0, opened: false,
           classList: { add(c) { if (c === 'open') this._o.opened = true; }, remove() {} },
           appendChild(c) { this.children.push(c); return c; }, remove() {} };
}
function _mk(tag) { const e = _el(tag); e.classList._o = e; return e; }
const _byId = {};
const document = {
  createElement: _mk,
  getElementById(id) { return _byId[id] || (_byId[id] = _mk('div')); },
};
function _classIconSrc() { return null; }
function _smDivider() { return _mk('hr'); }
function _authHeaders() { return {}; }
function _renderMarkdown(md) { return '<p>' + md + '</p>'; }
const _fetched = [];
async function fetch(url) { _fetched.push(url); return { ok: true, status: 200, text: async () => 'Ranger 3' }; }
let _openSheetName = null;
const _playerData = { Ann: { name: 'Ann', speed: 30 } };
"""


def _run(body: str):
    page = HTML.read_text(encoding="utf-8")
    parts = []
    for head in _FUNCS:
        m = re.search(r"(" + re.escape(head) + r" \{.*?\n\})\n", page, re.S)
        if not m:
            raise AssertionError(f"{head} not found in the template")
        parts.append(m.group(1))
    script = _SHIM + "\n".join(parts) + "\n(async () => {\n" + body + "\n})();\n"
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(script)
        path = f.name
    try:
        out = subprocess.run([NODE, path], capture_output=True, text=True, encoding="utf-8", timeout=60)
    finally:
        pathlib.Path(path).unlink()
    if out.returncode != 0:
        raise AssertionError(out.stderr[:2000])
    return json.loads(out.stdout.strip().splitlines()[-1])


_SPEED = ("(el => { const s = el.children.find(c => c.className === 'sm-combat-strip');"
          " return s ? s.children.find(c => c.innerHTML.includes('>Speed<'))"
          ".innerHTML.match(/sm-stat-val\">([^<]*)</)[1] : null; })")


@unittest.skipUnless(NODE, "node not available")
class SheetUnionTests(unittest.TestCase):
    def test_a_card_click_opens_the_sheet_with_the_character_file_below(self):
        got = _run("""
_openSheetWithFile('Ann');
await new Promise(r => setTimeout(r, 0));
const c = _byId['sheet-content'];
const titles = c.children.filter(x => x.className === 'sm-section-title').map(x => x.textContent);
const file = c.children.find(x => x.className === 'sm-charfile');
console.log(JSON.stringify({ speed: %s(c), opened: document.getElementById('sheet-modal').opened, name: _openSheetName,
  lastTitle: titles[titles.length - 1], file: file && file.innerHTML, fetched: _fetched }));
""" % _SPEED)
        self.assertEqual(got, {"speed": "30 ft", "opened": True, "name": "Ann",
                               "lastTitle": "Character file", "file": "<p>Ranger 3</p>",
                               "fetched": ["/character/Ann"]})

    def test_the_phone_gets_the_same_sheet_without_the_modal(self):
        got = _run("""
const st = _mk('div');
const ok = _fillSheet('Ann', st);
console.log(JSON.stringify({ ok, speed: %s(st), opened: document.getElementById('sheet-modal').opened, name: _openSheetName,
  modalEmpty: document.getElementById('sheet-content').children.length === 0,
  after: openSheet.into == null, fetched: _fetched }));
""" % _SPEED)
        self.assertEqual(got, {"ok": True, "speed": "30 ft", "opened": False, "name": None,
                               "modalEmpty": True, "after": True, "fetched": []})

    def test_an_unknown_character_opens_nothing(self):
        got = _run("""
const st = _mk('div');
const ok = _fillSheet('Nobody', st);
_openSheetWithFile('Nobody');
await new Promise(r => setTimeout(r, 0));
console.log(JSON.stringify({ ok, built: st.children.length, opened: document.getElementById('sheet-modal').opened,
  fetched: _fetched }));
""")
        self.assertEqual(got, {"ok": False, "built": 0, "opened": False, "fetched": []})


if __name__ == "__main__":
    unittest.main()
