"""`python -m installer` -> the modern React installer (pywebview window).

Flags:
  --cli        no-GUI install (same flow, streamed to the terminal) for headless boxes.
  --self-test  start the (frozen) interpreter, import the bundled modules and exit 0 —
               no window, no install. CI runs it on the oldest distros we promise.

On Linux the window needs a display and a GTK/WebKit (or Qt) backend. When either is
missing the installer explains why and offers the terminal install instead of dying
with a traceback (#62).
"""
from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys

HELP_TEXT = "{reason}.\n\nYou can install from the terminal instead:\n  {exe} --cli\n"


def _exe() -> str:
    # The AppImage runtime exports APPIMAGE (the .AppImage path); argv[0] would be the
    # binary inside the temporary mount, useless to copy-paste.
    return os.environ.get("APPIMAGE") or sys.argv[0] or "NammaAgentInstaller"


def cli_install() -> int:
    from installer import core
    dest = core.default_install_dir()
    core.bootstrap(dest, print)
    core.create_shortcuts(dest, print)
    print(f"\nInstalled to {dest}. Run the first-time setup:")
    print(f'  "{core.venv_python(dest)}" -m namma_agent --setup')
    return 0


def self_test() -> int:
    """Prove the interpreter loads (glibc!) and the bundle is complete, then exit."""
    import webview  # noqa: F401  — import only; no GUI backend is initialised

    from installer import core  # noqa: F401
    libc = " ".join(platform.libc_ver()).strip() or "n/a"
    print(f"installer self-test ok: python {platform.python_version()}, libc {libc}")
    return 0


def gui_unavailable_reason(env=None, system: "str | None" = None) -> "str | None":
    """Why the installer window can't open before even trying, or None."""
    if (system or platform.system()) != "Linux":
        return None
    env = os.environ if env is None else env
    if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        return "No graphical display was found (DISPLAY / WAYLAND_DISPLAY are not set)"
    return None


def is_missing_backend(exc: BaseException) -> bool:
    """pywebview raises WebViewException when no GTK/Qt backend can be loaded. Matched
    by name: its module moved between pywebview releases."""
    return type(exc).__name__ == "WebViewException"


def _desktop_alert(message: str) -> None:
    """Best effort: a double-clicked AppImage has no terminal, so stderr is invisible."""
    for cmd in (["zenity", "--error", "--no-wrap", "--title=Namma Agent Installer", f"--text={message}"],
                ["kdialog", "--title", "Namma Agent Installer", "--error", message]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, check=False, timeout=600)
            except Exception:  # noqa: BLE001
                pass
            return


def fallback(reason: str, *, interactive: bool, ask=input) -> int:
    message = HELP_TEXT.format(reason=reason, exe=_exe())
    print(message, file=sys.stderr)
    if not interactive:
        _desktop_alert(message)
        return 1
    try:
        answer = ask("Install from the terminal now? [Y/n] ")
    except EOFError:
        return 1
    if answer.strip().lower() in ("", "y", "yes"):
        return cli_install()
    return 1


def run(argv) -> int:
    if "--self-test" in argv:
        return self_test()
    if "--cli" in argv:
        return cli_install()
    interactive = sys.stdin is not None and sys.stdin.isatty()
    reason = gui_unavailable_reason()
    if reason:
        return fallback(reason, interactive=interactive)
    from installer.app import main
    try:
        main()
    except Exception as exc:  # noqa: BLE001
        if platform.system() != "Linux" or not is_missing_backend(exc):
            raise
        return fallback("The installer window needs a GTK/WebKit or Qt backend this build "
                        f"could not load ({exc})", interactive=interactive)
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
