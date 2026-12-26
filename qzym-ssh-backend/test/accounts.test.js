import { accounts, directory, logtoName } from "../src/accounts.js";
import { DatabaseSync } from "node:sqlite";
import assert from "node:assert/strict";
import test from "node:test";
import { canAssign } from "../src/roles.js";

test("ee3dc20: delegated permission sets cannot grant a missing right", () => {
  const keys = ["members", "assign", "manage", "access", "on", "on-admin", "overview"];
  const rights = mask => keys.filter((_, i) => mask & (1 << i));
  for (let actor = 0; actor < 128; actor++) {
    for (let target = 0; target < 128; target++) {
      const expected = !!(actor & 2) && (!!(actor & 4) || (target & ~actor) === 0);
      assert.equal(canAssign(rights(actor), rights(target)), expected, [actor, target].join("/"));
    }
  }
});

test("a failed audit write rolls back role, membership and session changes", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE sessions(body TEXT)");
  const api = accounts(db, new Set(["owner"]));
  api.setRole("owner", "other", "viewer", { run() {} });
  db.prepare("INSERT INTO sessions VALUES(?)").run(JSON.stringify({ user: "other" }));
  const broken = { run() { throw Error("audit unavailable"); } };
  const before = api.roles();
  const viewer = before.find(r => r.id === "viewer");
  for (const change of [
    () => api.saveRole("owner", { ...viewer, permissions: ["history"] }, broken),
    () => api.setRole("owner", "other", "operator", broken),
    () => api.setRole("owner", "other", "disabled", broken),
  ]) {
    assert.throws(change, /audit unavailable/);
    assert.deepEqual(api.roles(), before);
    assert.equal(api.current("other").role, "viewer");
    assert.equal(db.prepare("SELECT count(*) n FROM sessions").get().n, 1);
  }
  db.close();
});

test("delegates can assign only roles within their rights and cannot demote managers", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE sessions(body TEXT)");
  const api = accounts(db, new Set(["owner"]));
  const log = { run() {} };
  const role = api.saveRole(
    "owner",
    {
      name: "值班组长",
      permissions: ["members", "assign", "overview", "sessions"],
    },
    log,
  );
  api.setRole("owner", "delegate", role, log);
  assert.deepEqual(
    api
      .roles("delegate")
      .filter((r) => r.assignable)
      .map((r) => r.id),
    ["viewer", role],
  );
  api.setRole("delegate", "other", "viewer", log);
  assert.throws(() => api.setRole("delegate", "owner", "disabled", log));
  assert.throws(() => api.setRole("delegate", "other", "operator", log));
  assert.throws(() => api.setRole("delegate", "other", "viewer", log, 123));
  assert.throws(() =>
    api.saveRole("delegate", { name: "提权", permissions: ["settings"] }, log),
  );
  api.setRole("delegate", "other", "disabled", log);
  assert.equal(api.current("other"), undefined);
  db.close();
});

test("migrate existing members, edit roles, reject unsafe changes and revoke affected sessions", () => {
  const db = new DatabaseSync(":memory:");
  db.exec(
    "CREATE TABLE sessions(body TEXT); CREATE TABLE members(id TEXT PRIMARY KEY,role TEXT,nickname TEXT DEFAULT '',lastLogin INTEGER); INSERT INTO members(id,role) VALUES ('owner','admin'),('guest','viewer')",
  );
  const initial = accounts(db, new Set(["other"]));
  const events = [];
  const log = {
    run(...args) {
      events.push(args);
    },
  };
  const save = (body) => initial.saveRole("owner", body, log);
  const read = (id) => initial.roles().find((r) => r.id === id);
  assert.deepEqual(initial.current("guest").permissions, [
    "overview",
    "sessions",
  ]);
  assert.throws(() => save({ ...read("viewer"), remove: true }));
  for (const permissions of [
    [],
    ["unknown"],
    ["access", "customName"],
    ["access", "batchGrant"],
    ["removeAccount"],
    ["hostAccounts", "purgeAccount"],
    ["access", "reuseAccount"],
    ["export"],
    ["manage"],
    ["sessions", "root"],
  ])
    assert.throws(() => save({ name: "错误", permissions }));
  const id = save({ name: "夜间巡检", permissions: ["history"] });
  assert.throws(() => save({ name: " 夜间巡检 ", permissions: ["overview"] }));
  initial.setRole("owner", "guest", id, log);
  const old = read(id);
  assert.equal(old.count, 1);
  assert.throws(() => save({ ...old, remove: true }));
  for (const user of ["guest", "owner"])
    db.prepare("INSERT INTO sessions VALUES(?)").run(JSON.stringify({ user }));
  save({ ...old, name: "值班", permissions: ["frames", "export"] });
  assert.throws(() => save(old));
  assert.equal(db.prepare("SELECT count(*) AS n FROM sessions").get().n, 1);
  const again = accounts(db, new Set(["other"]));
  assert.equal(again.current("guest").roleName, "值班");
  assert.deepEqual(again.current("guest").permissions, ["frames", "export"]);
  save({ ...read("viewer"), permissions: ["history"] });
  again.setRole("owner", "guest", "viewer", log);
  assert.deepEqual(accounts(db, new Set()).current("guest").permissions, [
    "history",
  ]);
  save({ ...read(id), remove: true });
  assert.equal(read(id), undefined);
  assert.throws(() => again.setRole("owner", "guest", id, log));
  assert.ok(events.some((e) => e[1] === "permissions"));
  db.close();
});

test("upgrade only adds creation options once to an admin with existing create access", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE sessions(body TEXT)");
  accounts(db, new Set(["owner"]));
  const update = db.prepare("UPDATE roles SET grants=? WHERE id=?");
  const original = ["access", "on", "members", "assign", "manage"];
  update.run(JSON.stringify(original), "admin");
  update.run(JSON.stringify(["access", "on"]), "operator");
  db.exec("PRAGMA user_version=3");
  const list = accounts(db, new Set());
  assert.deepEqual(
    new Set(list.current("owner").permissions),
    new Set([...original, "customName", "batchGrant"]),
  );
  assert.deepEqual(
    list.roles("owner").find((r) => r.id === "operator").permissions,
    ["access", "on"],
  );
  update.run(JSON.stringify(original), "admin");
  assert.deepEqual(
    new Set(accounts(db, new Set()).current("owner").permissions),
    new Set(original),
  );
  db.close();
});
test("login display rights migrate once, only to a full administrator", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE sessions(body TEXT)");
  const full = accounts(db, new Set(["owner"])).current("owner").permissions;
  const old = full.filter((p) => p !== "loginDisplay");
  db.prepare("UPDATE roles SET grants=? WHERE id IN ('admin','operator')").run(JSON.stringify(old));
  db.exec("PRAGMA user_version=6");
  const next = accounts(db, new Set());
  assert.deepEqual(next.current("owner").permissions, full);
  assert.deepEqual(next.roles().find((r) => r.id === "operator").permissions, old);
  db.prepare("UPDATE roles SET grants=? WHERE id='admin'").run(JSON.stringify(old));
  assert.deepEqual(accounts(db, new Set()).current("owner").permissions, old);
  db.close();
});
test("host account rights migrate once and only to a full administrator", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE sessions(body TEXT)");
  const list = accounts(db, new Set(["owner"]));
  const full = list.current("owner").permissions;
  const previous = full.filter(
    (k) =>
      ![
        "hostAccounts",
        "removeAccount",
        "reuseAccount",
        "purgeAccount",
      ].includes(k),
  );
  assert.equal(previous.length, full.length - 4);
  const update = db.prepare("UPDATE roles SET grants=? WHERE id=?");
  update.run(JSON.stringify(previous), "admin");
  update.run(JSON.stringify(previous), "operator");
  db.exec("PRAGMA user_version=4");
  const next = accounts(db, new Set());
  assert.deepEqual(next.current("owner").permissions, full);
  assert.deepEqual(
    next.roles().find((r) => r.id === "operator").permissions,
    previous,
  );
  update.run(JSON.stringify(previous), "admin");
  assert.deepEqual(
    accounts(db, new Set()).current("owner").permissions,
    previous,
  );
  db.close();
});
test("first boot imports admins only once and role changes revoke target sessions", () => {
  const db = new DatabaseSync(":memory:");
  db.exec("CREATE TABLE sessions(body TEXT)");
  const list = accounts(db, new Set(["initial"]));
  assert.equal(list.current("initial").role, "admin");
  assert.equal(list.current("new"), undefined);
  const log = { run() {} };
  list.setRole("initial", "new", "auditor", log);
  list.nickname("new", "  审计甲  ");
  db.prepare("INSERT INTO sessions VALUES(?)").run(
    JSON.stringify({ user: "new" }),
  );
  const upgraded = accounts(db, new Set(["new"]));
  assert.equal(upgraded.current("new").role, "auditor");
  assert.equal(upgraded.current("new").nickname, "审计甲");
  assert.throws(() => upgraded.setRole("initial", "initial", "viewer", log));
  upgraded.setRole("initial", "new", "disabled", log);
  assert.equal(upgraded.current("new"), undefined);
  assert.equal(db.prepare("SELECT COUNT(*) n FROM sessions").get().n, 0);
  db.close();
});
test("Logto directory uses dedicated machine credentials and only returns display fields", async () => {
  let count = 0;
  const { list: read, nameFor } = directory(
    { ISSUER: "https://id.example/oidc", M2M_ID: "app", M2M_SECRET: "fixture" },
    async (url, options) => {
      if (String(url).endsWith("/token")) {
        count++;
        assert.equal(options.body.get("scope"), "read:users");
        return Response.json({ access_token: "example", expires_in: 300 });
      }
      if (String(url) === "https://id.example/api/users/user1") {
        assert.equal(options.headers.Authorization, "Bearer example");
        return Response.json({
          id: "user1",
          name: "姓名",
          profile: { nickname: "云帆" },
        });
      }
      assert.match(
        String(url),
        /^https:\/\/id\.example\/api\/users\?page=[12]&page_size=50$/,
      );
      assert.equal(options.headers.Authorization, "Bearer example");
      return Response.json([
        { id: "user1", username: "hello", customData: { private: "private" } },
      ]);
    },
  );
  for (const i of [1, 2]) {
    const data = await read(i);
    assert.equal(data[0].username, "hello");
    assert.equal(data[0].logtoName, "hello");
    assert.equal("customData" in data[0], false);
  }
  assert.equal(count, 1);
  assert.equal(await nameFor("user1"), "云帆");
  assert.equal(await directory({}).nameFor("user1"), "");
  await assert.rejects(directory({}).list(1), /机器应用/);
});
test("display name prefers Logto nickname and never falls back to a subject ID", () => {
  for (let mask = 0; mask < 32; mask++) {
    const fields = ["昵称", "资料", "姓名", "用户名", "首选"];
    const [nickname, nested, name, username, preferred_username] =
      fields.map((value, i) => mask & (1 << i) ? " " + value + " " : " ");
    assert.equal(
      logtoName({ sub: "private", nickname, profile: { nickname: nested }, name, username, preferred_username }),
      mask ? fields[Math.log2(mask & -mask)] : "",
    );
  }
  assert.equal(
    logtoName({ nickname: "  昵称  ", name: "姓名", username: "user" }),
    "昵称",
  );
  assert.equal(
    logtoName({ nickname: " ", name: "姓名", username: "user" }),
    "姓名",
  );
  assert.equal(logtoName({ preferred_username: "login" }), "login");
  assert.equal(logtoName({ sub: "opaque-id", id: "opaque-id" }), "");
});
