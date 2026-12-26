import os, sys, sqlite3, subprocess, time, re, json, socketserver, threading, shutil, traceback
from pathlib import Path
import dashboard
from access import (
    ROOT,
    run,
    status,
    manage,
    sessions,
    disconnect,
    expire,
    inspect_account,
    inventory,
    reusable,
    purge_account,
    import_retained,
    remove_account,
    locked,
)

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
        CREATE INDEX IF NOT EXISTS event_time ON events(ts);
        CREATE TABLE IF NOT EXISTS frames (
          id INTEGER PRIMARY KEY, ts INTEGER, rec TEXT, user TEXT, sid TEXT, pid TEXT,
          pos INTEGER, output TEXT, source TEXT UNIQUE, timing TEXT);
        CREATE INDEX IF NOT EXISTS recordings ON frames(rec,id);
        CREATE TABLE IF NOT EXISTS recording_info (rec TEXT PRIMARY KEY, ip TEXT, tty TEXT);
        CREATE TABLE IF NOT EXISTS state(name TEXT PRIMARY KEY,value TEXT);
        """)
        with locked():
            import_retained(db)
            refresh_displays(db)
        publish_policy(policy(db))


def ssh_users():
    import pwd

    return sorted({u.pw_name for u in pwd.getpwall() if u.pw_shell.endswith("/bash")})


def display_account(name):
    import pwd

    if isinstance(name, str) and name and "\0" not in name:
        try:
            user = pwd.getpwnam(name)
            if (
                user.pw_shell.endswith("/bash")
                and pwd.getpwuid(user.pw_uid).pw_name == name
            ):
                return user.pw_uid
        except KeyError:
            pass
    raise ValueError("请指定有效的 Bash 账号")


def publish_display(item):
    import tempfile

    folder = dashboard.DISPLAYS
    path = folder / str(item["uid"])
    if item["mode"] == "original":
        path.unlink(missing_ok=True)
        return
    folder.mkdir(exist_ok=True)
    folder.chmod(0o711)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(json.dumps(item, ensure_ascii=False).encode())
            stream.flush()
            os.fchmod(stream.fileno(), 0o400)
            os.fchown(stream.fileno(), item["uid"], -1)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def refresh_displays(db):
    active = set()
    for row in db.execute("SELECT value FROM state WHERE name GLOB 'display:*'"):
        item = json.loads(row[0])
        try:
            uid = display_account(item["username"])
        except ValueError:
            continue
        if uid == item["uid"]:
            publish_display(item)
            active.add(str(uid))
    for path in dashboard.DISPLAYS.glob("*"):
        if path.name.isdecimal() and path.name not in active:
            path.unlink()


def display(db, name, changes=None):
    uid = display_account(name)
    key = "display:" + name
    item = dict(username=name, uid=uid, mode="original", text="")
    if changes is None:
        row = db.execute("SELECT value FROM state WHERE name=?", (key,)).fetchone()
        if row and (saved := json.loads(row[0]))["uid"] == uid:
            item = saved
    else:
        if type(changes.get("uid")) is not int or changes["uid"] != uid:
            raise ValueError("主机账号已变更，请重新选择")
        mode, text = changes.get("mode"), changes.get("text")
        dashboard.validate_display(mode, text)
        item.update(mode=mode, text=text)
        if mode == "original":
            db.execute("DELETE FROM state WHERE name=?", (key,))
        else:
            db.execute(
                "INSERT OR REPLACE INTO state VALUES(?,?)", (key, json.dumps(item))
            )
        publish_display(item)
        db.commit()
    return dict(item, original=dashboard.original_mode(uid))


def publish_policy(p):
    # A root-owned data file only. The login hook never evaluates policy text.
    if not p["record"] and not any(p.get("overrides", {}).values()):
        FLAG.unlink(missing_ok=True)
        return
    import pwd

    lines = ["default=" + str(int(p["record"]))]
    for name, enabled in p.get("overrides", {}).items():
        try:
            uid = pwd.getpwnam(name).pw_uid
        except KeyError:
            continue
        lines.append(str(uid) + "=" + str(int(enabled)))
    tmp = FLAG.with_suffix(".new")
    tmp.write_text("\n".join(lines) + "\n")
    tmp.chmod(0o644)
    tmp.replace(FLAG)


def policy(db):
    row = db.execute("SELECT value FROM state WHERE name='policy'").fetchone()
    return {"overrides": {}, **(json.loads(row[0]) if row else DEFAULT)}


def event(db, ts, kind, user, detail, source=None):
    db.execute(
        "INSERT OR IGNORE INTO events(ts,type,user,detail,source) VALUES(?,?,?,?,?)",
        (ts, kind, user, detail[:2000], source),
    )


def capture_origin(db, rec, sid, user, ts):
    # Never associate old journal entries with a recycled systemd session number.
    if not re.fullmatch("[a-zA-Z0-9]+", sid) or abs(time.time() - ts) > 90:
        return
    if db.execute("SELECT 1 FROM recording_info WHERE rec=?", (rec,)).fetchone():
        return
    try:
        fields = dict(
            line.split("=", 1)
            for line in run("loginctl", "show-session", sid, check=False).splitlines()
            if "=" in line
        )
    except (OSError, subprocess.SubprocessError, RuntimeError):
        fields = {}
    if fields.get("Name") != user or fields.get("Service") not in (
        "sshd",
        "sshd-session",
    ):
        fields = {}
    db.execute(
        "INSERT OR IGNORE INTO recording_info VALUES(?,?,?)",
        (rec, fields.get("RemoteHost", ""), fields.get("TTY", "")),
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
        sid = j.get("_SYSTEMD_SESSION", "")
        if not sid:
            scope = re.search(
                r"/session-([a-zA-Z0-9]+)\.scope", j.get("_SYSTEMD_CGROUP", "")
            )
            if scope:
                sid = scope[1]
        capture_origin(db, j["_UID"] + "-" + rec, sid, user, t)
        db.execute(
            "INSERT OR IGNORE INTO frames(ts,rec,user,sid,pid,pos,output,source,timing) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                t,
                j["_UID"] + "-" + rec,
                user,
                sid,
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
            db.execute("DELETE FROM recording_info WHERE rec=?", (row["rec"],))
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
        if op == "trends":
            start, end, step, offset = (
                int(d.get(k, 0)) for k in ("start", "end", "step", "offset")
            )
            if not (
                0 <= start < end <= 253402300799
                and -86400 <= offset <= 86400
                and step
                in (60, 300, 900, 1800, 3600, 10800, 21600, 43200, 86400, 604800)
                and end - start <= step * 1500
            ):
                raise ValueError("时间范围或间隔无效，请选择更大的间隔")
            # SQLite truncates division toward zero. Anchor at the first bucket
            # so the numerator stays nonnegative even west of UTC near epoch.
            first = start - (start + offset) % step
            return [
                dict(row)
                for row in db.execute(
                    """
                SELECT (ts-?)/?*?+? AS bucket,type,count(*) AS count
                FROM events WHERE type IN ('success','failed') AND ts>=? AND ts<?
                GROUP BY bucket,type ORDER BY bucket
                """,
                    (first, step, step, first, start, end),
                )
            ]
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
                sshUsers=ssh_users(),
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
            # Both indexes end in (ts, rowid), so a reverse scan handles ties.
            kind = d.get("type", "")
            where = "" if kind == "" else "AND type=:kind"
            rows = db.execute(
                f"""SELECT id,ts,type,user,detail FROM events
                WHERE ts BETWEEN :start AND :end {where}
                AND (user LIKE :q OR detail LIKE :q)
                ORDER BY ts DESC,id DESC LIMIT 200 OFFSET :offset""",
                dict(
                    kind=kind,
                    q="%" + d.get("q", "") + "%",
                    start=int(d.get("start", 0)),
                    end=int(d.get("end", 9999999999)),
                    offset=max(0, int(d.get("offset", 0))),
                ),
            )
            return list(map(dict, rows))
        if op == "snapshot":
            row = db.execute(
                """SELECT f.rec,f.user,f.sid,f.pid,i.ip,i.tty,min(f.ts) start,
                max(f.ts) last,max(f.id) until,count(*) total
                FROM frames f LEFT JOIN recording_info i ON i.rec=f.rec
                WHERE f.rec=? GROUP BY f.rec""",
                (d["rec"],),
            ).fetchone()
            if not row:
                raise ValueError("录像不存在或已被清理")
            end = db.execute(
                "SELECT pos,timing FROM frames WHERE id=?", (row["until"],)
            ).fetchone()
            if not end:
                raise ValueError("录像已被清理")
            duration = end["pos"] + sum(map(int, re.findall(r"\+(\d+)", end["timing"])))
            return dict(row, active=active(row["pid"]), duration=duration)
        if op == "export_frames":
            page, size = [], 0
            for row in db.execute(
                "SELECT id,pos,output,timing FROM frames WHERE rec=? AND id>? AND id<=? ORDER BY id LIMIT 100",
                (d["rec"], int(d["after"]), int(d["until"])),
            ):
                page.append(dict(row))
                size += len(row["output"]) + len(row["timing"])
                if size >= 512 * 1024:
                    break
            return page
        if op == "frames":
            return [
                dict(r)
                for r in db.execute(
                    "SELECT id,ts,pos,output,timing FROM frames WHERE rec=? AND id>? ORDER BY id LIMIT 100",
                    (d["rec"], int(d.get("after", 0))),
                )
            ]
        if op == "hostAccounts":
            with locked():
                return inventory()
        if op in ("loginDisplay", "setLoginDisplay"):
            with locked():
                changes = d if op == "setLoginDisplay" else None
                return display(db, d.get("username"), changes)
        if op == "reusable":
            with locked():
                return reusable(d.get("allowAdmin") is True)
        if op in ("removeAccount", "purgeAccount"):
            with locked():
                if op == "purgeAccount":
                    purge_account(d)
                else:
                    remove_account(d)
                if not d.get("archived"):
                    db.execute(
                        "DELETE FROM state WHERE name=?", ("display:" + d["username"],)
                    )
                    (dashboard.DISPLAYS / str(d["uid"])).unlink(missing_ok=True)
                p = policy(db)
                if (
                    not d.get("archived")
                    and p["overrides"].pop(d["username"], None) is not None
                ):
                    db.execute(
                        "INSERT OR REPLACE INTO state VALUES('policy',?)",
                        (json.dumps(p),),
                    )
                    db.commit()
                    publish_policy(p)
                event(
                    db,
                    int(time.time()),
                    "account",
                    d["username"],
                    (
                        "彻底清理账号，UID "
                        if op == "purgeAccount"
                        else "移除本地账号，保留家目录，UID "
                    )
                    + str(d["uid"]),
                )
                return {"ok": True}
        if op == "policy":
            with locked():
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
                overrides = d.get("overrides", policy(db)["overrides"])
                users = set(ssh_users()) | set(policy(db)["overrides"])
                if not isinstance(overrides, dict) or any(
                    name not in users or type(value) != bool
                    for name, value in overrides.items()
                ):
                    raise ValueError("SSH 账号或录制配置无效")
                p["overrides"] = overrides
                db.execute(
                    "INSERT OR REPLACE INTO state VALUES('policy',?)", (json.dumps(p),)
                )
                db.commit()
                publish_policy(p)
                return p
        if op == "clean":
            cleanup(db)
            return health
        if op == "disconnect":
            return disconnect(d["key"], d.get("confirm"))
        if op == "status":
            return status()
        if op == "inspect":
            return inspect_account(d)
        if op in (
            "grant.on",
            "grant.on-admin",
            "grant.off",
            "grant.extend",
            "grant.reset",
        ):
            op = op.split(".", 1)[1]
            result = manage(op, d)
            for item in result["leases"]:
                event(
                    db,
                    int(time.time()),
                    "grant",
                    item["username"],
                    op + " " + json.dumps(item, ensure_ascii=False),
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
        expired = expire()
        if expired and DB.exists():
            with connect() as db:
                for name in expired:
                    event(db, int(time.time()), "grant", name, "已自动回收")
    else:
        initialize()
        SOCKET.unlink(missing_ok=True)
        with socketserver.ThreadingUnixStreamServer(str(SOCKET), Handler) as server:
            os.chown(SOCKET, 0, int(os.environ["QZYM_GID"]))
            os.chmod(SOCKET, 0o660)
            for task in (cleaner, follow, audit_loop):
                threading.Thread(target=task, daemon=True).start()
            server.serve_forever()
