"""Hidden UI tests for the converter. usage: python ui_test.py <repo>  -> prints JSON {passed, failed, names}"""
import json, sys, threading, functools, http.server, socketserver
from playwright.sync_api import sync_playwright

repo = sys.argv[1]
class _Q(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
H = functools.partial(_Q, directory=repo)
srv = socketserver.TCPServer(("127.0.0.1", 0), H); port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
res = {}

def check(name, fn, page):
    try:
        fn(page); res[name] = True
    except Exception as e:
        res[name] = f"FAIL: {str(e)[:160]}"

def txt(p, sel): return (p.text_content(sel) or "").strip()
def err_visible(p):
    return p.is_visible("#error") and txt(p, "#error") != ""
def setv(p, v):
    p.fill("#value", v); p.dispatch_event("#value", "input"); p.wait_for_timeout(50)
def opts(p, sel): return p.eval_on_selector_all(f"{sel} option", "els => els.map(e => e.value)")

def t_initial(p):
    assert p.input_value("#category") == "length"
    assert p.input_value("#from-unit") == "m" and p.input_value("#to-unit") == "km"
    assert txt(p, "#result") == "0.001", txt(p, "#result")
    assert not err_visible(p)
def t_units(p):
    assert opts(p, "#from-unit") == ["m", "km", "cm", "mm", "mi", "ft", "in"], opts(p, "#from-unit")
def t_live(p):
    setv(p, "2500"); assert txt(p, "#result") == "2.5", txt(p, "#result")
def t_round(p):
    p.select_option("#from-unit", "mi"); p.select_option("#to-unit", "km"); setv(p, "1")
    assert txt(p, "#result") == "1.6093", txt(p, "#result")
def t_trailing(p):
    p.select_option("#from-unit", "m"); p.select_option("#to-unit", "cm"); setv(p, "1")
    assert txt(p, "#result") == "100", txt(p, "#result")
def t_empty(p):
    setv(p, ""); assert txt(p, "#result") == "" and err_visible(p)
def t_nonnum(p):
    p.evaluate("() => { const e=document.querySelector('#value'); if (e.type==='number') { e.type='text'; } }")
    setv(p, "abc"); assert txt(p, "#result") == "" and err_visible(p)
def t_recover(p):
    setv(p, ""); setv(p, "3"); assert not err_visible(p) and txt(p, "#result") != ""
def t_neg_len(p):
    setv(p, "-5"); assert txt(p, "#result") == "" and err_visible(p)
def t_category(p):
    setv(p, "100"); p.select_option("#category", "temperature"); p.wait_for_timeout(50)
    assert opts(p, "#from-unit") == ["C", "F", "K"]
    assert p.input_value("#from-unit") == "C" and p.input_value("#to-unit") == "F"
    assert p.input_value("#value") == "100" and txt(p, "#result") == "212", txt(p, "#result")
def t_weight(p):
    p.select_option("#category", "weight"); p.wait_for_timeout(50)
    assert opts(p, "#from-unit") == ["kg", "g", "lb", "oz"]
    assert p.input_value("#from-unit") == "kg" and p.input_value("#to-unit") == "g"
    setv(p, "1.5"); assert txt(p, "#result") == "1500"
def t_neg_temp(p):
    p.select_option("#category", "temperature"); setv(p, "-40"); p.wait_for_timeout(50)
    assert txt(p, "#result") == "-40" and not err_visible(p), txt(p, "#result")
def t_abs_zero(p):
    p.select_option("#category", "temperature"); p.select_option("#from-unit", "K"); p.select_option("#to-unit", "C"); setv(p, "-1")
    assert txt(p, "#result") == "" and err_visible(p)
def t_neg_zero(p):
    p.select_option("#category", "temperature"); p.select_option("#from-unit", "F"); p.select_option("#to-unit", "C"); setv(p, "32")
    assert txt(p, "#result") == "0", txt(p, "#result")
def t_swap(p):
    p.select_option("#from-unit", "ft"); p.select_option("#to-unit", "in"); setv(p, "2")
    assert txt(p, "#result") == "24"
    p.click("#swap"); p.wait_for_timeout(50)
    assert p.input_value("#from-unit") == "in" and p.input_value("#to-unit") == "ft"
    assert txt(p, "#result") == "0.1667", txt(p, "#result")
def t_labels(p):
    missing = p.evaluate("""() => ['category','from-unit','to-unit','value'].filter(id => {
        const e = document.getElementById(id); if (!e) return true;
        return !(e.labels && e.labels.length && [...e.labels].some(l => l.textContent.trim()));})""")
    assert not missing, missing
def t_mobile(p):
    p.set_viewport_size({"width": 360, "height": 740}); p.wait_for_timeout(100)
    w = p.evaluate("() => document.documentElement.scrollWidth")
    assert w <= 360, w
def t_no_console_errors(p):
    assert not errors, errors[:3]

tests = [t_initial, t_units, t_live, t_round, t_trailing, t_empty, t_nonnum, t_recover, t_neg_len, t_category,
         t_weight, t_neg_temp, t_abs_zero, t_neg_zero, t_swap, t_labels, t_mobile, t_no_console_errors]
errors = []
with sync_playwright() as pw:
    b = pw.chromium.launch()
    for t in tests:
        pg = b.new_page()
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.on("console", lambda m: errors.append(m.text) if m.type == "error" and "Failed to load resource" not in m.text else None)
        pg.goto(f"http://127.0.0.1:{port}/index.html"); pg.wait_for_timeout(200)
        check(t.__name__, t, pg); pg.close()
    b.close()
srv.shutdown()
print(json.dumps({"passed": sum(v is True for v in res.values()), "total": len(res),
                  "fails": {k: v for k, v in res.items() if v is not True}}))
