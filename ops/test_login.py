"""Exercise the profile hook with a real PTY. Set QZYM_TEST_TLOG for recording."""

import json
import os
import pty
import pwd
import select
import signal
import subprocess
import tempfile
import termios
import time
import unittest
from pathlib import Path

OPS = Path(__file__).resolve().parent
AGENT = OPS.parent / "qzym-ssh-backend/agent"
TLOG = os.environ.get("QZYM_TEST_TLOG")


class Login(unittest.TestCase):
    def test_noninteractive(self):
        subprocess.run(
            ["bash", "-uc", '. "$1"; test -z "${QZYM_LOGIN_DONE:-}"', "test", OPS / "record.sh"],
            check=True,
        )

    def test_plain(self):
        self.login(False)

    @unittest.skipUnless(TLOG, "set QZYM_TEST_TLOG to the absolute path of tlog-rec")
    def test_recorded(self):
        self.login(True)

    def login(self, recorded):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        target = root / "SSH 管理"
        target.mkdir()
        rc = root / "profile"
        log = root / "tlog.json"
        uid = os.getuid()
        (root / str(uid)).write_text(
            json.dumps(
                dict(
                    uid=uid, username=pwd.getpwuid(uid).pw_name, mode="text", text="QZYM-once $(id)"
                )
            )
        )
        (root / "record").write_text(f"default={int(recorded)}\n")
        (root / "dashboard.py").write_text(
            (AGENT / "dashboard.py").read_text().replace("/run/qzym-ssh-login", str(root))
        )
        hook = (OPS / "record.sh").read_text()
        hook = hook.replace("/opt/qzym-ssh", str(root)).replace("/run/qzym-ssh-login", str(root))
        hook = hook.replace("/run/qzym-ssh-record", str(root / "record"))
        if recorded:
            hook = hook.replace("/usr/bin/tlog-rec", TLOG)
            (root / "recorder.py").write_text(
                (AGENT / "recorder.py")
                .read_text()
                .replace("/usr/bin/tlog-rec", TLOG)
                .replace('"--writer=journal"', f'"--writer=file", "--file-path={log}"')
                .replace('"-l"', f'"--noprofile", "--rcfile", "{rc}", "-i"')
            )
        (root / "hook").write_text(hook)
        rc.write_text(f'. {root}/hook\n. {root}/hook\nPS1="ready> "\n')
        pid, fd = pty.fork()
        if not pid:
            for name in ["QZYM_RECORDED", "QZYM_LOGIN_DONE"]:
                os.environ.pop(name, None)
            os.environ.update(
                TERM="xterm", SSH_TTY=os.ttyname(0), SSH_CONNECTION="127.0.0.1 1222 127.0.0.1 22"
            )
            os.execv("/bin/bash", ["bash", "--noprofile", "--rcfile", str(rc), "-i"])
        output = b""
        try:
            os.write(fd, f'clear && cd "{target}"\r'.encode())
            deadline = time.monotonic() + 10
            sent = False
            while time.monotonic() < deadline:
                if not select.select([fd], [], [], 0.2)[0]:
                    continue
                try:
                    data = os.read(fd, 16384)
                except OSError:
                    break
                if not data:
                    break
                output += data
                if not sent and b"ready> " in output:
                    sent = True
                    termios.tcsetwinsize(fd, (33, 107))
                    os.write(fd, b"sleep 0.1; pwd; stty size; exit\r")
            else:
                self.fail(f"shell timed out: {output!r}")
        finally:
            os.close(fd)
            if not os.waitpid(pid, os.WNOHANG)[0]:
                try:
                    os.kill(pid, signal.SIGHUP)
                except ProcessLookupError:
                    pass
                os.waitpid(pid, 0)
        self.assertEqual(output.count(b"QZYM-once $(id)"), 1, output)
        self.assertIn(f"{target}\r\n33 107\r\n".encode(), output)
        if recorded:
            self.assertIn("QZYM-once", log.read_text())


if __name__ == "__main__":
    unittest.main()
