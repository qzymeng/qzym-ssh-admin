import os, sys, sqlite3, subprocess, time, re, json, socketserver, threading, shutil, traceback
from pathlib import Path
from access import ROOT, run, status, manage, sessions, disconnect, expire

SOCKET = ROOT / "socket/agent.sock"
FLAG = Path("/run/qzym-ssh-record")
DEFAULT = {"record": False, "days": 30, "mb": 20480, "reserve": 1024}
DB = ROOT / "events.db"
health = {}


def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    return db


def initialize():
    with connect() as db:
        db.executescript("""
        PRAGMA auto_vacuum=FULL;
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, ts INTEGER, type TEXT, user TEXT, detail TEXT, source TEXT UNIQUE);
        CREATE INDEX IF NOT EXISTS history ON events(type,ts);
        CREATE TABLE IF NOT EXISTS frames (
          id INTEGER PRIMARY KEY, ts INTEGER, rec TEXT, user TEXT, sid TEXT, pid TEXT,
          pos INTEGER, output TEXT, source TEXT UNIQUE, timing TEXT);
        CREATE INDEX IF NOT EXISTS recordings ON frames(rec,id);
        CREATE TABLE IF NOT EXISTS state(name TEXT PRIMARY KEY,value TEXT);
        """)
        if policy(db)["record"]:
            FLAG.touch(mode=0o644)
        else:
            FLAG.unlink(missing_ok=True)


def policy(db):
    row = db.execute("SELECT value FROM state WHERE name='policy'").fetchone()
    return json.loads(row[0]) if row else DEFAULT.copy()


def event(db, ts, kind, user, detail, source=None):
    db.execute(
        "INSERT OR IGNORE INTO events(ts,type,user,detail,source) VALUES(?,?,?,?,?)",
        (ts, kind, user, detail[:2000], source),
    )


def journal(db, j):
    msg = j.get("MESSAGE")
    if not isinstance(msg, str):
        return
    t = int(j["__REALTIME_TIMESTAMP"]) // 1000000
    key = j["__CURSOR"]
    if j.get("_EXE") == "/usr/bin/tlog-rec":
        data = json.loads(msg)
        rec = str(data["rec"])
        if not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,180}", rec):
            return
        import pwd

        user = pwd.getpwuid(int(j["_UID"])).pw_name
        db.execute(
            "INSERT OR IGNORE INTO frames(ts,rec,user,sid,pid,pos,output,source,timing) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                t,
                j["_UID"] + "-" + rec,
                user,
                j.get("_SYSTEMD_SESSION", ""),
                j["_PID"],
                int(data["pos"]),
                str(data.get("out_txt", "")),
                key,
                str(data.get("timing", "")),
            ),
        )
    elif j.get("_UID") == "0" and j.get("_COMM", "").startswith("sshd"):
        match = re.search(
            r"^(Accepted|Failed) (\S+) for (?:invalid user )?(\S+) from (\S+)", msg
        )
        if match:
            event(
                db,
                t,
                "success" if match[1] == "Accepted" else "failed",
                match[3],
                match[4] + " · " + match[2],
                key,
            )
        elif match := re.search(r"session closed for user (\S+)", msg):
            event(db, t, "logout", match[1], msg, key)


def follow():
    while True:
        try:
            db = connect()
            last = db.execute("SELECT value FROM state WHERE name='cursor'").fetchone()
            args = ["journalctl", "--no-pager", "-o", "json", "-f", "--no-tail"]
            args += ["--after-cursor", last[0]] if last else ["--since", "24 hours ago"]
            with subprocess.Popen(
                args
                + [
                    "_COMM=sshd",
                    "+",
                    "_COMM=sshd-session",
                    "+",
                    "_EXE=/usr/bin/tlog-rec",
                ],
                stdout=subprocess.PIPE,
            ) as proc:
                health["journal"] = "运行中"
                for line in proc.stdout:
                    try:
                        item = json.loads(line)
                        with db:
                            if health.get("storage") != "暂停采集":
                                journal(db, item)
                            db.execute(
                                "INSERT OR REPLACE INTO state VALUES('cursor',?)",
                                (item["__CURSOR"],),
                            )
                    except (KeyError, ValueError, TypeError, sqlite3.Error):
                        health["journal"] = "存在缺失或格式异常的事件"
            health["journal"] = "日志中断，重试中"
            if proc.returncode:
                with db:
                    db.execute("DELETE FROM state WHERE name='cursor'")
        except Exception:
            health["journal"] = "日志采集异常"
            traceback.print_exc()
        time.sleep(5)


def audit(db, line):
    match = re.search(r"type=SYSCALL msg=audit\((\d+)\.\d+:(\d+)\)", line)
    if not match:
        return
    fields = dict(re.findall(r'(\w+)=("[^"]*"|\S+)', line))
    kind = fields.get("key", "").strip('"')
    if kind not in ("qzym_exec", "qzym_file"):
        return
    # Exclude unset loginuid. Never persist argv, which may contain credentials.
    uid = fields.get("auid", "4294967295")
    if uid == "4294967295":
        return
    import pwd

    try:
        user = pwd.getpwuid(int(uid)).pw_name
    except (KeyError, ValueError):
        user = uid
    detail = " ".join(
        k + "=" + fields[k]
        for k in ("exe", "comm", "tty", "ses", "success", "exit")
        if k in fields
    )
    event(db, int(match[1]), kind[5:], user, detail, match[0])


def audit_loop():
    db = connect()
    with subprocess.Popen(
        ["tail", "-n", "0", "-F", "/var/log/audit/audit.log"], stdout=subprocess.PIPE
    ) as proc:
        for line in proc.stdout:
            if health.get("storage") == "暂停采集":
                continue
            try:
                if b"qzym_" in line:
                    with db:
                        audit(db, line.decode(errors="replace"))
            except Exception:
                health["audit"] = "审计写入异常"
    health["audit"] = "采集停止"


def active(pid):
    return pid.isdecimal() and Path("/proc", pid, "exe").resolve() == Path(
        "/usr/bin/tlog-rec"
    )


def cleanup(db):
    p = policy(db)
    cutoff = time.time() - p["days"] * 86400
    limit = p["mb"] * 1048576

    def full():
        return (
            DB.stat().st_size >= limit
            or shutil.disk_usage(ROOT).free < p["reserve"] * 1048576
        )

    db.execute("DELETE FROM events WHERE ts<?", (cutoff,))
    db.commit()
    for row in db.execute(
        "SELECT rec,pid,max(ts) last FROM frames GROUP BY rec ORDER BY last"
    ).fetchall():
        if row["last"] >= cutoff and not full():
            break
        if not active(row["pid"]):
            db.execute("DELETE FROM frames WHERE rec=?", (row["rec"],))
            db.commit()
    for _ in range(20):
        if not full():
            break
        if not db.execute(
            "DELETE FROM events WHERE id IN (SELECT id FROM events ORDER BY ts LIMIT 500)"
        ).rowcount:
            break
        db.commit()
    health["storage"] = "暂停采集" if full() else "正常"


def cleaner():
    while True:
        try:
            with connect() as db:
                cleanup(db)
        except Exception:
            health["storage"] = "清理异常"
        time.sleep(30)


def dispatch(op, d):
    with connect() as db:
        if op == "overview":
            rows = [
                dict(r, active=active(r["pid"]))
                for r in db.execute(
                    "SELECT rec,user,sid,pid,min(ts) start,max(ts) last,max(pos) duration FROM frames GROUP BY rec ORDER BY last DESC LIMIT 300"
                )
            ]
            return dict(
                account=status(),
                sessions=sessions(),
                records=rows,
                policy=policy(db),
                health=dict(
                    health,
                    ssh=run("systemctl", "is-active", "ssh", check=False),
                    auditd=run("systemctl", "is-active", "auditd", check=False),
                ),
                bytes=DB.stat().st_size,
                free=shutil.disk_usage(ROOT).free,
                trends=[
                    dict(r)
                    for r in db.execute(
                        "SELECT ts/3600 hour,type,count(*) count FROM events WHERE ts>=? AND type IN ('success','failed') GROUP BY hour,type",
                        (int(time.time()) - 86400,),
                    )
                ],
            )
        if op == "history":
            return [
                dict(r)
                for r in db.execute(
                    """SELECT id,ts,type,user,detail FROM events WHERE
              (?='' OR type=?) AND (user LIKE ? OR detail LIKE ?) AND ts>=? AND ts<=?
              ORDER BY ts DESC,id DESC LIMIT 200 OFFSET ?""",
                    (
                        d.get("type", ""),
                        d.get("type", ""),
                        "%" + d.get("q", "") + "%",
                        "%" + d.get("q", "") + "%",
                        int(d.get("start", 0)),
                        int(d.get("end", 9999999999)),
                        max(0, int(d.get("offset", 0))),
                    ),
                )
            ]
        if op == "frames":
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,pos,output,timing FROM frames WHERE rec=? AND id>? ORDER BY id LIMIT 100",
                    (d["rec"], int(d.get("after", 0))),
                )
            ]
        if op == "policy":
            if type(d["record"]) != bool:
                raise ValueError("录制参数错误")
            for key, low, high in [
                ("days", 1, 3650),
                ("mb", 64, 1048576),
                ("reserve", 128, 1048576),
            ]:
                if type(d[key]) != int or not low <= d[key] <= high:
                    raise ValueError("策略超出范围")
            p = {k: d[k] for k in DEFAULT}
            db.execute(
                "INSERT OR REPLACE INTO state VALUES('policy',?)", (json.dumps(p),)
            )
            if p["record"]:
                FLAG.touch(mode=0o644)
            else:
                FLAG.unlink(missing_ok=True)
            return p
        if op == "clean":
            cleanup(db)
            return health
        if op == "disconnect":
            return disconnect(d["key"], d.get("confirm"))
        if op == "status":
            return status()
        if op in ("on", "on-admin", "off", "extend", "reset"):
            result = manage(op, d)
            event(
                db,
                int(time.time()),
                "grant",
                "ai-readonly",
                op + " " + json.dumps(result["lease"], ensure_ascii=False),
            )
            return result
        raise ValueError("不支持的操作")


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        self.request.settimeout(20)
        try:
            req = json.loads(self.rfile.readline(16384))
            result = {"data": dispatch(req["op"], req.get("data", {}))}
        except (ValueError, RuntimeError) as err:
            result = {"error": str(err)[:150]}
        except Exception:
            traceback.print_exc()
            result = {"error": "主机操作失败，请检查 Agent 日志"}
        self.wfile.write(json.dumps(result, ensure_ascii=False).encode() + b"\n")


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["expire"]:
        if expire() and DB.exists():
            with connect() as db:
                event(db, int(time.time()), "grant", "ai-readonly", "已自动回收")
    else:
        initialize()
        SOCKET.unlink(missing_ok=True)
        with socketserver.ThreadingUnixStreamServer(str(SOCKET), Handler) as server:
            os.chown(SOCKET, 0, int(os.environ["QZYM_GID"]))
            os.chmod(SOCKET, 0o660)
            for task in (cleaner, follow, audit_loop):
                threading.Thread(target=task, daemon=True).start()
            server.serve_forever()
