"""
The local file where issued tenant API keys are handed over (Phase 3 record
3.7, 3.D6, 3.D7): .tenant-keys/<prod|test|local>/<tenant_id>.txt, git-ignored,
directory 0700 and file 0600.

One line per key, tab-separated: scope, key_id (start of the key's hash, as
shown by scripts/tenant_keys.py list), label, plaintext. A revoked key's line
is kept and prefixed with "# REVOKED <date> ", so the file stays an accurate
record of which keys still work. Lines starting with "#" are comments.
"""
import os
from datetime import datetime

ENV_LABELS = {"nh_": "prod", "nh_test_": "test"}
REVOKED_MARK = "# REVOKED"


def keys_file_path(keys_dir, tenant_id, table_prefix):
    env = ENV_LABELS.get(table_prefix or "", "local")
    return os.path.join(keys_dir, env, f"{tenant_id}.txt")


def _secure(path):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    for d in (os.path.dirname(os.path.dirname(path)), os.path.dirname(path)):
        os.chmod(d, 0o700)


def append_keys(path, tenant_id, entries):
    """Append [(scope, key_id, label, plaintext)], owner-only, flushed to disk."""
    _secure(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    os.chmod(path, 0o600)
    with os.fdopen(fd, "a") as fh:
        fh.write(f"# {tenant_id}: keys issued {datetime.now().isoformat(timespec='seconds')}\n")
        for scope, key_id, label, plaintext in entries:
            fh.write(f"{scope}\t{key_id}\t{label}\t{plaintext}\n")
        fh.flush()
        os.fsync(fh.fileno())


def read_keys(path):
    """[(scope, key_id, label, plaintext, revoked)] for every key line in the file."""
    rows = []
    if not os.path.isfile(path):
        return rows
    with open(path) as fh:
        for line in fh:
            line = line.rstrip("\n")
            revoked = line.startswith(REVOKED_MARK)
            if revoked:
                line = line.split(" ", 3)[3] if line.count(" ") >= 3 else ""
            elif not line.strip() or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) == 4:
                rows.append((*parts, revoked))
    return rows


def mark_revoked(path, key_id):
    """Prefix the key's line with "# REVOKED <date> ". Returns True if a line was marked."""
    if not os.path.isfile(path):
        return False
    with open(path) as fh:
        lines = fh.readlines()
    today = datetime.now().date().isoformat()
    marked = False
    for i, line in enumerate(lines):
        parts = line.split("\t")
        if not line.startswith("#") and len(parts) == 4 and parts[1] == key_id:
            lines[i] = f"{REVOKED_MARK} {today} {line}"
            marked = True
    if marked:
        tmp = f"{path}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.writelines(lines)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    return marked
