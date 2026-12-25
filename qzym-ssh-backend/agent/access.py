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


def account(name=USER, uid=None):
    import pwd

    user = pwd.getpwnam(name)
    if (
        user.pw_uid < 1000
        or user.pw_uid in (27183, 65534)
        or user.pw_dir != "/home/" + name
        or (uid is not None and user.pw_uid != uid)
        or pwd.getpwuid(user.pw_uid).pw_name != name
    ):
        raise ValueError("账号身份异常，拒绝操作，请在主机核实")
    return user


def read_state():
    path = ROOT / "grants.json"
    state = json.loads(path.read_text()) if path.exists() else {"next": 1, "items": []}
    # Keep the pre-upgrade lease in its original file until it expires.
    old = lease()
    if old:
        if "id" not in old:
            try:
                uid = account().pw_uid
            except (KeyError, ValueError):
                uid = -1
            old.update(id=secrets.token_hex(16), username=USER, uid=uid)
            write(LEASE, old)
        state["items"].append(old)
    return state


def save(state):
    write(
        ROOT / "grants.json",
        dict(
            next=state["next"],
            items=[x for x in state["items"] if x["username"] != USER],
        ),
    )


def persist(state, item):
    if item["username"] == USER:
        write(LEASE, item)
    else:
        save(state)


def available(name):
    import pwd, grp

    if name in ("root", USER, "nobody", "sudo", "docker") or os.path.lexists(
        "/home/" + name
    ):
        return False
    for lookup in (pwd.getpwnam, grp.getgrnam):
        try:
            lookup(name)
            return False
        except KeyError:
            pass
    return True


def names_for(state, requested):
    reserved = {item["username"] for item in state["items"]}
    for name in requested:
        if not isinstance(name, str) or (
            name and not re.fullmatch("[a-z][a-z0-9_-]{0,30}", name)
        ):
            raise ValueError(
                "用户名需以小写字母开头，只能含小写字母、数字、下划线和短横线，最长 31 位"
            )
        if name:
            if name in reserved or not available(name):
                raise ValueError("用户名、同名组或主目录已存在，或名称已保留：" + name)
            reserved.add(name)
    names = []
    for name in requested:
        if not name:
            while True:
                name = f"ai-{state['next']:03d}"
                state["next"] += 1
                if name not in reserved and available(name):
                    break
        names.append(name)
    return names


def status():
    with locked():
        state = read_state()
        return {"items": state["items"], "next": names_for(state, [""])[0]}


def target(state, data):
    item = next((x for x in state["items"] if x["id"] == data.get("id")), None)
    if not item:
        raise ValueError("授权不存在或已回收，请刷新")
    return item


def inspect_account(data):
    with locked():
        item = target(read_state(), data)
        name = item["username"]
        user = account(name, item["uid"])
        home = Path(user.pw_dir)

        def inspect(*args):
            return run("runuser", "-u", name, "--", *args, check=False)

        return dict(
            username=name,
            groups=run("id", "-nG", name),
            password=run("passwd", "-S", name),
            keys=inspect("stat", "-Lc", "%s", str(home / ".ssh/authorized_keys"))
            or "0 / 未知",
            cron=bool(run("crontab", "-u", name, "-l", check=False)),
            services=bool(inspect("ls", "-A", str(home / ".config/systemd/user"))),
        )


def rotate(name):
    password = secrets.token_urlsafe(24)
    run("chpasswd", stdin=name + ":" + password + "\n")
    return password


def check_unprivileged(name):
    # Reject pre-existing group memberships and sudoers entries for this name.
    if run("id", "-nG", name).split() != [name]:
        raise ValueError("账号用户组不符合普通授权要求")
    result = subprocess.run(
        ["sudo", "-n", "-l", "-U", name],
        env={**os.environ, "LC_ALL": "C"},
        capture_output=True,
        text=True,
        timeout=8,
    )
    if result.returncode not in (0, 1) or not re.fullmatch(
        r"User " + re.escape(name) + r" is not allowed to run sudo on [^\r\n]+",
        (result.stdout + result.stderr).strip(),
    ):
        raise ValueError("无法确认普通账号没有 sudo 权限，已拒绝授权")


def revoke(state, item):
    name = item["username"]
    account(name, item["uid"])
    item.update(state="revoking")
    try:
        persist(state, item)
    except OSError:
        # A full state volume must not prevent locking the system account.
        print("could not save revocation marker", name, flush=True)
    run("chage", "-E", "1970-01-02", name)
    run("usermod", "-p", "!", name)
    run("loginctl", "terminate-user", name, check=False)
    run("pkill", "-KILL", "-u", name, check=False)
    groups = run("id", "-nG", name).split()
    for group in ("sudo", "docker"):
        if group in groups:
            run("gpasswd", "-d", name, group)
    if run("pgrep", "-u", name, check=False):
        raise RuntimeError("账号仍有进程，正在重试回收")
    if name != USER:
        run("usermod", "-s", "/usr/sbin/nologin", name)
    else:
        write(LEASE, {})
    state["items"].remove(item)
    save(state)


def expire():
    expired = []
    with locked():
        state = read_state()
        for item in list(state["items"]):
            if item.get("state") or item["until"] <= time.time():
                try:
                    revoke(state, item)
                    expired.append(item["username"])
                except Exception as error:
                    print(
                        "temporary access cleanup failed",
                        item["username"],
                        str(error),
                        flush=True,
                    )
    return expired


def set_expiry(name, until):
    date = datetime.datetime.fromtimestamp(
        until, datetime.timezone.utc
    ).date() + datetime.timedelta(days=1)
    run("chage", "-E", date.isoformat(), name)


def provision(name):
    if not available(name):
        raise ValueError("账号已存在，请更换用户名")
    # Start expired and locked, using a private group and a fresh home.
    run(
        "useradd",
        "-m",
        "-U",
        "-d",
        "/home/" + name,
        "-s",
        "/bin/bash",
        "-K",
        "UID_MAX=27182",
        "-K",
        "GID_MAX=27182",
        "-K",
        "HOME_MODE=0700",
        "-e",
        "1970-01-02",
        name,
    )
    user = account(name)
    if user.pw_gid == 27183:
        raise ValueError("账号与服务组冲突")
    return user.pw_uid


def issue(op, data, state, minutes):
    requested = data.get("usernames", [""])
    if not isinstance(requested, list) or not 1 <= len(requested) <= 10:
        raise ValueError("一次只能创建 1 至 10 个临时账号")
    if len(requested) > 1 and data.get("allowBatch") is not True:
        raise ValueError("没有批量创建权限")
    if any(requested) and data.get("allowCustom") is not True:
        raise ValueError("没有自定义用户名权限")
    if op == "on-admin" and (
        data.get("confirm") != "sudo" or data.get("allowAdmin") is not True
    ):
        raise ValueError("请确认 sudo 授权权限")
    if len(state["items"]) + len(requested) > 50:
        raise ValueError("同时托管的临时账号不能超过 50 个")
    names = names_for(state, requested)
    created = []
    credentials = []
    try:
        for name in names:
            uid = provision(name)
            item = dict(
                id=secrets.token_hex(16),
                username=name,
                uid=uid,
                mode=op,
                state="pending",
                until=0,
                note=str(data.get("note", ""))[:180],
            )
            created.append(item)
            state["items"].append(item)
            save(state)
            check_unprivileged(name)
        start = int(time.time())
        for item in created:
            name = item["username"]
            account(name, item["uid"])
            if op == "on-admin":
                run("usermod", "-aG", "sudo", name)
            item.update(start=start, until=start + minutes * 60)
            credentials.append(dict(username=name, password=rotate(name)))
            set_expiry(name, item["until"])
        for item in created:
            del item["state"]
        save(state)
        return dict(credentials=credentials, leases=created)
    except Exception as error:
        failed = []
        for item in created:
            item["state"] = "revoking"
        for item in created:
            try:
                revoke(state, item)
            except Exception:
                failed.append(item["username"])
        if failed:
            raise RuntimeError(
                "创建失败，以下账号待重试回收：" + ", ".join(failed)
            ) from error
        raise


def manage(op, data):
    with locked():
        state = read_state()
        minutes = data.get("minutes", 60)
        if op in ("on", "on-admin", "extend") and (
            type(minutes) != int or not 1 <= minutes <= 10080
        ):
            raise ValueError("时长必须为 1 至 10080 分钟")
        if op in ("on", "on-admin"):
            return issue(op, data, state, minutes)
        if op not in ("extend", "reset", "off"):
            raise ValueError("无效操作")
        item = target(state, data)
        name = item["username"]
        if item.get("mode") != "on" and data.get("allowAdmin") is not True:
            raise ValueError("操作 sudo 授权需要授予 sudo 权限")
        if op == "off":
            revoke(state, item)
            return {"leases": [item]}
        if item.get("state") or item["until"] <= time.time():
            raise ValueError("授权已过期或正在回收")
        account(name, item["uid"])
        if item["mode"] != "on-admin":
            check_unprivileged(name)
        if op == "reset":
            return dict(
                credentials=[dict(username=name, password=rotate(name))], leases=[item]
            )
        until = item["until"] + minutes * 60
        if until - time.time() > 604800:
            raise ValueError("剩余授权时长不能超过 7 天")
        previous = item["until"]
        item["until"] = until
        persist(state, item)
        try:
            set_expiry(name, until)
        except Exception:
            item["until"] = previous
            persist(state, item)
            raise
        return {"leases": [item]}
