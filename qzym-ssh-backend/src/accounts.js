import { roleStore, canAssign } from "./roles.js";
const idPattern = /^[a-zA-Z0-9_-]{1,128}$/;

// Logto exposes profile fields as claims in OIDC and under profile in its directory.
export function logtoName(user) {
  for (const value of [
    user?.nickname,
    user?.profile?.nickname,
    user?.name,
    user?.username,
    user?.preferred_username,
  ]) {
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

// The directory supplies identities only. Project roles never come from user metadata.
export function directory(env, request = fetch) {
  const { ISSUER, M2M_ID, M2M_SECRET, M2M_SCOPE = "read:users" } = env;
  let token,
    expires = 0;
  async function read(url, options = {}) {
    let response;
    try {
      response = await request(url, {
        ...options,
        redirect: "error",
        signal: AbortSignal.timeout(10000),
      });
    } catch {
      throw Error("Logto 用户目录连接失败，请检查网络和 issuer");
    }
    if (!response.ok) {
      expires = 0;
      throw Error(
        "Logto 用户目录请求失败（" +
          response.status +
          "），请核对机器应用凭据和 Management API 权限",
      );
    }
    return response.json();
  }
  async function get(path) {
    if (!M2M_ID || !M2M_SECRET)
      throw Error(
        "尚未配置 Logto 机器应用。请在服务器项目目录运行 bash deploy.sh directory。",
      );
    if (Date.now() >= expires) {
      const result = await read(ISSUER + "/token", {
        method: "POST",
        headers: {
          Authorization:
            "Basic " +
            Buffer.from(M2M_ID + ":" + M2M_SECRET).toString("base64"),
        },
        body: new URLSearchParams({
          grant_type: "client_credentials",
          resource: "https://default.logto.app/api",
          scope: M2M_SCOPE,
        }),
      });
      if (!result.access_token) throw Error("Logto 未返回访问令牌");
      token = result.access_token;
      expires =
        Date.now() + Math.max(0, Number(result.expires_in || 60) - 60) * 1000;
    }
    return read(new URL(path, ISSUER), {
      headers: { Authorization: "Bearer " + token },
    });
  }
  async function list(page) {
    const query = new URLSearchParams({ page: String(page), page_size: "50" });
    const users = await get("/api/users?" + query);
    if (!Array.isArray(users)) throw Error("Logto 用户列表格式异常");
    return users.map((user) => ({
      id: user.id,
      name: user.name,
      logtoName: logtoName(user),
      username: user.username,
      primaryEmail: user.primaryEmail,
      isSuspended: user.isSuspended,
    }));
  }
  async function nameFor(id) {
    if (!M2M_ID || !M2M_SECRET || !idPattern.test(id)) return "";
    const user = await get("/api/users/" + encodeURIComponent(id));
    return user.id === id ? logtoName(user) : "";
  }
  return { list, nameFor };
}
export function accounts(db, admins) {
  db.exec(
    "CREATE TABLE IF NOT EXISTS members (id TEXT PRIMARY KEY, role TEXT NOT NULL, nickname TEXT NOT NULL DEFAULT '', lastLogin INTEGER);",
  );
  const lookup = db.prepare("SELECT * FROM members WHERE id=?");
  const roles = roleStore(db);
  const identity = db.prepare(
    "SELECT m.*,r.name AS roleName,r.grants FROM members m JOIN roles r ON r.id=m.role WHERE m.id=?",
  );
  const assign = db.prepare(
    "INSERT INTO members(id,role) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET role=excluded.role",
  );
  if (!db.prepare("SELECT 1 FROM members LIMIT 1").get()) {
    if (!admins.size || [...admins].some((id) => !idPattern.test(id)))
      throw Error("请先配置有效的初始管理员 ID");
    db.exec("BEGIN IMMEDIATE");
    try {
      for (const id of admins) assign.run(id, "admin");
      db.exec("COMMIT");
    } catch (e) {
      db.exec("ROLLBACK");
      throw e;
    }
  }
  db.exec("PRAGMA user_version=3");
  function current(id) {
    if (!id) return;
    const row = identity.get(id);
    if (row && row.role !== "disabled") {
      const { grants, ...member } = row;
      return { ...member, permissions: JSON.parse(grants) };
    }
  }
  return {
    current,
    roles(actor) {
      const rights = current(actor)?.permissions ?? [];
      return roles
        .list()
        .map((r) => ({ ...r, assignable: canAssign(rights, r.permissions) }));
    },
    saveRole(actor, body, log) {
      db.exec("BEGIN IMMEDIATE");
      try {
        if (!current(actor)?.permissions.includes("manage"))
          throw Error("没有权限管理角色");
        const id = roles.save(actor, body, log);
        db.exec("COMMIT");
        return id;
      } catch (error) {
        db.exec("ROLLBACK");
        throw error;
      }
    },
    list: () =>
      db.prepare("SELECT * FROM members ORDER BY lastLogin DESC,id").all(),
    nickname(id, value) {
      if (
        typeof value !== "string" ||
        value.trim().length > 32 ||
        /[\x00-\x1f\x7f]/.test(value)
      )
        throw Error("昵称限 32 字且不能含控制字符");
      db.prepare("UPDATE members SET nickname=? WHERE id=?").run(
        value.trim(),
        id,
      );
      return current(id);
    },
    setRole(actor, id, role, log, revision) {
      const rights = current(actor)?.permissions ?? [];
      if (!rights.includes("assign")) throw Error("没有权限分配角色");
      if (
        typeof id !== "string" ||
        !idPattern.test(id) ||
        (role !== "disabled" && !roles.exists(role))
      )
        throw Error("用户 ID 或角色无效");
      if (actor === id) throw Error("不能更改自己的管理员权限");
      db.exec("BEGIN IMMEDIATE");
      try {
        const previous = lookup.get(id)?.role || "disabled";
        const choices = roles.list();
        const next = choices.find((r) => r.id === role);
        if (revision !== undefined && next?.revision !== revision)
          throw Error("角色已变更，请刷新后重试");
        for (const target of [previous, role]) {
          if (target === "disabled") continue;
          const item = choices.find((r) => r.id === target);
          if (!item || !canAssign(rights, item.permissions))
            throw Error("不能更改或授予超出自身权限的角色");
        }
        assign.run(id, role);
        db.prepare(
          "DELETE FROM sessions WHERE json_extract(body,'$.user')=?",
        ).run(id);
        log.run(actor, "role", JSON.stringify({ id, previous, role }), "成功");
        db.exec("COMMIT");
      } catch (e) {
        db.exec("ROLLBACK");
        throw e;
      }
    },
  };
}
