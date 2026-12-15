"""Build one private lab page against the currently published TideWatch shell."""
import json
from pathlib import Path
import re
import sys

from .render.site_chrome import hub, adapt


def page(home, data):
    shell = hub(home, "/follow/", "", False, "")
    shell = adapt(shell, "/research/lab/", "")
    shell = shell.replace("复利笔记 · TideWatch", "策略实验室 · 观潮")
    shell = re.sub(r'<a class="lang-switch".*?</a>', '', shell, flags=re.S)
    files = Path(__file__).parent / "render"
    form = (files.parent/"research_assets/lab.html").read_text(encoding="utf-8")
    css = (files/"assets/lab.css").read_text(encoding="utf-8")
    js = (files/"assets/lab.js").read_text(encoding="utf-8")
    payload = json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).replace("<",r"\u003c")
    shell = shell.replace("</head>", f"<style>{css}</style></head>")
    content = form + f'<script id="lab-data" type="application/json">{payload}</script><script>{js}</script>'
    return re.sub(r'<main.*?</main>', lambda m: content, shell, count=1, flags=re.S)


if __name__ == "__main__":
    html = page(Path("dist/index.html").read_text(encoding="utf-8"), json.load(sys.stdin))
    if html.count('href="/research/lab/"') != 1 or 'id="lab-data"' not in html:
        raise ValueError("unexpected site shell")
    print(html)
