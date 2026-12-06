"""
Diagrams for the repo scout report, drawn as inline SVG (no dependencies, no scripts, dark mode friendly), and an export
of the C4 model as Structurizr DSL.

Four views are drawn from the architecture and deployment data of a briefing:
  context_svg        C4 level 1: people, the system and the external systems around it
  containers_svg     C4 level 2: containers (apps, services, workers) and data stores with their relations
  integrations_svg   every external system with direction, mechanism, authentication and how its failure is handled
  deployment_svg     nested deployment nodes (environments, clusters, services) with the containers they host

All text that comes from the briefing is escaped. Layout is a simple layered layout: good for the 5 to 30 elements a
repository briefing has, and not meant for more.
"""
from __future__ import annotations

import html
import re
import textwrap
from urllib.parse import quote

CLIENT_KINDS = ("web-app", "spa", "mobile-app", "desktop-app")
PROCESS_KINDS = ("worker", "job")
STORE_KINDS = ("database", "cache", "queue", "blob-storage", "search")
KIND_LABEL = {"web-app": "Web application", "spa": "Single-page app", "mobile-app": "Mobile app", "desktop-app": "Desktop app",
              "api": "API", "service": "Service", "gateway": "Gateway", "worker": "Worker", "job": "Job", "database": "Database",
              "cache": "Cache", "queue": "Queue", "blob-storage": "Blob storage", "search": "Search index", "library": "Library",
              "other": "Container"}

CSS = """
.diagram{overflow-x:auto;margin:10px 0;border:1px solid var(--border);border-radius:8px;background:var(--surface)}
.diagram svg{display:block;margin:0 auto;max-width:none;font:13px system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
.dg-box{fill:var(--surface);stroke:var(--accent);stroke-width:1.5}
.dg-person{fill:var(--accent-soft);stroke:var(--accent)}
.dg-system{fill:var(--accent-soft);stroke:var(--accent);stroke-width:2.5}
.dg-client{fill:var(--accent-soft);stroke:var(--accent)}
.dg-service{fill:var(--surface);stroke:var(--accent);stroke-width:2}
.dg-process{fill:var(--warn-soft);stroke:var(--warn)}
.dg-store{fill:var(--good-soft);stroke:var(--good)}
.dg-ext{fill:var(--surface-2);stroke:var(--muted);stroke-dasharray:5 3}
.dg-node{fill:var(--surface);stroke:var(--border);stroke-width:1.5}
.dg-node.l1{fill:var(--surface-2)}
.dg-chip{fill:var(--accent-soft);stroke:var(--accent)}
.dg-chip.miss{fill:var(--surface-2);stroke:var(--muted);stroke-dasharray:3 2}
.dg-title{fill:var(--text);font-weight:650}
.dg-sub{fill:var(--muted);font-size:11.5px}
.dg-desc{fill:var(--text);font-size:11.5px}
.dg-edge{fill:none;stroke:var(--muted);stroke-width:1.4}
.dg-edge.async{stroke-dasharray:6 4}
.dg-arrow{fill:var(--muted)}
.dg-label{fill:var(--text);font-size:11px;paint-order:stroke;stroke:var(--surface);stroke-width:4px;stroke-linejoin:round}
.dg-group{fill:var(--muted);font-size:11px;font-weight:650;text-transform:uppercase;letter-spacing:.04em}
.dg-ok{fill:var(--good);font-weight:650}.dg-part{fill:var(--warn);font-weight:650}.dg-bad{fill:var(--bad);font-weight:650}
.dg-unk{fill:var(--muted)}
details.c4 pre{background:var(--surface-2);border:1px solid var(--border);border-radius:6px;padding:10px;overflow:auto;max-height:420px;font:12px/1.45 ui-monospace,Consolas,monospace}
"""


def esc(x) -> str:
    return html.escape("" if x is None else str(x), quote=True)


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _aliases(name: str) -> list[str]:
    """Keys under which an element can be found: the full name and the name without a parenthetical ("app (invoice API)" -> "app")."""
    keys = [_key(name)]
    short = _key(re.sub(r"\([^)]*\)", " ", name or ""))
    if short and short != keys[0]:
        keys.append(short)
    return [k for k in keys if k]


def _same(a: str, b: str) -> bool:
    """Two names for the same element: equal ignoring case, punctuation and a parenthetical."""
    return bool(set(_aliases(a)) & set(_aliases(b)))


CODE_EXTS = {"py", "cs", "vb", "ts", "tsx", "js", "jsx", "java", "kt", "go", "rs", "rb", "php"}


def _resolve(name: str, index: dict[str, str]) -> str | None:
    """Find an element by name: exact (ignoring case and punctuation), then by containment of one name in the other."""
    k = _key(name)
    if not k:
        return None
    if k in index:
        return index[k]
    # a file name stands for the component named after it: "auth.py" -> "auth.login_required / lookup", when that is unambiguous
    m = re.fullmatch(r"(.+)\.(\w{1,5})", (name or "").strip().replace("\\", "/").rsplit("/", 1)[-1])
    if m and m.group(2).lower() in CODE_EXTS:
        stem = _key(m.group(1))
        if stem in index:
            return index[stem]
        cands = {v for key, v in index.items() if len(stem) >= 3 and key.startswith(stem)}
        if len(cands) == 1:
            return cands.pop()
    for other, ident in index.items():
        if len(k) >= 4 and len(other) >= 4 and (k in other or other in k):
            return ident
    return None


def _wrap(text: str, width: int, maxlines: int) -> list[str]:
    ls = textwrap.wrap(text or "", width=width, break_long_words=True, break_on_hyphens=False) or []
    if len(ls) > maxlines:
        ls = ls[:maxlines]
        ls[-1] = ls[-1][:max(0, width - 1)].rstrip() + "…"
    return ls


def _rows_text(cx: float, y: float, rows: list[tuple[str, str, int]], anchor: str = "middle") -> str:
    """rows: (text, css class, line height). Returns one text element per row, top to bottom starting at y."""
    out = []
    for text, cls, lh in rows:
        y += lh
        out.append(f'<text x="{cx:.0f}" y="{y - 4:.0f}" text-anchor="{anchor}" class="{cls}">{esc(text)}</text>')
    return "".join(out)


def _svg(width: float, height: float, body: str, label: str, prefix: str) -> str:
    return (f'<div class="diagram"><svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="{esc(label)}" '
            f'viewBox="0 0 {width:.0f} {height:.0f}" width="{width:.0f}" height="{height:.0f}">'
            f'<defs><marker id="{prefix}-a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
            f'<path d="M0,0 L10,5 L0,10 z" class="dg-arrow"/></marker></defs>{body}</svg></div>')


# --------------------------------------------------------------------------------------------------
# Graph of elements and relations from the architecture section
# --------------------------------------------------------------------------------------------------

def _split_names(s: str) -> list[str]:
    return [x.strip() for x in re.split(r"[;,]", s or "") if x.strip()]


def runtime_externals(arch: dict) -> list[dict]:
    """External systems the running system talks to. Build and delivery systems (CI, registry, package feeds) are not drawn."""
    return [e for e in arch.get("externals") or [] if e.get("kind") != "dev-tooling"]


def container_components(arch: dict) -> list[dict]:
    """Containers: no libraries, and nothing that is also an external system (the same thing is not drawn twice)."""
    ext_keys = {_key(e["name"]) for e in runtime_externals(arch)}
    return [c for c in arch.get("components") or [] if c.get("kind") != "library" and _key(c["name"]) not in ext_keys]


def build_graph(arch: dict) -> dict:
    """Nodes (people, containers, external systems) and edges, with names resolved leniently. Libraries are not containers."""
    nodes: list[dict] = []
    index: dict[str, str] = {}

    def add(kind_group: str, name: str, **extra) -> str:
        ident = f"{kind_group[0]}{len(nodes)}"
        nodes.append({"id": ident, "group": kind_group, "name": name, **extra})
        for k in _aliases(name):
            index.setdefault(k, ident)
        return ident

    for a in arch.get("actors") or []:
        add("person", a["name"], desc=a.get("description", ""), kind="person")
    for c in container_components(arch):
        add("container", c["name"], desc=c.get("responsibility", ""), kind=c.get("kind") or "other", tech=c.get("technology", ""))
    for e in runtime_externals(arch):
        add("external", e["name"], desc=e.get("description", ""), kind=e.get("kind") or "other", direction=e.get("direction") or "unknown",
            mechanism=e.get("mechanism", ""), auth=e.get("auth", ""), used_by=e.get("used_by", ""))
    by_id = {n["id"]: n for n in nodes}
    edges: list[dict] = []
    seen: set[tuple] = set()

    def edge(a: str | None, b: str | None, label: str, style: str = "sync") -> None:
        if a and b and a != b and (a, b) not in seen:
            seen.add((a, b))
            edges.append({"from": a, "to": b, "label": label, "style": style})

    # libraries and components inside containers are deliberately not nodes here: a relation to one of them is not an error
    elsewhere = {k: "x" for c in arch.get("components") or [] if c.get("kind") == "library" for k in _aliases(c["name"])}
    elsewhere.update({k: "x" for i in arch.get("internals") or [] for k in _aliases(i["name"])})
    dropped: list[dict] = []
    for r in arch.get("relations") or []:
        a, b = _resolve(r["from"], index), _resolve(r["to"], index)
        edge(a, b, r.get("mechanism", ""), r.get("style") or "sync")
        unknown = [name for name, ident in ((r["from"], a), (r["to"], b)) if not ident and not _resolve(name, elsewhere)]
        if unknown:
            dropped.append({"from": r["from"], "to": r["to"], "unknown": unknown})
    for n in nodes:
        if n["group"] != "external":
            continue
        for user in _split_names(n["used_by"]):
            src = _resolve(user, index)
            if src and by_id[src]["group"] == "container":
                if n["direction"] == "inbound":
                    edge(n["id"], src, n["mechanism"])
                else:
                    edge(src, n["id"], n["mechanism"])
            elif not src and not _resolve(user, elsewhere):
                dropped.append({"from": user, "to": n["name"], "unknown": [user]})
    return {"nodes": nodes, "edges": edges, "index": index, "dropped": dropped}


# --------------------------------------------------------------------------------------------------
# Layered layout
# --------------------------------------------------------------------------------------------------

def _layer(n: dict) -> int:
    if n["group"] == "person":
        return 0
    if n["group"] == "external":
        return 5
    k = n["kind"]
    return 1 if k in CLIENT_KINDS else 3 if k in PROCESS_KINDS else 4 if k in STORE_KINDS else 2


def _node_class(n: dict) -> str:
    if n["group"] == "person":
        return "dg-person"
    if n["group"] == "external":
        return "dg-ext"
    k = n["kind"]
    return "dg-client" if k in CLIENT_KINDS else "dg-process" if k in PROCESS_KINDS else "dg-store" if k in STORE_KINDS else "dg-service"


def _node_rows(n: dict, width_chars: int = 26) -> list[tuple[str, str, int]]:
    rows = [(l, "dg-title", 16) for l in _wrap(n["name"], width_chars, 2)]
    if n["group"] == "person":
        sub = "Person"
    elif n["group"] == "component":
        sub = "Component" + (f" · {n['kind']}" if n.get("kind") and n["kind"] != "other" else "")
    elif n["group"] == "external":
        sub = f"External system · {n['kind']}" if n.get("kind") and n["kind"] != "other" else "External system"
    else:
        sub = KIND_LABEL.get(n["kind"], "Container") + (f" · {n['tech']}" if n.get("tech") else "")
    rows += [(l, "dg-sub", 14) for l in _wrap(f"[{sub}]", width_chars + 6, 2)]
    rows += [(l, "dg-desc", 14) for l in _wrap(n.get("desc", ""), width_chars + 4, 2)]
    return rows


def layered_layout(nodes: list[dict], edges: list[dict], max_per_row: int = 5, node_w: int = 210, gap_x: int = 36,
                   gap_y: int = 90, margin: int = 24, layer_map: dict[str, int] | None = None) -> tuple[float, float]:
    """Assign x, y, w, h to every node and return the canvas size. Rows follow the C4 flow: people, clients, services,
    processing, data stores, external systems; the order inside a row follows the connected nodes above (barycentre)."""
    lay = (lambda n: layer_map[n["id"]]) if layer_map else _layer
    for n in nodes:
        n["rows"] = _node_rows(n)
        n["w"] = node_w
        n["h"] = 14 + sum(lh for _, _, lh in n["rows"]) + 6
    layers: dict[int, list[dict]] = {}
    for n in nodes:
        layers.setdefault(lay(n), []).append(n)
    ids = {n["id"] for n in nodes}
    neigh: dict[str, list[str]] = {i: [] for i in ids}
    for e in edges:
        neigh[e["from"]].append(e["to"])
        neigh[e["to"]].append(e["from"])
    by_id = {n["id"]: n for n in nodes}
    for l in layers.values():
        for k, n in enumerate(l):
            n["ord"] = k / max(1, len(l) - 1)
    keys = sorted(layers)
    for sweep in range(4):
        for l in (keys if sweep % 2 == 0 else reversed(keys)):
            for n in layers[l]:
                vals = [by_id[m]["ord"] for m in neigh[n["id"]] if lay(by_id[m]) != l]
                n["bary"] = sum(vals) / len(vals) if vals else n["ord"]
            layers[l].sort(key=lambda n: n["bary"])
            for k, n in enumerate(layers[l]):
                n["ord"] = k / max(1, len(layers[l]) - 1)
    levels: list[list[dict]] = []
    for l in keys:
        row = layers[l]
        for i in range(0, len(row), max_per_row):
            levels.append(row[i:i + max_per_row])
    for k, r in enumerate(levels):
        for n in r:
            n["lvl"] = k
    n_channel = sum(1 for e in edges if abs(by_id[e["from"]]["lvl"] - by_id[e["to"]]["lvl"]) > 1)
    lanes = 12 * ((n_channel + 1) // 2) + (10 if n_channel else 0)  # edges that skip rows run in lanes beside the diagram
    widest = max((len(r) for r in levels), default=1)
    width = margin * 2 + lanes * 2 + widest * node_w + (widest - 1) * gap_x
    y = margin
    for r in levels:
        h = max(n["h"] for n in r)
        x = (width - (len(r) * node_w + (len(r) - 1) * gap_x)) / 2
        for n in r:
            n["x"], n["y"], n["h"] = x, y, h
            x += node_w + gap_x
        y += h + gap_y
    return width, y - gap_y + margin


def _anchor_edges(nodes: list[dict], edges: list[dict]) -> None:
    """Choose the sides and spread the anchor points of the edges over each node's top and bottom border."""
    by_id = {n["id"]: n for n in nodes}
    slots: dict[tuple[str, str], list[dict]] = {}
    for e in edges:
        a, b = by_id[e["from"]], by_id[e["to"]]
        if a["y"] < b["y"]:
            e["sa"], e["sb"] = "bottom", "top"
        elif a["y"] > b["y"]:
            e["sa"], e["sb"] = "top", "bottom"
        else:
            e["sa"] = e["sb"] = "top"
        slots.setdefault((a["id"], e["sa"]), []).append(e)
        slots.setdefault((b["id"], e["sb"]), []).append(e)
    for (nid, side), es in slots.items():
        n = by_id[nid]
        es.sort(key=lambda e: by_id[e["to"] if e["from"] == nid else e["from"]]["x"])
        for k, e in enumerate(es):
            x = n["x"] + n["w"] * (k + 1) / (len(es) + 1)
            y = n["y"] if side == "top" else n["y"] + n["h"]
            if e["from"] == nid and not e.get("pa"):
                e["pa"] = (x, y)
            elif e["to"] == nid:
                e["pb"] = (x, y)
    for e in edges:
        e.setdefault("pa", (by_id[e["from"]]["x"] + by_id[e["from"]]["w"] / 2, by_id[e["from"]]["y"]))
        e.setdefault("pb", (by_id[e["to"]]["x"] + by_id[e["to"]]["w"] / 2, by_id[e["to"]]["y"]))


def _edge_svg(e: dict, prefix: str, bidirectional: bool = False) -> str:
    (x1, y1), (x2, y2) = e["pa"], e["pb"]
    if e.get("route"):  # skips rows: leave the node, run down a lane beside the diagram, come in from the side
        lane, ya, yb = e["route"]
        path = f"M{x1:.0f},{y1:.0f} L{x1:.0f},{ya:.0f} L{lane:.0f},{ya:.0f} L{lane:.0f},{yb:.0f} L{x2:.0f},{yb:.0f} L{x2:.0f},{y2:.0f}"
        cls = "dg-edge async" if e.get("style") == "async" else "dg-edge"
        start = f' marker-start="url(#{prefix}-a)"' if bidirectional else ""
        label = (f'<text x="{(lane + x2) / 2:.0f}" y="{yb - 4:.0f}" text-anchor="middle" class="dg-label">{esc(_wrap(e["label"], 26, 1)[0])}</text>'
                 if e.get("label") else "")
        return f'<path d="{path}" class="{cls}" stroke-linejoin="round" marker-end="url(#{prefix}-a)"{start}/>{label}'
    if e["sa"] == e["sb"]:  # same row: arc over the top
        c1, c2 = (x1, y1 - 46), (x2, y2 - 46)
    else:
        dy = (y2 - y1) * 0.45
        c1, c2 = (x1, y1 + dy), (x2, y2 - dy)
    path = f"M{x1:.0f},{y1:.0f} C{c1[0]:.0f},{c1[1]:.0f} {c2[0]:.0f},{c2[1]:.0f} {x2:.0f},{y2:.0f}"
    mx = (x1 + 3 * c1[0] + 3 * c2[0] + x2) / 8
    my = (y1 + 3 * c1[1] + 3 * c2[1] + y2) / 8
    cls = "dg-edge async" if e.get("style") == "async" else "dg-edge"
    start = f' marker-start="url(#{prefix}-a)"' if bidirectional else ""
    label = f'<text x="{mx:.0f}" y="{my:.0f}" text-anchor="middle" class="dg-label">{esc(_wrap(e["label"], 26, 1)[0])}</text>' if e.get("label") else ""
    return f'<path d="{path}" class="{cls}" marker-end="url(#{prefix}-a)"{start}/>{label}'


def _node_svg(n: dict) -> str:
    cx = n["x"] + n["w"] / 2
    box = f'<rect x="{n["x"]:.0f}" y="{n["y"]:.0f}" width="{n["w"]}" height="{n["h"]:.0f}" rx="9" class="dg-box {_node_class(n)}"><title>{esc(n["name"])}</title></rect>'
    return box + _rows_text(cx, n["y"] + 8, n["rows"])


def _draw(nodes: list[dict], edges: list[dict], width: float, height: float, label: str, prefix: str, both: set[tuple] | None = None) -> str:
    _anchor_edges(nodes, edges)
    by_id = {n["id"]: n for n in nodes}
    channel = sorted((e for e in edges if abs(by_id[e["from"]]["lvl"] - by_id[e["to"]]["lvl"]) > 1), key=lambda e: e["pb"][0])
    half = (len(channel) + 1) // 2
    hops: dict[tuple[str, str], int] = {}
    for i, e in enumerate(channel):
        k = i if i < half else len(channel) - 1 - i
        lane = 14 + 12 * k if i < half else width - 14 - 12 * k
        ya_k, yb_k = hops.get((e["from"], e["sa"]), 0), hops.get((e["to"], e["sb"]), 0)
        hops[(e["from"], e["sa"])], hops[(e["to"], e["sb"])] = ya_k + 1, yb_k + 1
        e["route"] = (lane, e["pa"][1] + (1 if e["sa"] == "bottom" else -1) * (12 + 8 * ya_k),
                      e["pb"][1] + (1 if e["sb"] == "bottom" else -1) * (12 + 8 * yb_k))
    body = "".join(_edge_svg(e, prefix, bool(both and (e["from"], e["to"]) in both)) for e in edges) + "".join(_node_svg(n) for n in nodes)
    return _svg(width, height, body, label, prefix)


# --------------------------------------------------------------------------------------------------
# The four views
# --------------------------------------------------------------------------------------------------

def containers_svg(arch: dict) -> str:
    """C4 level 2. Externals are included only when something connects to them."""
    g = build_graph(arch)
    linked = {e["from"] for e in g["edges"]} | {e["to"] for e in g["edges"]}
    nodes = [n for n in g["nodes"] if n["group"] == "container" or n["id"] in linked]  # no floating people or unused externals
    if not any(n["group"] == "container" for n in nodes):
        return ""
    edges = [e for e in g["edges"] if e["from"] in {n["id"] for n in nodes} and e["to"] in {n["id"] for n in nodes}]
    w, h = layered_layout(nodes, edges)
    return _draw(nodes, edges, w, h, "C4 container diagram", "ct")


def components_svg(arch: dict, container: str) -> str:
    """C4 level 3: the components inside one container and the relations between them."""
    mine = [i for i in arch.get("internals") or [] if _same(i["container"], container)]
    if len(mine) < 2:
        return ""
    nodes = [{"id": f"k{n}", "group": "component", "name": i["name"], "desc": i.get("responsibility", ""), "kind": i.get("kind") or "other"}
             for n, i in enumerate(mine)]
    index = {k: n["id"] for n in nodes for k in _aliases(n["name"])}
    edges, seen = [], set()
    for r in arch.get("relations") or []:
        a, b = _resolve(r["from"], index), _resolve(r["to"], index)
        if a and b and a != b and (a, b) not in seen:
            seen.add((a, b))
            edges.append({"from": a, "to": b, "label": r.get("mechanism", ""), "style": r.get("style") or "sync"})
    depth = {n["id"]: 0 for n in nodes}
    for _ in range(len(nodes)):  # longest path from the entry points, bounded so that cycles terminate
        changed = False
        for e in edges:
            if depth[e["from"]] < 4 and depth[e["to"]] < depth[e["from"]] + 1:
                depth[e["to"]] = depth[e["from"]] + 1
                changed = True
        if not changed:
            break
    w, h = layered_layout(nodes, edges, max_per_row=4, layer_map=depth)
    return _draw(nodes, edges, w, h, f"C4 component diagram of {container}", "cp")


def context_svg(system_name: str, system_desc: str, arch: dict) -> str:
    """C4 level 1: people, the system and the external systems, all connected to the system as one box."""
    g = build_graph(arch)
    people = [n for n in g["nodes"] if n["group"] == "person"]
    exts = [n for n in g["nodes"] if n["group"] == "external"]
    if not people and not exts:
        return ""
    system = {"id": "s0", "group": "system", "name": system_name or "System", "desc": system_desc, "kind": "system"}
    nodes = people + [system] + exts
    edges = []
    for p in people:
        edges.append({"from": p["id"], "to": "s0", "label": "uses", "style": "sync"})
    for x in exts:
        a, b = ("s0", x["id"]) if x["direction"] != "inbound" else (x["id"], "s0")
        edges.append({"from": a, "to": b, "label": x.get("mechanism", ""), "style": "sync"})
    both = {(e["from"], e["to"]) for x in exts if x["direction"] == "both" for e in edges if x["id"] in (e["from"], e["to"])}
    # one row each: people, the system, the externals
    for n in nodes:
        n["rows"] = _node_rows(n if n["group"] != "system" else {**n, "kind": "system"})
        n["w"] = 210
        n["h"] = 14 + sum(lh for _, _, lh in n["rows"]) + 6
    system["rows"] = [(l, "dg-title", 16) for l in _wrap(system["name"], 26, 2)] + [("[Software system]", "dg-sub", 14)] + \
                     [(l, "dg-desc", 14) for l in _wrap(system_desc, 30, 3)]
    system["h"] = 14 + sum(lh for _, _, lh in system["rows"]) + 6
    system["w"] = 300
    per_row, gap, margin, gap_y = 6, 36, 24, 110
    rows_ = [people[i:i + per_row] for i in range(0, len(people), per_row)] + [[system]] + [exts[i:i + per_row] for i in range(0, len(exts), per_row)]
    width = margin * 2 + max(sum(n["w"] for n in r) + gap * (len(r) - 1) for r in rows_)
    y = margin
    for r in rows_:
        h = max(n["h"] for n in r)
        x = (width - (sum(n["w"] for n in r) + gap * (len(r) - 1))) / 2
        for n in r:
            n["x"], n["y"], n["h"] = x, y, h
            x += n["w"] + gap
        y += h + gap_y
    _anchor_edges(nodes, edges)
    body = "".join(_edge_svg(e, "cx", (e["from"], e["to"]) in both) for e in edges)
    for n in nodes:
        cls = "dg-system" if n["group"] == "system" else _node_class(n)
        cx = n["x"] + n["w"] / 2
        body += (f'<rect x="{n["x"]:.0f}" y="{n["y"]:.0f}" width="{n["w"]}" height="{n["h"]:.0f}" rx="9" class="dg-box {cls}"><title>{esc(n["name"])}</title></rect>'
                 + _rows_text(cx, n["y"] + 8, n["rows"]))
    return _svg(width, y - gap_y + margin, body, "C4 system context diagram", "cx")


HANDLED = {"handled": ("● handled", "dg-ok"), "partial": ("◐ partial", "dg-part"), "unhandled": ("▲ unhandled", "dg-bad"),
           "unknown": ("? no data", "dg-unk")}


def integrations_svg(system_name: str, arch: dict, dependencies: list[dict] | None = None) -> str:
    """One row per external system, grouped by kind: arrow with direction, mechanism and authentication, and how the
    system copes when that integration fails (taken from the resilience dependency table when it names the same system)."""
    exts = runtime_externals(arch)
    if not exts:
        return ""
    index = {_key(d["dependency"]): d for d in dependencies or []}

    def failure(name: str) -> str:
        k = _key(name)
        for other, d in index.items():
            if k and other and (k in other or other in k):
                return d["handled"]
        return "unknown"

    groups: dict[str, list[dict]] = {}
    for e in exts:
        groups.setdefault(e.get("kind") or "other", []).append(e)
    x_sys, w_sys, x_ext, w_ext, x_badge, w_badge = 24, 190, 470, 330, 820, 190
    row_h, head_h = 62, 26
    y = 20
    body_rows = ""
    first_y = y
    for kind, items in groups.items():
        body_rows += f'<text x="{x_ext}" y="{y + 16}" class="dg-group">{esc(kind)}</text>'
        y += head_h
        for e in items:
            mid = y + row_h / 2 - 6
            d = e.get("direction") or "unknown"
            fwd, back = d in ("outbound", "both", "unknown"), d in ("inbound", "both")
            x1, x2 = x_sys + w_sys, x_ext
            marker_end = ' marker-end="url(#ig-a)"' if fwd else ""
            marker_start = ' marker-start="url(#ig-a)"' if back else ""
            label = " · ".join(x for x in (e.get("mechanism", ""), e.get("auth", "")) if x and not x.lower().startswith("unknown"))
            body_rows += (f'<path d="M{x1},{mid:.0f} L{x2 - 2},{mid:.0f}" class="dg-edge"{marker_end}{marker_start}/>'
                          f'<text x="{(x1 + x2) / 2:.0f}" y="{mid - 6:.0f}" text-anchor="middle" class="dg-label">{esc(_wrap(label, 44, 1)[0] if label else "")}</text>'
                          f'<rect x="{x_ext}" y="{y}" width="{w_ext}" height="{row_h - 8}" rx="8" class="dg-box dg-ext"><title>{esc(e["name"])}</title></rect>'
                          + _rows_text(x_ext + w_ext / 2, y + 2, [(l, "dg-title", 16) for l in _wrap(e["name"], 40, 1)]
                                       + [(l, "dg-desc", 14) for l in _wrap(e.get("description", ""), 52, 2)]))
            text, cls = HANDLED[failure(e["name"])]
            body_rows += (f'<text x="{x_badge}" y="{y + 20}" class="{cls}">{esc(text)}</text>'
                          f'<text x="{x_badge}" y="{y + 36}" class="dg-sub">when it fails</text>')
            y += row_h
    height = y + 10
    system = (f'<rect x="{x_sys}" y="{first_y}" width="{w_sys}" height="{height - first_y - 10:.0f}" rx="10" class="dg-box dg-system"/>'
              + _rows_text(x_sys + w_sys / 2, (first_y + height) / 2 - 24, [(l, "dg-title", 16) for l in _wrap(system_name or "System", 20, 3)] + [("[Software system]", "dg-sub", 14)]))
    heading = f'<text x="{x_badge}" y="{first_y + 16}" class="dg-group">Failure handling</text>'
    return _svg(x_badge + w_badge + 10, height, system + heading + body_rows, "Integrations map", "ig")


# --------------------------------------------------------------------------------------------------
# Deployment: nested boxes
# --------------------------------------------------------------------------------------------------

def deployment_svg(topology: list[dict], component_names: list[str]) -> str:
    """Nested boxes: a node contains its children (by `parent`) and chips for the containers it hosts."""
    if not topology:
        return ""
    index = {_key(n["name"]): i for i, n in enumerate(topology)}
    children: dict[int, list[int]] = {i: [] for i in range(len(topology))}
    roots = []
    for i, n in enumerate(topology):
        p = _resolve(n.get("parent", ""), {k: str(v) for k, v in index.items()}) if n.get("parent") and _key(n["parent"]) != _key(n["name"]) else None
        (children[int(p)] if p is not None and int(p) != i else roots).append(i)
    # a cycle leaves nodes that are nobody's descendant of a root: make sure every node is drawn
    reach: set[int] = set()

    def walk(i: int) -> None:
        if i in reach:
            return
        reach.add(i)
        for c in children[i]:
            walk(c)

    for r in roots:
        walk(r)
    for i in range(len(topology)):
        if i not in reach:
            roots.append(i)
            children[i] = [c for c in children[i] if c not in reach or c == i]
            walk(i)
    known = {_key(c) for c in component_names}
    pad, head, gap, chip_h = 12, 44, 14, 22

    def chips_for(n: dict, width: float) -> tuple[list[tuple[str, float, float, bool]], float]:
        out, x, y = [], 0.0, 0.0
        for name in _split_names(n.get("hosts", "")):
            w = min(width - 2 * pad, len(name) * 7 + 18)
            if x and x + w > width - 2 * pad:
                x, y = 0.0, y + chip_h + 6
            out.append((name, x, y, _key(name) in known or any(_key(name) in k or k in _key(name) for k in known if len(k) >= 4)))
            x += w + 6
        return out, (y + chip_h + 8 if out else 0.0)

    placed: list[str] = []

    def draw(i: int, x: float, y: float, w: float, depth: int, seen: frozenset) -> float:
        n = topology[i]
        kids = [c for c in children[i] if c not in seen]
        chips, chips_h = chips_for(n, w)
        inner = w - 2 * pad
        cols = min(len(kids), 3) if kids else 1
        cw = (inner - gap * (cols - 1)) / cols
        # children first (to know the height), drawn into a temporary list
        mark = len(placed)
        cy = y + head + chips_h
        rowh, col = 0.0, 0
        for c in kids:
            cx = x + pad + col * (cw + gap)
            h = draw(c, cx, cy, cw, depth + 1, seen | {i})
            rowh = max(rowh, h)
            col += 1
            if col == cols:
                cy += rowh + gap
                rowh, col = 0.0, 0
        if col:
            cy += rowh + gap
        total = (cy - y - (gap if kids else 0)) + pad if kids else head + chips_h + pad
        sub = " · ".join(x_ for x_ in (n.get("kind", ""), n.get("technology", "")) if x_)
        tag = f" · {n['source']}" if n.get("source") in ("live", "code") else ""
        dash = ' stroke-dasharray="6 3"' if n.get("source") == "live" else ""
        box = (f'<rect x="{x:.0f}" y="{y:.0f}" width="{w:.0f}" height="{total:.0f}" rx="9" class="dg-box dg-node{" l1" if depth % 2 == 0 else ""}"'
               f'{dash}><title>{esc(n["name"])}</title></rect>'
               f'<text x="{x + pad:.0f}" y="{y + 20:.0f}" class="dg-title">{esc(_wrap(n["name"], max(10, int(w // 8)), 1)[0])}</text>'
               f'<text x="{x + pad:.0f}" y="{y + 36:.0f}" class="dg-sub">{esc(_wrap(sub + tag, max(10, int(w // 6.5)), 1)[0]) if sub or tag else ""}</text>')
        for name, dx, dy, ok in chips:
            cwid = min(w - 2 * pad, len(name) * 7 + 18)
            box += (f'<rect x="{x + pad + dx:.0f}" y="{y + head + dy:.0f}" width="{cwid:.0f}" height="{chip_h}" rx="11" class="dg-box dg-chip{"" if ok else " miss"}"/>'
                    f'<text x="{x + pad + dx + cwid / 2:.0f}" y="{y + head + dy + 15:.0f}" text-anchor="middle" class="dg-desc">{esc(_wrap(name, int(cwid // 6.6), 1)[0])}</text>')
        placed.insert(mark, box)  # parents first so that children are drawn on top
        return total

    width, y = 1040.0, 20.0
    for r in roots:
        y += draw(r, 20, y, width - 40, 0, frozenset()) + 18
    return _svg(width, y + 4, "".join(placed), "Deployment diagram", "dp")


# --------------------------------------------------------------------------------------------------
# Structurizr DSL
# --------------------------------------------------------------------------------------------------

def _ident(prefix: str, name: str, used: set[str]) -> str:
    base = f"{prefix}_{re.sub(r'[^a-z0-9]+', '_', (name or '').lower()).strip('_') or 'x'}"
    ident, n = base, 2
    while ident in used:
        ident, n = f"{base}_{n}", n + 1
    used.add(ident)
    return ident


def _q(text: str) -> str:
    return '"' + (text or "").replace("\\", "\\\\").replace('"', '\\"').replace("\r", " ").replace("\n", " ").strip() + '"'


def structurizr_dsl(system_name: str, system_desc: str, arch: dict, topology: list[dict] | None = None) -> str:
    """The briefing's architecture as a C4 model in Structurizr DSL (workspace with context, container and deployment views)."""
    used: set[str] = set()
    people = [(a, _ident("person", a["name"], used)) for a in arch.get("actors") or []]
    comps = [(c, _ident("c", c["name"], used)) for c in container_components(arch)]
    exts = [(e, _ident("ext", e["name"], used)) for e in runtime_externals(arch)]
    system_id = _ident("system", system_name or "system", used)
    g = build_graph(arch)
    ids = {n["id"]: None for n in g["nodes"]}
    order = [i for _, i in people] + [i for _, i in comps] + [i for _, i in exts]
    for n, ident in zip(g["nodes"], order):
        ids[n["id"]] = ident
    lines = [f"workspace {_q(system_name or 'System')} {_q('C4 model extracted by repo scout from the repository (verify before use)')} {{",
             "    model {"]
    for a, ident in people:
        lines.append(f"        {ident} = person {_q(a['name'])} {_q(a.get('description', ''))}")
    for e, ident in exts:
        lines.append(f"        {ident} = softwareSystem {_q(e['name'])} {_q(e.get('description', ''))} \"External\"")
    lines.append(f"        {system_id} = softwareSystem {_q(system_name or 'System')} {_q(system_desc)} {{")
    internals = arch.get("internals") or []
    int_ids: dict[str, str] = {}
    with_components: list[tuple[str, str]] = []
    for c, ident in comps:
        tech = c.get("technology") or KIND_LABEL.get(c.get("kind"), "")
        tags = f' "{c["kind"]}"' if c.get("kind") else ""
        head = f"            {ident} = container {_q(c['name'])} {_q(c.get('responsibility', ''))} {_q(tech)}{tags}"
        mine = [i for i in internals if _same(i["container"], c["name"])]
        if mine:
            lines.append(head + " {")
            for i in mine:
                iid = _ident("cmp", i["name"], used)
                int_ids.setdefault(_key(i["name"]), iid)
                lines.append(f"                {iid} = component {_q(i['name'])} {_q(i.get('responsibility', ''))} {_q(i.get('kind', ''))}")
            lines.append("            }")
            with_components.append((ident, c["name"]))
        else:
            lines.append(head)
    lines.append("        }")
    node_group = {n["id"]: n["group"] for n in g["nodes"]}
    for p, ident in people:
        lines.append(f"        {ident} -> {system_id} \"Uses\"")
    for e in g["edges"]:
        a, b = ids[e["from"]], ids[e["to"]]
        if node_group[e["from"]] == "person" and node_group[e["to"]] != "container":
            continue
        lines.append(f"        {a} -> {b} {_q(e['label'] or 'Uses')}")
    seen_int: set[tuple[str, str]] = set()
    for r in arch.get("relations") or []:
        a, b = int_ids.get(_key(r["from"])), int_ids.get(_key(r["to"]))
        if a and b and a != b and (a, b) not in seen_int:
            seen_int.add((a, b))
            lines.append(f"        {a} -> {b} {_q(r.get('mechanism') or 'Uses')}")
    comp_ids = {_key(c["name"]): ident for c, ident in comps}
    env_names: list[str] = []
    if topology:
        lines.append("")
        by_key = {_key(n["name"]): n for n in topology}
        kids: dict[str, list[dict]] = {}
        roots = []
        for n in topology:
            p = by_key.get(_key(n.get("parent", ""))) if n.get("parent") else None
            (kids.setdefault(_key(p["name"]), []) if p and p is not n else roots).append(n)
        env_roots = [n for n in roots if n.get("kind") == "environment"]
        loose = [n for n in roots if n.get("kind") != "environment"]
        if loose and not env_roots:
            env_roots = [{"name": "Deployment", "kind": "environment", "_virtual": True}]
            kids[_key("Deployment")] = loose
        elif loose:
            kids.setdefault(_key(env_roots[0]["name"]), []).extend(loose)

        def emit(n: dict, indent: int, seen: frozenset) -> None:
            pad = " " * indent
            lines.append(f"{pad}deploymentNode {_q(n['name'])} {_q(n.get('notes', ''))} {_q(n.get('technology') or n.get('kind', ''))} {{")
            for h in _split_names(n.get("hosts", "")):
                cid = comp_ids.get(_key(h)) or next((v for k, v in comp_ids.items() if len(k) >= 4 and (k in _key(h) or _key(h) in k)), None)
                if cid:
                    lines.append(f"{pad}    containerInstance {cid}")
            for c in kids.get(_key(n["name"]), []):
                if _key(c["name"]) not in seen:
                    emit(c, indent + 4, seen | {_key(n["name"])})
            lines.append(f"{pad}}}")

        for env in env_roots:
            lines.append(f"        deploymentEnvironment {_q(env['name'])} {{")
            for c in kids.get(_key(env["name"]), []):
                emit(c, 12, frozenset({_key(env["name"])}))
            lines.append("        }")
            env_names.append(env["name"])
    lines += ["    }", "", "    views {",
              f"        systemContext {system_id} \"Context\" {{ include * autolayout lr }}",
              f"        container {system_id} \"Containers\" {{ include * autolayout lr }}"]
    for k, (cid, _) in enumerate(with_components, 1):
        lines.append(f"        component {cid} {_q(f'Components_{k}')} {{ include * autolayout lr }}")
    for k, env in enumerate(env_names, 1):
        lines.append(f"        deployment {system_id} {_q(env)} {_q(f'deployment_{k}')} {{ include * autolayout lr }}")
    lines += ["        styles {",
              "            element \"External\" { background #999999 color #ffffff }",
              "            element \"Person\" { shape person background #08427b color #ffffff }",
              "            element \"database\" { shape cylinder }",
              "        }", "    }", "}"]
    return "\n".join(lines) + "\n"


def dsl_download_link(dsl: str, filename: str = "workspace.dsl") -> str:
    return f'<a download="{esc(filename)}" href="data:text/plain;charset=utf-8,{quote(dsl)}">Download {esc(filename)}</a>'
