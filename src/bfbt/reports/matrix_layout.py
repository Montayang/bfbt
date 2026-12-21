"""Matrix-only layout over the common Event workbench."""
from html import escape
from html.parser import HTMLParser


MATRIX_LAYOUT_CSS = """
.matrix-report main{padding-top:14px}
.matrix-report .bfbt-language-switch{margin-top:6px;font-size:12px}
.matrix-report .report-header{gap:20px;align-items:center;padding:2px 4px 8px}
.matrix-report .report-header h1{font-size:clamp(24px,2.3vw,32px);margin:5px 0;line-height:1.2}
.matrix-report .report-header .subtitle{margin:5px 0 0;font-size:12px;overflow-wrap:anywhere}
.matrix-report .header-context{grid-template-columns:minmax(160px,1fr) auto;gap:16px;max-width:48%;font-size:11px}
.matrix-report .header-context span{font-size:12px;line-height:1.5}
.matrix-notice{display:flex;gap:8px;align-items:baseline;padding:7px 10px;margin:4px 0 10px;
border:1px solid #e8d9bb;border-radius:8px;background:#fbf8f1;color:#875b1b;font-size:12px}
.matrix-report .report-nav{display:grid;grid-template-columns:auto minmax(0,1fr);gap:16px;padding:6px 8px}
.matrix-report .nav-kpis{width:100%;min-width:0;margin:0;grid-template-columns:repeat(4,minmax(0,1fr))}
.matrix-report .nav-kpis .kpi{display:flex;flex-direction:column;align-items:flex-start;justify-content:center;
min-width:0;gap:2px;padding:3px 12px}
.matrix-report .nav-kpis .kpi span{display:block;font-size:10px;color:var(--muted);line-height:1.35;max-width:100%}
.matrix-report .nav-kpis .kpi strong{display:block;max-width:100%;font-size:15px;font-variant-numeric:tabular-nums;
line-height:1.35}
.matrix-report .report-tabs button{padding:8px 12px;white-space:nowrap}
.matrix-view-context{display:flex;align-items:center;justify-content:space-between;gap:12px;margin:8px 2px 0}
.matrix-view-context p{margin:0;font-size:11px;line-height:1.5;color:var(--muted)}
.matrix-links,.matrix-pagination{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin:8px 0}
.matrix-links:empty,.matrix-pagination:empty{display:none}
.matrix-report .matrix-links a,.matrix-report .matrix-pagination a{
display:inline-flex;align-items:center;justify-content:center;padding:6px 10px;border:1px solid var(--line);
border-radius:7px;background:var(--panel);color:var(--green);text-decoration:none;font-size:12px;line-height:1.4}
.matrix-report .matrix-links a:hover,.matrix-report .matrix-pagination a:hover{background:var(--green-deep)}
.matrix-report a:focus-visible,.matrix-report button:focus-visible{outline:2px solid var(--green);outline-offset:3px}
.matrix-evidence{margin-top:16px;padding-top:14px;border-top:1px solid var(--line-soft)}
.matrix-evidence h3{font-size:14px}
.matrix-records{overflow:auto;max-height:650px}
.matrix-report .chart-card{margin-top:8px}
.matrix-report footer+details{margin-top:12px;border:1px solid var(--line);border-radius:10px;background:white;padding:12px}
.matrix-report footer+details summary{cursor:pointer;font-size:12px;color:var(--muted)}
@media(max-width:960px){
 .matrix-report .report-nav{grid-template-columns:1fr;gap:5px}
 .matrix-report .nav-kpis .kpi{border-top:1px solid var(--line-soft);padding:6px 12px}
 .matrix-report .nav-kpis .kpi:first-child{border-left:0}
}
@media(max-width:680px){
 .matrix-report main{width:calc(100% - 20px);padding-top:10px}
 .matrix-report .report-header{display:block;padding:2px 0 8px}
 .matrix-report .report-header h1{font-size:25px}
 .matrix-report .header-context{display:none}
 .matrix-report .report-nav{position:static;display:grid}
 .matrix-report .report-tabs{display:grid;min-width:0;grid-template-columns:repeat(3,minmax(0,1fr));gap:2px;overflow:visible}
 .matrix-report .report-tabs button{min-width:0;padding:8px 4px;font-size:12px;white-space:normal}
 .matrix-report .nav-kpis{grid-template-columns:repeat(2,minmax(0,1fr))}
 .matrix-report .nav-kpis .kpi{padding:7px 8px;border-left:0}
 .matrix-report .nav-kpis .kpi strong{font-size:16px}
 .matrix-view-context{align-items:flex-start;flex-direction:column;gap:0}
 .matrix-view-context p:first-child{display:none}
 .matrix-report .matrix-links a,.matrix-report .matrix-pagination a{padding:7px 9px}
 .matrix-report .matrix-notice{font-size:11px;margin-top:0}
 .matrix-report .local-nav{overflow-x:auto}
}
"""


class _Links(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.href = None
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.href = dict(attrs).get("href")
            self.label = []

    def handle_data(self, data):
        if self.href is not None:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            self.links.append((self.href, "".join(self.label)))
            self.href = None


def navigation_links(fragment, *, first_only=False):
    """Style native evidence links without visible separator text or URL rewriting."""
    parsed = _Links()
    parsed.feed(fragment)
    links = parsed.links[:1] if first_only else parsed.links
    return "".join(
        f'<a href="{escape(href, quote=True)}">{escape(label)}</a>' for href, label in links
    )
