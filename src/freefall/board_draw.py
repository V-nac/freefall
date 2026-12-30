"""Whole drawings for a whiteboard client (brain/board_prompt.py names them).

One line describes the drawing and the client lays it out, so a small model
never computes positions:

    grid X Y W H count=N [cols=N] ["label" ["caption"]]   N equal boxes; {n} is the box's number,
                                                the caption goes under them
    picture X Y W H <svg viewBox="...">...</svg>   an illustration
    screen X Y W H phone|browser "title" "kind: text" ...   a wireframe, top to bottom
    flow X Y W H [right|down] "A -> B: label" ...           a diagram, arranged by the client

A place that runs past the board is cut to it instead of refused.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

VERBS = ("grid", "picture", "screen", "flow")
MAX_COUNT = 1000
MAX_SVG = 24_000
MAX_PARTS = 40
MAX_PART_CHARS = 200
_SVG_NS = "http://www.w3.org/2000/svg"
_SVG_END = re.compile(r"</svg\s*>", re.I)
_SVG_TAGS = {
    "svg", "g", "defs", "path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "tspan",
    "linearGradient", "radialGradient", "stop", "clipPath",
}  # fmt: skip
_NUM = r"-?\d+(?:\.\d+)?"
_PLACE = re.compile(rf"\s*({_NUM})[\s,]+({_NUM})[\s,]+({_NUM})[\s,]+({_NUM})(?![\d.])[\s,]*(.*)$", re.S)
_SVG = re.compile(r"""["']?(<svg\b.*</svg\s*>)["']?(.*)$""", re.S | re.I)
_NEEDS = {
    "grid": 'grid needs X Y W H count=N "label"',
    "picture": 'picture needs X Y W H then <svg viewBox="0 0 400 400">...</svg>',
    "screen": 'screen needs X Y W H phone "title" "heading: text" "button: text" ...',
    "flow": 'flow needs X Y W H right "A -> B" "B -> C" ...',
}


def opens_picture(line: str) -> bool:
    return re.match(r"\s*picture\b.*<svg\b", line, re.I | re.S) is not None


def closes_picture(line: str) -> bool:
    return _SVG_END.search(line) is not None


def fill_color(value: str) -> str | None:
    """A colour name or hex; models also write CSS names such as lightblue."""
    from . import draw

    v = value.lower()
    if re.fullmatch(r"#[0-9a-f]{6}", v):
        return v
    v = re.sub(r"^(?:light|dark|pale|deep|sky)[-_]?(?=.)", "", v).replace("grey", "gray")
    return v if v in draw.COLORS else None


def clean_svg(source: str) -> str | ValueError:
    """The SVG with only drawing elements in it: no scripts, links or outside content."""
    if len(source) > MAX_SVG:
        return ValueError(f"the picture is longer than {MAX_SVG} characters: use fewer shapes")
    if "<!" in source or "<?" in source:
        return ValueError("the picture may only hold drawing elements")
    if "xlink:" in source and "xmlns:xlink" not in source:
        source = source.replace("xlink:", "")
    try:
        root = ET.fromstring(source)
    except ET.ParseError as exc:
        return ValueError(f"the picture's SVG is broken ({exc})")

    def visit(el) -> None:
        el.tag = el.tag.rsplit("}", 1)[-1]  # one namespace, declared once on the root
        for name in list(el.attrib):
            value = el.attrib[name]
            local = name.lower()
            if (
                name.startswith("{")
                or local.startswith("on")
                or local == "href"
                or re.search(r"url\((?!\s*['\"]?#)|javascript:", value, re.I)
            ):
                del el.attrib[name]
        for child in list(el):
            tag = child.tag.rsplit("}", 1)[-1] if isinstance(child.tag, str) else ""
            if tag not in _SVG_TAGS:
                el.remove(child)
                continue
            visit(child)

    visit(root)
    if not re.fullmatch(rf"\s*{_NUM}(?:[\s,]+{_NUM}){{3}}\s*", root.attrib.get("viewBox", "")):
        size = [root.attrib.get(k, "").removesuffix("px") for k in ("width", "height")]
        if not all(re.fullmatch(r"\d+(?:\.\d+)?", s) for s in size):
            return ValueError('the picture needs viewBox="0 0 W H"')
        root.set("viewBox", f"0 0 {size[0]} {size[1]}")
    if len(root) == 0:
        return ValueError("the picture is empty")
    root.set("xmlns", _SVG_NS)
    return " ".join(ET.tostring(root, encoding="unicode").split())


def parse(verb: str, rest: str, raw: str, index: int, bad, size, command_cls):
    """A Command, or what `bad` returns; None for prose ("Screen the calls")."""
    from . import draw

    m = _PLACE.match(rest)
    if not m:
        return bad(_NEEDS[verb]) if re.match(_NUM, rest) else None
    x, y, w, h = (round(float(v)) for v in m.groups()[:4])
    if w <= 0 or h <= 0:
        return bad(f"{verb} needs positive W H")
    if None not in size:
        x, y = max(0, min(x, size[0] - 20)), max(0, min(y, size[1] - 20))
        w, h = min(w, size[0] - x), min(h, size[1] - y)
    args: dict = {"x": x, "y": y, "w": w, "h": h}
    tail = m.group(5)
    if verb == "picture":
        found = _SVG.match(tail)
        if not found:
            return bad(_NEEDS[verb])
        svg = clean_svg(found.group(1))
        if isinstance(svg, ValueError):
            return bad(str(svg))
        args["svg"] = svg
        tail = found.group(2)
    toks = draw.tokens(tail)
    if isinstance(toks, draw.Bad):
        return bad(toks.reason)
    words: list[str] = []
    opts: list[str] = []
    numbers: dict[str, int] = {}
    for t in toks:
        key, eq, value = t.partition("=")
        if draw._quoted(t):
            words.append(" ".join(draw.unquote(t).split())[:MAX_PART_CHARS])
        elif verb == "grid" and eq and key.lower() in ("count", "cols", "rows"):
            n = draw._number(value)
            if n is None or not 1 <= n <= MAX_COUNT:
                return bad(f"{key} must be 1-{MAX_COUNT}")
            numbers[key.lower()] = n
        elif (
            verb == "screen" and t.lower() in ("phone", "browser") or verb == "flow" and t.lower() in ("right", "down")
        ):
            args["kind"] = t.lower()
        else:
            opts.append(t)
    options = draw._options(verb, opts)
    if isinstance(options, draw.Bad):
        return bad(options.reason)
    if verb != "grid":
        words = [word for word in words if word]
    if verb == "grid":
        if "count" not in numbers and {"rows", "cols"} <= numbers.keys():
            numbers["count"] = numbers["rows"] * numbers["cols"]
        if not 1 <= numbers.get("count", 0) <= MAX_COUNT:
            return bad(f"grid needs count=1-{MAX_COUNT}")
        args["count"] = numbers["count"]
        if "cols" in numbers:
            args["cols"] = numbers["cols"]
        elif "rows" in numbers:
            args["cols"] = -(-numbers["count"] // numbers["rows"])
        if words:
            args["label"] = words[0][:40]
        if len(words) > 1:
            args["caption"] = words[1]
    elif verb in ("screen", "flow"):
        if not words or verb == "flow" and not any("->" in word or "→" in word for word in words):
            return bad(_NEEDS[verb])
        args.setdefault("kind", "phone" if verb == "screen" else "right")
        args["parts"] = words[:MAX_PARTS]
    args.update(options)
    cmd = command_cls(verb, args, raw, index)
    cmd.raw = format_line(cmd)
    if cmd.raw != raw:
        cmd.source = raw
    return cmd


def format_line(cmd) -> str:
    from .commands import quote

    a = cmd.args
    out = [cmd.verb, *(str(a[k]) for k in ("x", "y", "w", "h"))]
    out += [f"{k}={a[k]}" for k in ("count", "cols") if k in a]
    out += [a[k] for k in ("svg", "kind") if k in a]
    out += [quote(word) for word in a.get("parts", [a[k] for k in ("label", "caption") if k in a])]
    if "id" in a:
        out.append("@" + a["id"])
    out += [f"{k}={a[k]}" for k in ("color", "fill") if k in a]
    if a.get("keep"):
        out.append("keep")
    return " ".join(out)
