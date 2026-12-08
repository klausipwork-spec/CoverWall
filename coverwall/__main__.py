"""Entry point: python -m coverwall"""
from __future__ import annotations

import getpass
import logging
import sys
from logging.handlers import RotatingFileHandler


def _setup_logging() -> None:
    from .config import LOG_FILE, ensure_dirs
    ensure_dirs()
    handlers: list[logging.Handler] = [RotatingFileHandler(LOG_FILE, maxBytes=512_000, backupCount=2,
                                                           encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, handlers=handlers,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    sys.excepthook = lambda *exc: logging.getLogger("coverwall").error("uncaught", exc_info=exc)


def main() -> int:
    _setup_logging()
    from PySide6.QtNetwork import QLocalServer, QLocalSocket
    from PySide6.QtWidgets import QApplication

    from .app import Controller, app_icon
    from .config import APP_NAME

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())

    # one copy only: a second launch just brings the mini player back
    name = f"{APP_NAME}-{getpass.getuser()}"
    sock = QLocalSocket()
    sock.connectToServer(name)
    if sock.waitForConnected(300):
        sock.write(b"show")
        sock.flush()
        sock.waitForBytesWritten(300)
        return 0
    QLocalServer.removeServer(name)
    server = QLocalServer()
    server.listen(name)

    ctl = Controller(app)

    def on_conn():
        c = server.nextPendingConnection()
        if c is not None:
            c.readyRead.connect(lambda: (c.readAll(), ctl.show_player()))

    server.newConnection.connect(on_conn)
    logging.getLogger("coverwall").info("started")
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
