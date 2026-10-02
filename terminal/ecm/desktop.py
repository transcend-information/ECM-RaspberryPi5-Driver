"""Launch an isolated ECM desktop terminal using the user's font family at 12 pt."""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile


MAX_CONFIG_BYTES = 256 * 1024
SYSTEM_CONFIGS = (Path("/etc/xdg/lxterminal/lxterminal.conf"),
                  Path("/usr/share/lxterminal/lxterminal.conf"))


def _font_at_12(value):
    # Pango descriptions end with a point size, or a size explicitly suffixed px.
    family = re.sub(r"\s+\d+(?:\.\d+)?(?:px)?\s*$", "", value.strip(), flags=re.I)
    return (family or "Monospace") + " 12"


def _resize_config(text):
    """Preserve all other preferences and comments; edit font only in [general]."""
    lines = text.splitlines()
    general = False
    found_general = False
    found_font = False
    output = []
    for line in lines:
        section = re.match(r"^\s*\[([^]]+)\]\s*$", line)
        if section:
            if general and not found_font:
                output.append("fontname=Monospace 12")
                found_font = True
            general = section.group(1).lower() == "general"
            found_general |= general
        font = re.match(r"^(\s*fontname\s*=\s*)(.*)$", line, re.I) if general else None
        if font:
            line = font.group(1) + _font_at_12(font.group(2))
            found_font = True
        output.append(line)
    if not found_general:
        output.extend(["", "[general]", "fontname=Monospace 12"])
    elif general and not found_font:
        output.append("fontname=Monospace 12")
    return "\n".join(output) + "\n"


def _prepare_config(home, environment, system_configs=SYSTEM_CONFIGS):
    configured = environment.get("XDG_CONFIG_HOME")
    original = Path(configured) if configured and Path(configured).is_absolute() else home / ".config"
    candidates = (original / "lxterminal/lxterminal.conf", *system_configs)
    text = "[general]\nfontname=Monospace 10\n"
    for source in candidates:
        try:
            with source.open("rb") as stream:
                data = stream.read(MAX_CONFIG_BYTES + 1)
        except FileNotFoundError:
            continue
        if len(data) > MAX_CONFIG_BYTES:
            raise ValueError("LXTerminal configuration exceeds the size limit")
        text = data.decode("utf-8")
        break
    private = home / ".config/transcend-ecm/terminal-profile"
    target = private / "lxterminal/lxterminal.conf"
    for item in (target, *target.parents):
        if item.is_symlink():
            raise ValueError("ECM terminal configuration path must not contain symbolic links")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".lxterminal-", dir=target.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(_resize_config(text))
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return private


def _restored_child(child_argv, args, environment):
    command = ["/usr/bin/env"]
    if "XDG_CONFIG_HOME" in environment:
        command.append("XDG_CONFIG_HOME=" + environment["XDG_CONFIG_HOME"])
    else:
        command.extend(["-u", "XDG_CONFIG_HOME"])
    return command + list(child_argv) + list(args)


def launch(args, child_argv=None, *, environment=None, home=None, runner=None, which=None,
           system_configs=SYSTEM_CONFIGS):
    """Start a desktop emulator; CLI and all camera operations stay in the child."""
    environment = dict(os.environ if environment is None else environment)
    home = Path.home() if home is None else Path(home)
    runner = subprocess.call if runner is None else runner
    which = shutil.which if which is None else which
    child_argv = ["/usr/bin/ecm-camera", "--desktop-child"] if child_argv is None else list(child_argv)
    terminal = which("lxterminal")
    if terminal:
        try:
            private = _prepare_config(home, environment, system_configs)
            terminal_environment = {**environment, "XDG_CONFIG_HOME": str(private)}
            command = _restored_child(child_argv, args, environment)
            return runner([terminal, "--no-remote", "--title=ECM For Raspberry Pi",
                           "--command=" + shlex.join(command)], env=terminal_environment)
        except (OSError, ValueError, UnicodeError):
            # Keep the app usable when an emulator or local preference is unavailable.
            pass
    fallback = which("x-terminal-emulator")
    if fallback:
        try:
            return runner([fallback, "-e", *child_argv, "--desktop-font-warning", *args], env=environment)
        except OSError:
            pass
    print("Unable to open a desktop terminal. Run ecm-camera from an existing terminal.", file=sys.stderr)
    return 127
