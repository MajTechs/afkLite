"""Hidden UI tests for the todo app. usage: python ui_test.py <repo>  -> JSON"""
import json, sys, threading, functools, http.server, socketserver
from datetime import date, timedelta
from playwright.sync_api import sync_playwright

repo = sys.argv[1]
class _Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
H = functools.partial(_Q, directory=repo)
srv = socketserver.TCPServer(("127.0.0.1", 0), H); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{port}/index.html"
res, errors = {}, []

def txt(p, sel): return (p.text_content(sel) or "").strip()
def add(p, title, due=None, enter=False):
    p.fill("#new-title", title)
    if due: p.fill("#new-due", due)
    if enter: p.press("#new-title", "Enter")
    else: p.click("#add")
    p.wait_for_timeout(60)
def titles(p): return [t.strip() for t in p.locator("#list li .title").all_text_contents()]
def err_visible(p): return p.is_visible("#error") and txt(p, "#error") != ""
def li(p, i): return p.locator("#list li").nth(i)

def t_add(p):
    add(p, "Buy milk"); assert titles(p) == ["Buy milk"]
    assert p.input_value("#new-title") == ""
def t_enter(p):
    add(p, "a", enter=True); add(p, "b", enter=True); assert titles(p) == ["a", "b"]
def t_empty_error(p):
    add(p, "   "); assert titles(p) == [] and err_visible(p)
    add(p, "ok"); assert not err_visible(p)
def t_toggle(p):
    add(p, "a"); li(p, 0).locator(".toggle").check(); p.wait_for_timeout(60)
    assert "done" in (li(p, 0).get_attribute("class") or "")
def t_count(p):
    assert txt(p, "#count") == "0 items left", txt(p, "#count")
    add(p, "a"); assert txt(p, "#count") == "1 item left", txt(p, "#count")
    add(p, "b"); assert txt(p, "#count") == "2 items left"
    li(p, 0).locator(".toggle").check(); p.wait_for_timeout(60); assert txt(p, "#count") == "1 item left"
def t_delete(p):
    add(p, "a"); add(p, "b"); li(p, 0).locator(".delete").click(); p.wait_for_timeout(60); assert titles(p) == ["b"]
def t_edit(p):
    add(p, "a"); li(p, 0).locator(".edit").click(); inp = p.locator("#list .edit-input")
    assert inp.input_value() == "a"; inp.fill("renamed"); inp.press("Enter"); p.wait_for_timeout(60)
    assert titles(p) == ["renamed"]
def t_edit_escape(p):
    add(p, "a"); li(p, 0).locator(".edit").click(); inp = p.locator("#list .edit-input")
    inp.fill("nope"); inp.press("Escape"); p.wait_for_timeout(60); assert titles(p) == ["a"]
def t_edit_empty(p):
    add(p, "a"); li(p, 0).locator(".edit").click(); inp = p.locator("#list .edit-input")
    inp.fill("  "); inp.press("Enter"); p.wait_for_timeout(60)
    assert err_visible(p)
    p.reload(); p.wait_for_timeout(150); assert titles(p) == ["a"]
def t_filters(p):
    add(p, "a"); add(p, "b"); li(p, 0).locator(".toggle").check(); p.wait_for_timeout(60)
    p.click('[data-filter="active"]'); p.wait_for_timeout(60); assert titles(p) == ["b"]
    assert p.get_attribute('[data-filter="active"]', "aria-pressed") == "true"
    assert p.get_attribute('[data-filter="all"]', "aria-pressed") == "false"
    p.click('[data-filter="completed"]'); p.wait_for_timeout(60); assert titles(p) == ["a"]
    p.click('[data-filter="all"]'); p.wait_for_timeout(60); assert titles(p) == ["a", "b"]
def t_search(p):
    add(p, "Buy Milk"); add(p, "walk dog"); p.fill("#search", "milk"); p.dispatch_event("#search", "input"); p.wait_for_timeout(60)
    assert titles(p) == ["Buy Milk"]
    assert txt(p, "#count") == "2 items left"
def t_clear_completed(p):
    add(p, "a"); assert not p.is_visible("#clear-completed")
    li(p, 0).locator(".toggle").check(); p.wait_for_timeout(60); assert p.is_visible("#clear-completed")
    p.click("#clear-completed"); p.wait_for_timeout(60); assert titles(p) == [] and not p.is_visible("#clear-completed")
def t_undo(p):
    assert p.is_disabled("#undo")
    add(p, "a"); add(p, "b"); li(p, 0).locator(".delete").click(); p.wait_for_timeout(60)
    assert p.is_enabled("#undo"); p.click("#undo"); p.wait_for_timeout(60); assert titles(p) == ["a", "b"]
def t_persist(p):
    add(p, "keep me", due="2030-05-01"); li(p, 0).locator(".toggle").check(); p.wait_for_timeout(60)
    p.reload(); p.wait_for_timeout(200); assert titles(p) == ["keep me"]
    assert li(p, 0).locator(".toggle").is_checked()
def t_overdue(p):
    y = (date.today() - timedelta(days=2)).isoformat(); f = (date.today() + timedelta(days=2)).isoformat()
    add(p, "late", due=y); add(p, "future", due=f)
    assert "overdue" in (li(p, 0).get_attribute("class") or "")
    assert "overdue" not in (li(p, 1).get_attribute("class") or "")
def t_data_id(p):
    add(p, "a"); assert li(p, 0).get_attribute("data-id")
def t_labels(p):
    bad = p.evaluate("""() => [...document.querySelectorAll('input:not([type=hidden]):not(.toggle):not(.edit-input)')].filter(e =>
        !((e.labels && [...e.labels].some(l => l.textContent.trim())) || e.getAttribute('aria-label') || e.getAttribute('aria-labelledby'))).map(e => e.id || e.className)""")
    assert not bad, bad
def t_mobile(p):
    p.set_viewport_size({"width": 360, "height": 740}); add(p, "a" * 120); p.wait_for_timeout(100)
    w = p.evaluate("() => document.documentElement.scrollWidth"); assert w <= 360, w
def t_xss(p):
    add(p, "<img src=x onerror=window.__pwned=1>"); p.wait_for_timeout(100)
    assert not p.evaluate("() => window.__pwned"); assert titles(p) == ["<img src=x onerror=window.__pwned=1>"]
def t_no_console_errors(p):
    assert not errors, errors[:3]

tests = [t_add, t_enter, t_empty_error, t_toggle, t_count, t_delete, t_edit, t_edit_escape, t_edit_empty, t_filters,
         t_search, t_clear_completed, t_undo, t_persist, t_overdue, t_data_id, t_labels, t_mobile, t_xss, t_no_console_errors]
with sync_playwright() as pw:
    b = pw.chromium.launch()
    for t in tests:
        ctx = b.new_context(); pg = ctx.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(URL); pg.wait_for_timeout(200)
        try:
            t(pg); res[t.__name__] = True
        except Exception as e:
            res[t.__name__] = f"FAIL: {str(e)[:160]}"
        ctx.close()
    b.close()
srv.shutdown()
print(json.dumps({"passed": sum(v is True for v in res.values()), "total": len(res),
                  "fails": {k: v for k, v in res.items() if v is not True}}))
