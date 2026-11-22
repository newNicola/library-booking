"""Sequential batch booking state machine for the appointment GUI."""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING, List, Tuple

from .api_client import SeatInfo
from .control_server import is_banned, report_booking

if TYPE_CHECKING:
    from .gui import BookingApp


class _BatchBooker:
    """Sequentially submits a batch of (date, begin, end) bookings.

    Each step runs on its own worker thread and posts ``("batch_next", self)``
    back to the app queue so the UI thread drives the next step. This unifies
    the former single-day-multi-slot and multi-day flows.
    """

    def __init__(self, app: "BookingApp", seat: SeatInfo, sub_floor: dict,
                 label: str, tasks: List[tuple], refresh_seats_on_done: bool) -> None:
        self._app = app
        self._seat = seat
        self._sub_floor = sub_floor
        self._label = label
        self._pending = list(tasks)
        self._total = len(self._pending)
        self._success = 0
        self._fail = 0
        self._checked = False
        self._banned: Tuple[bool, str] = (False, "")
        self._refresh_seats_on_done = refresh_seats_on_done

    @property
    def is_done(self) -> bool:
        return not self._pending

    def process_next(self) -> None:
        if self.is_done:
            self._app._booking_finished()
            self._app.log(f"{self._label}预约完成: 成功 {self._success}, 失败 {self._fail}")
            self._app.status_bar.set_step(
                f"批量完成 · 成功 {self._success} / 失败 {self._fail}"
            )
            if self._refresh_seats_on_done:
                self._app.queue.put(("refresh_seats", None))
            return

        date_str, begin, end = self._pending.pop(0)
        done = self._total - len(self._pending)
        self._app.status_bar.set_step(
            f"{self._label}预约 {done}/{self._total} — {date_str} {begin}-{end}"
        )

        def _flow() -> None:
            try:
                api = self._app.api
                if not self._checked:
                    # Read the notice and check the ban only once for the whole
                    # batch instead of repeating both on every single booking.
                    api.read_notice()
                    self._banned = is_banned(api.get_user_id())
                    self._checked = True
                banned, ban_msg = self._banned
                if banned:
                    self._pending.clear()
                    self._fail += 1
                    self._app.queue.put(("result", f"失败 {date_str} {begin}-{end} {ban_msg}"))
                    return
                ok, msg = api.submit_booking(
                    self._seat,
                    self._sub_floor["PLACE_WID"],
                    self._sub_floor["WID"],
                    self._sub_floor.get("FLOOR_NUM", ""),
                    date_str,
                    begin,
                    end,
                )
                if ok == "expired":
                    self._pending.clear()
                    self._fail += 1
                    self._app.queue.put(("auth_expired", msg))
                    return
                if ok:
                    self._success += 1
                    self._app.queue.put(("result", f"成功 {date_str} {begin}-{end} {msg}"))
                    report_booking(api, self._sub_floor, self._seat, date_str, begin, end)
                else:
                    self._fail += 1
                    self._app.queue.put(("result", f"失败 {date_str} {begin}-{end} {msg or '未知错误'}"))
            except Exception as exc:
                self._fail += 1
                self._app.queue.put(("result", f"异常 {date_str} {begin}-{end} {exc}"))
            finally:
                self._app.queue.put(("batch_next", self))

        threading.Thread(target=_flow, daemon=True).start()
