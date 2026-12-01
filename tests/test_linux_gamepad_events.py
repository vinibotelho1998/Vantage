from types import SimpleNamespace

from vantage.platform import linux_gamepad as pad


def test_le_eixos_botoes_e_estado_inicial(tmp_path, monkeypatch):
    events = b"".join(pad._EVENT.pack(*event) for event in (
        (0, -32768, pad._AXIS | pad._INITIAL, 0),
        (1, 16383, pad._AXIS, 1),
        (2, 1, pad._BUTTON | pad._INITIAL, 3),
        (3, 0, pad._BUTTON, 4),
    ))
    calls = []

    def open_(path, flags):
        calls.append((path, flags))
        return 7

    def read(fd, _length):
        assert fd == 7
        if len(calls) == 1:
            calls.append("read")
            return events
        raise BlockingIOError

    monkeypatch.setattr(pad, "os", SimpleNamespace(open=open_, read=read, close=calls.append,
                                                   O_RDONLY=0, O_NONBLOCK=1, O_CLOEXEC=2))
    node = tmp_path / "js0"
    reader = pad.GamepadReader(node)
    reader.poll()
    reader.poll()
    reader.close()

    assert reader.axes == {0: -100, 1: 50}
    assert reader.buttons == {3: True, 4: False}
    assert calls == [(node, 3), "read", 7]
