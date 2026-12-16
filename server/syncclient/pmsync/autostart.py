"""Starting with Windows: the user's own Run key, read and written as it is (no copy of
it in the settings, so taking it off in Windows' own list shows here too). Only the
installed program can: a checkout has no exe to name."""
import sys

RUN_KEY, VALUE = r'Software\Microsoft\Windows\CurrentVersion\Run', 'PaperMeisterSync'


def available() -> bool:
    return sys.platform == 'win32' and bool(getattr(sys, 'frozen', False))


def command() -> str:
    return f'"{sys.executable}" --background'


def enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return bool(winreg.QueryValueEx(key, VALUE)[0])
    except OSError:
        return False


def set_enabled(on: bool) -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, command())
        else:
            try:
                winreg.DeleteValue(key, VALUE)
            except FileNotFoundError:
                pass
