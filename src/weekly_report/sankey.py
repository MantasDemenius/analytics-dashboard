"""Lays out the first session flow as the shapes of an SVG drawing."""

from dataclasses import dataclass

from weekly_report.formatting import whole_percent
from weekly_report.model import FirstSession

START = "Open the app"
LEFT = "Left the app"
HEADS = ("Start", "1st step", "2nd step", "3rd step", "4th step")
WIDTH = 1060
COLUMN = 212
BAR = 12
GAP = 24
TOP = 34
FULL_HEIGHT = 345
LABEL_SIZE = 14
LONGEST_LABEL = 20
SMALLEST_BAR = 2


@dataclass(frozen=True)
class Node:
    column: int
    label: str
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
        return self.y + max(self.height / 2, 4) + LABEL_SIZE / 3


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
    height: float
    heads: tuple[tuple[float, str], ...]
    nodes: tuple[Node, ...]
    ribbons: tuple[Ribbon, ...]


def shortened(name: str) -> str:
    if len(name) <= LONGEST_LABEL:
        return name
    return name[: LONGEST_LABEL - 1].rstrip() + "…"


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
    bottoms: dict[int, float] = {}
    for key in sorted(sizes, key=rank):
        column, name = key
        left = column > 0 and name is None
        whole = START if column == 0 else LEFT if left else name
        users = sizes[key]
        y = bottoms[column] + GAP if column in bottoms else TOP
        nodes[key] = Node(
            column,
            shortened(whole),
            f"{whole}: {users} users",
            whole_percent(users / session.users * 100),
            left,
            x_of(column),
            y,
            users * unit,
        )
        bottoms[column] = y + users * unit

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
                f"{source.title.rsplit(':', 1)[0]} to "
                f"{target.title.rsplit(':', 1)[0]}: {link.users} users",
            )
        )
        out[link.column, link.source] += height
        into[link.column + 1, link.target] += height

    return Diagram(
        WIDTH,
        max(bottoms.values()) + LABEL_SIZE,
        tuple((x_of(column), head) for column, head in enumerate(HEADS)),
        tuple(nodes.values()),
        tuple(ribbons),
    )
