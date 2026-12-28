"""Расчёт табеля и работа с базой SQLite (без интерфейса)."""
import sqlite3, calendar
from datetime import date, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS departments(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS schedules(id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE,
  pattern TEXT NOT NULL, anchor TEXT NOT NULL, start_min INTEGER NOT NULL CHECK(start_min BETWEEN 0 AND 1439),
  work_min INTEGER NOT NULL CHECK(work_min BETWEEN 1 AND 1440), holidays INTEGER NOT NULL CHECK(holidays IN(0,1)));
CREATE TABLE IF NOT EXISTS units(id INTEGER PRIMARY KEY, department_id INTEGER NOT NULL REFERENCES departments(id),
  position TEXT NOT NULL, schedule_id INTEGER NOT NULL REFERENCES schedules(id),
  rates_milli INTEGER NOT NULL CHECK(rates_milli>0));
CREATE TABLE IF NOT EXISTS employees(id INTEGER PRIMARY KEY, number TEXT NOT NULL UNIQUE, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, employee_id INTEGER NOT NULL REFERENCES employees(id),
  unit_id INTEGER NOT NULL REFERENCES units(id), rate_milli INTEGER NOT NULL CHECK(rate_milli>0),
  date_from TEXT NOT NULL, date_to TEXT, CHECK(date_to IS NULL OR date_to>date_from));
CREATE TABLE IF NOT EXISTS holidays(day TEXT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS deviations(id INTEGER PRIMARY KEY, assignment_id INTEGER NOT NULL REFERENCES assignments(id),
  code TEXT NOT NULL CHECK(code IN('ОТ','Б','К','ДО','ПР','С')), date_from TEXT NOT NULL,
  date_to TEXT NOT NULL, minutes INTEGER NOT NULL DEFAULT 0 CHECK(minutes BETWEEN 0 AND 720),
  CHECK(date_to>=date_from));
CREATE TABLE IF NOT EXISTS audit_log(id INTEGER PRIMARY KEY, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  action TEXT NOT NULL, details TEXT NOT NULL);
"""

def connect(path="kadry.db"):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript(SCHEMA)
    return db

def log(db, action, *details):
    """Запись в журнал внутри той же транзакции, что и само изменение."""
    db.execute("INSERT INTO audit_log(action,details) VALUES(?,?)", (action, " ".join(map(str, details))))

def add_employee(db, number, name):
    if not number.strip() or not name.strip():
        raise ValueError("Заполните номер и ФИО")
    with db:
        db.execute("INSERT INTO employees(number,name) VALUES(?,?)", (number.strip(), name.strip()))
        log(db, "добавлен сотрудник", number)

def delete_deviation(db, deviation_id):
    with db:
        if not db.execute("DELETE FROM deviations WHERE id=?", (deviation_id,)).rowcount:
            raise ValueError("Отклонение не найдено")
        log(db, "удалено отклонение", deviation_id)

def assign(db, employee_id, unit_id, rate, date_from, date_to=None):
    """Назначение с контролем свободных ставок; date_to не входит в период."""
    end = date_to or "9999-12-31"
    date.fromisoformat(date_from); date.fromisoformat(end)
    with db:
        db.execute("BEGIN IMMEDIATE")
        limit = db.execute("SELECT rates_milli FROM units WHERE id=?", (unit_id,)).fetchone()[0]
        rows = db.execute("SELECT * FROM assignments WHERE unit_id=? AND date_from<? "
                          "AND coalesce(date_to,'9999-12-31')>?", (unit_id, end, date_from)).fetchall()
        # занятость меняется только в даты начала периодов
        for d in [date_from] + [r["date_from"] for r in rows if r["date_from"] > date_from]:
            busy = sum(r["rate_milli"] for r in rows if r["date_from"] <= d < (r["date_to"] or "9999-12-31"))
            if busy + rate > limit:
                raise ValueError(f"Нет свободных ставок на {d}")
        db.execute("INSERT INTO assignments(employee_id,unit_id,rate_milli,date_from,date_to) VALUES(?,?,?,?,?)",
                   (employee_id, unit_id, rate, date_from, date_to))
        log(db, "назначение", employee_id, unit_id, rate, date_from)

def add_deviation(db, assignment_id, code, first, last, minutes=0):
    date.fromisoformat(first); date.fromisoformat(last)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM deviations WHERE assignment_id=? AND date_from<=? AND date_to>=?",
                      (assignment_id, last, first)).fetchone():
            raise ValueError("Отклонения пересекаются")
        db.execute("INSERT INTO deviations(assignment_id,code,date_from,date_to,minutes) VALUES(?,?,?,?,?)",
                   (assignment_id, code, first, last, minutes))
        log(db, "отклонение", assignment_id, code, first, last)

def shift(d, s, hol):
    """Минуты смены, начавшейся в дату d: (до полуночи, после), ночные так же."""
    i = (d - date.fromisoformat(s["anchor"])).days % len(s["pattern"])
    if s["pattern"][i] != "1" or (s["holidays"] and d.isoformat() in hol):
        return (0, 0), (0, 0)
    a, b = s["start_min"], s["start_min"] + s["work_min"]
    def cut(x, y): return max(0, min(b, y) - max(a, x))
    work = (cut(0, 1440), cut(1440, 2880))
    night = (cut(0, 360) + cut(1320, 1440), cut(1440, 1800) + cut(2760, 2880))
    return work, night

def timesheet(db, department_id, year, month):
    hol = {r["day"] for r in db.execute("SELECT day FROM holidays")}
    days = [date(year, month, n) for n in range(1, calendar.monthrange(year, month)[1] + 1)]
    result = []
    for a in db.execute("""SELECT a.*, e.name, e.number, u.position, s.pattern, s.anchor, s.start_min,
            s.work_min, s.holidays FROM assignments a JOIN employees e ON e.id=a.employee_id
            JOIN units u ON u.id=a.unit_id JOIN schedules s ON s.id=u.schedule_id
            WHERE u.department_id=? ORDER BY e.name, a.date_from""", (department_id,)).fetchall():
        devs = db.execute("SELECT * FROM deviations WHERE assignment_id=?", (a["id"],)).fetchall()
        inside = lambda d: a["date_from"] <= d.isoformat() < (a["date_to"] or "9999-12-31")
        cells, total, night, worked = [], 0, 0, 0
        for d in days:
            if not inside(d):
                cells.append(("", 0)); continue
            prev = d - timedelta(1)
            w, n = shift(d, a, hol)
            minutes, nm = w[0], n[0]
            if inside(prev):
                pw, pn = shift(prev, a, hol)
                minutes, nm = minutes + pw[1], nm + pn[1]
            dev = next((x for x in devs if x["date_from"] <= d.isoformat() <= x["date_to"]), None)
            code = "Я" if minutes else "В"
            if dev and dev["code"] == "С":
                code, minutes = "С", minutes + dev["minutes"]
            elif dev:
                code, minutes, nm = dev["code"], 0, 0
            cells.append((code, minutes)); total += minutes; night += nm; worked += bool(minutes)
        if any(c for c, _ in cells):
            result.append(dict(name=a["name"], number=a["number"], position=a["position"],
                rate=a["rate_milli"] / 1000, cells=cells, days=worked, minutes=total, night=night))
    return days, result

KAFEDRY = ['информационных технологий', 'интегрированных компьютерных технологий и систем', 'индустриальных технологий и машиноведения', 'электроэнергетики и электротехники', 'высшей и прикладной математики и информатики', 'фундаментальной физики, электроники и систем связи']

def demo(db):
    """Вымышленные демонстрационные данные."""
    if db.execute("SELECT 1 FROM departments").fetchone():
        return
    with db:
        db.executemany("INSERT INTO departments VALUES(?,?)", [(1, "Кафедра программного обеспечения вычислительной техники"), (2, "Служба охраны")]
                       + [(i, "Кафедра " + n) for i, n in enumerate(KAFEDRY, 3)])
        db.executemany("INSERT INTO schedules VALUES(?,?,?,?,?,?,?)", [
            (1, "Пятидневка", "1111100", "2026-01-05", 510, 480, 1),
            (2, "Сутки через трое", "1000", "2026-12-30", 480, 1440, 0)])
        db.executemany("INSERT INTO units VALUES(?,?,?,?,?)", [(1, 1, "Преподаватель", 1, 2000),
            (2, 1, "Лаборант", 1, 1000), (3, 2, "Сторож", 2, 4000)])
        db.executemany("INSERT INTO employees VALUES(?,?,?)", [(1, "001", "Иванов И. И."),
            (2, "002", "Петрова А. С."), (3, "003", "Сидоров П. П.")])
        for i in range(3, 9):
            db.execute("INSERT INTO units VALUES(?,?,?,?,?)", (i + 1, i, "Преподаватель", 1, 2000))
            db.execute("INSERT INTO employees VALUES(?,?,?)", (i + 1, f"{i + 1:03}", f"Сотрудник {i + 1}"))
        db.execute("INSERT INTO holidays VALUES('2027-01-01','Новый год')")
    assign(db, 1, 1, 1000, "2026-09-01")
    assign(db, 2, 2, 500, "2026-09-01")
    assign(db, 3, 3, 1000, "2026-09-01")
    for i in range(4, 10):
        assign(db, i, i, 1000, "2026-09-01")
    add_deviation(db, 1, "ОТ", "2027-01-11", "2027-01-15")
    add_deviation(db, 2, "С", "2027-01-20", "2027-01-20", 120)
