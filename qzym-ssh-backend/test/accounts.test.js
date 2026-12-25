import { accounts, directory, logtoName } from "../src/accounts.js";
import { DatabaseSync } from "node:sqlite";
import assert from "node:assert/strict";
import test from "node:test";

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
