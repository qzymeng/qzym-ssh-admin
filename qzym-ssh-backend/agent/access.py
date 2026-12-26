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
        # systemd session IDs need not equal the kernel audit session ID.
        audit_id = fields.get("Audit", "")
        if not audit_id.isdecimal() or audit_id in ("0", "4294967295"):
            try:
                audit_id = Path("/proc", leader, "sessionid").read_text().strip()
            except OSError:
                audit_id = ""
        mono = fields.get("TimestampMonotonic", "")
        since = (
            int(time.time() - time.monotonic() + int(mono) / 1000000)
            if mono.isdecimal()
            else 0
        )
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
                auditId=audit_id
                if audit_id.isdecimal() and audit_id != "4294967295"
                else "",
                since=since,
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


def local_users():
    # Match the local account file to NSS. Never pass a directory-only name to userdel.
    users = {}
    for line in Path("/etc/passwd").read_text(errors="replace").splitlines():
        fields = line.split(":")
        if len(fields) == 7 and fields[2].isdigit():
            users[fields[0]] = int(fields[2])
    return users


def login_states():
    # Only return status and expiry. No authentication data leaves this function.
    result = {}
    today = int(time.time() // 86400)
    try:
        with Path("/etc/shadow").open(errors="replace") as source:
            for line in source:
                fields = line.rstrip("\n").split(":")
                if len(fields) < 8:
                    continue
                expired = fields[7].isdigit() and int(fields[7]) <= today
                result[fields[0]] = (
                    "locked"
                    if fields[1].startswith(("!", "*"))
                    else "set"
                    if fields[1]
                    else "empty",
                    expired,
                )
    except OSError:
        pass
    return result


def account_list():
    import pwd
    from collections import Counter

    local = local_users()
    states = login_states()
    managed = {x["username"] for x in read_state()["items"]}
    users = list(pwd.getpwall())
    counts = Counter(u.pw_uid for u in users)
    names = Counter(u.pw_name for u in users)
    result = []
    for user in users:
        name, uid = user.pw_name, user.pw_uid
        shell = user.pw_shell or "/bin/sh"
        is_local = local.get(name) == uid
        password, expired = (
            states.get(name, ("unknown", False)) if is_local else ("unknown", False)
        )
        interactive = (
            os.path.basename(shell)
            not in ("nologin", "false", "true", "sync", "halt", "shutdown")
            and os.path.isabs(shell)
            and os.path.isfile(shell)
            and os.access(shell, os.X_OK)
        )
        reason = ""
        if name == "root" or uid == 0:
            reason = "根账号受保护"
        elif not is_local:
            reason = "由外部目录管理"
        elif not 1000 <= uid <= 60000 or uid == 27183:
            reason = "系统账号受保护"
        elif counts[uid] != 1 or names[name] != 1:
            reason = "账号身份不唯一"
        elif not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]{0,62}[$]?", name):
            reason = "请在主机核实用户名"
        elif name in managed:
            reason = "请先回收临时授权"
        result.append(
            dict(
                username=name,
                uid=uid,
                home=user.pw_dir,
                shell=shell,
                local=is_local,
                password=password,
                expired=expired,
                interactive=interactive,
                managed=name in managed,
                reason=reason,
            )
        )
    return sorted(
        result,
        key=lambda x: (x["uid"] != 0, not x["interactive"], x["uid"], x["username"]),
    )


def removed_ids():
    file = ROOT / "removed.json"
    return (
        json.loads(file.read_text())
        if file.exists()
        else {"names": [], "uids": [], "gids": []}
    )


HOME_ROOT = Path("/home")
MAIL_ROOT = Path("/var/mail")
CRON_ROOT = Path("/var/spool/cron/crontabs")


def remember(name, uid, home, deleted, admin=False):
    registry = removed_ids()
    kept = registry.setdefault("kept", {})
    old = kept.get(name, {})
    kept[name] = dict(
        uid=uid,
        home=home,
        deleted=deleted,
        admin=admin or (old.get("uid") == uid and old.get("admin", False)),
    )
    write(ROOT / "removed.json", registry)


def import_retained(db):
    # Older removals only stored separate lists of names and UIDs. Match audit pairs.
    registry = removed_ids()
    if "imported" in registry:
        return
    if not (ROOT / "grants.json").exists() and not (ROOT / "removed.json").exists():
        # An audit database restored on a different machine proves no local ownership.
        registry["imported"] = True
        write(ROOT / "removed.json", registry)
        return
    kept = registry.setdefault("kept", {})
    for row in db.execute(
        "SELECT type,user,detail FROM events WHERE type IN ('account','grant') ORDER BY id DESC"
    ):
        kind, name, detail = row
        if (
            not name
            or name in kept
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*[$]?", name)
        ):
            continue
        deleted = kind == "account"
        if deleted:
            match = re.fullmatch(r"移除本地账号，保留家目录，UID (\d+)", detail)
            if (
                not match
                or name not in registry["names"]
                or int(match[1]) not in registry["uids"]
            ):
                continue
            uid = int(match[1])
            admin = True
        else:
            try:
                item = json.loads(detail.split(" ", 1)[1])
                uid = item["uid"]
                admin = item["mode"] != "on"
            except (IndexError, KeyError, ValueError, TypeError):
                continue
        if type(uid) == int and 1000 <= uid <= 60000 and uid != 27183:
            kept[name] = dict(
                uid=uid, home=str(HOME_ROOT / name), deleted=deleted, admin=admin
            )
    registry["imported"] = True
    write(ROOT / "removed.json", registry)


def archive_dir(name, uid):
    return HOME_ROOT / ".qzym-retained" / f"{uid}-{name}"


def archive_paths(name, uid):
    folder = archive_dir(name, uid)
    return [(HOME_ROOT / name, folder / "home"), (MAIL_ROOT / name, folder / "mail")]


def check_folder(folder, create=False):
    import stat

    if create:
        folder.mkdir(mode=0o700, exist_ok=True)
    info = folder.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("保留目录权限不安全")


def move_retained(name, info, restore=False):
    """Move only verified, same-filesystem data. No copying or overwriting."""
    import stat

    uid = info["uid"]
    folder = archive_dir(name, uid)
    check_absent(name, uid)
    idle(name, uid)
    if os.path.lexists(CRON_ROOT / name):
        raise ValueError("存在旧定时任务，请先核实")
    if restore:
        check_folder(folder.parent)
        check_folder(folder)
    protected_home(name, uid, info["home"], True)
    check_folder(folder.parent, True)
    check_folder(folder, True)
    registry = removed_ids()
    kept = registry.setdefault("kept", {})
    archives = registry.setdefault("archives", {})
    key = str(uid)
    if restore:
        if name in kept or archives.get(key) != info:
            raise ValueError("保留记录已变化")
        del archives[key]
        kept[name] = dict(info, home=str(HOME_ROOT / name))
    else:
        if key in archives or kept.get(name) != info:
            raise ValueError("保留记录已变化")
        del kept[name]
        archives[key] = dict(info, username=name, home=str(folder / "home"))
    moved = []
    try:
        for index, (current, archived) in enumerate(archive_paths(name, uid)):
            src, dst = (archived, current) if restore else (current, archived)
            if os.path.lexists(dst):
                raise ValueError("目标路径已占用，拒绝覆盖")
            if os.path.lexists(src):
                meta = src.lstat()
                if meta.st_uid != uid or not (
                    stat.S_ISREG(meta.st_mode) if index else stat.S_ISDIR(meta.st_mode)
                ):
                    raise ValueError("保留文件归属异常")
                src.rename(dst)
                moved.append((src, dst))
        write(ROOT / "removed.json", registry)
    except Exception:
        for src, dst in reversed(moved):
            if not os.path.lexists(src):
                dst.rename(src)
        raise
    if restore:
        folder.rmdir()


def park_previous(name):
    info = removed_ids().get("kept", {}).get(name)
    if info and info["deleted"]:
        move_retained(name, info)


def protected_home(name, uid, home, missing=False):
    import stat, pwd

    path = HOME_ROOT / name
    if str(archive_dir(name, uid) / "home") == home:
        path = Path(home)
        check_folder(path.parent.parent)
        check_folder(path.parent)
    if (
        not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_.-]{0,62}[$]?", name)
        or name == "root"
        or type(uid) != int
        or not 1000 <= uid <= 60000
        or uid == 27183
        or str(path) != home
        or HOME_ROOT.resolve() != HOME_ROOT
    ):
        raise ValueError("仅支持独立的 /home/用户名 目录")
    parent = HOME_ROOT.stat()
    if parent.st_uid != os.geteuid() or parent.st_mode & 0o022:
        raise ValueError("家目录上级权限不安全")
    if missing and not os.path.lexists(path):
        return None
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise ValueError("原家目录不存在，不能恢复原账号") from None
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid:
        raise ValueError("家目录类型或归属异常")
    for user in pwd.getpwall():
        if (
            user.pw_name != name
            and user.pw_dir
            and (Path(user.pw_dir) == path or path in Path(user.pw_dir).parents)
        ):
            raise ValueError("其他账号正在共用此目录")
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        mount = Path(line.split()[4])
        if mount == path or path in mount.parents:
            raise ValueError("家目录包含挂载点，请先在主机核实")
    return path


def check_absent(name, uid):
    import pwd

    for lookup, value in ((pwd.getpwnam, name), (pwd.getpwuid, uid)):
        try:
            lookup(value)
        except KeyError:
            continue
        raise ValueError("用户名或 UID 已被占用")
    if name in local_users() or uid in local_users().values():
        raise ValueError("本地账号身份冲突")


def idle(name, uid):
    if any(s["user"] == name for s in sessions()):
        raise ValueError("账号仍有在线 SSH 会话，请先断开")
    processes = run("ps", "-e", "-o", "ruid=,euid=")
    if not processes or str(uid) in processes.split():
        raise ValueError("账号仍有进程或无法确认状态，请先在主机核实")


def inventory(registry=None):
    rows = [dict(row) for row in account_list()]
    active = {item["username"] for item in read_state()["items"]}
    known = {r["username"]: r for r in rows}
    occupied = {r["uid"] for r in rows}
    if registry is None:
        registry = removed_ids()
    entries = list(registry.get("kept", {}).items())
    entries.extend(
        (item["username"], item) for item in registry.get("archives", {}).values()
    )
    for name, info in entries:
        uid = info["uid"]
        row = known.get(name)
        if info["deleted"]:
            if (row or name in active) and info["home"] != str(
                archive_dir(name, uid) / "home"
            ):
                continue
            conflict = uid in occupied
            occupied.add(uid)
            rows.append(
                dict(
                    username=name,
                    uid=uid,
                    home=info["home"],
                    local=True,
                    managed=False,
                    shell="",
                    interactive=False,
                    expired=True,
                    password="unknown",
                    archived=True,
                    reason="UID 已被占用" if conflict else "",
                )
            )
        elif (
            row
            and row["uid"] == uid
            and not row["managed"]
            and row["expired"]
            and row["password"] == "locked"
        ):
            row["retired"] = True
    return rows


def reusable(allow_admin):
    registry = removed_ids()
    kept = registry.get("kept", {})
    result = []
    rows = inventory(registry)
    occupied = {r["username"] for r in rows if not r.get("archived")}
    for row in rows:
        name = row["username"]
        info = registry.get("archives", {}).get(str(row["uid"])) or kept.get(name)
        if (
            not info
            or info["uid"] != row["uid"]
            or (row.get("archived") and name in occupied)
            or row["reason"]
            or not (row.get("archived") or row.get("retired"))
            or (info["admin"] and not allow_admin)
            or row["home"]
            not in (str(HOME_ROOT / name), str(archive_dir(name, row["uid"]) / "home"))
            or not re.fullmatch("[a-z][a-z0-9_-]{0,30}", name)
        ):
            continue
        result.append(
            dict(username=name, uid=row["uid"], archived=bool(row.get("archived")))
        )
    return result


def reopen(data):
    import grp

    choice = data.get("reuse")
    if (
        not isinstance(choice, dict)
        or type(choice.get("uid")) is not int
        or type(choice.get("archived")) is not bool
        or data.get("allowReuse") is not True
        or choice not in reusable(data.get("allowAdmin") is True)
    ):
        raise ValueError("账号状态已变化或没有重新授权权限")
    name, uid = choice["username"], choice["uid"]
    archived = removed_ids().get("archives", {}).get(str(uid))
    path = protected_home(
        name, uid, archived["home"] if archived else str(HOME_ROOT / name)
    )
    idle(name, uid)
    if any(
        os.path.lexists(path / x)
        for x in (
            ".ssh/authorized_keys",
            ".ssh/authorized_keys2",
            ".config/systemd/user",
        )
    ) or os.path.lexists(CRON_ROOT / name):
        raise ValueError("存在旧公钥、用户服务或定时任务，请先在主机核实并处理")
    if choice["archived"]:
        check_absent(name, uid)
        for lookup, key in ((grp.getgrnam, name), (grp.getgrgid, uid)):
            try:
                lookup(key)
            except KeyError:
                continue
            raise ValueError("原用户组名称或编号已被占用")
        if archived:
            park_previous(name)
            move_retained(name, archived, True)
            path = HOME_ROOT / name
        run(
            "useradd",
            "-M",
            "-U",
            "-u",
            str(uid),
            "-K",
            f"GID_MIN={uid}",
            "-K",
            f"GID_MAX={uid}",
            "-d",
            str(path),
            "-s",
            "/usr/sbin/nologin",
            "-e",
            "1970-01-02",
            name,
        )
    account(name, uid)
    remember(name, uid, str(path), False)
    return name, uid


def purge_account(data):
    import shutil, stat

    name, uid = data.get("username"), data.get("uid")
    if type(uid) != int or not isinstance(name, str) or data.get("confirm") != name:
        raise ValueError("请确认用户名和 UID")
    row = next(
        (r for r in inventory() if r["username"] == name and r["uid"] == uid), None
    )
    if (
        not row
        or row["reason"]
        or bool(row.get("archived")) is not data.get("archived")
    ):
        raise ValueError("账号受保护或状态已变化，请刷新")
    if not shutil.rmtree.avoids_symlink_attacks:
        raise ValueError("主机不支持安全目录清理")
    registry = removed_ids()
    saved = registry.get("archives", {}).get(str(uid))
    if saved and saved["username"] == name and row.get("archived"):
        import pwd

        try:
            pwd.getpwuid(uid)
        except KeyError:
            pass
        else:
            raise ValueError("UID 已被占用")
        path = protected_home(name, uid, saved["home"], True)
        folder = archive_dir(name, uid)
        mail = folder / "mail"
        if os.path.lexists(mail):
            meta = mail.lstat()
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != uid:
                raise ValueError("保留邮箱归属异常")
            mail.unlink()
        if path:
            shutil.rmtree(path)
        folder.rmdir()
        del registry["archives"][str(uid)]
        write(ROOT / "removed.json", registry)
        return
    # Check ownership before deleting the account so a known conflict cannot
    # leave a partially removed account.
    protected_home(name, uid, row["home"], True)
    for parent in (MAIL_ROOT, CRON_ROOT):
        file = parent / name
        if os.path.lexists(file):
            info = file.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
                raise ValueError("邮件或定时任务归属异常，已拒绝清理")
    if not row.get("archived"):
        remove_account(data)
    check_absent(name, uid)
    idle(name, uid)
    path = protected_home(name, uid, row["home"], True)
    for parent in (MAIL_ROOT, CRON_ROOT):
        file = parent / name
        if os.path.lexists(file):
            info = file.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_uid != uid:
                raise ValueError("邮件或定时任务归属异常，已保留待核实")
            file.unlink()
    if path:
        shutil.rmtree(path)
    registry = removed_ids()
    registry.get("kept", {}).pop(name, None)
    write(ROOT / "removed.json", registry)


def remove_account(data):
    """Caller holds the same lock as grant creation, expiry and policy updates."""
    import pwd, grp

    name, uid = data.get("username"), data.get("uid")
    if not isinstance(name, str) or data.get("confirm") != name or type(uid) != int:
        raise ValueError("请核对要移除的用户名和 UID")
    row = next(
        (u for u in account_list() if u["username"] == name and u["uid"] == uid), None
    )
    if not row:
        raise ValueError("账号身份已变化，请刷新后重试")
    if row["reason"]:
        raise ValueError(row["reason"])
    idle(name, uid)
    user = pwd.getpwnam(name)
    if (
        uid == 0
        or name == "root"
        or user.pw_uid != uid
        or pwd.getpwuid(uid).pw_name != name
        or local_users().get(name) != uid
        or user.pw_dir != row["home"]
        or (user.pw_shell or "/bin/sh") != row["shell"]
    ):
        raise ValueError("账号身份已变化，请刷新后重试")
    # Files are retained. Don't hand their numeric ownership to later temporary accounts.
    reserved = removed_ids()
    for key, value in (("names", name), ("uids", uid), ("gids", user.pw_gid)):
        if value not in reserved[key]:
            reserved[key].append(value)
    try:
        gid = grp.getgrnam(name).gr_gid
        if gid not in reserved["gids"]:
            reserved["gids"].append(gid)
    except KeyError:
        pass
    write(ROOT / "removed.json", reserved)
    prior = reserved.get("kept", {}).get(name)
    remember(name, uid, row["home"], True, not prior or prior["uid"] != uid)
    try:
        run("userdel", "--", name)
    except Exception:
        if local_users().get(name) == uid:
            write(ROOT / "removed.json", reserved)
        raise


def grant_id_options():
    reserved = removed_ids()
    if not reserved["uids"]:
        return ["-K", "UID_MAX=27182", "-K", "GID_MAX=27182"]
    import pwd, grp

    unavailable = set(reserved["uids"] + reserved["gids"])
    for user in pwd.getpwall():
        unavailable.update((user.pw_uid, user.pw_gid))
    unavailable.update(g.gr_gid for g in grp.getgrall())
    start = 1 + max((n for n in unavailable if 1000 <= n < 27183), default=999)
    for number in (*range(start, 27183), *range(1000, start)):
        if number not in unavailable:
            return [
                "-u",
                str(number),
                "-K",
                "UID_MAX=27182",
                "-K",
                f"GID_MIN={number}",
                "-K",
                f"GID_MAX={number}",
            ]
    raise ValueError("无可用的临时账号 UID 或 GID")


def retained_names():
    # "names" is an append-only migration history, including completed purges.
    registry = removed_ids()
    return set(registry.get("kept", {})) | {
        item["username"] for item in registry.get("archives", {}).values()
    }


def available(name, retained=None):
    import pwd, grp

    if retained is None:
        retained = retained_names()
    if (
        name in retained
        or name in ("root", USER, "nobody", "sudo", "docker")
        or any(
            os.path.lexists(base / name) for base in (HOME_ROOT, MAIL_ROOT, CRON_ROOT)
        )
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
    retained = retained_names()
    for name in requested:
        if not isinstance(name, str) or (
            name and not re.fullmatch("[a-z][a-z0-9_-]{0,30}", name)
        ):
            raise ValueError(
                "用户名需以小写字母开头，只能含小写字母、数字、下划线和短横线，最长 31 位"
            )
        if name:
            if name in reserved:
                raise ValueError("用户名重复或正在使用：" + name)
            if name in retained:
                raise ValueError(
                    f"{name} 已回收或移除，不能同名新建。请在「账号来源」中单独重新授权，"
                    "如无可选记录请联系管理员。只有彻底清理后才能新建。"
                )
            if not available(name, retained):
                raise ValueError(
                    "用户名、同名组或关联文件已存在，或名称受保护：" + name
                )
            reserved.add(name)
    names = []
    state["next"] = 1
    for name in requested:
        if not name:
            while True:
                name = f"ai-{state['next']:03d}"
                state["next"] += 1
                if name not in reserved and available(name, retained):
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
    remember(name, item["uid"], "/home/" + name, False, item.get("mode") != "on")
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
        *grant_id_options(),
        "-K",
        "HOME_MODE=0700",
        "-e",
        "1970-01-02",
        name,
    )
    user = account(name)
    if user.pw_gid == 27183:
        raise ValueError("账号与服务组冲突")
    reserved = removed_ids()
    if user.pw_uid in reserved["uids"] or user.pw_gid in reserved["gids"]:
        raise ValueError("账号编号与已移除的账号冲突，已拒绝激活")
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
    reuse = data.get("reuse") is not None
    if reuse and requested != [""]:
        raise ValueError("重新授权请单独操作")
    names = [""] if reuse else names_for(state, requested)
    created = []
    credentials = []
    try:
        for name in names:
            if reuse:
                name, uid = reopen(data)
            else:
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
            if reuse:
                run("usermod", "-s", "/bin/bash", name)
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
