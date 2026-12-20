import os
import sys
import tempfile

import pytest

from vvm.utils import lock


@pytest.mark.skipif(sys.platform == "win32", reason="Windows temp dirs are per user")
@pytest.mark.skipif(sys.platform != "win32" and os.geteuid() == 0, reason="root can write any file")
def test_lock_ignores_other_users_lock_file(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    monkeypatch.setattr(lock, "_locks", {})
    other_lock = tmp_path / ".vvm-lock-9.9.9"
    other_lock.touch()
    other_lock.chmod(0o444)

    process_lock = lock.get_process_lock("9.9.9")
    assert process_lock.acquire(False)
    process_lock.release()
