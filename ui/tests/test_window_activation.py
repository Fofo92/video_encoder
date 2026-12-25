import unittest
from unittest.mock import Mock

from video_encoder_ui.window_activation import reveal_window


class WindowActivationTest(unittest.TestCase):
    def window(self, minimized=False, maximized=False):
        return Mock(isMinimized=Mock(return_value=minimized),
                    isMaximized=Mock(return_value=maximized))

    def test_a_minimized_queue_is_restored_and_requested_in_foreground(self):
        window = self.window(minimized=True)
        reveal_window(window)
        window.showNormal.assert_called_once_with()
        window.show.assert_not_called()
        window.raise_.assert_called_once_with()
        window.activateWindow.assert_called_once_with()
        window.windowHandle.return_value.requestActivate.assert_called_once_with()

    def test_a_maximized_queue_keeps_its_maximized_state_when_restored(self):
        window = self.window(minimized=True, maximized=True)
        reveal_window(window)
        window.showMaximized.assert_called_once_with()
        window.showNormal.assert_not_called()

    def test_a_hidden_or_visible_queue_is_shown_without_changing_its_size(self):
        window = self.window()
        window.windowHandle.return_value = None
        reveal_window(window)
        window.show.assert_called_once_with()
        window.showNormal.assert_not_called()
        window.showMaximized.assert_not_called()
