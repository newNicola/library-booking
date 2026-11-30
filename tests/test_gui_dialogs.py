"""确认框返回值判断：okcancel 返回按钮文字，两个都是真值字符串。"""

import pytest

from lib.gui import _dialog_confirmed


@pytest.mark.parametrize("result", ["OK", "确定"])
def test_dialog_confirmed_accepts_ok(result):
    assert _dialog_confirmed(result) is True


@pytest.mark.parametrize("result", ["Cancel", "取消", None, ""])
def test_dialog_confirmed_rejects_everything_else(result):
    assert _dialog_confirmed(result) is False
