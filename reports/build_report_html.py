"""Render reports/v2/report.md to docs/report/index.html (the report page on the site)."""
import os
import re
import markdown

HERE = os.path.dirname(os.path.abspath(__file__))
src = os.path.join(HERE, "v2", "report.md")
out = os.path.join(HERE, "..", "docs", "report", "index.html")

md = open(src, encoding="utf-8").read()
md = re.sub(r"\n(\[\d+\] )", r"\n\n\1", md)  # one paragraph per reference
body = markdown.markdown(md, extensions=["tables", "fenced_code", "toc"])
body = re.sub(r"<table>", '<div class="scroll"><table>', body).replace("</table>", "</table></div>")
body = re.sub(r"(https?://[^\s<]+)(?=</p>|<br|\n)", r'<a href="\1">\1</a>', body)
toc = "".join(f'<a href="#{i}">{t}</a>' for i, t in re.findall(r'<h2 id="([^"]+)">([^<]+)</h2>', body))

page = f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>PQ-QUIC report v2</title>
<style>
:root{{color-scheme:light dark;--bg:light-dark(#ffffff,#07130d);--ink:light-dark(#111216,#e8f3ec);--soft:light-dark(#4b5058,#a9bcb1);--rule:light-dark(#e3e6e8,#1d3328);--g:light-dark(#00794a,#2fe09a);--tint:light-dark(#eafaf2,#0c2117)}}
:root[data-theme=light]{{color-scheme:light}}:root[data-theme=dark]{{color-scheme:dark}}
*{{box-sizing:border-box;min-width:0}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16.5px/1.65 Georgia,"Times New Roman",serif;overflow-x:clip}}
.bar{{position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--rule);font:14px system-ui,sans-serif;display:flex;gap:16px;overflow-x:auto;padding:10px max(5vw,16px)}}
.bar a{{flex:none;color:var(--ink);text-decoration:none}}.bar a:hover{{color:var(--g)}}
main{{max-width:820px;margin:0 auto;padding:28px max(5vw,16px) 64px}}
h1{{font:700 clamp(28px,4vw,40px)/1.1 system-ui,sans-serif;letter-spacing:-.02em;margin:10px 0 12px}}
h2{{font:700 25px/1.2 system-ui,sans-serif;margin:42px 0 10px;padding-top:12px;border-top:1px solid var(--rule)}}
h3{{font:600 19px/1.3 system-ui,sans-serif;margin:26px 0 8px}}
a{{color:var(--g);overflow-wrap:anywhere}}
table{{border-collapse:collapse;width:100%;font:14px/1.45 system-ui,sans-serif;margin:12px 0}}
th,td{{text-align:left;padding:7px 8px;border-bottom:1px solid var(--rule);vertical-align:top}}
th{{color:var(--soft);font-weight:600}}
.scroll,pre{{overflow-x:auto}}
pre{{background:var(--tint);padding:14px;border-radius:6px;font-size:14px}}
code{{font-size:.9em}}
hr{{border:0}}
@media print{{.bar{{display:none}}body{{font-size:11.5pt}}h2{{break-after:avoid}}}}
</style></head><body>
<div class="bar"><a href="../index.html">← Results site</a>{toc}<a href="../versions/">Versions</a></div>
<main>{body}</main></body></html>"""
os.makedirs(os.path.dirname(out), exist_ok=True)
open(out, "w", encoding="utf-8").write(page)
print("wrote", out)
