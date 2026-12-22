"""Local controls for this checkout. No TCP listener, shell, transcripts or commands."""
from __future__ import annotations

import hashlib
import os

from PySide6.QtCore import QLockFile, QTimer
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .config import DATA, ROOT


def endpoint():
    path = os.path.normcase(str(ROOT.resolve())).encode("utf8")
    return "LocalDive-" + hashlib.sha256(path).hexdigest()[:24]


def instance_lock():
    lock = QLockFile(str(DATA / "localdive.lock"))
    lock.setStaleLockTime(0)
    return lock


def locked():
    """Also cover early startup and shutdown, when the GUI can't answer yet."""
    if not (DATA / "localdive.lock").exists():
        return False
    lock = instance_lock()
    if not lock.tryLock(0):
        return True
    lock.unlock()
    return False


def request(action="status", timeout=180):
    """No reply from a busy instance does not mean the app has exited."""
    if action not in ("status", "stop", "show"):
        raise ValueError(action)
    socket = QLocalSocket()
    try:
        socket.connectToServer(endpoint())
        if socket.waitForConnected(timeout):
            socket.write((action + "\n").encode("ascii"))
            socket.flush()
            if socket.canReadLine() or socket.waitForReadyRead(timeout):
                reply = bytes(socket.readLine(48)).strip()
                if reply in (b"running", b"hidden", b"muted", b"typing", b"stopping", b"starting"):
                    return reply.decode("ascii")
        return "busy" if locked() else "off"
    finally:
        socket.abort()


class ControlServer(QLocalServer):
    """The app owns the launch lock before opening this user-only named pipe."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.stopping = False
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.newConnection.connect(self._accept)
        if not self.listen(endpoint()):
            raise RuntimeError("LocalDive 无法打开本机开关通道")

    def _accept(self):
        while self.hasPendingConnections():
            peer = self.nextPendingConnection()
            peer.setReadBufferSize(48)
            peer.disconnected.connect(peer.deleteLater)
            timer = QTimer(peer)
            timer.setSingleShot(True)
            timer.timeout.connect(peer.abort)
            timer.start(1200)
            peer.readyRead.connect(self._read)
            if peer.canReadLine():
                self._reply(peer)

    def _read(self):
        peer = self.sender()
        if peer and peer.canReadLine():
            self._reply(peer)

    def _reply(self, peer):
        cmd = bytes(peer.readLine(48)).strip()
        if cmd not in (b"status", b"show", b"stop"):
            peer.abort()
            return
        app = self.app
        if cmd == b"stop" and not self.stopping:
            self.stopping = True
            # Allow the acknowledgement to leave before stopping the worker.
            QTimer.singleShot(0, app.quit)
        elif cmd == b"show" and not app.open and not self.stopping:
            app.set_open(True)
        if self.stopping or app.closing:
            state = "stopping"
        elif not app.open:
            state = "hidden"
        elif app.bar.isVisible():
            state = "typing"
        elif app.panel.muted or app.args.no_stt:
            state = "muted"
        elif app.agent.state == "starting":
            state = "starting"
        else:
            state = "running"
        peer.write((state + "\n").encode("ascii"))
        peer.flush()
        peer.disconnectFromServer()
