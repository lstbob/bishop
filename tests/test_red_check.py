import unittest

from bishop.stages.red_check import _first_error


class FirstErrorTest(unittest.TestCase):
    def test_error_line(self):
        tail = "build start\nMSBUILD : error MSB1003: Specify a project or solution file.\ndone"
        self.assertEqual(_first_error(tail), "MSBUILD : error MSB1003: Specify a project or solution file.")

    def test_last_line_without_error(self):
        self.assertEqual(_first_error("a\nb\n\n"), "b")

    def test_empty(self):
        self.assertEqual(_first_error(""), "no output")


if __name__ == "__main__":
    unittest.main()
