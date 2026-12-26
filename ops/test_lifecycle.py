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
            PROFILE=root,
        )
        p = patch.multiple(m, **self.paths)
        p.start()
        self.addCleanup(p.stop)
        m.cfg = self.env
        self.envfile = "".join(k + "=" + v + "\n" for k, v in self.env.items())
        m.atomic(m.CONF, self.envfile)
        m.atomic(root / "docker-compose.yml", "name: qzym-ssh")

    def test_profile_migration(self):
        legacy = m.PROFILE / "90-qzym-ssh.sh"
        saved = m.PROFILE / "90-qzym-ssh.sh.qzym-original"
        original = (m.SCRIPT / "legacy-profile.txt").read_bytes()
        legacy.write_bytes(original + b"# custom\n")
        with self.assertRaises(ValueError):
            m.install_profile()
        self.assertFalse(saved.exists())
        legacy.write_bytes(original)
        with patch.object(m, "atomic", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                m.install_profile()
        self.assertEqual(legacy.read_bytes(), original)
        m.install_profile()
        m.install_profile()
        self.assertFalse(legacy.exists())
        self.assertEqual(saved.read_bytes(), original)
        self.assertEqual((m.PROFILE / "qzym-ssh.sh").read_bytes(), (m.SCRIPT / "record.sh").read_bytes())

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

    def test_image_permissions_under_checkout_masks(self):
        """96a182f: replay only the image's chmod operations on a private copy."""
        import re, subprocess
        from itertools import product

        recipe = (
            Path(__file__).resolve().parents[1] / "qzym-ssh-backend/Dockerfile"
        ).read_text()
        # Only accept literal modes and known relative paths, never execute Dockerfile shell.
        changes = re.findall(
            r"^RUN chmod (-R )?([0-7a-zA-Z+]+) (package\*\.json|src)(?: &&|$)",
            recipe.split("USER ")[0],
            re.M,
        )
        for file_mode, dir_mode in product(
            (0o600, 0o640, 0o644), (0o700, 0o750, 0o755)
        ):
            with (
                self.subTest(file=file_mode, folder=dir_mode),
                tempfile.TemporaryDirectory() as d,
            ):
                root = Path(d)
                folders = [root / "src", root / "src/sub"]
                files = [
                    root / name
                    for name in (
                        "package.json",
                        "package-lock.json",
                        "src/sub/module.js",
                    )
                ]
                for folder in folders:
                    folder.mkdir()
                    folder.chmod(dir_mode)
                for path in files:
                    path.touch()
                    path.chmod(file_mode)
                for recursive, mode, target in changes:
                    args = ["-R"] if recursive else []
                    subprocess.run(
                        ["chmod", *args, mode, *root.glob(target)], check=True
                    )
                for path in files:
                    self.assertTrue(path.stat().st_mode & 0o004, path)
                for folder in folders:
                    self.assertTrue(folder.stat().st_mode & 0o001, folder)

    def test_precheck_before_activation(self):
        m.atomic(m.ACTIVE, "abc123")

        def build_web(*args, **kw):
            if args[:2] == ("docker", "run") and "--env-file" not in args:
                web = next((m.R / "releases").glob("*/web"))
                (web / "index.html").write_text("new")
            elif "--env-file" in args:
                self.assertIn("27183:27183", args)
                self.assertIn("--read-only", args)
                self.assertIn(":memory:", args[-1])
                self.assertNotIn("-v", args)
                raise RuntimeError("image unreadable")

        with (
            patch.object(m.os, "geteuid", return_value=0),
            patch.object(m.shutil, "which", return_value="test"),
            patch.object(m, "cmd", side_effect=build_web),
            patch.object(m, "preflight"),
            patch.object(m, "prepare"),
            patch.object(m, "activate") as activate,
            patch.object(m, "compose"),
            patch.object(m.shutil, "copytree"),
        ):
            (m.R / "releases").mkdir()
            with self.assertRaisesRegex(RuntimeError, "image unreadable"):
                m.main("deploy", "publish")
            activate.assert_not_called()
            self.assertEqual(m.ACTIVE.read_text(), "abc123")
            self.assertFalse((m.R / "pending").exists())

    def test_diagnostics_on_unhealthy(self):
        release = "abc123"
        folder = m.R / "releases" / release / "agent"
        folder.mkdir(parents=True)
        for f in ("agent.py", "access.py"):
            (folder / f).write_text("test")
        with (
            patch.object(m, "system"),
            patch.object(m, "agent_check"),
            patch.object(m, "compose", side_effect=RuntimeError("unhealthy")),
            patch.object(m.subprocess, "run") as logs,
            patch.object(m, "publish") as publish,
        ):
            logs.return_value.stdout = "EACCES " + m.cfg["CLIENT_SECRET"]
            with self.assertRaisesRegex(RuntimeError, "unhealthy"):
                m.activate(release)
            publish.assert_not_called()
            path = m.R / "backend-failure-abc123.log"
            self.assertEqual(path.read_text(), "EACCES [已隐藏]")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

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
                "agent/dashboard.py",
                "agent/recorder.py",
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
            for name in ("dashboard.py", "recorder.py"):
                self.assertEqual((m.OPT / name).read_text(), "test")
                self.assertEqual((m.OPT / name).stat().st_mode & 0o777, 0o644)
            self.assertTrue((m.DATA / "main.db").exists())
            self.assertTrue((m.HOST / "events.db").exists())
            self.assertFalse((m.HOST / "lease.json").exists())
            self.assertEqual((self.site / "index.html").read_text(), "test")
            self.assertEqual(m.load(m.CONF)["CLIENT_SECRET"], "fixture")


if __name__ == "__main__":
    unittest.main()
