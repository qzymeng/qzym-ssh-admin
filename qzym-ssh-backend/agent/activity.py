"""Bounded correlation of Linux audit records. Never save raw EXECVE/PROCTITLE."""

import json
import os
import re
import select
import time

HEADER = re.compile(
    r"^(?:node=\S+ )?type=(SYSCALL|CWD|PATH|EXECVE|EOE|PROCTITLE) msg=audit\(((\d+)\.\d+:\d+)\):"
)
PAIR = re.compile(r'(\w+)=("[^"]*"|\S+)')
VERBS = {
    "git": "status diff log show clone pull push branch checkout switch restore add commit reset fetch merge rebase stash clean init",
    "docker": "compose build pull push ps logs run exec restart start stop rm inspect images up down",
    "systemctl": "status start stop reload restart enable disable daemon-reload is-active",
    "npm": "install ci run build test start publish uninstall",
    "apt": "update upgrade install remove purge list",
    "pip": "install uninstall list show",
}
FILES = {
    "ls",
    "cat",
    "head",
    "tail",
    "stat",
    "less",
    "more",
    "rm",
    "mv",
    "cp",
    "mkdir",
    "rmdir",
    "touch",
    "chmod",
    "chown",
    "ln",
    "cd",
    "du",
    "wc",
    "readlink",
    "realpath",
}


def decoded(value):
    if value.startswith('"'):
        value = value[1:-1]
    elif re.fullmatch(r"(?:[0-9A-Fa-f]{2})+", value):
        value = bytes.fromhex(value).decode(errors="replace")
    return re.sub(r"[\x00-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]", "�", value)


def allowed_argument(name, previous, arg):
    i = len(previous)
    tool = "apt" if name == "apt-get" else name
    if tool in VERBS:
        if i == 1 or (name == "docker" and i == 2 and previous[-1] == "compose"):
            return arg in VERBS[tool].split()
        return (
            name == "systemctl"
            and i == 2
            and re.fullmatch(r"[a-z][a-z0-9-]{0,22}\.(service|timer|socket)", arg)
        )
    if name in ("bash", "sh", "dash") and i == 1 and arg in ("-c", "-lc"):
        return True
    if name in FILES:
        if re.fullmatch(r"-[alhRrdFftipvn]{1,5}|--|[.]{1,2}", arg):
            return True
    elif i != 1 or not re.fullmatch(r"python[0-9.]*|node|bash|dash|sh", name):
        return False
    return re.fullmatch(
        r"(?:(?:/|\.\.?/)[\w./-]{0,160}|[\w./-]{1,120}\.(?:py|sh|js|ts|vue|md|json|conf|txt|log|yaml|yml))",
        arg,
    ) and not re.search(r"[\w-]{24}|token|password|secret", arg, re.IGNORECASE)


def summary(exe, fields):
    # Positive list only. Do not try to redact arbitrary scripts, URLs or tokens.
    name = exe.rsplit("/", 1)[-1]
    result = [name]
    count = int(fields.get("argc", "0"))
    for i in range(1, min(count, 9)):
        arg = decoded(fields.get("a" + str(i), ""))
        if not allowed_argument(name, result, arg):
            break
        result.append(arg)
    if len(result) < count:
        result.append("…")
    return " ".join(result)[:320]


def records(stream):
    """Flush even the last event if the kernel omits EOE or the log is quiet."""
    pending = {}
    buf = b""
    fd = stream.fileno()
    while True:
        block = None
        if select.select([fd], [], [], 0.4)[0]:
            block = os.read(fd, 65536)
            *lines, buf = (buf + block).split(b"\n")
            if len(buf) > 65536:
                buf = b""
            for raw in lines:
                line = raw.decode(errors="replace")
                match = HEADER.match(line)
                if not match:
                    continue
                kind, key, ts = match.groups()
                if kind in ("EOE", "PROCTITLE"):
                    if key in pending:
                        yield pending.pop(key)
                    continue
                if kind == "SYSCALL" and "qzym_" not in line:
                    continue
                if key not in pending and len(pending) >= 512:
                    yield pending.pop(next(iter(pending)))
                item = pending.setdefault(
                    key, {"created": time.monotonic(), "ts": int(ts), "key": key}
                )
                if kind in item:
                    continue
                fields = dict(PAIR.findall(line[match.end() :].split("\x1d", 1)[0]))
                if kind == "PATH" and fields.get("nametype") == "PARENT":
                    continue
                item[kind] = fields
        while pending:
            key = next(iter(pending))
            if block != b"" and time.monotonic() - pending[key]["created"] < 0.8:
                break
            yield pending.pop(key)
        if block == b"":
            return


def describe(item):
    fields = item["SYSCALL"]
    exe = decoded(fields.get("exe", ""))[:240]
    data = {
        k: fields[k][:32]
        for k in ("tty", "ses", "pid", "ppid", "success", "exit", "euid", "auid")
        if k in fields
    }
    data["exe"] = exe
    data["comm"] = decoded(fields.get("comm", ""))[:64]
    data["cwd"] = decoded(item.get("CWD", {}).get("cwd", ""))[:300]
    if fields["key"].strip('"') == "qzym_file":
        data["path"] = decoded(item.get("PATH", {}).get("name", ""))[:300]
    elif "EXECVE" in item:
        data["command"] = summary(exe or data["comm"], item["EXECVE"])
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def unpack(row):
    if row["type"] in ("exec", "file") and row["detail"]:
        text = row["detail"]
        if text.startswith("{"):
            data = json.loads(text)
        else:
            # Original events have no argv, cwd or pid.
            data = {k: v.strip('"') for k, v in PAIR.findall(text)}
        if data:
            row["audit"] = data
            row["detail"] = (
                data.get("command") or data.get("exe") or data.get("comm") or text
            )
    return row


def history(db, d, mode):
    args = {"start": int(d.get("start", 0)), "end": int(d.get("end", 9999999999))}
    where = ["ts BETWEEN :start AND :end"]
    for key in ("type", "user"):
        if d.get(key):
            args[key] = d[key]
            where.append(key + "=:" + key)
    if d.get("ai") == "1":
        where.append("user GLOB 'ai-*'")
    if d.get("ses"):
        ses = str(d["ses"])
        if not re.fullmatch(r"[0-9]{1,10}", ses) or not d.get("user"):
            raise ValueError("请选择账号和有效的审计会话")
        args["ses"] = ses
        where.append("""type IN ('exec','file') AND CASE WHEN json_valid(detail)
            THEN json_extract(detail,'$.ses')=:ses
            ELSE instr(' '||detail||' ',' ses='||:ses||' ')>0 END""")
    if d.get("q"):
        args["q"] = "%" + d["q"] + "%"
        where.append("(user LIKE :q OR detail LIKE :q)")
    if mode == "history_snapshot":
        return dict(
            db.execute(
                "SELECT count(*) total, max(id) until FROM events WHERE "
                + " AND ".join(where),
                args,
            ).fetchone()
        )
    if mode == "history_export":
        args.update(until=int(d["until"]), last=int(d["last"]), after=int(d["after"]))
        where.append("id<=:until AND (ts,id)>(:last,:after)")
        order = "ts,id"
    else:
        order = "ts DESC,id DESC"
        if d.get("beforeId"):
            args.update(before_ts=int(d["beforeTs"]), before_id=int(d["beforeId"]))
            where.append("(ts,id)<(:before_ts,:before_id)")
    args["offset"] = max(0, int(d.get("offset", 0))) if mode == "history" else 0
    sql = "SELECT id,ts,type,user,detail FROM events WHERE " + " AND ".join(where)
    rows = db.execute(sql + " ORDER BY " + order + " LIMIT 200 OFFSET :offset", args)
    return [unpack(dict(row)) for row in rows]
