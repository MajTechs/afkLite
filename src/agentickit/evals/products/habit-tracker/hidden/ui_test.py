"""Hidden UI tests for the habit tracker page. usage: python ui_test.py <repo>  -> JSON {passed, total, failures}"""
import functools
import http.server
import json
import socketserver
import sys
import threading

from playwright.sync_api import sync_playwright

repo = sys.argv[1]


class _Q(http.server.SimpleHTTPRequestHandler):
    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".mjs": "text/javascript"}

    def log_message(self, *a):
        pass


srv = socketserver.TCPServer(("127.0.0.1", 0), functools.partial(_Q, directory=repo))
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{port}/index.html"
NOW_MS = 1761631200000          # 2025-10-28T06:00:00Z — Tuesday 11:30 in Kolkata
NOW_ISO = "2025-10-28T06:00:00Z"


def fix_time(page):
    if hasattr(page, "clock"):
        page.clock.set_fixed_time(NOW_ISO)
    else:   # older Playwright: pin Date.now / new Date()
        page.add_init_script("""(() => { const T = %d; const O = Date;
          class D extends O { constructor(...a) { if (a.length) super(...a); else super(T); } static now() { return T; } }
          window.Date = D; })();""" % NOW_MS)


def txt(p, sel):
    return (p.text_content(sel) or "").strip()


def err_visible(p):
    return p.is_visible("#error") and txt(p, "#error") != ""


def add(p, name, schedule="daily", days=None, times=None, enter=False):
    p.fill("#new-name", name)
    p.select_option("#new-schedule", schedule)
    if days is not None:
        p.fill("#new-days", days)
    if times is not None:
        p.fill("#new-times", str(times))
    if enter:
        p.press("#new-name", "Enter")
    else:
        p.click("#add")
    p.wait_for_timeout(80)


def rows(p):
    return p.locator("#week tr[data-habit-id]")


def names(p):
    return [t.strip() for t in p.locator("#week tr[data-habit-id] .name").all_text_contents()]


def cell(p, row, date):
    return rows(p).nth(row).locator(f'button.cell[data-date="{date}"]')


def t_add(p):
    add(p, "Read")
    assert names(p) == ["Read"], names(p)
    assert p.input_value("#new-name") == ""


def t_enter_and_schedules(p):
    add(p, "Gym", "weekdays", days="1,3,5", enter=True)
    add(p, "Call", "weekly", times=2)
    assert names(p) == ["Gym", "Call"], names(p)


def t_errors(p):
    add(p, "   ")
    assert names(p) == [] and err_visible(p)
    add(p, "Read")
    assert not err_visible(p)
    add(p, "read")
    assert err_visible(p) and names(p) == ["Read"]


def t_week(p):
    assert txt(p, "#week-label") == "2025-10-27 – 2025-11-02", txt(p, "#week-label")
    add(p, "Read")
    dates = [b.get_attribute("data-date") for b in rows(p).nth(0).locator("button.cell").all()]
    assert dates == ["2025-10-27", "2025-10-28", "2025-10-29", "2025-10-30", "2025-10-31", "2025-11-01", "2025-11-02"], dates
    assert cell(p, 0, "2025-10-29").is_disabled() and not cell(p, 0, "2025-10-28").is_disabled()


def t_toggle_and_streak(p):
    add(p, "Read")
    cell(p, 0, "2025-10-27").click(); p.wait_for_timeout(60)
    cell(p, 0, "2025-10-28").click(); p.wait_for_timeout(60)
    assert cell(p, 0, "2025-10-28").get_attribute("aria-pressed") == "true"
    assert txt(p, "#week tr[data-habit-id] .streak") == "2", txt(p, "#week tr[data-habit-id] .streak")
    cell(p, 0, "2025-10-28").click(); p.wait_for_timeout(60)
    assert cell(p, 0, "2025-10-28").get_attribute("aria-pressed") == "false"
    assert txt(p, "#week tr[data-habit-id] .streak") == "1"


def t_navigation(p):
    add(p, "Read")
    p.click("#prev-week"); p.wait_for_timeout(60)
    assert txt(p, "#week-label") == "2025-10-20 – 2025-10-26"
    cell(p, 0, "2025-10-26").click(); p.wait_for_timeout(60)
    assert cell(p, 0, "2025-10-26").get_attribute("aria-pressed") == "true"
    p.click("#next-week"); p.click("#next-week"); p.wait_for_timeout(60)
    assert txt(p, "#week-label") == "2025-11-03 – 2025-11-09"
    assert cell(p, 0, "2025-11-03").is_disabled()
    p.click("#this-week"); p.wait_for_timeout(60)
    assert txt(p, "#week-label") == "2025-10-27 – 2025-11-02"


def t_reload(p):
    add(p, "Read")
    cell(p, 0, "2025-10-28").click(); p.wait_for_timeout(60)
    p.reload(); p.wait_for_timeout(200)
    assert names(p) == ["Read"]
    assert cell(p, 0, "2025-10-28").get_attribute("aria-pressed") == "true"


def t_archive(p):
    add(p, "Read"); add(p, "Walk")
    rows(p).nth(0).locator(".archive").click(); p.wait_for_timeout(80)
    assert names(p) == ["Walk"], names(p)


def t_timezone(p):
    assert p.input_value("#tz") in ("Asia/Kolkata", "Asia/Calcutta"), p.input_value("#tz")   # Chromium may report the old ICU name
    p.fill("#tz", "Pacific/Pago_Pago")          # UTC-11: 2025-10-27 19:00
    p.click("#tz-save"); p.wait_for_timeout(80)
    add(p, "Read")
    assert cell(p, 0, "2025-10-28").is_disabled() and not cell(p, 0, "2025-10-27").is_disabled()
    p.fill("#tz", "Not/AZone"); p.click("#tz-save"); p.wait_for_timeout(80)
    assert err_visible(p)
    p.reload(); p.wait_for_timeout(200)
    assert p.input_value("#tz") == "Pacific/Pago_Pago"


def t_export_import(p):
    add(p, "Read")
    cell(p, 0, "2025-10-27").click(); p.wait_for_timeout(60)
    p.click("#export"); p.wait_for_timeout(60)
    data = json.loads(p.input_value("#transfer"))
    assert data["version"] == 1 and [h["name"] for h in data["habits"]] == ["Read"]
    data["habits"].append({"id": "h9", "name": "Stretch", "schedule": {"type": "daily"}, "createdOn": "2025-10-01",
                           "archived": False, "checks": ["2025-10-28"]})
    p.fill("#transfer", json.dumps(data))
    p.select_option("#import-mode", "merge")
    p.click("#import"); p.wait_for_timeout(100)
    assert names(p) == ["Read", "Stretch"], names(p)
    assert cell(p, 1, "2025-10-28").get_attribute("aria-pressed") == "true"
    p.fill("#transfer", "{broken")
    p.click("#import"); p.wait_for_timeout(80)
    assert err_visible(p) and names(p) == ["Read", "Stretch"]


TESTS = [t_add, t_enter_and_schedules, t_errors, t_week, t_toggle_and_streak, t_navigation, t_reload, t_archive,
         t_timezone, t_export_import]

passed, failures = 0, []
with sync_playwright() as pw:
    b = pw.chromium.launch()
    for t in TESTS:
        ctx = b.new_context(timezone_id="Asia/Kolkata")
        page = ctx.new_page()
        fix_time(page)
        try:
            page.goto(URL)
            page.wait_for_selector("#new-name", timeout=5000)
            page.wait_for_timeout(150)
            t(page)
            passed += 1
        except Exception as e:
            failures.append(f"{t.__name__}: {str(e)[:200]}")
        finally:
            ctx.close()
    b.close()
srv.shutdown()
print(json.dumps({"passed": passed, "total": len(TESTS), "failures": failures}))
