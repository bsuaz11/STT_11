"""Phase 5 — render the hand-in documents (Markdown -> PDF, with headless Chrome).

    uv run --with markdown python Phase5/make_pdfs.py
"""

from __future__ import annotations

import pathlib
import subprocess
import tempfile

import markdown

HERE = pathlib.Path(__file__).resolve().parent
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
CSS = """
@page { size: Letter; margin: %(margin)s; }
body { font: %(size)s/1.32 Helvetica, Arial, sans-serif; color: #111; }
h1 { font-size: 1.7em; margin: 0 0 .25em; }
h2 { font-size: 1.22em; color: #1f3864; margin: .75em 0 .25em; break-after: avoid; }
p { margin: .38em 0; } ul, ol { margin: .3em 0; padding-left: 1.5em; } li { margin: .18em 0; }
table { border-collapse: collapse; width: 100%%; margin: .4em 0; font-size: .86em; }
th, td { border: 1px solid #bbb; padding: 2px 5px; text-align: left; vertical-align: top; }
th { background: #e8eef6; } tr { break-inside: avoid; }
code { font: .88em Menlo, monospace; } small { font-size: .8em; color: #444; }
pre { background: #f4f4f4; padding: 6px; } pre code { font-size: .85em; }
blockquote { margin: .5em 0; padding: .1em .9em; border-left: 3px solid #4a78b5; background: #f3f7fc; }
"""
DOCS = {"POSTMORTEM": ("9.3pt", "0.6in 0.65in"), "SUBMISSION": ("11pt", "0.9in"),
        "demo/RECORDING": ("10.5pt", "0.7in"), "demo/VOICEOVER_BRETT": ("12pt", "0.75in"),
        "demo/VOICEOVER_MEGAN": ("12pt", "0.75in")}


def main() -> None:
    for name, (size, margin) in DOCS.items():
        text = (HERE / f"{name}.md").read_text()
        body = markdown.markdown(text, extensions=["tables", "fenced_code", "sane_lists"])
        css = CSS % {"size": size, "margin": margin}
        with tempfile.TemporaryDirectory() as tmp:
            page = pathlib.Path(tmp) / f"{pathlib.Path(name).name}.html"
            page.write_text(f"<!doctype html><meta charset=utf-8><title>STT_11 {name}</title><style>{css}</style>{body}")
            subprocess.run([CHROME, "--headless", "--disable-gpu", "--no-pdf-header-footer",
                            f"--user-data-dir={tmp}/profile", f"--print-to-pdf={HERE / (name + '.pdf')}",
                            page.as_uri()], check=True, capture_output=True, timeout=90)
        print(f"{name}.pdf")


if __name__ == "__main__":
    main()
