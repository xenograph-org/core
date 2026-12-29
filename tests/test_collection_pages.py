"""The names of magazine issues and page ranges on the pages inside a collection (site/collection_pages.py)."""
import importlib.util
import os
import unittest

HERE = os.path.join(os.path.dirname(__file__), "..", "src", "xenograph_library", "site", "collection_pages.py")
spec = importlib.util.spec_from_file_location("collection_pages", HERE)
CP = importlib.util.module_from_spec(spec)
spec.loader.exec_module(CP)


class Issues(unittest.TestCase):
    def test_issue_names(self):
        for text, want in (("Flying Saucer Review vol. 17 no. 2 (March/April 1971)", ("17", "2", "March/April 1971")),
                           ("Flying Saucer Review vol. 21 nos. 3 and 4 (November 1975, double issue)", ("21", "3 and 4", "November 1975, double issue")),
                           ("Two Classic Sightings (Flying Saucer Review vol. 9 no. 3, May/June 1963)", ("9", "3", "May/June 1963"))):
            m = CP.ISSUE.search(text)
            self.assertEqual((m.group(1), m.group(2), m.group(3) or m.group(4)), want)
        self.assertIsNone(CP.ISSUE.search("Flying Saucer Review Case Histories, Supplement 9 (February 1972)"))

    def test_pages(self):
        for value, want in ((13, "page 13"), ("4-9", "pages 4-9"), ("2-3, 27", "pages 2-3, 27"), (None, ""),
                            ("98 PDF pages; printed page = PDF page minus 1", ""), ("running pp. 301-600", "")):
            self.assertEqual(CP.pages_text(value), want)


if __name__ == "__main__":
    unittest.main()
