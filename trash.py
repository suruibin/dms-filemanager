#!/usr/bin/env python3
"""Trash helper for the DMS file manager plugin.

`gio trash` moves a file into the trash directory of the volume it lives on:
the home trash for the home volume, and <mount>/.Trash-<uid> or
<mount>/.Trash/<uid> for every other mount. The plugin used to read only
~/.local/share/Trash/files, so files deleted from another mount (for example
/projects) never showed up in its Trash view.

Usage:
  trash.py list               print a JSON array of every trashed entry
  trash.py restore <path>     move <path> back to its recorded original path
  trash.py delete <path>      permanently delete <path> and its .trashinfo
  trash.py empty              permanently delete every entry in every trash
"""
import json
import os
import re
import shutil
import sys
import urllib.parse


def _unescape_mount_point(value):
    # /proc/self/mountinfo octal-escapes characters such as spaces (\040).
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


def trash_roots():
    """Every existing trash root, home first (duplicates removed)."""
    home = os.path.expanduser("~")
    candidates = [os.path.join(home, ".local/share/Trash")]
    uid = os.getuid()
    try:
        with open("/proc/self/mountinfo", "r", errors="replace") as f:
            for line in f:
                fields = line.split()
                if len(fields) <= 4:
                    continue
                mount = _unescape_mount_point(fields[4])
                candidates.append(os.path.join(mount, ".Trash-%d" % uid))
                candidates.append(os.path.join(mount, ".Trash", str(uid)))
    except OSError:
        pass

    roots = []
    seen = set()
    for root in candidates:
        root = os.path.normpath(root)
        if root in seen:
            continue
        seen.add(root)
        if os.path.isdir(os.path.join(root, "files")):
            roots.append(root)
    return roots


def trash_root_for(path):
    parent = os.path.dirname(os.path.normpath(path))
    if os.path.basename(parent) != "files":
        return None
    return os.path.dirname(parent)


def info_path_for(path):
    root = trash_root_for(path)
    if root is None:
        return None
    return os.path.join(root, "info",
                        os.path.basename(os.path.normpath(path)) + ".trashinfo")


def original_path(path):
    """Resolve the original location recorded in the matching .trashinfo."""
    info = info_path_for(path)
    if info is None or not os.path.isfile(info):
        return None
    raw = None
    try:
        with open(info, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("Path="):
                    raw = line[5:].rstrip("\r\n")
                    break
    except OSError:
        return None
    if not raw:
        return None

    decoded = urllib.parse.unquote(raw)
    if decoded.startswith("/"):
        return os.path.normpath(decoded)

    # Relative Path= values are relative to the mount that owns the trash
    # directory (.Trash-<uid> or .Trash/<uid> is directly under that mount).
    root = trash_root_for(path)
    if os.path.basename(root).startswith(".Trash-"):
        mount = os.path.dirname(root)
    elif os.path.basename(os.path.dirname(root)) == ".Trash":
        mount = os.path.dirname(os.path.dirname(root))
    else:
        mount = os.path.dirname(root)
    return os.path.normpath(os.path.join(mount, decoded))


def cmd_list():
    items = []
    for root in trash_roots():
        files_dir = os.path.join(root, "files")
        try:
            names = os.listdir(files_dir)
        except OSError:
            continue
        for name in names:
            path = os.path.join(files_dir, name)
            try:
                st = os.lstat(path)
            except OSError:
                continue
            items.append({
                "path": path,
                "name": name,
                "isDir": os.path.isdir(path) and not os.path.islink(path),
                "size": st.st_size,
                "mtime": st.st_mtime,
                "root": root,
            })
    sys.stdout.write(json.dumps(items))
    return 0


def cmd_restore(path):
    if not os.path.lexists(path):
        print("NOINFO")
        return 2
    dest = original_path(path)
    if dest is None:
        print("NOINFO")
        return 2
    if os.path.lexists(dest):
        print("CONFLICT:" + dest)
        return 1
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.move(path, dest)
        info = info_path_for(path)
        if info:
            try:
                os.remove(info)
            except OSError:
                pass
        print("OK:" + dest)
        return 0
    except OSError as e:
        print("ERROR:" + str(e))
        return 3


def cmd_delete(path):
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)
        info = info_path_for(path)
        if info:
            try:
                os.remove(info)
            except OSError:
                pass
        print("OK")
        return 0
    except OSError as e:
        sys.stderr.write(str(e))
        return 1


def cmd_empty():
    errors = []
    for root in trash_roots():
        for sub in ("files", "info"):
            directory = os.path.join(root, sub)
            try:
                names = os.listdir(directory)
            except OSError:
                continue
            for name in names:
                target = os.path.join(directory, name)
                try:
                    if os.path.isdir(target) and not os.path.islink(target):
                        shutil.rmtree(target)
                    else:
                        os.remove(target)
                except OSError as e:
                    errors.append(str(e))
    if errors:
        print("ERROR:" + "; ".join(errors[:3]))
        return 1
    print("OK")
    return 0


def main(argv):
    if len(argv) < 2:
        sys.stderr.write(__doc__)
        return 64
    command = argv[1]
    if command == "list":
        return cmd_list()
    if command == "restore" and len(argv) >= 3:
        return cmd_restore(argv[2])
    if command == "delete" and len(argv) >= 3:
        return cmd_delete(argv[2])
    if command == "empty":
        return cmd_empty()
    sys.stderr.write("invalid arguments\n")
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv))
