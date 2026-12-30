"""Whole drawings on the whiteboard (board_draw.py) and the board's limits."""

import asyncio
import re

import pytest

from freefall import draw
from freefall.brain.board_prompt import BOARD_PROMPT
from freefall.brain.loop import BOARD_BUDGET
from freefall.commands import NORM1000, Command, Rejected, parse_all, parse_line
from freefall.providers.chatgpt import split_lines

from brain_host import as_brain_host
from test_guide import guide_brain

SVG = '<svg viewBox="0 0 10 10"><circle cx="5" cy="5" r="4" fill="#ff0000"/></svg>'


def one(line, w=1200, h=800):
    return parse_line(line, width=w, height=h)


@pytest.mark.parametrize(
    "line, wire",
    [
        ('grid 50 50 900 500 count=200 "$20" fill=lightblue @m', 'grid 50 50 900 500 count=200 "$20" @m fill=blue'),
        ('grid 9 9 90 50 count=2 "" "Two" @m', 'grid 9 9 90 50 count=2 "" "Two" @m'),
        ("grid 50 50 900 500 rows=10 cols=20", "grid 50 50 900 500 count=200 cols=20"),
        ('grid 1000 700 900 500 count=7 "{n}"', 'grid 1000 700 200 100 count=7 "{n}"'),
        ('screen 10 10 300 600 "Hi" "button: Go" @s', 'screen 10 10 300 600 phone "Hi" "button: Go" @s'),
        ('flow 10 10 900 300 down "A -> B: yes"', 'flow 10 10 900 300 down "A -> B: yes"'),
        ('box 10 10 90 30 "a" fill=#FFEEAA', 'box 10 10 90 30 "a" fill=#ffeeaa'),
        ('text 10 10 "Total" size=28', 'text 10 10 "Total" size=28'),
    ],
)
def test_the_client_gets_one_checked_line(line, wire):
    cmd = one(line)
    assert isinstance(cmd, Command) and cmd.raw == wire
    assert one(cmd.raw).raw == wire


@pytest.mark.parametrize(
    "line",
    [
        'grid 50 50 900 500 "$20"',
        "grid 50 50 900 500 count=5000",
        "grid 50 50 900 500 rows=100 cols=100",
        'flow 10 10 900 300 "A and B"',
        "screen 10 10 300 600 phone",
        "picture 10 10 300 300 a cat",
        'picture 10 10 300 300 <svg viewBox="0 0 9 9"><circle r="3"></svg>',
        'picture 10 10 300 300 <svg viewBox="0 0 9 9"></svg>',
        "picture 10 10 300 300 <svg><rect width='3' height='3'/></svg>",
        'picture 1 1 300 300 <!DOCTYPE svg [<!ENTITY a "b">]><svg viewBox="0 0 9 9"><text>&a;</text></svg>',
    ],
)
def test_a_line_the_board_cannot_draw_is_rejected(line):
    assert isinstance(one(line), Rejected)


@pytest.mark.parametrize("line", ["Screen the calls first", "grid lines help", "flow is important"])
def test_prose_is_not_a_drawing(line):
    assert one(line) is None


def test_a_picture_keeps_only_drawing_elements():
    cmd = one(
        'picture 10 10 300 300 <svg viewBox="0 0 9 9" onload="x()"><script>x()</script><image href="http://a/b"/>'
        "<foreignObject><p>hi</p></foreignObject><style>*{fill:url(http://a)}</style>"
        '<rect width="3" height="3" fill="url(http://a/b)" onclick="x()"/>'
        '<circle r="2" fill="url(#g)"/></svg> @cat'
    )
    svg = cmd.args["svg"]
    assert not re.search(r"script|image|foreignObject|style|onload|onclick|http://a", svg)
    assert "<rect" in svg and 'fill="url(#g)"' in svg and 'xmlns="http://www.w3.org/2000/svg"' in svg
    assert cmd.args["id"] == "cat"


def test_a_picture_may_span_lines_and_the_next_line_still_runs():
    reply = "picture 10 10 300 300 " + SVG.replace("><", ">\n<") + ' @cat\ntext 10 400 "Cat"\n'
    pic, caption = parse_all(reply, width=1200, height=800)
    assert pic.verb == "picture" and pic.args["id"] == "cat" and caption.verb == "text"


def test_a_spaced_closing_tag_ends_the_picture():
    pic, box = parse_all(f"picture 10 10 300 300 {SVG[:-1]} >\nbox 1 1 5 5\n", width=1200, height=800)
    assert pic.verb == "picture" and box.verb == "box"


def test_mixed_namespaces_are_declared_once():
    svg = one(
        'picture 1 1 300 300 <svg viewBox="0 0 9 9" xmlns:x="http://www.w3.org/2000/svg">'
        '<x:rect width="3" height="3"/></svg>'
    ).args["svg"]
    assert svg.count("xmlns") == 1 and "<rect" in svg


def test_an_unfinished_picture_is_rejected():
    (p,) = parse_all('picture 10 10 300 300 <svg viewBox="0 0 9 9">\n<circle', width=1200, height=800)
    assert isinstance(p, Rejected)


def test_a_grid_reply_scales_to_the_frame():
    (cmd,) = parse_all('grid 100 100 500 500 count=20 "x"', width=2000, height=800, space=NORM1000)
    assert [cmd.args[k] for k in "xywh"] == [200, 80, 1000, 400] and cmd.args["count"] == 20


def test_two_hundred_single_boxes_pass_the_board_limits():
    b = draw.DrawBudget(**BOARD_BUDGET)
    b.new_turn()
    refused = [b.check(one(f"box {i} 10 20 20 @b{i} keep"), 0.0) for i in range(200)]
    assert refused == [None] * 200


def test_the_chatgpt_tool_passes_a_long_picture_whole():
    line = "picture 10 10 300 300 " + SVG.replace("/></svg>", "/>" + '<path d="M1 1 L2 2"/>' * 500 + "</svg>")
    assert split_lines({"lines": [line]}) == [line]


def test_every_example_in_the_board_prompt_is_a_valid_line():
    block = BOARD_PROMPT.split("Examples:\n")[1].split("\nHow to work")[0]
    lines = [line for line in block.splitlines() if line and not line.startswith("User asks")]
    assert len(lines) == 4
    for line in lines:
        assert isinstance(one(line), Command), line


@pytest.fixture
def mac(monkeypatch):
    as_brain_host(monkeypatch, "macos")


def board_brain(script):
    brain, rec = guide_brain(script)
    brain.cfg.board = True
    return brain, rec


def test_a_bad_line_does_not_stop_the_rest_and_the_model_finishes_the_drawing(mac):
    brain, rec = board_brain(["box 1 1 5 5 @a\nbox 1 1 0 5 @b\nbox 9 9 5 5 @c\n", "box 1 1 6 5 @b\n"])
    result = asyncio.run(brain.run("three boxes"))
    assert rec.seen == ["box 1 1 5 5 @a", "box 9 9 5 5 @c", "box 1 1 6 5 @b"]
    assert result.status == "done" and result.turns == 2 and not brain.unfinished
    assert "positive W H" in brain.provider.calls[1]["messages"][1].content


def test_a_model_that_keeps_failing_stops_and_the_drawing_is_known_to_be_unfinished(mac):
    brain, _ = board_brain(["box 1 1 5 5 @a\nbox 1 1 0 5 @b\n"] * 5)
    result = asyncio.run(brain.run("two boxes"))
    assert result.turns == 3 and brain.unfinished


def test_a_whole_drawing_is_one_turn(mac):
    brain, _ = board_brain("grid 1 1 50 40 count=200 @m\n")
    assert asyncio.run(brain.run("200 boxes")).turns == 1
