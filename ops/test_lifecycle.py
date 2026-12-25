"""Exercise real files, snapshots and release switches without touching Docker or /etc."""

import os, sqlite3, unittest, tempfile, socket
from pathlib import Path
from unittest.mock import patch
import manage as m


class Lifecycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name) / "项目 with spaces"
        root.mkdir()
        root.chmod(0o700)
        self.site = Path(temp.name) / "www/qzym/index"
        self.site.mkdir(parents=True)
        runtime = root / ".runtime"
        runtime.mkdir()
        self.env = dict(
            ORIGIN="https://ssh.qzym.top",
            CLIENT_ID="id",
            CLIENT_SECRET="fixture",
            ISSUER="https://login.example/oidc",
            ADMINS="test",
            SESSION_SECRET="a" * 48,
            PORT="18301",
            APP_ID="27183",
            SITE=str(self.site),
        )
        self.paths = dict(
            BASE=root,
            R=runtime,
            HOST=runtime / "host",
            DATA=runtime / "database",
            CONF=root / ".env",
            BACK=root / "backups",
            ACTIVE=runtime / "active",
            LINK=root / "link",
            OPT=root / "opt",
        )
        p = patch.multiple(m, **self.paths)
        p.start()
        self.addCleanup(p.stop)
        m.cfg = self.env
        self.envfile = "".join(k + "=" + v + "\n" for k, v in self.env.items())
        m.atomic(m.CONF, self.envfile)
        m.atomic(root / "docker-compose.yml", "name: qzym-ssh")

    def test_status_and_update_guard(self):
        m.atomic(m.ACTIVE, "abc123")
        with (
            patch.object(m.os, "geteuid", return_value=0),
            patch.object(m.shutil, "which", return_value="test"),
            patch.object(m, "cmd"),
            patch.object(m, "out", return_value=" M file"),
        ):
            with self.assertRaisesRegex(ValueError, "工作区"):
                m.main("deploy", "update")

    def test_port_and_conflicts(self):
        class Root:
            st_uid = 0
            st_mode = 0o700

        real = Path.stat

        def stat(path, *a, **kw):
            return (
                Root() if path == m.BASE and not a and not kw else real(path, *a, **kw)
            )

        with (
            patch.object(Path, "stat", stat),
            patch.object(m, "out", return_value=""),
            socket.socket() as sock,
        ):
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            self.env["PORT"] = str(sock.getsockname()[1])
            with self.assertRaises(OSError):
                m.preflight(True)
        with (
            patch.object(Path, "stat", stat),
            patch.object(m, "out", side_effect=["", "", "cid", "/other"]),
        ):
            with self.assertRaisesRegex(ValueError, "容器名称冲突"):
                m.preflight(True)

    def test_backup_restore(self):
        release = "abc123"

        def fake_cmd(*args, **kw):
            if args[:3] == ("docker", "image", "save"):
                args[4].write_bytes(b"fixture")
            return 0

        def fake_out(*args, **kw):
            if "{{.Size}}" in args:
                return "7"
            return "sha256:" + "a" * 64

        with (
            patch.object(os, "chown"),
            patch.object(m, "out", side_effect=fake_out),
            patch.object(m, "cmd", side_effect=fake_cmd),
            patch.object(m, "preflight"),
            patch.object(m, "system"),
            patch.object(m, "agent_check"),
            patch.object(m, "compose"),
        ):
            m.prepare()
            folder = m.R / "releases" / release
            for name in (
                "agent/agent.py",
                "agent/access.py",
                "web/index.html",
                "web/assets/bundle.js",
            ):
                f = folder / name
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text("test")
            for name, tables in m.TABLES.items():
                db = sqlite3.connect((m.DATA if name == "main.db" else m.HOST) / name)
                for t in [*tables, "sessions"]:
                    db.execute("CREATE TABLE " + t + "(name text)")
                    db.execute("INSERT INTO " + t + ' VALUES("fixture")')
                db.commit()
                db.close()
            m.activate(release)
            m.backup()
            archive = m.choose()
            with self.assertRaisesRegex(ValueError, "拒绝覆盖"):
                m.restore(archive, False)
            m.R.rename(m.BASE / "old")
            m.CONF.rename(m.BASE / "old.env")
            m.R.mkdir()
            m.restore(archive, False)
            self.assertEqual(m.ACTIVE.read_text(), release)
            self.assertTrue((m.DATA / "main.db").exists())
            self.assertTrue((m.HOST / "events.db").exists())
            self.assertFalse((m.HOST / "lease.json").exists())
            self.assertEqual((self.site / "index.html").read_text(), "test")
            self.assertEqual(m.load(m.CONF)["CLIENT_SECRET"], "fixture")


if __name__ == "__main__":
    unittest.main()
