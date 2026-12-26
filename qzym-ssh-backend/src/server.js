import express from "express";
import session from "express-session";
import helmet from "helmet";
import * as oidc from "openid-client";
import { DatabaseSync } from "node:sqlite";
import { createServer } from "node:http";
import net from "node:net";
import { Server } from "socket.io";
import { pathToFileURL } from "node:url";
import { accounts, directory, logtoName } from "./accounts.js";
import { exportRecording } from "./export.js";
import { exportHistory } from "./history.js";
import { catalog } from "./roles.js";

export function agent(op, data) {
  return new Promise((resolve, reject) => {
    const client = net.connect("/ipc/agent.sock");
    let raw = "";
    client.setEncoding("utf8");
    client.on("connect", () =>
      client.write(JSON.stringify({ op, data }) + "\n"),
    );
    client.on("data", (chunk) => {
      raw += chunk;
      if (raw.length > 8 * 1024 * 1024)
        client.destroy(new Error("response too large"));
    });
    client.setTimeout(45000, () => client.destroy(new Error("timeout")));
    client.on("error", () =>
      reject(new Error("主机服务连接失败，请检查 Agent")),
    );
    client.on("end", () => {
      try {
        const msg = JSON.parse(raw);
        if (msg.error) reject(new Error(msg.error));
        else resolve(msg.data);
      } catch {
        reject(new Error("Agent 响应不完整"));
      }
    });
  });
}

export function build(env, call = agent, path = "/data/main.db") {
  const { ORIGIN, CLIENT_ID, CLIENT_SECRET, ISSUER, ADMINS, SESSION_SECRET } =
    env;
  if (
    ![CLIENT_ID, CLIENT_SECRET, ADMINS, SESSION_SECRET].every(Boolean) ||
    SESSION_SECRET.length < 32 ||
    new URL(ORIGIN).origin !== ORIGIN ||
    !ORIGIN.startsWith("https://") ||
    !ISSUER.startsWith("https://")
  )
    throw Error("配置缺失");
  const allowed = new Set(
    ADMINS.split(",")
      .map((s) => s.trim())
      .filter(Boolean),
  );
  const db = new DatabaseSync(path);
  db.exec(
    "PRAGMA busy_timeout=5000; PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS operations(id INTEGER PRIMARY KEY, ts INTEGER, actor TEXT, action TEXT, detail TEXT, result TEXT); CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, expires INTEGER, body TEXT);",
  );
  const members = accounts(db, allowed),
    users = directory(env);
  const log = db.prepare(
    "INSERT INTO operations(ts,actor,action,detail,result) VALUES(unixepoch(),?,?,?,?)",
  );
  const updateResult = db.prepare("UPDATE operations SET result=? WHERE id=?");
  async function audited(actor, action, detail, execute) {
    const { lastInsertRowid: id } = log.run(actor, action, JSON.stringify(detail), "待核实");
    try {
      const data = await execute(id);
      updateResult.run("成功", id);
      io.emit("changed");
      return data;
    } catch (e) {
      updateResult.run("失败或未确认", id);
      throw e;
    }
  }
  class Store extends session.Store {
    get(id, cb) {
      const entry = db
        .prepare("SELECT body FROM sessions WHERE id=? AND expires>unixepoch()")
        .get(id);
      cb(null, entry ? JSON.parse(entry.body) : null);
    }
    set(id, s, cb) {
      db.prepare("INSERT OR REPLACE INTO sessions VALUES(?,?,?)").run(
        id,
        Math.floor(Date.parse(s.cookie.expires) / 1000),
        JSON.stringify(s),
      );
      cb?.();
    }
    destroy(id, cb) {
      db.prepare("DELETE FROM sessions WHERE id=?").run(id);
      cb?.();
    }
  }
  const store = new Store();
  setInterval(
    () => db.exec("DELETE FROM sessions WHERE expires<=unixepoch()"),
    60000,
  ).unref();
  const auth = session({
    secret: SESSION_SECRET,
    name: "__Host-qzym-ssh",
    store,
    resave: false,
    saveUninitialized: false,
    cookie: { httpOnly: true, sameSite: "lax", secure: true, maxAge: 3600000 },
  });
  const app = express(),
    server = createServer(app);
  app.set("trust proxy", 1);
  app.use(helmet(), express.json({ limit: "8kb" }), (req, res, next) => {
    res.set("Cache-Control", "no-store");
    if (
      req.method !== "GET" &&
      (req.get("Origin") !== ORIGIN || !req.is("application/json"))
    )
      return res.sendStatus(403);
    next();
  });
  app.get("/healthz", (req, res) => {
    db.prepare("SELECT 1").get();
    res.json({ ok: true });
  });
  app.use(auth);
  let config;
  async function provider() {
    return (config ??= await oidc.discovery(
      new URL(ISSUER),
      CLIENT_ID,
      CLIENT_SECRET,
    ));
  }
  const callback = ORIGIN + "/auth/callback";
  app.get("/auth/login", async (req, res) => {
    const p = await provider(),
      verifier = oidc.randomPKCECodeVerifier(),
      state = oidc.randomState(),
      nonce = oidc.randomNonce();
    req.session.flow = { verifier, state, nonce, time: Date.now() };
    res.redirect(
      oidc.buildAuthorizationUrl(p, {
        redirect_uri: callback,
        scope: "openid profile",
        ...(req.query.reauth === "1" ? { prompt: "login" } : {}),
        state,
        nonce,
        code_challenge: await oidc.calculatePKCECodeChallenge(verifier),
        code_challenge_method: "S256",
      }).href,
    );
  });
  app.get("/auth/callback", async (req, res) => {
    const flow = req.session.flow;
    delete req.session.flow;
    if (!flow || Date.now() - flow.time > 600000)
      return res.redirect("/?auth=expired");
    const tokens = await oidc.authorizationCodeGrant(
      await provider(),
      new URL(ORIGIN + req.originalUrl),
      {
        pkceCodeVerifier: flow.verifier,
        expectedState: flow.state,
        expectedNonce: flow.nonce,
        idTokenExpected: true,
      },
    );
    const claims = tokens.claims();
    const sub = claims?.sub;
    if (!members.current(sub)) {
      req.session.destroy(() => res.redirect("/?auth=denied"));
      return;
    }
    let name = logtoName(claims);
    if (!claims.nickname && tokens.access_token) {
      try {
        const info = await oidc.fetchUserInfo(
          await provider(),
          tokens.access_token,
          sub,
        );
        name = logtoName({ ...claims, ...info }) || name;
      } catch {
        // Profile data is optional. The verified ID token still identifies the user.
        console.warn("无法获取 Logto 昵称，使用已有资料");
      }
    }
    await new Promise((resolve, reject) =>
      req.session.regenerate((e) => (e ? reject(e) : resolve())),
    );
    req.session.user = sub;
    req.session.logtoName = name;
    db.prepare("UPDATE members SET lastLogin=unixepoch() WHERE id=?").run(sub);
    req.session.deadline = Date.now() + 3600000;
    log.run(sub, "login", "", "成功");
    res.redirect("/");
  });
  const valid = (s) => s?.deadline > Date.now() && members.current(s.user);
  app.use("/api", (req, res, next) =>
    valid(req.session) ? next() : res.status(401).json({ error: "请登录" }),
  );
  const can = (session, key) => valid(session)?.permissions?.includes(key);
  const permit =
    (...keys) =>
    (req, res, next) => {
      const permissions = valid(req.session)?.permissions;
      if (keys.some((key) => permissions?.includes(key))) return next();
      res.status(403).json({ error: "当前账号没有此操作权限" });
    };
  app.get("/api/me", async (req, res) => {
    const id = req.session.user;
    // Sessions issued before the upgrade have no OIDC profile attached.
    const name =
      req.session.logtoName || (await users.nameFor(id).catch(() => ""));
    const member = valid(req.session);
    if (!member) return res.status(401).json({ error: "请登录" });
    res.json({ user: id, ...member, logtoName: name });
  });
  app.post("/api/nickname", (req, res) => {
    const result = members.nickname(req.session.user, req.body.nickname);
    log.run(req.session.user, "nickname", "", "成功");
    res.json(result);
  });
  app.post("/api/logout", (req, res) => {
    log.run(req.session.user, "logout", "", "成功");
    req.session.destroy(() => {
      res.clearCookie("__Host-qzym-ssh", {
        secure: true,
        path: "/",
        httpOnly: true,
        sameSite: "lax",
      });
      res.json({ ok: true });
    });
  });
  app.get("/api/members", permit("members"), (req, res) =>
    res.json(members.list()),
  );
  app.get("/api/roles", permit("members"), (req, res) =>
    res.json({ catalog, roles: members.roles(req.session.user) }),
  );
  function revokeSockets(matches) {
    for (const s of io.sockets.sockets.values()) {
      if (matches(s.request.session.user)) {
        s.emit("revoked");
        s.disconnect(true);
      }
    }
  }
  app.post("/api/roles", permit("manage"), (req, res) => {
    const id = members.saveRole(req.session.user, req.body, log);
    res.json({ id, roles: members.roles(req.session.user) });
    revokeSockets((user) => members.current(user)?.role === id);
  });
  app.get("/api/directory", permit("members"), async (req, res) => {
    const page = Number(req.query.page || 1);
    if (!Number.isSafeInteger(page) || page < 1) throw Error("页码无效");
    const entries = await users.list(page);
    if (!can(req.session, "members")) return res.sendStatus(403);
    res.json(entries);
  });
  app.post("/api/role", permit("assign"), (req, res) => {
    members.setRole(
      req.session.user,
      req.body.id,
      req.body.role,
      log,
      req.body.revision,
    );
    revokeSockets((user) => user === req.body.id);
    res.json({ ok: true });
  });
  app.post("/api/export", permit("export"), (req, res) =>
    exportRecording(req, res, call, db, log, valid),
  );
  app.post("/api/exportHistory", permit("exportHistory"), (req, res) =>
    exportHistory(req, res, call, db, log, valid),
  );
  app.get("/api/operations", permit("operations"), (req, res) =>
    res.json(
      db.prepare("SELECT * FROM operations ORDER BY id DESC LIMIT 500").all(),
    ),
  );
  for (const op of ["overview", "history", "frames", "trends"]) {
    const required =
      op === "overview"
        ? ["overview", "sessions", "access", "frames", "settings"]
        : [op === "trends" ? "overview" : op];
    const guard = permit(...required);
    app.get("/api/" + op, guard, async (req, res) => {
      if (op === "frames" && !Number(req.query.after))
        log.run(req.session.user, "play", String(req.query.rec), "已请求");
      const data = await call(op, req.query);
      const rights = valid(req.session)?.permissions;
      const has = (key) => rights?.includes(key);
      if (!required.some(has)) return res.sendStatus(403);
      if (op === "overview") {
        const result = {};
        if (has("overview")) {
          result.trends = data.trends;
          result.sessionCount = data.sessions?.length ?? 0;
          result.onlineUsers = new Set(data.sessions?.map((s) => s.user)).size;
        }
        if (has("overview") || has("settings")) result.health = data.health;
        if (has("sessions")) result.sessions = data.sessions;
        if (has("frames")) result.records = data.records;
        if (has("access")) result.account = data.account;
        if (has("settings")) {
          for (const key of ["policy", "sshUsers", "bytes", "free"])
            result[key] = data[key];
          result.database = {
            version: db.prepare("SELECT sqlite_version() v").get().v,
            bytes: db
              .prepare(
                "SELECT page_count*page_size b FROM pragma_page_count(),pragma_page_size()",
              )
              .get().b,
          };
        }
        return res.json(result);
      }
      res.json(data);
    });
  }
  app.get("/api/loginDisplay", permit("loginDisplay"), async (req, res) => {
    const { username } = req.query;
    if (typeof username !== "string" || !username) throw Error("请选择主机账号");
    const display = await call("loginDisplay", { username });
    if (!can(req.session, "loginDisplay")) return res.sendStatus(403);
    res.json(display);
  });
  app.post("/api/loginDisplay", permit("loginDisplay"), async (req, res) => {
    const { username, uid, mode, text } = req.body;
    if (typeof username !== "string" || !username || !Number.isSafeInteger(uid) ||
        uid < 0 || !["original", "text", "panel", "off"].includes(mode) ||
        typeof text !== "string" || text.length > 1500 ||
        /[\p{C}\p{Zl}\p{Zp}]/u.test(text.replaceAll("\n", "")) ||
        (mode === "text" && !text.trim()) ||
        (["off", "original"].includes(mode) && text))
      throw Error("登录显示参数无效，请使用 1500 字以内的纯文本");
    const target = { username, uid, mode };
    const result = await audited(req.session.user, "loginDisplay", target, () =>
      call("setLoginDisplay", { ...target, text }));
    res.json(result);
  });
  app.get("/api/hostAccounts", permit("hostAccounts"), async (req, res) => {
    const rows = await call("hostAccounts", {});
    if (!can(req.session, "hostAccounts")) return res.sendStatus(403);
    res.json(rows);
  });
  app.get("/api/reusable", permit("reuseAccount"), async (req, res) => {
    const rows = await call("reusable", {
      allowAdmin: can(req.session, "on-admin"),
    });
    if (!can(req.session, "reuseAccount")) return res.sendStatus(403);
    res.json(rows);
  });
  for (const action of ["removeAccount", "purgeAccount"])
    app.post("/api/" + action, permit(action), async (req, res) => {
      const purge = action === "purgeAccount";
      if (
        purge &&
        (!can(req.session, "removeAccount") ||
          typeof req.body?.archived !== "boolean" ||
          req.body?.purge !== true)
      )
        return res.status(400).json({ error: "请确认彻底清理" });
      if (!can(req.session, "hostAccounts")) return res.sendStatus(403);
      const { username, uid, confirm } = req.body ?? {};
      if (
        typeof username !== "string" ||
        !/^[a-zA-Z_][a-zA-Z0-9_.-]{0,62}[$]?$/.test(username) ||
        !Number.isSafeInteger(uid) ||
        confirm !== username
      )
        throw Error("请准确输入要移除的主机用户名");
      if (username === "root" || uid < 1000 || uid > 60000 || uid === 27183)
        return res
          .status(403)
          .json({ error: "不能移除 root 或受保护的系统账号" });
      const target = { username, uid };
      const payload = { ...target, confirm, ...(purge ? { archived: req.body.archived } : {}) };
      res.json(await audited(req.session.user, action, target, () => call(action, payload)));
    });
  const grantId = /^[a-f0-9]{32}$/;
  app.get("/api/inspect", permit("access"), async (req, res) => {
    const id = req.query.id;
    if (typeof id !== "string" || !grantId.test(id))
      throw Error("无效授权编号");
    const result = await call("inspect", { id });
    if (!can(req.session, "access")) return res.sendStatus(403);
    res.json(result);
  });
  for (const op of [
    "on",
    "on-admin",
    "extend",
    "reset",
    "off",
    "disconnect",
    "clean",
    "policy",
    "check",
  ]) {
    app.post("/api/" + op, permit(op), async (req, res) => {
      if (op === "disconnect" && !can(req.session, "root")) {
        if (req.body.confirm === "root")
          return res.status(403).json({ error: "没有断开 root 会话的权限" });
        req.body.confirm = "";
      }
      const create = op === "on" || op === "on-admin";
      const grant = create || ["reset", "extend", "off"].includes(op);
      let payload = req.body ?? {};
      if (grant) {
        const {
          id,
          minutes = 60,
          note = "",
          confirm,
          usernames = [""],
        } = payload;
        const allowAdmin = can(req.session, "on-admin");
        if (create) {
          const reuse = payload.reuse;
          if (reuse != null) {
            if (!can(req.session, "reuseAccount"))
              return res.status(403).json({ error: "没有重新授权权限" });
            if (
              !Array.isArray(usernames) ||
              usernames.length !== 1 ||
              usernames[0] !== "" ||
              typeof reuse.username !== "string" ||
              !Number.isInteger(reuse.uid) ||
              typeof reuse.archived !== "boolean"
            )
              throw Error("保留账号参数无效");
          }
          const allowBatch = can(req.session, "batchGrant");
          const allowCustom = can(req.session, "customName");
          if (
            !Array.isArray(usernames) ||
            usernames.length < 1 ||
            usernames.length > 10 ||
            usernames.some(
              (name) =>
                typeof name !== "string" ||
                (name !== "" && !/^[a-z][a-z0-9_-]{0,30}$/.test(name)),
            )
          )
            throw Error("用户名或创建数量无效");
          if (usernames.length > 1 && !allowBatch)
            return res.status(403).json({ error: "没有批量创建权限" });
          if (usernames.some(Boolean) && !allowCustom)
            return res.status(403).json({ error: "没有自定义用户名权限" });
          if (op === "on-admin" && confirm !== "sudo")
            throw Error("请确认 sudo 授权");
          if (typeof note !== "string" || note.length > 180)
            throw Error("用途最长 180 字");
          payload = {
            minutes,
            note,
            usernames,
            confirm,
            allowAdmin,
            allowCustom,
            allowBatch,
            ...(reuse != null
              ? {
                  allowReuse: true,
                  reuse: {
                    username: reuse.username,
                    uid: reuse.uid,
                    archived: reuse.archived,
                  },
                }
              : {}),
          };
        } else {
          if (typeof id !== "string" || !grantId.test(id))
            throw Error("请指定有效的授权编号");
          payload = { id, allowAdmin };
          if (op === "extend") payload.minutes = minutes;
        }
        if (
          (create || op === "extend") &&
          (!Number.isInteger(minutes) || minutes < 1 || minutes > 10080)
        )
          throw Error("时长必须为 1 至 10080 分钟");
      }
      const { key, minutes, note, days, mb, reserve, record } = payload;
      const detail = {
        key, minutes, note, days, mb, reserve, record,
        overrides: payload.overrides,
        id: grant ? payload.id : undefined,
        usernames: create ? payload.usernames : undefined,
      };
      const result = await audited(req.session.user, op, detail, async (id) => {
        // A single-account Agent must never interpret an ID-targeted action.
        const data =
          op === "check"
            ? db.prepare("PRAGMA quick_check").get()
            : await call(grant ? "grant." + op : op, payload);
        if (grant && data.leases) {
          db.prepare("UPDATE operations SET detail=? WHERE id=?").run(
            JSON.stringify({
              minutes,
              note,
              accounts: data.leases.map(({ username, id, mode }) => ({
                username,
                id,
                mode,
              })),
            }),
            id,
          );
        }
        return data;
      });
      if (grant && (!can(req.session, op) ||
          !db.prepare("SELECT 1 FROM sessions WHERE id=? AND expires>unixepoch()").get(req.sessionID)))
        return res.sendStatus(403);
      res.json(result);
    });
  }
  app.use((err, req, res, next) => {
    console.error(req.path, err.name, err.code || "");
    if (req.path.startsWith("/auth/")) return res.redirect("/?auth=error");
    res
      .status(400)
      .json({ error: req.path.startsWith("/api/") ? err.message : "请求失败" });
  });
  const io = new Server(server, {
    allowRequest: (req, cb) => cb(null, req.headers.origin === ORIGIN),
    transports: ["websocket"],
  });
  io.engine.use(auth);
  io.use((s, next) =>
    valid(s.request.session) ? next() : next(new Error("请登录")),
  );
  io.on("connection", (s) => {
    // Never send terminal content over a broadcast channel.
    const timer = setInterval(
      () =>
        store.get(s.request.sessionID, (_, v) => {
          if (!valid(v)) s.disconnect(true);
          else s.emit("tick");
        }),
      10000,
    );
    s.on("disconnect", () => clearInterval(timer));
  });
  return { server, db, io };
}
if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href)
  build(process.env).server.listen(3000);
