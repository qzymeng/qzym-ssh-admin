"""Local-only privileged operations. No arbitrary commands or client-supplied paths."""

import os, re, time, json, subprocess, secrets, datetime, fcntl
from pathlib import Path
from contextlib import contextmanager

ROOT = Path(os.environ.get("QZYM_STATE", "/var/lib/qzym-ssh"))
USER = "ai-readonly"
LEASE = ROOT / "lease.json"


def run(*args, check=True, stdin=None):
    result = subprocess.run(
        args, input=stdin, capture_output=True, text=True, errors="replace", timeout=12
    )
    if result.returncode and check:
        raise RuntimeError(args[0] + " 执行失败，请检查主机服务及权限")
    return result.stdout.strip()


def write(path, data, mode=0o600):
    temp = path.with_suffix(".new")
    with temp.open("w") as out:
        os.fchmod(out.fileno(), mode)
        json.dump(data, out, ensure_ascii=False)
        out.flush()
        os.fsync(out.fileno())
    temp.replace(path)


@contextmanager
def locked():
    with (ROOT / "access.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def lease():
    return json.loads(LEASE.read_text()) if LEASE.exists() else {}


def sessions():
    rows = []
    for line in run(
        "loginctl", "list-sessions", "--no-legend", "--no-pager"
    ).splitlines():
        sid = line.split()[0]
        if not re.fullmatch("[a-zA-Z0-9]+", sid):
            continue
        fields = dict(
            s.split("=", 1)
            for s in run("loginctl", "show-session", sid, check=False).splitlines()
            if "=" in s
        )
        if fields.get("Service") not in ("sshd", "sshd-session"):
            continue
        tty = fields.get("TTY", "")
        leader = fields.get("Leader", "")
        if not leader.isdecimal():
            continue
        processes = (
            run("ps", "-t", tty, "-o", "pid,ppid,stat,comm", check=False)
            if re.fullmatch("pts/[0-9]+", tty)
            else ""
        )
        rows.append(
            dict(
                id=sid,
                key=sid + "-" + leader + "-" + fields.get("TimestampMonotonic", ""),
                user=fields.get("Name"),
                ip=fields.get("RemoteHost", ""),
                tty=tty,
                start=fields.get("Timestamp"),
                state=fields.get("State"),
                leader=leader,
                processes=processes[:4096],
            )
        )
    return rows


def disconnect(key, confirm):
    for s in sessions():
        if s["key"] == key:
            if s["user"] == "root" and confirm != "root":
                raise ValueError("请确认 root")
            run("loginctl", "terminate-session", s["id"])
            return s["user"]
    raise ValueError("会话已经结束或发生变化")


def account():
    import pwd

    user = pwd.getpwnam(USER)
    if user.pw_uid < 1000 or user.pw_dir != "/home/" + USER:
        raise ValueError("账号 UID 或主目录不符合预期")
    return user


def status():
    result = {"lease": lease(), "exists": False}
    try:
        user = account()
    except KeyError:
        return result
    home = Path(user.pw_dir)

    # Do not read user-controlled files as root.
    def inspect(*args):
        return run("runuser", "-u", USER, "--", *args, check=False)

    result.update(
        exists=True,
        groups=run("id", "-nG", USER),
        password=run("passwd", "-S", USER),
        keys=inspect("stat", "-Lc", "%s", str(home / ".ssh/authorized_keys"))
        or "0 / 未知",
        cron=bool(run("crontab", "-u", USER, "-l", check=False)),
        services=bool(inspect("ls", "-A", str(home / ".config/systemd/user"))),
    )
    return result


def rotate():
    password = secrets.token_urlsafe(24)
    run("chpasswd", stdin=USER + ":" + password + "\n")
    return password


def strip_groups():
    groups = run("id", "-nG", USER).split()
    for name in ["sudo", "docker"]:
        if name in groups:
            run("gpasswd", "-d", USER, name)


def revoke():
    account()
    write(LEASE, dict(mode="revoking", until=1))
    run("chage", "-E", "1970-01-02", USER)
    run("usermod", "-L", USER)
    run("loginctl", "terminate-user", USER, check=False)
    run("pkill", "-KILL", "-u", USER, check=False)
    strip_groups()
    rotate()
    run("usermod", "-L", USER)
    if run("pgrep", "-u", USER, check=False):
        raise RuntimeError("账号仍有进程，正在重试回收")
    write(LEASE, {})


def expire():
    with locked():
        current = lease()
        if current and current["until"] <= time.time():
            revoke()
            print("temporary access expired", flush=True)
            return True


def manage(op, data):
    with locked():
        account()
        old = lease()
        if op == "off":
            revoke()
            return status()
        if op == "extend" or op == "reset":
            if old.get("mode") == "on-admin" and data.get("allowAdmin") is not True:
                raise ValueError("操作 sudo 授权需要授予 sudo 权限")
            if old.get("until", 0) <= time.time():
                raise ValueError("授权未开启或已过期")
        elif op not in ("on", "on-admin"):
            raise ValueError("无效操作")
        if op == "reset":
            return {"password": rotate(), "lease": old}
        minutes = data.get("minutes", 60)
        if type(minutes) != int or not 1 <= minutes <= 10080:
            raise ValueError("时长必须为 1 至 10080 分钟")
        start = int(time.time())
        until = (old["until"] if op == "extend" else start) + minutes * 60
        if until - start > 604800:
            raise ValueError("剩余授权时长不能超过 7 天")
        if op == "extend":
            updated = dict(old, until=until)
        else:
            if old or run("pgrep", "-u", USER, check=False):
                raise ValueError("请先回收现有授权")
            if op == "on-admin" and data.get("confirm") != "sudo":
                raise ValueError("请确认 sudo")
            revoke()
            updated = dict(
                mode=op, start=start, until=until, note=str(data.get("note", ""))[:180]
            )
        # Date-only fallback, never truncate an active grant at midnight.
        date = datetime.datetime.fromtimestamp(
            until, datetime.timezone.utc
        ).date() + datetime.timedelta(days=1)
        write(LEASE, updated)
        try:
            response = {"lease": updated}
            if op != "extend":
                if op == "on-admin":
                    run("usermod", "-aG", "sudo", USER)
                response["password"] = rotate()
            run("chage", "-E", date.isoformat(), USER)
            return response
        except Exception:
            revoke()
            raise
