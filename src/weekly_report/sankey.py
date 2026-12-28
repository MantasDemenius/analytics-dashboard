"""Lays out the first session flow as the shapes of an SVG drawing."""

import textwrap
from dataclasses import dataclass

from weekly_report.formatting import whole_percent
from weekly_report.model import DRAWN_STEPS, FirstSession

START = "Open the app"
LEFT = "Left the app"
ORDINALS = {1: "1st", 2: "2nd", 3: "3rd"}
HEADS = (
    "Start",
    *(f"{ORDINALS.get(n, f'{n}th')} step" for n in range(1, DRAWN_STEPS + 1)),
)
WIDTH = 1060
COLUMN = 212
BAR = 12
GAP = 24
TOP = 34
FULL_HEIGHT = 345
LABEL_SIZE = 14
LINE = 22
LONGEST_LINE = 14
MOST_LINES = 2
SMALLEST_BAR = 2


@dataclass(frozen=True)
class Node:
    column: int
    name: str
    lines: tuple[str, ...]
    title: str
    percent: str
    left: bool
    x: float
    y: float
    height: float

    @property
    def bar_height(self) -> float:
        return max(self.height, SMALLEST_BAR)

    @property
    def label_x(self) -> float:
        return self.x + BAR + 6

    @property
    def label_y(self) -> float:
        """The first line's baseline; the lines are centred on the node."""
        middle = self.y + max(self.height / 2, 4)
        return middle - LINE * (len(self.lines) - 1) / 2 + LABEL_SIZE / 3


@dataclass(frozen=True)
class Ribbon:
    """One link, from `start`, `top` to `end`, `end_top`, `height` thick."""

    start: float
    top: float
    end: float
    end_top: float
    height: float
    left: bool
    title: str

    @property
    def path(self) -> str:
        middle = (self.start + self.end) / 2
        bottom, end_bottom = self.top + self.height, self.end_top + self.height
        return (
            f"M{self.start:g},{self.top:g}"
            f"C{middle:g},{self.top:g} {middle:g},{self.end_top:g} "
            f"{self.end:g},{self.end_top:g}"
            f"V{end_bottom:g}"
            f"C{middle:g},{end_bottom:g} {middle:g},{bottom:g} {self.start:g},{bottom:g}Z"
        )


@dataclass(frozen=True)
class Diagram:
    width: int
    line: int
    height: float
    heads: tuple[tuple[float, str], ...]
    nodes: tuple[Node, ...]
    ribbons: tuple[Ribbon, ...]


def wrapped(name: str) -> tuple[str, ...]:
    """`name` in at most `MOST_LINES` lines of `LONGEST_LINE` characters, cut with an ellipsis
    when it does not fit."""
    lines = textwrap.wrap(
        name,
        LONGEST_LINE,
        max_lines=MOST_LINES,
        placeholder="\u2026",
        break_long_words=True,
    )
    return tuple(lines)


def counted(users: int) -> str:
    return f"{users} {'user' if users == 1 else 'users'}"


def x_of(column: int) -> int:
    return 4 + column * COLUMN


def diagram(session: FirstSession) -> Diagram:
    """Nodes are sized by their users, the most first in each column and leaving last; every
    percent is of all the session's users."""
    sizes: dict[tuple[int, str | None], int] = {(0, None): session.users}
    for link in session.links:
        key = link.column + 1, link.target
        sizes[key] = sizes.get(key, 0) + link.users

    def rank(key: tuple[int, str | None]) -> tuple:
        column, name = key
        return column, name is None, -sizes[key], name or ""

    unit = FULL_HEIGHT / session.users
    nodes: dict[tuple[int, str | None], Node] = {}
    above: dict[int, Node] = {}
    for key in sorted(sizes, key=rank):
        column, name = key
        left = column > 0 and name is None
        whole = START if column == 0 else LEFT if left else name
        users = sizes[key]
        lines = wrapped(whole)
        height = users * unit
        y = TOP
        if previous := above.get(column):
            apart = LINE * (len(previous.lines) + len(lines)) / 2 + 2
            middle = previous.y + max(previous.height / 2, 4)
            y = max(
                previous.y + previous.height + GAP,
                middle + apart - max(height / 2, 4),
            )
        nodes[key] = above[column] = Node(
            column,
            whole,
            lines,
            f"{whole}: {counted(users)}",
            whole_percent(users / session.users * 100),
            left,
            x_of(column),
            y,
            height,
        )

    out = {key: node.y for key, node in nodes.items()}
    into = dict(out)
    ribbons = []
    for link in sorted(
        session.links,
        key=lambda link: (
            rank((link.column, link.source)),
            rank((link.column + 1, link.target)),
        ),
    ):
        source = nodes[link.column, link.source]
        target = nodes[link.column + 1, link.target]
        height = link.users * unit
        ribbons.append(
            Ribbon(
                source.x + BAR,
                out[link.column, link.source],
                target.x,
                into[link.column + 1, link.target],
                height,
                target.left,
                f"{source.name} to {target.name}: {counted(link.users)}",
            )
        )
        out[link.column, link.source] += height
        into[link.column + 1, link.target] += height

    return Diagram(
        WIDTH,
        LINE,
        max(
            max(node.y + node.height, node.label_y + LINE * (len(node.lines) - 1))
            for node in above.values()
        )
        + LABEL_SIZE,
        tuple((x_of(column), head) for column, head in enumerate(HEADS)),
        tuple(nodes.values()),
        tuple(ribbons),
    )
