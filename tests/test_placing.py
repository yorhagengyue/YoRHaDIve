"""Where a box of words goes: next to what it is about, on the side that hides the least."""
import unittest

import numpy as np

from spacedive.targets import Element, about
from spacedive.ui import placing
from spacedive.ui.placing import Seen, choose

SCREEN = (0, 0, 1600, 1000)
SIZE = (360, 90)
SIZES = [(*SIZE, 0.0)]


def page(*full, screen=SCREEN):
    """A screen that is empty but for these places, which are full of words. Gives what `look` gives."""
    px = np.full((screen[3], screen[2], 4), 250, np.uint8)
    for l, t, r, b in full:
        px[t:b:4, l:r:3] = 20
    return lambda r: Seen(px[int(r[1]):int(r[3]), int(r[0]):int(r[2])], r[0], r[1])


def box(s):
    return s.x, s.y, s.x + SIZE[0], s.y + SIZE[1]


def meet(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


class Looking(unittest.TestCase):
    def test_it_looks_at_the_place_itself_whatever_a_point_is(self):
        """On Windows controls count in pixels, on a Mac in points; the picture is in pixels on both, two to a point on a fine screen."""
        from unittest.mock import MagicMock, patch

        from spacedive import app as A
        for ratio, per_point, left in ((1.5, 1.5, 0), (2.0, 1.0, 0), (1.0, 1.0, 0), (2.0, 2.0, 1000), (2.0, 1.0, 1000)):
            with self.subTest(ratio=ratio, per_point=per_point, left=left):
                scr = MagicMock(devicePixelRatio=lambda r=ratio: r)
                scr.geometry.return_value = MagicMock(x=lambda v=left: v, y=lambda: 0)
                asked = []
                grab = lambda x, y, w, h: (asked.append((x, y, w, h)), np.zeros((h, w, 4), np.uint8))[1]  # noqa: E731
                it = MagicMock()
                it._physical = lambda x, y: A.App._physical(it, x, y)
                with patch.object(A, "QGuiApplication", MagicMock(screenAt=lambda p: scr)), patch.object(A.desk, "per_point", lambda s: per_point), \
                        patch.object(A.glass, "grab", grab), patch.object(placing.time, "sleep"):
                    seen = A.App._look(it, (left + 100, 40, left + 500, 240))
                it.broke.assert_not_called()
                x0 = left + 100 * ratio if per_point == ratio else (left + 100) * ratio          # where the next screen begins is told in points on a Mac as well
                self.assertEqual((asked[0][0], asked[0][1], asked[0][2], sum(a[3] for a in asked)), (x0, 40 * ratio, 400 * ratio, 200 * ratio))
                self.assertEqual(seen((left + 100, 40, left + 500, 240)), 0)


class Again(unittest.TestCase):
    def test_on_a_mac_the_one_that_is_ending_is_not_taken_for_the_new_one(self):
        from unittest.mock import patch

        from spacedive import control
        for again, how in ((False, ["-W", "-g"]), (True, ["-n", "-g"])):
            with patch.object(control, "APP", "/Applications/spacedive.app"), patch.object(control.subprocess, "Popen") as started:
                control.launch(again) if again else control.launch()
            self.assertEqual(started.call_args.args[0], ["/usr/bin/open", *how, "/Applications/spacedive.app"])


class Placing(unittest.TestCase):
    def test_it_takes_the_side_where_nothing_is(self):
        field = (600, 500, 1000, 540)
        for full, side in (((), "below"), (((590, 550, 1010, 1000),), "above"), (((590, 0, 1010, 490), (590, 550, 1010, 1000)), "right"),
                           (((600, 0, 1600, 490), (600, 550, 1600, 1000), (1010, 480, 1600, 560)), "left")):
            s = choose(SIZES, SCREEN, field, look=page(*full))
            self.assertEqual(s.side, side, full)
            self.assertFalse(meet(box(s), field))
            self.assertFalse(any(meet(box(s), f) for f in full), (side, box(s)))
            tip = s.tip                                     # and its drop is at the thing
            self.assertTrue(field[0] - 8 <= tip[0] <= field[2] + 8 and field[1] - 8 <= tip[1] <= field[3] + 8, tip)

    def test_a_field_at_the_bottom_of_a_chat(self):
        """已输入…，还没发送 stood in the middle of the conversation."""
        chat, field = (500, 60, 1100, 890), (500, 900, 1100, 960)
        s = choose(SIZES, SCREEN, field, window=SCREEN, look=page(chat))
        self.assertIn(s.side, ("right", "left"))
        self.assertFalse(meet(box(s), chat) or meet(box(s), field))

    def test_words_about_nothing_belong_to_the_orb_unless_that_hides_something(self):
        home = (794, 10, 806, 150)
        self.assertEqual(choose(SIZES, SCREEN, home=home, look=page()).side, "below")
        game = (400, 100, 1200, 700)                        # a game in a window: beside it, and not in it
        s = choose(SIZES, SCREEN, home=home, window=game, look=page(game))
        self.assertFalse(meet(box(s), game), box(s))
        s = choose(SIZES, SCREEN, home=home, window=SCREEN, look=page(SCREEN))      # it fills the screen: where one knows it from
        self.assertEqual(s.side, "below")

    def test_a_whole_page_has_no_beside(self):
        s = choose(SIZES, SCREEN, thing=(100, 80, 1500, 960), home=(794, 10, 806, 70), look=page((100, 80, 1100, 960)))
        self.assertFalse(meet(box(s), (100, 80, 1100, 960)), box(s))

    def test_it_stays_on_the_screen_and_off_what_is_in_the_way(self):
        for thing in ((0, 0, 10, 10), (1590, 990, 1600, 1000), (0, 990, 10, 1000), (780, 0, 820, 1000), (0, 480, 1600, 520), (-300, 200, 4, 230)):
            b = box(choose(SIZES, SCREEN, thing, look=page()))
            self.assertTrue(b[0] >= 0 and b[1] >= 0 and b[2] <= 1600 and b[3] <= 1000, (thing, b))
            b = box(choose(SIZES, SCREEN, thing))
            self.assertTrue(b[0] >= 0 and b[1] >= 0 and b[2] <= 1600 and b[3] <= 1000, (thing, b))
        thing, other = (600, 400, 700, 430), (450, 440, 900, 560)
        self.assertFalse(meet(box(choose(SIZES, SCREEN, thing, keep=[(other, 1.5)], look=page())), other))

    def test_it_takes_the_shape_that_fits(self):
        """A margin of 260 beside a page: only the narrow one goes there."""
        sizes = [(500, 60, 0.0), (240, 130, 0.06), (760, 40, 0.09)]
        s = choose(sizes, SCREEN, thing=(300, 500, 1320, 540), look=page((0, 0, 1320, 490), (0, 550, 1320, 1000)))
        self.assertEqual((s.size, s.side), (1, "right"))

    def test_the_place_that_was_asked_for(self):
        for at, want in (((1, 0), (1232, 8)), ((0, 1), (8, 902)), ((0.5, 0.5), (620, 455))):
            s = choose(SIZES, SCREEN, thing=(300, 500, 1320, 540), look=page(SCREEN), at=at)
            self.assertEqual((s.x, s.y, s.side), (*want, ""))

    def test_how_much_there_is_to_see(self):
        look = page((100, 100, 700, 400))
        seen = look((0, 0, 1600, 1000))
        self.assertGreater(seen((150, 150, 500, 240)), 0.9)
        self.assertEqual(seen((800, 500, 1200, 600)), 0.0)
        big = np.repeat(np.repeat(np.full((500, 800, 4), 250, np.uint8), 2, 0), 2, 1)
        big[200:400:8, 200:900:6] = 0                       # the same on a screen with two dots to the pixel
        seen = Seen(big, 0, 0, 2.0)
        self.assertGreater(seen((110, 110, 400, 190)), 0.9)
        self.assertEqual(seen((500, 300, 700, 400)), 0.0)

    def test_a_copy_in_pieces_is_the_same_copy(self):
        px = np.random.default_rng(1).integers(0, 255, (1700, 2100, 4), np.uint8)
        got = placing.copied(lambda x, y, w, h: px[y:y + h, x:x + w], 10, 20, 2000, 1600)
        self.assertTrue(np.array_equal(got, px[20:1620, 10:2010]))


class About(unittest.TestCase):
    def test_what_they_quote(self):
        el = [Element(1, "text", "合计 4,608", (0, 0, 9, 9)), Element(2, "edit", "输入", (0, 0, 9, 9), value="检查log，并且我还在用", focused=True),
              Element(3, "item", "报告.docx", (0, 0, 9, 9)), Element(4, "item", "微信", (0, 0, 9, 9)), Element(5, "button", "微信", (0, 0, 9, 9))]
        for text, n in (("一共 4608 元", 1), ("已输入「检查log」，还没发送", 2), ("找到「报告.docx」了", 3), ("已打开「微信」", None), ("我不能自己闭麦", None), ("", None)):
            e = about(text, el)
            self.assertEqual(e and e.id, n, text)


if __name__ == "__main__":
    unittest.main()
