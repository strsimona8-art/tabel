"""Веб-интерфейс: python app.py -> http://127.0.0.1:8080"""
import csv, io, json, secrets, webbrowser
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse
import core

TOKEN = secrets.token_hex(16)
UNITS = ("SELECT u.id, d.name||' / '||position FROM units u "
         "JOIN departments d ON d.id=department_id")
STYLE = """<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Кадры ПГУ: табель</title><style>
*{box-sizing:border-box}body{font:14px 'Segoe UI',system-ui,sans-serif;margin:0;padding:24px;background:#eef6fd;color:#14324a}
header{background:linear-gradient(120deg,#1e78c8,#5bb8f0);color:#fff;padding:18px 24px;border-radius:16px}
header h1{margin:0;font-size:22px}header p{margin:4px 0 0;opacity:.9}
.card,fieldset{background:#fff;border:1px solid #d3e8f8;border-radius:14px;padding:16px;margin:16px 0 0;box-shadow:0 4px 14px #1e78c814}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:12px}
th{background:#dbeefc;color:#155a94}td,th{border:1px solid #d3e8f8;padding:5px 4px;text-align:center}
td:first-child{text-align:left;white-space:nowrap;font-weight:600}
.В{background:#f2f7fb;color:#8aa3b8}.ОТ,.Б,.К,.ДО,.ПР{background:#bfe3fb}.С{background:#8fd0f7}
legend{font-weight:600;color:#1e78c8;padding:0 6px}
input,select{font:inherit;padding:7px 10px;margin:4px 6px 4px 0;border:1px solid #b9d9f1;border-radius:8px;background:#f8fcff;color:inherit;max-width:100%}
input:focus,select:focus{outline:2px solid #5bb8f0}
button,a.btn{font:inherit;background:#1e78c8;color:#fff;border:0;border-radius:8px;padding:8px 18px;cursor:pointer;text-decoration:none;display:inline-block}
button:hover,a.btn:hover{background:#155a94}</style>"""

def csv_text(days, rows):
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["Таб. №", "ФИО", "Должность", "Ставка"] + [d.day for d in days] + ["Дней", "Часов", "Ночных"])
    for r in rows:
        name = r["name"] if r["name"][:1] not in "=+-@" else "'" + r["name"]
        w.writerow([r["number"], name, r["position"], r["rate"]] +
                   [f"{c} {m/60:g}" if m else c for c, m in r["cells"]] +
                   [r["days"], f"{r['minutes']/60:g}", f"{r['night']/60:g}"])
    return out.getvalue()

def options(db, sql):
    return "".join(f"<option value={r[0]}>{escape(r[1])}</option>" for r in db.execute(sql))

def form(action, title, fields):
    return f"<form method=post action=/{action}><fieldset><legend>{title}</legend><input type=hidden name=token value={TOKEN}>{fields}<button>Добавить</button></fieldset></form>"

def page(db, dep, period):
    days, rows = core.timesheet(db, dep, *map(int, period.split("-")))
    head = "".join(f"<th>{d.day}</th>" for d in days)
    body = "".join(f"<tr><td>{escape(r['name'])}<br>{escape(r['position'])}, {r['rate']:g}</td>" +
        "".join(f"<td class='{c}'>{c}<br>{format(m/60,'g') if m else ''}</td>" for c, m in r["cells"]) +
        f"<td>{r['days']}</td><td>{r['minutes']/60:g}</td><td>{r['night']/60:g}</td></tr>" for r in rows)
    devs = "".join(f"<option value={r['id']}>{escape(r['name'])}: {r['code']} {r['date_from']} – {r['date_to']}</option>"
        for r in db.execute("SELECT d.*, e.name FROM deviations d JOIN assignments a ON a.id=d.assignment_id JOIN employees e ON e.id=a.employee_id"))
    select = options(db, "SELECT id,name FROM departments").replace(f"value={dep}>", f"value={dep} selected>")
    who = options(db, "SELECT a.id, e.name||', '||u.position FROM assignments a JOIN employees e ON e.id=employee_id JOIN units u ON u.id=unit_id")
    date = lambda n, req="required": f"<input type=date name={n} {req}>"
    return (STYLE + "<header><h1>Табель учёта рабочего времени</h1><p>Управление кадров ПГУ</p></header>"
        f"<form class=card>Подразделение <select name=dep>{select}</select> Месяц <input type=month name=period value={period}> "
        f"<button>Сформировать</button> <a class=btn href='/csv?dep={dep}&period={period}'>Скачать для Excel (CSV)</a></form>"
        f"<div class='card scroll'><table><tr><th>Сотрудник</th>{head}<th>Дней</th><th>Часов</th><th>Ночных</th></tr>{body}</table></div>"
        + form("employee", "Новый сотрудник", "Таб. № <input name=number required> ФИО <input name=name required> ")
        + form("assign", "Назначение на должность", f"<select name=employee>{options(db,'SELECT id,name FROM employees')}</select> "
            f"<select name=unit>{options(db, UNITS)}</select> "
            f"Ставка <input name=rate value=1 size=4> с {date('first')} по (не включая) {date('last','')} ")
        + form("deviation", "Отклонение", f"<select name=who>{who}</select> <select name=code>"
            + "".join(f"<option>{c}</option>" for c in ["ОТ", "Б", "К", "ДО", "ПР", "С"])
            + f"</select> с {date('first')} по {date('last')} сверхурочно, часов <input name=hours value=0 size=3> ")
        + f"<form method=post action=/delete><fieldset><legend>Удалить отклонение</legend><input type=hidden name=token value={TOKEN}><select name=id>{devs}</select> <button>Удалить</button></fieldset></form>")

class Handler(BaseHTTPRequestHandler):
    db_path = "kadry.db"

    def send(self, body, kind="text/html", code=200, headers=()):
        data = body.encode("utf-8-sig" if kind == "text/csv" else "utf-8")
        self.send_response(code)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        for h in headers: self.send_header(*h)
        self.end_headers(); self.wfile.write(data)

    def local(self):  # защита от обращения через чужое доменное имя
        return self.headers.get("Host", "").split(":")[0] in ("127.0.0.1", "localhost")

    def do_GET(self):
        if not self.local(): return self.send("Запрещено", code=403)
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        db = core.connect(self.db_path)
        try:
            if url.path == "/api/v1/health":
                return self.send(json.dumps({"status": "ok"}), "application/json")
            if url.path == "/api/v1/departments":
                rows = [dict(r) for r in db.execute("SELECT * FROM departments")]
                return self.send(json.dumps(rows, ensure_ascii=False), "application/json")
            dep, period = int(q.get("dep", 1)), q.get("period", "2027-01")
            if url.path == "/csv":
                return self.send(csv_text(*core.timesheet(db, dep, *map(int, period.split("-")))), "text/csv",
                                 headers=[("Content-Disposition", "attachment; filename=tabel.csv")])
            if url.path == "/api/v1/timesheet":
                days, rows = core.timesheet(db, dep, *map(int, period.split("-")))
                return self.send(json.dumps({"period": period, "rows": rows}, ensure_ascii=False), "application/json")
            self.send(page(db, dep, period))
        except (ValueError, TypeError):
            self.send("Неверные параметры", code=400)
        finally:
            db.close()

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        f = {k: v[0] for k, v in parse_qs(self.rfile.read(min(size, 10000)).decode()).items()}
        if not self.local() or f.get("token") != TOKEN:
            return self.send("Запрещено", code=403)
        db = core.connect(self.db_path)
        try:
            if self.path == "/employee":
                core.add_employee(db, f["number"], f["name"])
            elif self.path == "/assign":
                core.assign(db, int(f["employee"]), int(f["unit"]), round(float(f["rate"].replace(",", ".")) * 1000),
                            f["first"], f.get("last") or None)
            elif self.path == "/delete":
                core.delete_deviation(db, int(f["id"]))
            else:
                core.add_deviation(db, int(f["who"]), f["code"], f["first"], f["last"],
                                   round(float(f["hours"].replace(",", ".")) * 60) if f["code"] == "С" else 0)
            self.send("", code=303, headers=[("Location", "/?" + urlparse(self.headers.get("Referer", "")).query)])
        except Exception as e:
            self.send(STYLE + f"<p>Ошибка: {escape(str(e))}</p><a href=/>Назад</a>", code=400)
        finally:
            db.close()

if __name__ == "__main__":
    db = core.connect(); core.demo(db); db.close()
    server = HTTPServer(("127.0.0.1", 8080), Handler)
    webbrowser.open("http://127.0.0.1:8080")
    server.serve_forever()
