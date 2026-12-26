<script setup lang="ts">
import { computed, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Plus, CopyDocument, Search } from "@element-plus/icons-vue";
import { api, date, duration } from "./api";
type Grant = {
  id: string;
  username: string;
  mode: string;
  start: number;
  until: number;
  note: string;
  state?: string;
};
const props = defineProps<{
  initialSearch?: string;
  account: { items: Grant[]; next: string };
  permissions: string[];
  now: number;
}>();
const emit = defineEmits(["refresh", "history"]);
const can = (key: string) => props.permissions.includes(key);
const rows = computed(() => props.account?.items ?? []);
const filter = ref(props.initialSearch ?? "");
const visible = computed(() =>
  rows.value.filter((item) =>
    (item.username + " " + (item.note || ""))
      .toLowerCase()
      .includes(filter.value.trim().toLowerCase()),
  ),
);
const busy = ref(false),
  creating = ref(false),
  count = ref(1),
  names = ref<string[]>([]),
  note = ref(""),
  minutes = ref(60),
  admin = ref(false);
const details = ref<any>(),
  credentials = ref<{ username: string; password: string }[]>([]);
type Choice = { username: string; uid: number; archived: boolean };
const options = ref<Choice[]>([]),
  reuse = ref<Choice>(),
  loadingOptions = ref(false);
async function loadChoices() {
  if (!can("reuseAccount")) return;
  loadingOptions.value = true;
  try {
    options.value = await api("reusable");
  } catch (e: any) {
    options.value = [];
    ElMessage.error(e.message);
  } finally {
    loadingOptions.value = false;
  }
}
async function open() {
  options.value = [];
  reuse.value = undefined;
  names.value = [];
  count.value = 1;
  minutes.value = 60;
  note.value = "";
  admin.value = !can("on");
  creating.value = true;
  await loadChoices();
}
const inputs = computed(() =>
  Array.from(
    { length: count.value || 1 },
    (_, i) => names.value[i]?.trim() || "",
  ),
);
const invalid = computed(() => {
  if (reuse.value) return "";
  const named = inputs.value.filter(Boolean);
  if (named.some((x) => !/^[a-z][a-z0-9_-]{0,30}$/.test(x)))
    return "以小写字母开头，仅限小写字母、数字、短横线和下划线";
  if (
    new Set(named).size !== named.length ||
    named.some((name) => rows.value.some((x) => x.username === name))
  )
    return "用户名重复或正在使用";
  return "";
});
const matches = computed(() =>
  reuse.value || !can("reuseAccount")
    ? []
    : options.value.filter((item) => inputs.value.includes(item.username)),
);
const singleMatch = computed(() =>
  inputs.value.length === 1 && matches.value.length === 1
    ? matches.value[0]
    : undefined,
);
async function copy(password: string) {
  try {
    await navigator.clipboard.writeText(password);
    ElMessage.success("密码已复制");
  } catch {
    ElMessage.warning("请手动复制密码");
  }
}
async function run(op: string, row?: Grant) {
  if (busy.value || (!row && (loadingOptions.value || invalid.value))) return;
  busy.value = true;
  const choice = row ? undefined : reuse.value || singleMatch.value;
  try {
    if (op === "inspect" && row) {
      details.value = await api("inspect?id=" + encodeURIComponent(row.id));
      return;
    }
    if (!row && !choice && matches.value.length) {
      const conflicts = [
        ...new Set(matches.value.map((item) => item.username)),
      ];
      await ElMessageBox.alert(
        conflicts.join("、") +
          " 已保留，不能同名新建。" +
          (inputs.value.length > 1
            ? "本批未创建任何账号。请更换或清空这些用户名，再单独重新授权。"
            : "存在多条同名记录，请在「账号来源」中按 UID 选择原账号重新授权。"),
        "请单独重新授权",
        { type: "warning", confirmButtonText: "返回修改" },
      );
      return;
    }
    const payload: any = row
      ? { id: row.id }
      : {
          ...(choice ? { reuse: choice } : { usernames: inputs.value }),
          minutes: minutes.value,
          note: note.value,
        };
    if (choice)
      await ElMessageBox.confirm(
        `${choice.username}（UID ${choice.uid}）${choice.archived ? "已移除，数据仍保留" : "已回收"}，不能同名新建。是否重新授权原账号？将沿用原 UID 和家目录并重置密码，仅限原使用者。`,
        "重新授权",
        {
          type: "warning",
          confirmButtonText: "确认重新授权",
          cancelButtonText: "取消",
        },
      );
    if (op === "extend") {
      const { value } = await ElMessageBox.prompt(
        "延长 " + row!.username + " 的授权，剩余总时长最多 7 天。",
        "延长授权（分钟）",
        {
          inputValue: "60",
          inputValidator: (v) =>
            (/^\d+$/.test(v) && +v >= 1 && +v <= 10080) ||
            "请输入 1 至 10080 的整数",
        },
      );
      payload.minutes = Number(value);
    } else if (op === "on-admin") {
      await ElMessageBox.prompt(
        (choice
          ? "将为 " + choice.username + " 重新授予 sudo 权限。"
          : "将创建 " + inputs.value.length + " 个拥有 sudo 权限的账号。") +
          "输入 sudo 确认。",
        "授予管理员权限",
        { inputValidator: (v) => v === "sudo" || "请输入 sudo" },
      );
      payload.confirm = "sudo";
    } else if (row) {
      const action = op === "off" ? "回收" : "重置密码";
      const info =
        op === "off"
          ? "将立即停用账号并结束会话，保留家目录。"
          : "旧密码将立即失效。";
      await ElMessageBox.confirm(info, action + " · " + row.username, {
        type: "warning",
        confirmButtonText: action,
        cancelButtonText: "取消",
      });
    }
    const result = await api(op, payload);
    creating.value = false;
    if (result.credentials?.length) credentials.value = result.credentials;
    else ElMessage.success(op === "off" ? "授权已回收" : "授权已延长");
    filter.value = "";
    emit("refresh");
  } catch (e: any) {
    if (e.message) {
      emit("refresh");
      if (!row && !choice && inputs.value.some(Boolean)) {
        // The host may have changed since the dialog opened.
        await loadChoices();
        await ElMessageBox.alert(e.message, "新建授权未完成", {
          type: "warning",
          confirmButtonText: "返回修改",
        }).catch(() => {});
      } else ElMessage.error(e.message);
    }
  } finally {
    busy.value = false;
  }
}
function allowed(row: Grant) {
  return row.mode !== "on-admin" || can("on-admin");
}
function active(row: Grant) {
  return !row.state && row.until > props.now;
}
</script>
<template>
  <section>
    <div class="line">
      <h3>
        托管账号 <small>{{ rows.length }}</small>
      </h3>
      <span class="push"></span>
      <el-button v-if="can('history')" link @click="emit('history')"
        >授权历史</el-button
      >
      <el-button
        v-if="can('on') || can('on-admin')"
        type="primary"
        :icon="Plus"
        :disabled="busy"
        @click="open"
        >新建授权</el-button
      >
    </div>
    <p>到期自动回收。回收和移除后可重新授权，彻底清理后才释放用户名。</p>
    <el-input
      v-if="rows.length"
      :prefix-icon="Search"
      clearable
      placeholder="搜索用户名或用途"
      v-model="filter"
      style="max-width: 250px"
    />
    <div class="grants">
      <div class="grant header">
        <span>用户名 / 用途</span><span>权限</span
        ><span>剩余时间 / 到期时间</span><span>操作</span>
      </div>
      <div class="grant" v-for="row in visible" :key="row.id">
        <div class="identity">
          <strong>{{ row.username }}</strong><small
            class="sub"
            v-if="row.note"
            >{{ row.note }}</small
          >
        </div>
        <el-tag
          :disable-transitions="true"
          :type="row.mode === 'on-admin' ? 'warning' : 'info'"
          >{{ row.mode === "on-admin" ? "sudo" : "普通" }}</el-tag
        >
        <div class="remaining">
          <code v-if="active(row)">{{ duration(row.until - now) }}</code>
          <el-tag v-else type="warning">待回收</el-tag>
          <small class="sub" v-if="row.until > 1">{{ date(row.until) }}</small>
        </div>
        <div class="actions">
          <el-button
            link
            type="primary"
            :disabled="busy"
            @click="run('inspect', row)"
            >详情</el-button
          >
          <template v-if="allowed(row)">
            <el-button
              v-if="can('extend') && active(row)"
              link
              type="primary"
              :disabled="busy"
              @click="run('extend', row)"
              >延期</el-button
            >
            <el-button
              v-if="can('reset') && active(row)"
              link
              type="primary"
              :disabled="busy"
              @click="run('reset', row)"
              >重置密码</el-button
            >
            <el-button
              v-if="can('off')"
              link
              type="danger"
              :disabled="busy"
              @click="run('off', row)"
              >回收</el-button
            >
          </template>
        </div>
      </div>
      <p v-if="!visible.length" class="empty">
        {{ filter ? "没有匹配的账号" : "暂无临时授权" }}
      </p>
    </div>
  </section>
  <el-dialog
    title="新建临时授权"
    v-model="creating"
    width="min(94%,550px)"
    top="6vh"
    :close-on-click-modal="false"
    :show-close="!busy"
    :close-on-press-escape="!busy"
  >
    <el-form label-position="top" :disabled="busy">
      <el-form-item v-if="can('reuseAccount')" label="账号来源">
        <el-select
          v-model="reuse"
          :loading="loadingOptions"
          clearable
          filterable
          value-key="uid"
          placeholder="新建账号，或选择保留账号重新授权"
          no-data-text="暂无可重新授权的账号"
          @change="
            count = 1;
            names = [];
          "
        >
          <el-option
            v-for="item in options"
            :key="item.uid"
            :value="item"
            :label="
              item.username +
              ' · UID ' +
              item.uid +
              ' · ' +
              (item.archived ? '已移除 · 保留数据' : '已回收')
            "
          />
        </el-select>
      </el-form-item>
      <div class="line">
        <el-form-item label="权限类型"
          ><el-select v-model="admin" style="width: 140px">
            <el-option v-if="can('on')" label="普通账号" :value="false" />
            <el-option
              v-if="can('on-admin')"
              label="管理员 sudo"
              :value="true"
            /> </el-select
        ></el-form-item>
        <el-form-item label="授权时长（分钟）"
          ><el-input-number
            v-model="minutes"
            :min="1"
            :max="10080"
            :precision="0"
            style="width: 145px"
        /></el-form-item>
        <el-form-item v-if="!reuse && can('batchGrant')" label="账号数量"
          ><el-input-number
            v-model="count"
            :min="1"
            :max="10"
            :precision="0"
            :value-on-clear="1"
            style="width: 128px"
        /></el-form-item>
      </div>
      <el-form-item v-if="!reuse && can('customName')" label="用户名（选填）">
        <div class="names">
          <el-input
            v-for="(_, i) in inputs"
            :key="i"
            v-model="names[i]"
            :aria-label="'用户名 ' + (i + 1)"
            :placeholder="'账号 ' + (i + 1) + ' · 留空自动编号'"
            maxlength="31"
          />
        </div>
      </el-form-item>
      <small v-if="reuse"
        >沿用原 UID 和家目录，仅限原使用者。清空选择可新建账号。</small
      ><small v-else :class="{ invalid }">{{
        invalid ||
        (matches.length
          ? "用户名已保留，可单独重新授权。彻底清理后才能同名新建。"
          : "从 ai-001 起按序分配，当前首个空号为 " +
            account.next +
            "。回收和移除仍占号。")
      }}</small>
      <el-form-item label="授权用途" style="margin-top: 16px"
        ><el-input
          v-model="note"
          maxlength="180"
          placeholder="选填，如版本联调"
      /></el-form-item>
      <el-alert
        v-if="admin"
        type="warning"
        :closable="false"
        title="sudo 账号可以更改系统，回收不会撤销已做的修改。"
      />
    </el-form>
    <template #footer>
      <el-button :disabled="busy" @click="creating = false">取消</el-button>
      <el-button
        type="primary"
        :loading="busy"
        :disabled="loadingOptions || !!invalid || !minutes || !count"
        @click="run(admin ? 'on-admin' : 'on')"
        >{{
          reuse || singleMatch
            ? "重新授权"
            : matches.length
              ? "查看冲突"
              : "创建 " + inputs.length + " 个账号"
        }}</el-button
      >
    </template></el-dialog
  >
  <el-dialog
    :model-value="!!credentials.length"
    @close="credentials = []"
    title="临时登录凭据"
    destroy-on-close
    :close-on-click-modal="false"
    width="min(94%,540px)"
  >
    <p>密码仅显示一次，请在关闭前妥善保存。</p>
    <div class="credentials">
      <div class="credential" v-for="c in credentials" :key="c.username">
        <div class="line">
          <strong>ssh {{ c.username }}@qzym.top</strong
          ><span class="push"></span
          ><el-button
            link
            type="primary"
            :icon="CopyDocument"
            @click="copy(c.password)"
            >复制密码</el-button
          >
        </div>
        <code>{{ c.password }}</code>
      </div>
    </div>
  </el-dialog>
  <el-dialog
    :model-value="!!details"
    @close="details = null"
    title="账号检查"
    width="min(94%,480px)"
    destroy-on-close
  >
    <template v-if="details"
      ><h3>{{ details.username }}</h3>
      <p>用户组　{{ details.groups }}</p>
      <p>密码状态　{{ details.password }}</p>
      <p>authorized_keys 字节数　{{ details.keys }}</p>
      <p>定时任务　{{ details.cron ? "存在" : "未发现" }}</p>
      <p>用户服务　{{ details.services ? "存在" : "未发现" }}</p></template
    >
  </el-dialog>
</template>
<style scoped>
.grants {
  margin-top: 18px;
  container-type: inline-size;
}
.grant {
  display: grid;
  align-items: center;
  grid-template-columns: minmax(0, 1fr) 78px 184px 220px;
  gap: 10px;
  padding: 15px 12px;
  border-bottom: 1px solid #e3ebf2;
}
.grant.header {
  background: #f5f8fa;
  color: #516479;
  font-weight: 600;
}
.grant .el-tag {
  justify-self: start;
}
.identity {
  overflow-wrap: anywhere;
}
.empty {
  text-align: center;
  padding: 20px 0;
}
@container (max-width:700px) {
  .grant.header {
    display: none;
  }
  .grant {
    grid-template-columns: 1fr auto;
    padding: 17px 0;
  }
  .grant .el-tag {
    justify-self: end;
  }
  .remaining,
  .actions {
    grid-column: 1/-1;
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
  }
  .remaining .sub {
    margin: 0;
  }
  .actions {
    justify-content: space-between;
  }
  .actions .el-button {
    margin: 0;
  }
}

.sub {
  display: block;
  line-height: 1.5;
  margin-top: 5px;
  overflow-wrap: anywhere;
}
.names,
.credentials {
  display: grid;
  gap: 9px;
  width: 100%;
  max-height: 38vh;
  overflow: auto;
  scrollbar-gutter: stable;
}
.credentials {
  max-height: 53vh;
}
.credential {
  background: #f2f7f8;
  padding: 15px;
  border-radius: 8px;
  min-width: 0;
  overflow-wrap: anywhere;
}
.credential code {
  display: block;
  margin-top: 10px;
  color: #166f67;
  user-select: all;
}
.invalid {
  color: #ba4e30;
}
</style>
