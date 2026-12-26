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
            (agent.dashboard, "DISPLAYS", "displays"),
            (agent.dashboard, "ORIGINAL", "legacy"),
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

    def test_no_tty_session_uses_audit_id_not_logind_id(self):
        fields = "Service=sshd\nName=ai-002\nLeader=912\nAudit=37\nTimestampMonotonic=8000000"
        with patch.object(access, "run", side_effect=["860 1001 ai-002", fields]), patch.object(
            access.time, "time", return_value=150
        ), patch.object(access.time, "monotonic", return_value=11):
            session = access.sessions()[0]
        self.assertEqual(session["auditId"], "37")
        self.assertEqual(session["id"], "860")
        self.assertEqual(session["tty"], "")
        self.assertEqual(session["since"], 147)

    def test_activity_without_terminal(self):
        from types import SimpleNamespace

        lines = [
            'type=SYSCALL msg=audit(120.001:5): pid=96 ppid=92 auid=1001 euid=0 ses=7 tty=(none) exe="/usr/bin/ls" success=yes exit=0 key="qzym_exec"',
            'type=SYSCALL msg=audit(120.002:6): auid=1001 ses=71 tty=pts0 exe="/bin/bash" key="qzym_exec"',
            'type=EXECVE msg=audit(120.002:6): argc=3 a0="bash" a1="-c" a2="password=private"',
            'type=EXECVE msg=audit(120.001:5): argc=3 a0="ls" a1="-la" a2="/tmp"',
            'type=CWD msg=audit(120.001:5): cwd=2F746D702FE4B8AD',
            'type=PROCTITLE msg=audit(120.001:5): proctitle=private',
            'type=SYSCALL msg=audit(121.002:7): auid=1001 ses=7 exe="/usr/bin/vim" key="qzym_file"',
            'type=PATH msg=audit(121.002:7): name="/etc/" nametype=PARENT',
            'type=PATH msg=audit(121.002:7): name="/etc/sudoers" nametype=NORMAL',
            'type=SYSCALL msg=audit(121.002:8): auid=4294967295 key="qzym_exec"',
        ]
        with tempfile.TemporaryFile() as stream, agent.connect() as db, patch(
            "pwd.getpwuid", return_value=SimpleNamespace(pw_name="ai-002")
        ):
            stream.write(("\n".join(lines) + "\n").encode())
            stream.seek(0)
            for item in agent.activity.records(stream):
                agent.audit(db, item)
            self.assertNotIn("private", str(list(db.iterdump())))
            agent.event(db, 110, "exec", "ai-002", 'exe="/bin/cat" ses=7 tty=pts0')
            agent.event(db, 115, "exec", "ai-0020", 'exe="/bin/cat" ses=7')
        result = agent.dispatch("history", dict(user="ai-002", ses="7"))
        self.assertEqual(len(result), 3)
        self.assertEqual(result[0]["audit"]["path"], "/etc/sudoers")
        self.assertEqual(result[1]["detail"], "ls -la /tmp")
        self.assertEqual(result[1]["audit"]["cwd"], "/tmp/中")
        self.assertEqual(result[1]["audit"]["tty"], "(none)")
        self.assertEqual(result[1]["audit"]["euid"], "0")
        self.assertEqual(result[2]["detail"], "/bin/cat")
        self.assertEqual(agent.dispatch("history", dict(user="ai-002", ses="71"))[0]["detail"], "bash -c …")

    def test_history_export_snapshot(self):
        with agent.connect() as db:
            for i in range(405):
                agent.event(db, 100 + i % 2, "exec", "ai-002", "test")
            agent.event(db, 100, "exec", "root", "test")
            agent.event(db, 100, "exec", "ai-005", "other")
        d = dict(ai="1", start=100, end=101, q="test")
        snap = agent.dispatch("history_snapshot", d)
        self.assertEqual(snap["total"], 405)
        with agent.connect() as db:
            agent.event(db, 100, "exec", "ai-002", "test")
        ids = []
        d.update(last=-1, after=0, until=snap["until"])
        for _ in range(3):
            rows = agent.dispatch("history_export", d)
            ids.extend((r["ts"], r["id"]) for r in rows)
            d.update(last=ids[-1][0], after=ids[-1][1])
        self.assertEqual(ids, sorted(set(ids)))
        self.assertEqual(len(ids), 405)
        # A live insert between reads must not shift the older replay page.
        first = agent.dispatch("history", {"user": "ai-002"})
        with agent.connect() as db:
            agent.event(db, 105, "exec", "ai-002", "new")
        older = agent.dispatch("history", dict(
            user="ai-002", beforeTs=first[-1]["ts"], beforeId=first[-1]["id"]
        ))
        expected = agent.dispatch("history", dict(user="ai-002", offset=201))
        self.assertEqual(older, expected)
        self.assertEqual(len(older), 200)

    def test_history_pages(self):
        from itertools import product

        with agent.connect() as db:
            db.executemany(
                "INSERT INTO events(ts,type,user,detail) VALUES (?,?,?,?)",
                (
                    (
                        i * 37 % 120,
                        "exec" if i % 3 else "file",
                        f"ab{i % 7}",
                        "中" if i % 2 else None,
                    )
                    for i in range(12000)
                ),
            )
        with patch.object(agent, "connect", return_value=db):
            for kind, query, offset in product(
                ("", "file", "absent"), ("", "中", "_b%", "AB3"), (-1, 200)
            ):
                with self.subTest(kind=kind, query=query, offset=offset):
                    # Original query, including LIKE wildcards and timestamp ties.
                    expected = db.execute(
                        """SELECT id,ts,type,user,detail FROM events WHERE
                        (?='' OR type=?) AND (user LIKE ? OR detail LIKE ?) AND ts>=10 AND ts<=100
                        ORDER BY ts DESC,id DESC LIMIT 200 OFFSET ?""",
                        (kind, kind, f"%{query}%", f"%{query}%", max(0, offset)),
                    )
                    self.assertEqual(
                        agent.dispatch(
                            "history",
                            dict(type=kind, q=query, offset=offset, start=10, end=100),
                        ),
                        list(map(dict, expected)),
                    )
            # Bound work, not wall time. A full scan of 12000 rows exceeds this budget.
            for kind in ("", "file", "absent"):
                with self.subTest(first_page=kind):
                    ticks = []
                    db.set_progress_handler(lambda: ticks.append(1), 1000)
                    try:
                        agent.dispatch("history", dict(type=kind))
                    finally:
                        db.set_progress_handler(None, 0)
                    self.assertLess(len(ticks), 20)

    def test_bucket_contains_each_event_even_before_local_epoch(self):
        from collections import Counter
        from itertools import product

        stamps = [0, 1, 59, 60, 61, 86399, 86400]
        with agent.connect() as db:
            for ts in stamps:
                agent.event(db, ts, "success", "demo", "")
        for step, offset in product(
            (60, 900, 86400, 604800), (-86400, -3600, -1, 0, 19800)
        ):
            with self.subTest(step=step, offset=offset):
                rows = agent.dispatch(
                    "trends", dict(start=0, end=86401, step=step, offset=offset)
                )
                counts = Counter((ts + offset) // step * step - offset for ts in stamps)
                self.assertEqual(
                    [(r["bucket"], r["count"]) for r in rows], sorted(counts.items())
                )

    def test_login_display(self):
        import os, pwd, io, contextlib

        uid = os.getuid()
        name = pwd.getpwuid(uid).pw_name
        user = dict(username=name, uid=uid)
        item = dict(user, mode="text", text="欢迎\n$(id) %s")
        from types import SimpleNamespace
        user_info = SimpleNamespace(pw_uid=uid, pw_shell="/bin/bash")
        with patch.object(pwd, "getpwnam", return_value=user_info):
            for bad in [dict(uid=uid+1), dict(text="\x1b]52;"), dict(text="a\rb"),
                        dict(text=" "), dict(mode="off"), dict(username="../x")]:
                with self.assertRaises(ValueError):
                    agent.dispatch("setLoginDisplay", {**item, **bad})
            agent.dispatch("setLoginDisplay", item)
            path = agent.dashboard.DISPLAYS / str(uid)
            self.assertEqual(path.stat().st_mode & 0o777, 0o400)
            path.unlink()
            agent.initialize()
            with contextlib.redirect_stdout(io.StringIO()) as out:
                agent.dashboard.show()
            self.assertEqual(out.getvalue(), item["text"]+"\n")
            agent.dashboard.ORIGINAL.touch()
            self.assertEqual(agent.dashboard.original_mode(0), "panel")
            self.assertEqual(agent.dashboard.original_mode(1002), "off")
            agent.dispatch("setLoginDisplay", dict(user, mode="original", text=""))
            self.assertFalse(path.exists())
            self.assertEqual(agent.dispatch("loginDisplay", user)["mode"], "original")

    def test_dynamic_display(self):
        import contextlib, io

        panel = agent.dashboard
        for uid in (0, 1002):
            with (
                patch.object(panel.os, "getuid", return_value=uid),
                patch.object(panel, "sessions", return_value=[]) as online,
                patch.object(panel, "previous", return_value=None) as previous,
                patch.object(panel, "cmd", return_value=None),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                panel.dashboard("zh", [])
                self.assertEqual(out.getvalue().count("系统信息"), 1)
                self.assertIn("资源状态", out.getvalue())
                self.assertEqual(online.called, uid == 0)
                self.assertEqual(previous.called, uid == 0)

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
        with agent.connect() as db:
            with patch.object(
                agent,
                "run",
                return_value="Name=root\nService=sshd\nTTY=pts/2\nRemoteHost=192.0.2.3",
            ):
                agent.capture_origin(db, "0-rec", "3", "root", agent.time.time())
            db.execute("UPDATE frames SET timing='>1+500>1'")
        snap = agent.dispatch("snapshot", dict(rec="0-rec"))
        self.assertEqual(
            (snap["ip"], snap["tty"], snap["duration"]), ("192.0.2.3", "pts/2", 1000)
        )
        with agent.connect() as db:
            db.execute(
                "INSERT INTO frames(rec,pid,ts,pos,output,timing) VALUES('0-rec','32',3,1200,'later','')"
            )
        exported = agent.dispatch(
            "export_frames", dict(rec="0-rec", after=0, until=snap["until"])
        )
        self.assertEqual([r["output"] for r in exported], ["OK"])
        with self.assertRaises(ValueError):
            agent.dispatch("snapshot", dict(rec="missing"))
        with patch.object(agent, "active", return_value=False):
            agent.dispatch("clean", {})
        with agent.connect() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM recording_info").fetchone())

    def test_guards(self):
        with patch.object(
            access, "sessions", return_value=[{"user": "root", "key": "A"}]
        ):
            with self.assertRaises(ValueError):
                access.disconnect("B", "root")
            with self.assertRaises(ValueError):
                access.disconnect("A", "")
        with self.assertRaises(ValueError):
            access.manage("on", {"minutes": 0})
        with self.assertRaises(ValueError):
            access.manage("reset", {})

    def test_expiration(self):
        from types import SimpleNamespace

        access.write(access.LEASE, {"until": 1, "mode": "on"})
        with (
            patch.object(access, "account", return_value=SimpleNamespace(pw_uid=1012)),
            patch.object(access, "run", return_value="") as run,
        ):
            self.assertEqual(access.expire(), ["ai-readonly"])
            self.assertEqual(access.lease(), {})
            run.assert_any_call("usermod", "-p", "!", "ai-readonly")

    def fake_host(self):
        from types import SimpleNamespace

        users = {}

        def provision(name):
            self.assertNotIn(name, users)
            users[name] = 1001 + len(users)
            return users[name]

        def account(name, uid):
            if users.get(name) != uid:
                raise ValueError("UID mismatch")
            return SimpleNamespace(pw_uid=uid)

        for key, impl in [
            (
                "available",
                lambda name, retained=None: (
                    name not in (retained or set())
                    and name not in users
                    and name not in ["root", "ai-002", "existing"]
                ),
            ),
            ("account", account),
            ("provision", provision),
            ("check_unprivileged", lambda n: None),
        ]:
            patcher = patch.object(access, key, impl)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(access, "run", return_value="")
        run = patcher.start()
        self.addCleanup(patcher.stop)
        return users, run

    def test_grant_batch_identity_and_recovery(self):
        users, run = self.fake_host()
        batch = access.manage(
            "on", dict(usernames=["", "sam", ""], allowBatch=True, allowCustom=True)
        )
        a, b, c = batch["leases"]
        self.assertEqual(
            [x["username"] for x in batch["credentials"]], ["ai-001", "sam", "ai-003"]
        )
        self.assertEqual(len(set(x["password"] for x in batch["credentials"])), 3)
        self.assertNotIn("password", (access.ROOT / "grants.json").read_text())
        self.assertEqual(access.status()["next"], "ai-004")
        access.manage("extend", dict(id=b["id"], minutes=15, username="root"))
        self.assertEqual(access.status()["items"][1]["until"], b["until"] + 900)
        self.assertEqual(access.status()["items"][0]["until"], a["until"])
        access.manage("off", dict(id=a["id"], username="sam"))
        run.assert_any_call("usermod", "-p", "!", "ai-001")
        with self.assertRaises(ValueError):
            access.manage("reset", dict(id=a["id"]))
        users["sam"] = 1999
        with self.assertRaisesRegex(ValueError, "UID"):
            access.manage("reset", dict(id=b["id"]))
        with patch.object(access.time, "time", return_value=c["until"] + 10):
            self.assertEqual(access.expire(), ["ai-003"])
        self.assertEqual([x["username"] for x in access.status()["items"]], ["sam"])

    def test_agent_grant_protocol_and_audit(self):
        self.fake_host()
        with self.assertRaises(ValueError):
            agent.dispatch("on", {})
        issued = agent.dispatch("grant.on", dict(usernames=["", ""], allowBatch=True))
        events = agent.dispatch("history", {"type": "grant"})
        self.assertEqual({row["user"] for row in events}, {"ai-001", "ai-003"})
        for secret in issued["credentials"]:
            self.assertNotIn(secret["password"], json.dumps(events))
        first = issued["leases"][0]["id"]
        agent.dispatch("grant.off", dict(id=first))
        self.assertEqual(len(agent.dispatch("status", {})["items"]), 1)

    def test_privilege_checks(self):
        with (
            patch.object(access, "run", return_value="demo") as groups,
            patch.object(access.subprocess, "run") as sudo,
        ):
            result = sudo.return_value
            result.returncode, result.stderr = 0, ""
            result.stdout = "User demo is not allowed to run sudo on test.\n"
            access.check_unprivileged("demo")
            for text in [
                "",
                "User demo may run the following commands",
                "User other is not allowed to run sudo on test.",
            ]:
                result.stdout = text
                with self.assertRaisesRegex(ValueError, "sudo"):
                    access.check_unprivileged("demo")
            groups.return_value = "demo docker"
            with self.assertRaisesRegex(ValueError, "用户组"):
                access.check_unprivileged("demo")

    def test_host_inventory_and_local_removal_guards(self):
        import pwd, grp

        def entry(name, uid, shell="/bin/bash"):
            return pwd.struct_passwd((name, "x", uid, uid, "", "/home/" + name, shell))

        users = [
            entry("root", 0),
            entry("alias", 0),
            entry("system", 100),
            entry("ops", 1010, "/bin/sh"),
            entry("directory", 1011),
            entry("locked", 1012, "/usr/sbin/nologin"),
            entry("expired", 1013),
            entry("managed", 1014),
            entry("shared", 1015),
            entry("duplicate", 1015),
            entry("service", 27183),
            entry("demo", 1016),
        ]
        local = {u.pw_name: u.pw_uid for u in users if u.pw_name != "directory"}
        access.write(
            self.root / "grants.json",
            dict(next=1, items=[dict(username="managed", uid=1014)]),
        )

        def remove(name, uid, confirm=None):
            return agent.dispatch(
                "removeAccount",
                dict(
                    username=name, uid=uid, confirm=name if confirm is None else confirm
                ),
            )

        # No system account command can run during these tests.
        with (
            patch.object(access, "run", return_value="0 0\n1001 1001") as command,
            patch.object(access, "sessions", return_value=[]) as online,
            patch.object(access, "local_users", return_value=local),
            patch.object(
                access,
                "login_states",
                return_value={"ops": ("locked", False), "expired": ("set", True)},
            ),
            patch.object(pwd, "getpwall", return_value=users),
            patch.object(
                pwd,
                "getpwnam",
                side_effect=lambda n: next(u for u in users if u.pw_name == n),
            ),
            patch.object(
                pwd,
                "getpwuid",
                side_effect=lambda uid: next(u for u in users if u.pw_uid == uid),
            ),
            patch.object(grp, "getgrnam", side_effect=KeyError),
        ):
            rows = {r["username"]: r for r in agent.dispatch("hostAccounts", {})}
            self.assertTrue(rows["ops"]["interactive"])
            self.assertEqual(rows["ops"]["password"], "locked")
            self.assertFalse(rows["locked"]["interactive"])
            self.assertTrue(rows["expired"]["expired"])
            for name in (
                "root",
                "alias",
                "system",
                "directory",
                "managed",
                "shared",
                "duplicate",
                "service",
            ):
                self.assertTrue(rows[name]["reason"])
                with self.assertRaises(ValueError):
                    remove(name, rows[name]["uid"])
            for args in [
                ("ops", 0),
                ("root", 1010),
                ("ops", 1010, "other"),
                ("ops", 1016),
                ("-rf", 1010),
            ]:
                with self.assertRaises(ValueError):
                    remove(*args)
            online.return_value = [dict(user="ops")]
            with self.assertRaisesRegex(ValueError, "会话"):
                remove("ops", 1010)
            online.return_value = []
            command.return_value = "1010 0"
            with self.assertRaisesRegex(ValueError, "进程"):
                remove("ops", 1010)
            command.return_value = "0 0"
            with patch.object(pwd, "getpwnam", return_value=entry("ops", 0)):
                with self.assertRaisesRegex(ValueError, "身份"):
                    remove("ops", 1010)
            self.assertFalse(
                any(c.args[0] == "userdel" for c in command.call_args_list)
            )
            agent.dispatch(
                "policy", dict(agent.DEFAULT, overrides={"demo": True, "root": True})
            )
            self.assertTrue(remove("demo", 1016)["ok"])
            command.assert_called_with("userdel", "--", "demo")
            with agent.connect() as db:
                self.assertEqual(agent.policy(db)["overrides"], {"root": True})
            self.assertFalse(access.available("demo"))
            self.assertIn(1016, access.removed_ids()["uids"])
            with (
                patch.object(pwd, "getpwall", return_value=[entry("another", 1015)]),
                patch.object(grp, "getgrall", return_value=[]),
            ):
                options = access.grant_id_options()
                self.assertEqual(options[1], "1017")
                self.assertIn("GID_MIN=1017", options)
            self.assertEqual(
                agent.dispatch("history", {"type": "account"})[0]["user"], "demo"
            )
            self.assertNotIn("1016=", agent.FLAG.read_text())

    def test_retained_account_purge(self):
        name = "former"
        path = self.root / name
        path.mkdir()
        other = self.root / "unrelated"
        other.write_text("preserve")
        (path / "link").symlink_to(other)
        data = dict(username=name, uid=1004, confirm=name, archived=True)
        access.remember(name, 1004, str(path), True)
        with (
            patch.object(access, "account_list", return_value=[]),
            patch.object(access, "check_absent") as absent,
            patch.object(access, "idle"),
            patch.object(access, "HOME_ROOT", self.root),
            patch.object(access, "MAIL_ROOT", self.root / "mail"),
            patch.object(access, "CRON_ROOT", self.root / "cron"),
            patch.object(
                access, "run", side_effect=AssertionError("no host operations")
            ),
        ):
            for changes in [
                dict(username="root"),
                dict(uid=0),
                dict(confirm="wrong"),
                dict(archived=False),
            ]:
                with self.assertRaises(ValueError):
                    agent.dispatch("purgeAccount", {**data, **changes})
            (self.root / "redirect").symlink_to(path)
            with self.assertRaisesRegex(ValueError, "归属"):
                access.protected_home("redirect", 1004, str(self.root / "redirect"))
            with patch.object(access, "protected_home", return_value=path):
                absent.side_effect = ValueError("UID conflict")
                with self.assertRaises(ValueError):
                    agent.dispatch("purgeAccount", data)
                self.assertTrue(path.exists())
                absent.side_effect = None
                agent.dispatch("purgeAccount", data)
                self.assertFalse(path.exists())
                self.assertEqual(other.read_text(), "preserve")
                self.assertEqual(access.inventory(), [])

    def test_reopen_retained(self):
        import grp

        users, run = self.fake_host()
        users["former"] = 1004
        choice = dict(username="former", uid=1004, archived=True)
        access.remember("former", 1004, "/home/former", True, True)
        with (
            patch.object(access, "account_list", return_value=[]),
            patch.object(access, "protected_home", return_value=self.root),
            patch.object(access, "idle"),
            patch.object(access, "check_absent"),
            patch.object(access, "CRON_ROOT", self.root / "cron"),
            patch.object(grp, "getgrnam", side_effect=KeyError),
            patch.object(grp, "getgrgid", side_effect=KeyError),
        ):
            self.assertEqual(access.reusable(False), [])
            self.assertEqual(access.reusable(True), [choice])
            for args in [dict(), dict(allowReuse=True), dict(allowAdmin=True)]:
                with self.assertRaises(ValueError):
                    access.manage("on", dict(reuse=choice, **args))
            args = dict(allowAdmin=True, allowReuse=True, reuse=choice)
            issued = access.manage("on", args)
            self.assertEqual(issued["leases"][0]["uid"], 1004)
            run.assert_any_call("usermod", "-s", "/bin/bash", "former")
            self.assertEqual(access.reusable(True), [])
            access.manage("off", dict(id=issued["leases"][0]["id"]))
            row = dict(
                username="former",
                uid=1004,
                reason="",
                managed=False,
                expired=True,
                password="locked",
                home="/home/former",
            )
            with patch.object(access, "account_list", return_value=[row]):
                choice["archived"] = False
                (self.root / ".ssh").mkdir()
                (self.root / ".ssh" / "authorized_keys").touch()
                with self.assertRaisesRegex(ValueError, "公钥"):
                    access.manage("on", args)

    def test_smallest_free_names_across_retention_states(self):
        """bec834e, 17c8748: all distributions of four names, including mixed batches."""
        import pwd, grp
        from itertools import product

        names = [f"ai-{n:03d}" for n in range(1, 9)]
        with (
            patch.object(access, "HOME_ROOT", self.root),
            patch.object(access, "MAIL_ROOT", self.root),
            patch.object(access, "CRON_ROOT", self.root),
            patch.object(pwd, "getpwnam", side_effect=KeyError),
            patch.object(grp, "getgrnam", side_effect=KeyError),
        ):
            for states in product(
                ("free", "active", "retired", "removed", "archive"), repeat=4
            ):
                buckets = {
                    s: [n for n, k in zip(names, states) if k == s] for s in set(states)
                }
                state = dict(
                    next=777,
                    items=[dict(username=n) for n in buckets.get("active", [])],
                )
                kept = {
                    n: dict(deleted=k == "removed")
                    for n, k in zip(names, states)
                    if k in ("retired", "removed")
                }
                archives = {
                    str(i + 1001): dict(username=n)
                    for i, n in enumerate(buckets.get("archive", []))
                }
                free = buckets.get("free", []) + names[4:]
                with (
                    self.subTest(states=states),
                    patch.object(
                        access,
                        "removed_ids",
                        return_value=dict(names=names, kept=kept, archives=archives),
                    ),
                ):
                    self.assertEqual(
                        access.names_for(state, ["", free[0], ""]),
                        [free[1], free[0], free[2]],
                    )
                    for name in set(names) - set(free):
                        with self.assertRaises(ValueError):
                            access.names_for(state, ["", name])

    def test_reusable_uses_one_inventory_and_checks_each_uid(self):
        name = "ai-009"
        archives = {
            str(uid): dict(
                username=name,
                uid=uid,
                admin=uid % 2 == 0,
                deleted=True,
                home=str(access.archive_dir(name, uid) / "home"),
            )
            for uid in range(1001, 1006)
        }
        for occupied in (None, 1001, 1004):
            for admin in (False, True):
                rows = (
                    []
                    if not occupied
                    else [dict(username="busy", uid=occupied, reason="managed")]
                )
                with (
                    self.subTest(occupied=occupied, admin=admin),
                    patch.object(
                        access, "removed_ids", return_value=dict(archives=archives)
                    ),
                    patch.object(access, "account_list", return_value=rows) as scan,
                ):
                    expected = {1001, 1003, 1005} | ({1002, 1004} if admin else set())
                    self.assertEqual(
                        {c["uid"] for c in access.reusable(admin)},
                        expected - {occupied},
                    )
                    self.assertEqual(scan.call_count, 1)

    def test_number_released_only_after_purge(self):
        import pwd, grp
        from types import SimpleNamespace

        def lookup(name):
            if name in ("ai-001", "ai-004"):
                return SimpleNamespace(pw_name=name)
            raise KeyError(name)

        state = dict(next=109, items=[dict(username="ai-002")])
        access.save(state)
        access.write(
            self.root / "removed.json", dict(names=["ai-003"], uids=[1003], gids=[1003])
        )
        with (
            patch.object(pwd, "getpwnam", side_effect=lookup),
            patch.object(grp, "getgrnam", side_effect=KeyError),
            patch.object(access, "HOME_ROOT", self.root),
            patch.object(access, "MAIL_ROOT", self.root / "mail"),
            patch.object(access, "CRON_ROOT", self.root / "cron"),
            patch.object(access, "account_list", return_value=[]),
            patch.object(access, "check_absent"),
            patch.object(access, "idle"),
            patch.object(access, "run", side_effect=AssertionError("no host commands")),
        ):
            name = "ai-003"
            for deleted in [False, True]:
                access.remember(name, 1003, str(self.root / name), deleted)
                self.assertEqual(access.status()["next"], "ai-005")
                self.assertEqual(
                    access.names_for(state, ["", ""]), ["ai-005", "ai-006"]
                )
                self.assertFalse(access.available(name))
                with self.assertRaises(ValueError):
                    access.provision(name)
                for names in [[name], ["", "new-user", name]]:
                    with self.assertRaisesRegex(ValueError, "重新授权"):
                        access.manage(
                            "on",
                            dict(usernames=names, allowBatch=True, allowCustom=True),
                        )
                self.assertEqual(access.read_state()["items"], state["items"])
            data = dict(username=name, uid=1003, archived=True, confirm=name)
            with patch.object(access, "idle", side_effect=ValueError("busy")):
                with self.assertRaisesRegex(ValueError, "busy"):
                    access.purge_account(data)
            self.assertEqual(access.status()["next"], "ai-005")
            access.purge_account(data)
            self.assertEqual(access.status()["next"], "ai-003")
            self.assertIn(1003, access.removed_ids()["uids"])
            self.assertEqual(access.names_for(state, ["", ""]), ["ai-003", "ai-005"])
            self.assertEqual(
                access.names_for(state, ["", "ai-003", ""]),
                ["ai-005", "ai-003", "ai-006"],
            )
            for taken in ["ai-001", "ai-002", "ai-004"]:
                with self.assertRaises(ValueError):
                    access.names_for(state, [taken])
            (self.root / "ai-003").mkdir()
            self.assertEqual(access.names_for(state, [""]), ["ai-005"])
            with self.assertRaises(ValueError):
                access.names_for(state, ["ai-003"])

    def test_same_name_archive_isolation(self):
        import pwd, grp

        name = "ai-003"
        home = self.root / name
        home.mkdir()
        (home / "old").write_text("kept")
        access.remember(name, 1003, str(home), True)

        # Simulate the old UID only on the original directory inode.
        inode = home.stat().st_ino
        original = Path.lstat

        def fake_owner(path):
            info = original(path)
            if info.st_ino != inode:
                return info
            fields = list(info)
            fields[4] = 1003
            return type(info)(fields)

        with (
            patch.object(access, "HOME_ROOT", self.root),
            patch.object(access, "MAIL_ROOT", self.root / "mail"),
            patch.object(access, "CRON_ROOT", self.root / "cron"),
            patch.object(access, "account_list", side_effect=list),
            patch.object(access, "local_users", return_value={}),
            patch.object(access, "idle"),
            patch.object(Path, "lstat", fake_owner),
            patch.object(pwd, "getpwall", return_value=[]),
            patch.object(
                access, "run", side_effect=AssertionError("no system commands")
            ),
            patch.object(pwd, "getpwnam", side_effect=KeyError),
            patch.object(pwd, "getpwuid", side_effect=KeyError),
            patch.object(grp, "getgrnam", side_effect=KeyError),
        ):
            self.assertFalse(access.available(name))
            with patch.object(
                access, "write", side_effect=OSError("simulated full disk")
            ):
                with self.assertRaises(OSError):
                    access.park_previous(name)
            self.assertEqual((home / "old").read_text(), "kept")
            access.park_previous(name)
            self.assertFalse(home.exists())
            self.assertFalse(access.available(name))
            with self.assertRaisesRegex(ValueError, "重新授权"):
                access.names_for({"items": []}, [name])
            archive = access.archive_dir(name, 1003)
            self.assertEqual((archive / "home/old").read_text(), "kept")
            self.assertEqual(archive.stat().st_mode & 0o777, 0o700)
            access.move_retained(name, access.removed_ids()["archives"]["1003"], True)
            self.assertEqual((home / "old").read_text(), "kept")
            access.park_previous(name)
            home.mkdir()
            (home / "new").write_text("new")
            access.remember(name, 1005, str(home), True)
            self.assertEqual({c["uid"] for c in access.reusable(True)}, {1003, 1005})
            active = dict(
                username=name, uid=1005, managed=True, reason="请先回收临时授权"
            )
            with (
                patch.object(access, "account_list", return_value=[active]),
                patch.object(agent, "ssh_users", return_value=[name]),
                patch.object(agent, "publish_policy"),
            ):
                self.assertEqual(access.reusable(True), [])
                agent.dispatch("policy", dict(agent.DEFAULT, overrides={name: True}))
                agent.dispatch(
                    "purgeAccount",
                    dict(username=name, confirm=name, uid=1003, archived=True),
                )
                with agent.connect() as db:
                    self.assertEqual(agent.policy(db)["overrides"], {name: True})
            self.assertEqual((home / "new").read_text(), "new")
            self.assertEqual([c["uid"] for c in access.reusable(True)], [1005])
            self.assertFalse(access.available(name))

    def test_parallel_grants(self):
        from concurrent.futures import ThreadPoolExecutor

        self.fake_host()
        with ThreadPoolExecutor(max_workers=5) as pool:
            batches = list(pool.map(lambda _: access.manage("on", {}), range(5)))
        self.assertEqual(len(set(b["leases"][0]["username"] for b in batches)), 5)
        self.assertEqual(len(access.status()["items"]), 5)

    def test_conflicts_sudo_and_partial_failure(self):
        users, run = self.fake_host()
        for names in [
            ["root"],
            ["existing"],
            ["a", "a"],
            ["../x"],
            ["test bad"],
            ["a"] * 11,
        ]:
            with self.assertRaises(ValueError):
                access.manage(
                    "on", dict(usernames=names, allowBatch=True, allowCustom=True)
                )
        for invalid in [dict(usernames=["", ""]), dict(usernames=["bob"])]:
            with self.assertRaises(ValueError):
                access.manage("on", invalid)
        with self.assertRaises(ValueError):
            access.manage("on-admin", dict(confirm="sudo"))
        self.assertFalse(users)
        admin = access.manage("on-admin", dict(confirm="sudo", allowAdmin=True))[
            "leases"
        ][0]
        for op in ("extend", "reset", "off"):
            with self.assertRaisesRegex(ValueError, "sudo"):
                access.manage(op, dict(id=admin["id"], mode="on"))
        with patch.object(
            access, "rotate", side_effect=["secret", RuntimeError("mock failure")]
        ):
            with self.assertRaisesRegex(RuntimeError, "mock failure"):
                access.manage("on", dict(usernames=["", ""], allowBatch=True))
        self.assertEqual(access.status()["items"], [admin])
        run.assert_any_call("usermod", "-p", "!", "ai-003")
        run.assert_any_call("usermod", "-p", "!", "ai-004")
        access.manage("off", dict(id=admin["id"], allowAdmin=True))
        self.assertEqual(access.status()["items"], [])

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
