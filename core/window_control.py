"""FriendAlly's own window (the browser running with its private profile): minimise it, and switch it in and out of
full screen, for the page's top bar and a double-click on the avatar. A page can't do either itself: the window
starts full screen the browser's way (--start-fullscreen, like F11), which only the browser's F11 undoes.
Windows only; elsewhere, or without FriendAlly's window, each call says it couldn't."""
import ctypes
import sys
import time

SW_MINIMIZE, VK_F11, KEYEVENTF_KEYUP = 6, 0x7A, 0x0002


def _pids(profile):
    import psutil
    out = set()
    for proc in psutil.process_iter(["cmdline"]):
        try:
            if any(f"--user-data-dir={profile}" in a for a in (proc.info["cmdline"] or [])):
                out.add(proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    return out


def find(profile):
    """The visible top-level window of the browser using this profile, or None."""
    if sys.platform != "win32":
        return None
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    pids, found = _pids(profile), []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            found.append(hwnd)
        return True

    if pids:
        user32.EnumWindows(each, 0)
    return found[0] if found else None


def alive(hwnd):
    """The window is still there (a remembered handle: finding it again scans every process, ~1 s)."""
    u = ctypes.windll.user32
    return bool(hwnd) and bool(u.IsWindow(hwnd)) and bool(u.IsWindowVisible(hwnd))


def minimise(hwnd):
    ctypes.windll.user32.ShowWindow(hwnd, SW_MINIMIZE)
    return True


def toggle_fullscreen(hwnd):
    """F11 for FriendAlly's window, only when it's the window in front (the user just clicked in it): a key press
    must never land in another program."""
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):                           # minimised: nothing to switch (and no key for later)
        return False
    if user32.GetForegroundWindow() != hwnd:
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.05)
        if user32.GetForegroundWindow() != hwnd:
            return False
    user32.keybd_event(VK_F11, 0, 0, 0)
    user32.keybd_event(VK_F11, 0, KEYEVENTF_KEYUP, 0)
    return True


def is_fullscreen(hwnd):
    """The window covers its whole monitor (full screen)."""
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]
    info = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    user32.GetMonitorInfoW(user32.MonitorFromWindow(hwnd, 2), ctypes.byref(info))
    m = info.rcMonitor
    return (rect.left, rect.top, rect.right, rect.bottom) == (m.left, m.top, m.right, m.bottom)
