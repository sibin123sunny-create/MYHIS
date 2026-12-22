"""Write the same "Document map" block at the top of every project document.

Edit DOCS / ORDER below, then run:  .venv/Scripts/python scripts/sync_doc_map.py
The block sits between <!-- doc-map:start --> and <!-- doc-map:end -->; links are made relative to each file.
"""
import io
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (path from the repository root, what it holds, update it when)
DOCS = [
    ("handoff.md", "Session handover: current state (§02), next step (§06), one dated section per session",
     "At the end of every part / session"),
    ("CLAUDE.md", "Project guide: what is built, conventions, gotchas, standing user instructions, next work for OpenCode",
     "A module, rule, convention or instruction changes"),
    ("AGENTS.md", "Rules for every coding agent and the review checklist", "A working rule changes"),
    ("GEMINI.md", "Start page for Antigravity / Gemini agents", "Pointers or rules for other agents change"),
    ("IMPLEMENTATION_PLAN.md", "Plan of every phase with numbered rules, and the decisions taken",
     "Before building (the plan) and after (built note, decisions)"),
    ("vision.md", "Target module catalogue (Saudi-aligned) with the % built per module", "A module's status changes"),
    ("README.md", "Overview, module table, install / run / backup / production checklist", "Modules or setup change"),
    ("ARCHITECTURE.md", "Stack, layers, module files, flows, security, deployment",
     "A module file, layer, flow or security pattern is added"),
    ("DATABASE.md", "Data model: every table and column, ownership, privacy", "The schema changes (keep the table count)"),
    ("API.md", "Every route (catalogue §15), sign-in / privileges, JSON and error conventions",
     "A route is added, changed or removed"),
    ("DESIGN.md", "UI tokens, components, states and UX rules", "A UI pattern or rule changes"),
    ("TESTING.md", "Test strategy, test count, how and when to run the suites", "Tests are added (count) or test rules change"),
    ("Daily Development/Daily Update.md", "Daily log, one heading per day", "Every working day / push"),
]
ORDER = ("code + tests → `API.md` / `DATABASE.md` → `CLAUDE.md` (and `AGENTS.md` / `GEMINI.md` for rules) → "
         "`IMPLEMENTATION_PLAN.md` / `vision.md` → `README.md` / `ARCHITECTURE.md` if the shape changed → "
         "`TESTING.md` count → `handoff.md` section → `Daily Update.md`")
START, END = "<!-- doc-map:start -->", "<!-- doc-map:end -->"


def block(for_path):
    here = os.path.dirname(for_path)
    rows = []
    for path, holds, when in DOCS:
        rel = os.path.relpath(path, here or ".").replace(os.sep, "/").replace(" ", "%20")
        name = os.path.basename(path)
        rows.append(f"> | [{name}]({rel}) | {holds} | {when} |")
    return "\n".join([
        START,
        "> **Document map** – the same block is at the top of every project document (change it with",
        "> `scripts/sync_doc_map.py`). Start each session with `handoff.md` (newest section last), then `CLAUDE.md`.",
        ">",
        "> | Document | Holds | Update it when |",
        "> |---|---|---|",
        *rows,
        ">",
        f"> **After a change, update in this order:** {ORDER}.",
        END,
    ])


def place(text, new):
    if START in text:
        return re.sub(re.escape(START) + r".*?" + re.escape(END), lambda m: new, text, count=1, flags=re.S)
    lines = text.split("\n")
    i = next(k for k, l in enumerate(lines) if l.startswith("# ")) + 1
    # keep a blockquote that directly follows the title (the handoff pointer) above the map
    j = i
    while j < len(lines) and not lines[j].strip():
        j += 1
    if j < len(lines) and lines[j].startswith(">"):
        while j < len(lines) and lines[j].startswith(">"):
            j += 1
        i = j
    return "\n".join(lines[:i] + ["", new, ""] + lines[i:])


def main():
    for path, _h, _w in DOCS:
        full = os.path.join(ROOT, path)
        text = io.open(full, encoding="utf-8").read()
        out = place(text, block(path))
        out = re.sub(r"\n{3,}(" + re.escape(START) + ")", r"\n\n\1", out)
        out = re.sub("(" + re.escape(END) + r")\n{3,}", r"\1\n\n", out)
        if out != text:
            io.open(full, "w", encoding="utf-8", newline="").write(out)
            print("updated", path)


if __name__ == "__main__":
    main()
