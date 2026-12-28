import itertools
import unittest
from datetime import date

from weekly_report.model import FirstSession, Link
from weekly_report.periods import Period
from weekly_report.sankey import LABEL_SIZE, diagram

WEEK = Period(date(2027, 3, 22), date(2027, 3, 28))


def drawn(*links: Link):
    users = sum(link.users for link in links if link.column == 0)
    return diagram(FirstSession(WEEK, users, links))


def many_small():
    names = [f"Step {number}" for number in range(8)]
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
            [(node.column, node.label, node.percent) for node in found.nodes],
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
        found = many_small()
        for column in (0, 1, 2):
            baselines = sorted(
                node.label_y for node in found.nodes if node.column == column
            )
            for above, below in itertools.pairwise(baselines):
                self.assertGreaterEqual(below - above, LABEL_SIZE + 4)

    def test_everything_lies_inside_the_drawing(self):
        found = many_small()
        for node in found.nodes:
            self.assertLess(node.y + node.height, found.height)
            self.assertLess(node.label_y, found.height)
            self.assertLess(node.x, found.width)

    def test_a_long_name_is_cut_in_the_label_and_whole_in_the_tooltip(self):
        name = "Compare every saved route with last month"
        node = drawn(Link(0, None, name, 1)).nodes[1]
        self.assertTrue(node.label.endswith("…"))
        self.assertLess(len(node.label), 25)
        self.assertIn(name, node.title)


if __name__ == "__main__":
    unittest.main()
