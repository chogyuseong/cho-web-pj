"""tests/browser_port.py: 시험 서버 포트가 Chromium 금지 포트(ERR_UNSAFE_PORT)면 다른 포트를 받는다(2026-11-28 로컬 전체 실행에서 6000번으로 실패)."""

import browser_port


class FakeSocket:
    ports = []
    made = []

    def __init__(self):
        self.port, self.closed, self.listening = FakeSocket.ports.pop(0), False, False
        FakeSocket.made.append(self)

    def bind(self, address):
        assert address == ("127.0.0.1", 0)

    def getsockname(self):
        return ("127.0.0.1", self.port)

    def listen(self, backlog):
        self.listening = True

    def close(self):
        self.closed = True


def test_unsafe_ports_are_skipped_and_closed(monkeypatch):
    monkeypatch.setattr(browser_port.socket, "socket", FakeSocket)
    FakeSocket.ports, FakeSocket.made = [6000, 10080, 5060, 6001], []
    sock = browser_port.browser_socket()
    assert sock.port == 6001 and sock.listening and not sock.closed
    # 거른 금지 포트 셋은 모두 닫고, 고른 뒤에 닫아 같은 포트를 다시 받지 않는다.
    assert [(s.port, s.closed, s.listening) for s in FakeSocket.made[:-1]] == [
        (6000, True, False),
        (10080, True, False),
        (5060, True, False),
    ]


def test_real_socket_listens_on_a_safe_port():
    sock = browser_port.browser_socket()
    try:
        assert sock.getsockname()[1] not in browser_port.UNSAFE_PORTS
    finally:
        sock.close()
