"""Select the local storage adapter without loading a guest runtime."""

import os
from pathlib import Path

WINDOWS = os.name == "nt"
if WINDOWS:
    from .windows import Folder, host
else:
    from .linux import Folder, host


def connect(name: str, path: Path):
    if name == "folder":
        return Folder(path)
    if name == "vm":
        if WINDOWS:
            raise ValueError("The RV64 guest requires Linux")
        from .guest import Records

        return Records(path)
    raise ValueError("Use folder or vm")


def attach(workspace, name, path):
    if name in workspace.stores:
        raise ValueError(f"Detach {name} before replacing it")
    return workspace.attach(name, connect(name, path.expanduser()))
