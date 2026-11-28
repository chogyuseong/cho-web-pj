"""브라우저 시험용 로컬 서버 소켓(2026-11-28 fix/flaky-tests).

127.0.0.1 의 빈 포트(0번 바인드)를 OS 에 받아 쓰면, 받은 포트가 Chromium 이 막는 포트일 때 page.goto 가
net::ERR_UNSAFE_PORT 로 바로 실패한다. Windows 기본 동적 포트 범위(이 PC 는 1024~15000)에는 6000(X11)·5060(SIP)·
10080 같은 금지 포트가 들어 있어, 화면을 수백 번 여는 전체 테스트에서 가끔 한 번 걸렸다(로컬 실행 중 6000번으로 재현).
Linux CI 의 범위(32768~60999)에는 금지 포트가 없어 CI 에서는 나지 않는다.
목록: Chromium net/base/port_util.cc 의 kRestrictedPorts."""

import socket

UNSAFE_PORTS = frozenset(
    {
        1,
        7,
        9,
        11,
        13,
        15,
        17,
        19,
        20,
        21,
        22,
        23,
        25,
        37,
        42,
        43,
        53,
        69,
        77,
        79,
        87,
        95,
        101,
        102,
        103,
        104,
        109,
        110,
        111,
        113,
        115,
        117,
        119,
        123,
        135,
        137,
        139,
        143,
        161,
        179,
        389,
        427,
        465,
        512,
        513,
        514,
        515,
        526,
        530,
        531,
        532,
        540,
        548,
        554,
        556,
        563,
        587,
        601,
        636,
        989,
        990,
        993,
        995,
        1719,
        1720,
        1723,
        2049,
        3659,
        4045,
        4190,
        5060,
        5061,
        6000,
        6566,
        6665,
        6666,
        6667,
        6668,
        6669,
        6679,
        6697,
        10080,
    }
)


def browser_socket():
    """듣고 있는 127.0.0.1 소켓. 포트가 브라우저 금지 포트면 다른 포트를 받는다(받은 금지 포트는 다 고른 뒤 닫아 같은 포트를 또 받지 않게)."""
    rejected = []
    try:
        while True:
            sock = socket.socket()
            sock.bind(("127.0.0.1", 0))
            if sock.getsockname()[1] not in UNSAFE_PORTS:
                sock.listen(128)
                return sock
            rejected.append(sock)
    finally:
        for sock in rejected:
            sock.close()
