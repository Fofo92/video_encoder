"""Reveal an existing desktop window without changing its work or ownership."""


def reveal_window(window):
    if window.isMinimized():
        if window.isMaximized():
            window.showMaximized()
        else:
            window.showNormal()
    else:
        window.show()
    window.raise_()
    window.activateWindow()
    handle = window.windowHandle()
    if handle is not None:
        handle.requestActivate()
