import copy
import os
import tempfile
import unittest

import campus_resource_management as app

START = copy.deepcopy(app.resources)


class Tests(unittest.TestCase):
    def setUp(self):
        app.DATA_FILE = None  # tests never touch a real data file
        app.resources[:] = copy.deepcopy(START)
        app.borrow_records.clear()

    def state(self):
        return copy.deepcopy((app.resources, app.borrow_records))

    def avail(self, rid):
        return app.find_resource(rid)["available"]

    def test_required_sequence(self):
        self.assertTrue(app.borrow("F001", "R001", 2)[0])
        self.assertEqual(self.avail("R001"), 8)
        self.assertTrue(app.borrow("F002", "R002", 3)[0])
        self.assertEqual(self.avail("R002"), 2)
        self.assertTrue(app.return_item("F001", "R001", 1)[0])
        self.assertEqual(self.avail("R001"), 9)
        self.assertFalse(app.borrow("F003", "R003", 4)[0])
        self.assertEqual(self.avail("R003"), 3)
        self.assertFalse(app.return_item("F002", "R002", 4)[0])
        self.assertEqual(self.avail("R002"), 2)
        self.assertEqual([r["name"] for r in app.search_by_name("LAPtop")], ["Laptop"])

    def test_rejections_do_not_change_state(self):
        app.borrow("F002", "R002", 3)
        before = self.state()
        bad_borrows = [("F999", "R001", 1), ("F001", "R999", 1), ("F001", "R001", 0),
                       ("F001", "R001", -2), ("F001", "R001", "abc"), ("F001", "R001", "2.5"),
                       ("F001", "R001", 11), ("F003", "R003", 4)]
        bad_returns = [("F002", "R002", 4), ("F001", "R002", 1), ("F002", "R001", 1),
                       ("F002", "R002", 0), ("F002", "R002", "x"), ("F404", "R002", 1)]
        for args in bad_borrows:
            self.assertFalse(app.borrow(*args)[0])
        for args in bad_returns:
            self.assertFalse(app.return_item(*args)[0])
        self.assertEqual(self.state(), before)

    def test_every_borrow_and_return_is_logged(self):
        app.borrow("F001", "R001", 1)
        app.borrow("F001", "R001", 2)
        self.assertTrue(app.return_item("F001", "R001", 2)[0])
        self.assertEqual([b["qty"] for b in app.borrow_records], [1, 2, -2])
        self.assertEqual(app.on_loan("R001", "F001"), 1)
        self.assertEqual(self.avail("R001"), 9)

    def test_add_resource_and_duplicates(self):
        self.assertTrue(app.add_resource("R004", "Mouse", "Accessories", "4")[0])
        self.assertEqual(self.avail("R004"), 4)
        before = self.state()
        self.assertFalse(app.add_resource("r004", "Other", "X", 1)[0])
        self.assertFalse(app.add_resource("R005", "", "X", 1)[0])
        self.assertFalse(app.add_resource("R005", "Thing", "X", 0)[0])
        self.assertEqual(self.state(), before)

    def test_search_and_filter(self):
        self.assertEqual([r["id"] for r in app.filter_by_category("accessories")], ["R002", "R003"])
        self.assertEqual(app.search_by_name(""), [])
        self.assertEqual(app.search_by_name("zzz"), [])

    def test_quantity_parsing(self):
        self.assertEqual(app.parse_quantity("3"), 3)
        for bad in ["", " ", "0", "-1", "1.5", "abc", None, 2.0, True]:
            self.assertIsNone(app.parse_quantity(bad))

    def test_report_numbers_and_ties(self):
        app.borrow("F001", "R001", 2)
        app.borrow("F002", "R002", 2)
        self.assertEqual(sum(r["total"] for r in app.resources), 18)
        self.assertEqual(sum(r["available"] for r in app.resources), 14)
        self.assertEqual(sum(app.on_loan(r["id"]) for r in app.resources), 4)
        self.assertEqual(app.on_loan("R001"), app.on_loan("R002"))  # tie for most borrowed

    def test_save_and_load(self):
        with tempfile.TemporaryDirectory() as folder:
            app.DATA_FILE = os.path.join(folder, "data.json")
            app.borrow("F001", "R001", 2)
            saved = self.state()
            app.resources[:] = copy.deepcopy(START)
            app.borrow_records.clear()
            app.load()
            self.assertEqual(self.state(), saved)
            self.assertEqual(app.on_loan("R001", "F001"), 2)         # remembered after "restart"
            self.assertFalse(app.return_item("F001", "R001", 3)[0])  # cannot return more than borrowed
            self.assertTrue(app.return_item("F001", "R001", 2)[0])   # can return what was borrowed
            self.assertEqual(self.avail("R001"), 10)


if __name__ == "__main__":
    unittest.main()
