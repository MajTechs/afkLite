"""Development / single-box server built on ``wsgiref``.

Good enough behind a reverse proxy for a handful of users. For anything
bigger, point a real WSGI server at ``ledgerly.http_server:application``.
"""

from wsgiref.simple_server import WSGIRequestHandler, make_server

from ledgerly import config as config_mod, db
from ledgerly.api import App
from ledgerly.logging_ import configure, get_logger

log = get_logger("http")


class _QuietHandler(WSGIRequestHandler):
    def log_message(self, format, *args):  # noqa: A002 - stdlib signature
        # Access logging happens in App.__call__ through our own logger.
        pass


def build(cfg=None):
    cfg = cfg or config_mod.load()
    conn = db.open_db(cfg.db_path)
    return App(conn, cfg)


def serve(cfg=None):
    cfg = cfg or config_mod.load()
    configure(cfg.log_level)
    app = build(cfg)
    httpd = make_server(cfg.host, cfg.port, app, handler_class=_QuietHandler)
    log.info("ledgerly listening on http://%s:%d", cfg.host, cfg.port)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("shutting down")
    finally:
        httpd.server_close()


def application(environ, start_response):
    """Module-level WSGI entry point (lazy so imports stay side-effect free)."""
    global _app
    try:
        app = _app
    except NameError:
        app = _app = build()
    return app(environ, start_response)
