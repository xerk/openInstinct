import unittest

from calc import power


class TestPower(unittest.TestCase):
    def test_power(self):
        self.assertEqual(power(2, 10), 1024)

    def test_zero_exponent(self):
        self.assertEqual(power(7, 0), 1)


if __name__ == "__main__":
    unittest.main()
