import threading

from c8051f500_flasher.backends.simulate import SimulateBus
from c8051f500_flasher.bus_test import run_bus_test
from c8051f500_flasher.canbus import CanError
from c8051f500_flasher.config import AppConfig


def test_bus_test_passes_on_a_live_bus():
    cfg = AppConfig()
    logs: list[str] = []
    text = run_bus_test(SimulateBus(cfg), cfg, logs.append, threading.Event())
    assert "自检通过" in text
    assert any("20/20" in line for line in logs)


def test_bus_test_goes_through_send_so_the_adapter_can_recover():
    """自检必须走 send（带复位/重开重试），不能走 send_raw，否则 bus-off 的盒子救不回来。"""

    class Stuck:
        def __init__(self) -> None:
            self.calls = 0

        def send(self, _frame) -> None:
            self.calls += 1
            raise CanError("bus off")

        def recv(self, _timeout):
            return None

        def close(self) -> None:
            return None

    cfg = AppConfig()
    bus = Stuck()
    text = run_bus_test(bus, cfg, lambda _line: None, threading.Event())
    assert "自检失败" in text
    assert bus.calls == 1
