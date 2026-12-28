import itertools
import unittest
from datetime import date

from weekly_report.model import DRAWN_STEPS, FirstSession, Link
from weekly_report.periods import Period
from weekly_report.sankey import LINE, LONGEST_LINE, diagram

WEEK = Period(date(2027, 3, 22), date(2027, 3, 28))


def drawn(*links: Link):
    users = sum(link.users for link in links if link.column == 0)
    return diagram(FirstSession(WEEK, users, links))


def many_small(named: str = "Step {}"):
    names = [named.format(number) for number in range(8)]
    links = [Link(0, None, "Common", 400), Link(1, "Common", None, 400)]
    for name in names:
        links += [Link(0, None, name, 1), Link(1, name, None, 1)]
    return drawn(*links)


class DiagramTest(unittest.TestCase):
    def test_a_node_per_step_and_column_with_its_share_of_all_new_users(self):
        found = drawn(
            Link(0, None, "Look", 3),
            Link(0, None, None, 1),
            Link(1, "Look", "Save", 1),
            Link(1, "Look", None, 2),
            Link(2, "Save", None, 1),
        )
        self.assertEqual(
            [(node.column, node.name, node.percent) for node in found.nodes],
            [
                (0, "Open the app", "100%"),
                (1, "Look", "75%"),
                (1, "Left the app", "25%"),
                (2, "Save", "25%"),
                (2, "Left the app", "50%"),
                (3, "Left the app", "25%"),
            ],
        )
        self.assertEqual([node.left for node in found.nodes][-1], True)

    def test_ribbons_start_and_end_on_their_nodes_and_fill_them(self):
        found = drawn(
            Link(0, None, "Look", 2), Link(0, None, "Save", 2), Link(1, "Look", None, 2)
        )
        start, look, save, _ = found.nodes
        first, second = found.ribbons[:2]
        self.assertEqual((first.top, first.end_top), (start.y, look.y))
        self.assertEqual((second.top, second.end_top), (start.y + look.height, save.y))
        self.assertAlmostEqual(start.height, look.height + save.height)
        self.assertIn(f"M{first.start:g},{first.top:g}C", first.path)

    def test_labels_of_many_small_nodes_do_not_overlap(self):
        for found in (many_small(), many_small("A much longer step name {}")):
            for column in (0, 1, 2):
                spans = sorted(
                    (node.label_y, node.label_y + LINE * (len(node.lines) - 1))
                    for node in found.nodes
                    if node.column == column
                )
                for above, below in itertools.pairwise(spans):
                    self.assertGreaterEqual(below[0] - above[1], LINE)

    def test_everything_lies_inside_the_drawing(self):
        found = many_small("A much longer step name {}")
        for node in found.nodes:
            self.assertLess(node.y + node.height, found.height)
            self.assertLess(node.label_y + LINE * (len(node.lines) - 1), found.height)
            self.assertGreater(node.label_y - LINE, 0)
            self.assertLess(node.x, found.width)

    def test_a_longer_name_takes_two_lines_that_fit_between_the_columns(self):
        name = "Settings and import"
        node = drawn(Link(0, None, name, 1)).nodes[1]
        self.assertEqual(node.lines, ("Settings and", "import"))
        self.assertEqual(node.name, name)

    def test_a_name_too_long_for_two_lines_is_cut_and_whole_in_the_tooltip(self):
        name = "Compare every saved route with last month"
        node = drawn(Link(0, None, name, 1)).nodes[1]
        self.assertEqual(len(node.lines), 2)
        self.assertTrue(node.lines[-1].endswith("\u2026"))
        for line in node.lines:
            self.assertLessEqual(len(line), LONGEST_LINE)
        self.assertIn(name, node.title)

    def test_one_user_is_not_users(self):
        found = drawn(Link(0, None, "Save: all", 1))
        self.assertEqual(found.nodes[1].title, "Save: all: 1 user")
        self.assertEqual(found.ribbons[0].title, "Open the app to Save: all: 1 user")

    def test_a_column_head_for_each_drawn_step(self):
        heads = [head for _, head in drawn(Link(0, None, None, 1)).heads]
        self.assertEqual(
            heads, ["Start", "1st step", "2nd step", "3rd step", "4th step"]
        )
        self.assertEqual(len(heads), DRAWN_STEPS + 1)


if __name__ == "__main__":
    unittest.main()
