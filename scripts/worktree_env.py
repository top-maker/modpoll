"""Write the ignored env file that keeps linked worktrees' local stacks apart.

Run by `mise run deps`. In a linked worktree it writes ENV_FILE with Compose
project names `<default>-<directory name>` and host ports `<default> + 10 * k`,
where k = 1 + (POSIX cksum of the directory name mod 99). The main checkout
keeps the defaults and gets no file. An existing file is left alone, so a
manual override survives; two directory names with the same k bind the same
ports, so rename one worktree or edit the ports in its file. `mise run dev`,
`dev:modsim` and `clean` load the file.
"""

import re
import subprocess
from pathlib import Path

ENV_FILE = ".env.worktree"
PROJECTS = {"MODPOLL_PROJECT": "modpoll", "MODSIM_LAB_PROJECT": "modsim-lab"}
PORTS = {"MODPOLL_MODSIM_PORT": 5020, "MODPOLL_MQTT_PORT": 18883, "MODSIM_LAB_PORT": 5020}


def _run(cmd, *, input=None):
    """Run a command and return its stdout, exiting with stderr context on failure."""
    result = subprocess.run(cmd, input=input, capture_output=True, text=True)
    if result.returncode != 0:
        raise SystemExit(f"worktree_env: {' '.join(cmd)} failed (exit {result.returncode}): {result.stderr.strip()}")
    return result.stdout


def rev_parse(*args):
    return _run(["git", "rev-parse", "--path-format=absolute", *args]).strip()


def is_linked_worktree():
    return rev_parse("--git-dir") != rev_parse("--git-common-dir")


def stable_hash(name):
    return int(_run(["cksum"], input=name).split()[0])


def port_step(name):
    """The offset added to every default host port for a worktree directory name."""
    return 10 * (1 + stable_hash(name) % 99)


def derive(name):
    """The Compose project names and host ports for a worktree directory name."""
    step = port_step(name)
    slug = re.sub(r"[^a-z0-9_-]", "-", name.lower())
    values = {key: f"{default}-{slug}" for key, default in PROJECTS.items()}
    values.update({key: str(default + step) for key, default in PORTS.items()})
    return values


def main():
    root = Path(rev_parse("--show-toplevel"))
    target = root / ENV_FILE
    if not is_linked_worktree() or target.exists():
        return
    values = derive(root.name)
    target.write_text("".join(f"{key}={value}\n" for key, value in values.items()))
    print(f"worktree_env: wrote {ENV_FILE}: {values['MODPOLL_PROJECT']}, ports +{port_step(root.name)}")


if __name__ == "__main__":
    main()
