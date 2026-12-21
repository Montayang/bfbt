/* Pure offline DOM harness, runnable in Node or the tool's V8 isolate. */
function verifyMatrixReport(html) {
  function assert(value, message) { if (!value) { throw new Error(message); } }
  const all = [], scripts = [];
  function matches(element, selector) {
    const attribute = selector.match(/^([a-z-]+)?\[([a-z-]+)(?:=["']?([^"'\]]+)["']?)?\]$/i);
    if (attribute) {
      return (!attribute[1] || element.tag === attribute[1])
        && element.attrs[attribute[2]] !== undefined
        && (attribute[3] === undefined || element.attrs[attribute[2]] === attribute[3]);
    }
    if (selector[0] === ".") { return element.classes.has(selector.slice(1)); }
    return element.tag === selector;
  }
  class Element {
    constructor(tag, attrs = {}) {
      this.tag = tag; this.attrs = attrs; this.children = []; this.handlers = {};
      this.classes = new Set((attrs.class || "").split(/\s+/).filter(Boolean));
      this.style = {}; this.hidden = false; this.disabled = false; this._text = "";
      this.clientWidth = 1280; this.clientHeight = 650;
      this.classList = {toggle: (name, active) => {
        if (active === undefined) { active = !this.classes.has(name); }
        if (active) { this.classes.add(name); } else { this.classes.delete(name); }
      }};
      this.dataset = {};
      Object.keys(attrs).filter(key => key.startsWith("data-")).forEach(key => {
        this.dataset[key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = attrs[key];
      });
      all.push(this);
    }
    get lang() { return this.attrs.lang; }
    get textContent() { return this._text + this.children.map(child => child.textContent).join(""); }
    set textContent(value) { this._text = String(value); this.children = []; }
    setAttribute(key, value) { this.attrs[key] = String(value); }
    getAttribute(key) { return this.attrs[key] === undefined ? null : this.attrs[key]; }
    removeAttribute(key) { delete this.attrs[key]; }
    appendChild(child) { child.parentElement = this; this.children.push(child); return child; }
    replaceChildren(...children) { this.children = []; this._text = ""; children.forEach(child => this.appendChild(child)); }
    replaceWith(child) {
      const parent = this.parentElement; parent.children[parent.children.indexOf(this)] = child;
    }
    querySelectorAll(selector) {
      const found = [];
      function visit(node) {
        node.children.forEach(child => { if (matches(child, selector)) { found.push(child); } visit(child); });
      }
      visit(this); return found;
    }
    getBoundingClientRect() { return {left: 0, top: 0, width: 1280, height: 650}; }
    addEventListener(event, handler) { (this.handlers[event] ||= []).push(handler); }
    fire(event, data = {}) { (this.handlers[event] || []).forEach(handler => handler(data)); }
  }
  const root = new Element("document"), stack = [root];
  const tokens = html.match(/<script\b[^>]*>[\s\S]*?<\/script>|<\/?[^>]+>|[^<]+/gi) || [];
  tokens.forEach(token => {
    if (/^<!/i.test(token)) { return; }
    if (/^<\/[^>]+>$/.test(token)) { if (stack.length > 1) { stack.pop(); } return; }
    if (token[0] !== "<") { stack[stack.length-1]._text += token; return; }
    const match = token.match(/^<([a-z0-9-]+)([^>]*)>/i);
    if (!match) { return; }
    const attrs = {};
    const pattern = /([a-z-]+)(?:=(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/gi;
    let value;
    while ((value = pattern.exec(match[2]))) { attrs[value[1]] = value[2] ?? value[3] ?? value[4] ?? ""; }
    const element = new Element(match[1].toLowerCase(), attrs);
    stack[stack.length-1].appendChild(element);
    if (element.tag === "script") {
      element.textContent = token.slice(match[0].length, token.lastIndexOf("</script>"));
      if (attrs.type !== "application/json") { scripts.push(element.textContent); }
    } else if (!["meta", "link", "input", "br", "hr", "img"].includes(element.tag)) { stack.push(element); }
  });
  const document = {
    documentElement: all.find(element => element.tag === "html"),
    getElementById: id => all.find(element => element.attrs.id === id),
    createElement: tag => new Element(tag),
    createElementNS: (_, tag) => new Element(tag),
    createTextNode: text => { const element = new Element("#text"); element.textContent = text; return element; },
    querySelectorAll: selector => root.querySelectorAll(selector)
  };
  const lang = document.documentElement.lang;
  const window = {
    location: {hash: "", pathname: "/report." + lang + ".html", href: ""},
    history: {replaceState: (_, __, hash) => { window.location.hash = hash; }},
    scrollTo: () => {}
  };
  scripts.forEach(script => new Function("document", "window", script)(document, window));
  const data = JSON.parse(document.getElementById("interactive-report-data").textContent);
  const byId = id => document.getElementById(id);
  const button = action => all.find(element => element.attrs["data-chart-action"] === action);
  const marker = byId("selected-marker");
  assert(marker && marker.attrs.hidden === undefined, "selected marker rendered");
  assert(byId("snapshot-matrix-trades").children.length, "native Matrix records rendered");
  const first = data.points[0], last = data.points[data.points.length-1];
  button("end").fire("click");
  assert(byId("point-time").textContent === last.timestamp, "end navigation");
  button("start").fire("click");
  assert(byId("point-time").textContent === first.timestamp, "start navigation");
  button("worst").fire("click");
  const worst = data.points.reduce((a, b) => b.drawdown < a.drawdown ? b : a);
  assert(byId("point-time").textContent === worst.timestamp, "true worst drawdown navigation");
  const tradePoints = data.points.filter(point => data.snapshots[point.snapshot].trades.length);
  if (tradePoints.length) {
    button("start").fire("click");
    button("next-trade").fire("click");
    assert(tradePoints.some(point => point.timestamp === byId("point-time").textContent), "trade navigation");
    button("previous-trade").fire("click");
    assert(byId("snapshot-matrix-trades").textContent.length > 0, "trade and cost table populated");
  }
  const overlay = all.find(element => element.attrs.class === "chart-overlay");
  overlay.fire("mousemove", {clientX: 400, offsetX: 400, offsetY: 150});
  assert(byId("chart-tooltip").hidden === false, "hover tooltip");
  overlay.fire("click", {clientX: 400});
  assert(data.points.some(point => point.timestamp === byId("point-time").textContent), "curve click selection");
  overlay.fire("mouseleave");
  assert(byId("chart-tooltip").hidden === true, "tooltip hides");
  const details = all.find(element => element.attrs["data-report-target"] === "details");
  details.fire("click");
  assert(details.attrs["aria-selected"] === "true" && window.location.hash === "#details", "main tab selection");
  const warnings = all.find(element => element.attrs["data-local-target"] === "warnings");
  warnings.fire("click");
  assert(all.find(element => element.attrs["data-local-panel"] === "warnings").classes.has("active"), "warning tab");
  if (data.page_links.next) {
    button("end").fire("click"); button("next-trade").fire("click");
    assert(window.location.href.endsWith("." + lang + ".html"), "cross-page navigation preserves locale");
  }
  const anchors = document.querySelectorAll("a[href]");
  anchors.filter(a => /\.html(?:#|$)/.test(a.attrs.href)).forEach(a => {
    assert(a.attrs.href.includes("." + lang + ".html"), "HTML link preserves locale");
  });
  assert(!byId("snapshot-risk-events"), "Event-only risk panel omitted");
  return {status: "passed", language: lang, points: data.points.length,
    loaded_records: Object.values(data.snapshots).reduce((n, s) => n + s.trades.length, 0),
    checks: "curve click, hover, start/end/worst, trade navigation, linked native tables, tabs, offline locale links"};
}

if (typeof module !== "undefined" && typeof require !== "undefined" && require.main === module) {
  const input = JSON.parse(require("fs").readFileSync(0, "utf8"));
  console.log(JSON.stringify(verifyMatrixReport(input.html)));
}
