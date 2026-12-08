"""Bus self test: can the adapter put a frame on the bus at all?

Answers the question the flasher's own error message cannot: is the *adapter
and wiring* unable to transmit, or is the target simply not answering the
bootloader protocol?  Frames go out on a neutral ID, so nothing on the target
is modified.
"""

from __future__ import annotations

from .canbus import CanError, CanFrame
from .protocol import Cancelled

TEST_ID = 0x7FE
TEST_ROUNDS = 20


def _send_once(bus, frame: CanFrame) -> bool:
    """One transmit attempt through the normal ``send`` path.

    ``send`` is preferred over ``send_raw`` because the zlg backend retries it
    with a channel restart (and finally a reopen), which is exactly what clears
    a bus-off adapter left behind by an earlier session.  A raw transmit only
    reports the failure and leaves the adapter stuck.
    """
    try:
        bus.send(frame)
        return True
    except CanError:
        return False
    except Exception:
        return False


def run_bus_test(bus, cfg, log, cancel, rounds: int = TEST_ROUNDS) -> str:
    frame = CanFrame(TEST_ID, bytes(8), cfg.extended)
    log(
        f"总线自检：向 ID 0x{TEST_ID:03X} 连发 {rounds} 个中性帧，"
        f"波特率 {cfg.bitrate} bps。不会改动目标里的任何内容。"
    )
    sent = 0
    for _ in range(rounds):
        if cancel.is_set():
            raise Cancelled("已取消")
        if not _send_once(bus, frame):
            break
        sent += 1
    log(f"已发出 {sent}/{rounds} 帧")

    detail = ""
    info = getattr(bus, "error_info_text", None)
    if callable(info):
        try:
            detail = info()
        except Exception:
            detail = ""
    if detail:
        log(detail)

    if sent == rounds:
        return (
            f"自检通过：{sent}/{rounds} 帧全部发出并被应答。\n"
            "适配器、接线、终端电阻和波特率都正常。\n"
            "如果升级仍然失败，问题在目标端：确认板子已进入引导模式（LED 常灭）。"
        )

    reason = detail or "适配器没有返回错误信息"
    return (
        f"自检失败：只发出 {sent}/{rounds} 帧。\n"
        "这说明 CAN 盒发不出去、或总线上没有节点应答（ACK）。请依次检查：\n"
        "1) C2 调试器是否还插着（C2 和 CAN 盒不能同时用），拔掉后给板子重新上电；\n"
        "2) 板子是否上电，CAN_H / CAN_L 是否接好（Side B = J26，J17 要拔掉）；\n"
        "3) CAN 盒是否被上一次的总线错误卡住：拔掉 USB 重新插一次；\n"
        "4) 终端电阻：总线两端各需要 120 Ω；\n"
        f"5) 波特率是否与固件一致（当前上位机配置 {cfg.bitrate} bps）；\n"
        "6) 是否还有 CANTest 等程序占着同一个 CAN 盒。\n\n"
        f"适配器状态：{reason}"
    )
