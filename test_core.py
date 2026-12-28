import unittest, core

class Test(unittest.TestCase):
    def setUp(self):
        self.db = core.connect(":memory:"); core.demo(self.db)
    def row(self, dep, y, m, i=0):
        return core.timesheet(self.db, dep, y, m)[1][i]
    def test_holiday_and_vacation(self):
        r = self.row(1, 2027, 1)
        self.assertEqual(r["cells"][0], ("В", 0))
        self.assertEqual(r["cells"][10], ("ОТ", 0))
        self.assertEqual((r["days"], r["minutes"]), (15, 15 * 480))
    def test_overtime(self):
        self.assertEqual(self.row(1, 2027, 1, 1)["cells"][19], ("С", 600))
    def test_day_over_midnight_and_year(self):
        c = self.row(2, 2027, 1)["cells"]   # смены 30.12, 03.01, 07.01
        self.assertEqual([m for _, m in c[:4]], [0, 0, 960, 480])
    def test_night(self):
        self.assertEqual(self.row(2, 2027, 1)["night"], 8 * 480 - 360)  # хвост смены 31.01 уходит в февраль
    def test_no_free_rate(self):
        with self.assertRaises(ValueError):
            core.assign(self.db, 2, 2, 600, "2027-01-01")
    def test_overlap(self):
        with self.assertRaises(ValueError):
            core.add_deviation(self.db, 1, "Б", "2027-01-15", "2027-01-18")
    def test_dismissal(self):
        self.db.execute("UPDATE assignments SET date_to='2027-01-20' WHERE id=1")
        c = self.row(1, 2027, 1)["cells"]
        self.assertEqual((c[18][0], c[19][0]), ("Я", ""))
    def test_delete_and_audit(self):
        core.delete_deviation(self.db, 1)
        self.assertEqual(self.row(1, 2027, 1)["days"], 20)
        last = self.db.execute("SELECT action FROM audit_log ORDER BY id DESC").fetchone()
        self.assertEqual(last[0], "удалено отклонение")
    def test_departments(self):
        self.assertEqual(self.db.execute("SELECT count(*) FROM departments").fetchone()[0], 8)

if __name__ == "__main__":
    unittest.main()
