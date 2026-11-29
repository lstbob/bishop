import io
import unittest
from unittest import mock

from bishop import banner


class _Tty(io.StringIO):
    def isatty(self):
        return True


class BannerTest(unittest.TestCase):
    def test_logo_has_14_rows_of_half_blocks(self):
        rows = banner.logo().splitlines()
        self.assertEqual(14, len(rows))
        self.assertIn("▀", rows[5])

    def test_no_logo_when_output_is_not_a_terminal(self):
        out = io.StringIO()
        self.assertFalse(banner.print_logo(out))
        self.assertEqual("", out.getvalue())

    def test_no_logo_when_no_color_is_set(self):
        out = _Tty()
        with mock.patch.dict("os.environ", {"NO_COLOR": "1"}):
            self.assertFalse(banner.print_logo(out))
        self.assertEqual("", out.getvalue())

    def test_logo_on_a_terminal(self):
        out = _Tty()
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertTrue(banner.print_logo(out))
        self.assertEqual(banner.logo(), out.getvalue())


if __name__ == "__main__":
    unittest.main()
