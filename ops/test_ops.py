import sys, unittest, tempfile, sqlite3, tarfile, json, socket
from pathlib import Path
from unittest.mock import patch
import archive as ar

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "qzym-ssh-backend/agent"))
import agent, access


class Archive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.src = self.root / "dir with spaces 中文"
        for name in ar.REQUIRED:
            path = self.src / name
            path.parent.mkdir(exist_ok=True, parents=True)
            if name not in ar.TABLES:
                path.write_text("test")
        counts = {}
        for name, tables in ar.TABLES.items():
            db = sqlite3.connect(self.root / name)
            db.execute("PRAGMA journal_mode=WAL")
            for table in [*tables, "sessions"]:
                db.execute("CREATE TABLE " + table + "(name text)")
                db.execute("INSERT INTO " + table + ' VALUES("fixture")')
            db.commit()
            counts[name] = ar.snapshot(self.root / name, self.src / name)
            db.close()
        self.file = self.root / "test.tar.gz"
        self.dest = self.root / "out"
        ar.pack(
            self.src,
            self.file,
            dict(counts=counts, image="sha256:" + "a" * 64, release="abc123"),
        )

    def test_roundtrip(self):
        self.assertEqual(
            ar.verify(self.file, self.dest)["counts"]["main.db"]["operations"], 1
        )
        db = sqlite3.connect(self.dest / "main.db")
        self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone()[0], 0)
        db.close()

    def test_truncate(self):
        self.file.write_bytes(self.file.read_bytes()[:-6])
        with self.assertRaises((EOFError, OSError)):
            ar.verify(self.file, self.dest)

    def test_checksum(self):
        Path(str(self.file) + ".sha256").write_text("bad")
        with self.assertRaises(ValueError):
            ar.verify(self.file, self.dest)

    def test_bad_entries(self):
        for n, name in enumerate(["../file", "/root/test", "config.env"]):
            path = self.root / (str(n) + ".tar.gz")
            with tarfile.open(path, "w:gz") as tar:
                tar.add(self.src / "config.env", name if n != 1 else "../bad")
            with self.assertRaises(ValueError):
                ar.verify(path, self.root / str(n))

    def test_tamper(self):
        (self.src / "config.env").write_text("modified")
        with tarfile.open(self.file, "w:gz") as tar:
            for f in self.src.rglob("*"):
                if f.is_file():
                    tar.add(f, f.relative_to(self.src).as_posix())
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            ar.verify(self.file, self.dest)


class Agent(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for module, key, path in [
            (agent, "DB", "events.db"),
            (agent, "ROOT", "."),
            (agent, "FLAG", "record"),
            (access, "ROOT", "."),
            (access, "LEASE", "lease.json"),
        ]:
            p = patch.object(module, key, self.root / path)
            p.start()
            self.addCleanup(p.stop)
        agent.initialize()

    def test_login_and_retention(self):
        with agent.connect() as db:
            for i in range(2):
                agent.journal(
                    db,
                    dict(
                        _UID="0",
                        _COMM="sshd",
                        __CURSOR="a",
                        __REALTIME_TIMESTAMP="1000000",
                        MESSAGE="Accepted publickey for demo from 192.0.2.1 port 1323",
                    ),
                )
        self.assertEqual(len(agent.dispatch("history", {})), 1)
        agent.dispatch("clean", {})
        self.assertEqual(agent.dispatch("history", {}), [])

    def test_policy(self):
        with self.assertRaises(ValueError):
            agent.dispatch("policy", dict(agent.DEFAULT, days=-1))
        agent.dispatch("policy", dict(agent.DEFAULT, record=True))
        self.assertTrue(agent.FLAG.is_file())
        agent.dispatch("policy", dict(agent.DEFAULT, overrides={"root": True}))
        self.assertEqual(agent.FLAG.read_text(), "default=0\n0=1\n")
        agent.dispatch(
            "policy", dict(agent.DEFAULT, record=True, overrides={"root": False})
        )
        self.assertEqual(agent.FLAG.read_text(), "default=1\n0=0\n")
        with self.assertRaises(ValueError):
            agent.dispatch(
                "policy", dict(agent.DEFAULT, overrides={"not/a/user": True})
            )

    def test_trends(self):
        with agent.connect() as db:
            for stamp in [59, 60, 89, 90, 119, 120]:
                agent.event(db, stamp, "success", "test", "")
            agent.event(db, 100, "failed", "test", "")
        self.assertEqual(
            agent.dispatch("trends", dict(start=60, end=120, step=60, offset=30)),
            [
                dict(bucket=30, type="success", count=2),
                dict(bucket=90, type="failed", count=1),
                dict(bucket=90, type="success", count=2),
            ],
        )
        for step in [0, 61, 60]:
            with self.assertRaises(ValueError):
                agent.dispatch("trends", dict(start=60, end=999999, step=step))

    def test_tlog(self):
        with agent.connect() as db:
            agent.journal(
                db,
                dict(
                    _EXE="/usr/bin/tlog-rec",
                    _PID="32",
                    _UID="0",
                    _SYSTEMD_SESSION="3",
                    __REALTIME_TIMESTAMP="2000000",
                    __CURSOR="i",
                    MESSAGE=json.dumps(
                        dict(
                            rec="rec",
                            pos=500,
                            timing="=80x24>2",
                            in_txt="not stored",
                            out_txt="OK",
                        )
                    ),
                ),
            )
        frames = agent.dispatch("frames", dict(rec="0-rec"))
        self.assertEqual(frames[0]["output"], "OK")
        self.assertNotIn("not stored", json.dumps(frames))

    def test_guards(self):
        with patch.object(
            access, "sessions", return_value=[{"user": "root", "key": "A"}]
        ):
            with self.assertRaises(ValueError):
                access.disconnect("B", "root")
            with self.assertRaises(ValueError):
                access.disconnect("A", "")
        with patch.object(access, "account"):
            with self.assertRaises(ValueError):
                access.manage("on", {"minutes": 0})
            with self.assertRaises(ValueError):
                access.manage("reset", {})

    def test_expiration(self):
        access.write(access.LEASE, {"until": 1})
        with patch.object(access, "revoke") as r:
            access.expire()
            r.assert_called_once()

    @unittest.skipUnless(hasattr(socket, "AF_UNIX"), "Unix socket")
    def test_socket(self):
        path = str(self.root / "agent.sock")
        with agent.socketserver.ThreadingUnixStreamServer(
            path, agent.Handler
        ) as server:
            with socket.socket(socket.AF_UNIX) as s:
                s.connect(path)
                s.sendall(b'{"op":"history"}\n')
                server.handle_request()
                self.assertEqual(json.loads(s.recv(100)), {"data": []})


if __name__ == "__main__":
    unittest.main()
