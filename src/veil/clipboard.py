"""Cross-platform clipboard helpers with native Windows PowerShell fallback."""

from __future__ import annotations

import platform
import shutil
import subprocess


def read_clipboard() -> str:
    try:
        import pyperclip  # type: ignore

        return str(pyperclip.paste())
    except Exception:
        pass

    system = platform.system()
    if system == "Windows":
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Get-Clipboard -Raw"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return proc.stdout
    if system == "Darwin" and shutil.which("pbpaste"):
        proc = subprocess.run(["pbpaste"], capture_output=True, text=True, encoding="utf-8", check=True)
        return proc.stdout
    for cmd in (["xclip", "-selection", "clipboard", "-o"], ["xsel", "--clipboard", "--output"]):
        if shutil.which(cmd[0]):
            proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", check=True)
            return proc.stdout

    raise RuntimeError("No clipboard backend available. Install pyperclip (`pip install pyperclip`).")


def write_clipboard(text: str) -> None:
    try:
        import pyperclip  # type: ignore

        pyperclip.copy(text)
        return
    except Exception:
        pass

    system = platform.system()
    if system == "Windows":
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value ([Console]::In.ReadToEnd())"],
            input=text,
            text=True,
            encoding="utf-8",
            check=True,
        )
        return
    if system == "Darwin" and shutil.which("pbcopy"):
        subprocess.run(["pbcopy"], input=text, text=True, encoding="utf-8", check=True)
        return
    for cmd in (["xclip", "-selection", "clipboard", "-i"], ["xsel", "--clipboard", "--input"]):
        if shutil.which(cmd[0]):
            subprocess.run(cmd, input=text, text=True, encoding="utf-8", check=True)
            return

    raise RuntimeError("No clipboard backend available. Install pyperclip (`pip install pyperclip`).")
