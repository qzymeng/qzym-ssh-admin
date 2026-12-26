<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage } from "element-plus";
import { Lock, Search } from "@element-plus/icons-vue";
import { api } from "./api";

type HostAccount = {
  username: string;
  uid: number;
  home: string;
  shell: string;
  local: boolean;
  managed: boolean;
  interactive: boolean;
  expired: boolean;
  password: "locked" | "set" | "empty" | "unknown";
  reason: string;
  retired?: boolean;
  archived?: boolean;
};
defineProps<{
  editable: boolean;
  purgeable: boolean;
  grants: boolean;
  settings: boolean;
}>();
const emit = defineEmits<{
  removed: [name: string];
  grants: [name: string];
  recording: [name: string];
}>();
const rows = ref<HostAccount[]>([]);
const loaded = ref(false),
  error = ref(""),
  search = ref(""),
  scope = ref("login");
const target = ref<HostAccount>(),
  confirm = ref(""),
  busy = ref(false);
const passwords = {
  locked: "密码锁定",
  set: "已设密码",
  empty: "空密码",
  unknown: "密码状态未知",
};
const purge = ref(false),
  sort = ref("type"),
  descending = ref(false);
const labels = [
  "根账号",
  "本地账号",
  "临时授权",
  "已回收 · 保留账号",
  "已移除 · 保留数据",
  "外部目录",
  "系统账号",
  "非交互系统账号",
];
function group(r: HostAccount) {
  if (!r.uid || r.username === "root") return 0;
  if (r.archived) return 4;
  if (r.retired) return 3;
  if (r.managed) return 2;
  if (!r.local) return 5;
  if (r.uid < 1000 || r.uid === 27183 || r.uid > 60000)
    return r.interactive ? 6 : 7;
  return 1;
}
const candidates = computed(() => rows.value.filter((r) => group(r) !== 7));
const filters = computed(() => [
  { id: "login", name: "常用账号", count: candidates.value.length },
  { id: "all", name: "全部账号", count: rows.value.length },
]);
const groups = computed(() => {
  const text = search.value.trim().toLowerCase();
  const list = (scope.value === "login" ? candidates.value : rows.value).filter(
    (r) =>
      [r.username, r.shell, String(r.uid)].some((v) =>
        v.toLowerCase().includes(text),
      ),
  );
  const direction = descending.value ? -1 : 1;
  const compare = (a: HostAccount, b: HostAccount) =>
    direction *
    (sort.value === "name"
      ? a.username.localeCompare(b.username, "zh-CN", { numeric: true })
      : a.uid - b.uid);
  const order = labels.map((_, i) => i);
  if (sort.value === "type" && descending.value)
    order.unshift(...order.splice(0, 7).reverse());
  return order
    .map((i) => ({
      label: labels[i],
      items: list.filter((r) => group(r) === i).sort(compare),
    }))
    .filter((g) => g.items.length);
});
let sequence = 0;
async function load() {
  const current = ++sequence;
  try {
    const result = await api("hostAccounts");
    if (current !== sequence) return;
    rows.value = result;
    loaded.value = true;
    error.value = "";
  } catch (e: any) {
    if (current === sequence) error.value = e.message;
  }
}
defineExpose({ load });
onMounted(load);
function ask(row: HostAccount, clean = false) {
  purge.value = clean;
  confirm.value = "";
  target.value = row;
}
async function remove() {
  const account = target.value;
  if (
    !account ||
    account.reason ||
    account.username !== confirm.value ||
    busy.value
  )
    return;
  busy.value = true;
  try {
    await api(purge.value ? "purgeAccount" : "removeAccount", {
      ...(purge.value ? { purge: true, archived: !!account.archived } : {}),
      username: account.username,
      uid: account.uid,
      confirm: confirm.value,
    });
    ElMessage.success(
      purge.value
        ? "已彻底清理 " + account.username
        : "已移除 " + account.username + "，家目录已保留",
    );
    if (!account.archived) emit("removed", account.username);
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    target.value = undefined;
    await load();
    busy.value = false;
  }
}
</script>
<template>
  <section class="directory">
    <div class="line">
      <div class="filters">
        <button
          v-for="option in filters"
          :key="option.id"
          :aria-pressed="scope === option.id"
          @click="scope = option.id"
        >
          {{ option.name }} <b>{{ option.count }}</b>
        </button>
      </div>
      <span class="push"></span>
      <div class="sort">
        <el-select aria-label="账号排序" v-model="sort" style="width: 130px"
          ><el-option label="按类型排序" value="type" /><el-option
            label="组内按用户名"
            value="name" /><el-option label="组内按 UID" value="uid"
        /></el-select>
        <el-button
          aria-label="切换排序方向"
          @click="descending = !descending"
          >{{ descending ? "降序 ↓" : "升序 ↑" }}</el-button
        >
      </div>
      <el-input
        v-model="search"
        class="search"
        clearable
        :prefix-icon="Search"
        placeholder="搜索用户名、UID 或 Shell"
      />
    </div>
    <p>
      默认隐藏非交互系统账号。已回收或移除的账号，可在「临时授权 →
      新建授权」选择重新启用。Shell 可用不代表一定能登录。
    </p>
    <el-alert
      v-if="error"
      type="error"
      :closable="false"
      :title="error + '，请刷新后重试'"
    />
    <div class="list">
      <div class="entry labels">
        <span>用户名 / UID</span><span>来源</span
        ><span>登录 Shell / 家目录</span><span>登录状态</span><span>操作</span>
      </div>
      <template v-for="g in groups" :key="g.label">
        <h4>
          {{ g.label }} <small>{{ g.items.length }}</small>
        </h4>
        <div
          v-for="row in g.items"
          :key="row.username + ':' + row.uid"
          class="entry"
        >
          <div class="identity">
            <strong>{{ row.username }}</strong><small>UID {{ row.uid }}</small>
          </div>
          <div class="origin">
            <el-tag
              :disable-transitions="true"
              :type="row.managed ? 'success' : 'info'"
              >{{
                row.archived
                  ? "保留数据"
                  : row.retired
                    ? "已回收"
                    : row.managed
                      ? "临时授权"
                      : row.local
                        ? "本地"
                        : "外部目录"
              }}</el-tag
            >
          </div>
          <div class="paths">
            <code>{{ row.shell || "—" }}</code><small>{{
              row.home || "无家目录"
            }}</small>
          </div>
          <div class="state">
            <span :class="{ enabled: row.interactive && !row.expired }">{{
              row.archived
                ? "已移除"
                : row.retired
                  ? "已停用"
                  : row.expired
                    ? "账号过期"
                    : row.interactive
                      ? "Shell 可用"
                      : "非交互"
            }}</span>
            <small v-if="!row.archived">{{ passwords[row.password] }}</small>
          </div>
          <div class="controls">
            <el-button
              v-if="settings && row.shell.endsWith('/bash')"
              type="primary"
              link
              @click="emit('recording', row.username)"
              >录制设置</el-button
            >
            <el-button
              v-if="row.managed && grants"
              type="primary"
              link
              @click="emit('grants', row.username)"
              >管理授权</el-button
            >
            <el-button
              v-if="
                editable &&
                !row.archived &&
                !row.reason &&
                row.username !== 'root' &&
                row.uid !== 0
              "
              link
              type="danger"
              :disabled="busy || !!error"
              @click="ask(row)"
              >移除</el-button
            >
            <el-button
              v-if="
                purgeable &&
                editable &&
                !row.reason &&
                row.uid &&
                row.username !== 'root'
              "
              link
              type="danger"
              :disabled="busy || !!error"
              @click="ask(row, true)"
              >彻底清理</el-button
            >
            <small
              v-if="row.reason && !(row.managed && grants)"
              class="protected"
              ><el-icon><Lock /></el-icon>{{ row.reason }}</small
            >
            <small
              v-else-if="
                !editable &&
                !row.managed &&
                !(settings && row.shell.endsWith('/bash'))
              "
              >仅查看</small
            >
          </div>
        </div>
      </template>
      <p class="empty" v-if="!groups.length && !error">
        {{ loaded ? "没有匹配的账号" : "正在读取主机账号…" }}
        <el-button
          v-if="loaded && scope === 'login'"
          type="primary"
          link
          @click="scope = 'all'"
          >查看全部账号</el-button
        >
      </p>
    </div>
  </section>
  <el-dialog
    :title="purge ? '彻底清理主机账号' : '移除主机账号'"
    :model-value="!!target"
    width="min(94%,460px)"
    destroy-on-close
    :close-on-click-modal="false"
    :show-close="!busy"
    :close-on-press-escape="!busy"
    @close="target = undefined"
  >
    <template v-if="target">
      <p class="warning" v-if="purge">
        将永久清理 <strong>{{ target.username }}</strong>（UID
        {{ target.uid }}）的{{
          target.archived ? "保留数据，原家目录" : "本地账号、家目录"
        }}
        <code>{{
          target.home
        }}</code>、本地邮箱与个人定时任务。保留审计记录，其他路径的文件不会自动删除。请确认已有备份和其他管理入口。
      </p>
      <template v-else
        ><p class="warning">
          将从 Linux 删除本地账号 <strong>{{ target.username }}</strong>（UID
          {{ target.uid }}），并清除该账号的录制设置。此操作无法撤销。
        </p>
        <p class="warning">
          保留家目录
          <code>{{ target.home }}</code>
          和历史审计记录。请确认还有其他管理入口，并在复用 UID 前核查遗留文件。
        </p> </template
      ><el-input
        v-model="confirm"
        :disabled="busy"
        autocomplete="off"
        :placeholder="
          '输入 ' + target.username + (purge ? ' 确认彻底清理' : ' 确认移除')
        "
      />
    </template>
    <template #footer>
      <el-button :disabled="busy" @click="target = undefined">取消</el-button>
      <el-button
        type="danger"
        :loading="busy"
        :disabled="!target || confirm !== target.username || !!error"
        @click="remove"
        >{{ purge ? "确认彻底清理" : "确认移除" }}</el-button
      >
    </template>
  </el-dialog>
</template>
<style scoped>
.sort {
  display: flex;
  gap: 6px;
}
h4 {
  margin: 0;
  padding: 13px 12px 9px;
  color: #116e66;
  background: #f5faf9;
  border-top: 1px solid #d9eae7;
}
h4 small {
  margin-left: 6px;
}

.directory {
  container-type: inline-size;
}
.filters {
  display: flex;
  gap: 4px;
  background: #f1f5f8;
  border-radius: 9px;
  padding: 4px;
}
.filters button {
  display: flex;
  align-items: center;
  gap: 8px;
  border: 0;
  background: transparent;
  color: #53687a;
  font: inherit;
  padding: 8px 12px;
  cursor: pointer;
  border-radius: 6px;
}
.filters b {
  font: 600 13px monospace;
}
.filters [aria-pressed="true"] {
  background: white;
  color: #08675f;
  font-weight: 600;
  box-shadow: 0 1px 4px #19344a1a;
}
.search {
  max-width: 265px;
}
.list {
  margin-top: 18px;
}
.entry {
  display: grid;
  grid-template-columns:
    minmax(106px, 1fr) 90px minmax(140px, 1.4fr)
    114px minmax(154px, 1fr);
  gap: 14px;
  align-items: center;
  padding: 16px 12px;
  border-bottom: 1px solid #e5edf2;
  overflow-wrap: anywhere;
}
.labels {
  color: #526879;
  background: #f5f8fa;
  font-weight: 600;
}
.entry:not(.labels):hover {
  background: #f8fcfb;
}
.entry small {
  display: block;
  margin-top: 5px;
}
.state span {
  display: flex;
  align-items: center;
  gap: 7px;
  color: #667b8d;
}
.state span::before {
  content: "";
  width: 7px;
  height: 7px;
  background: #99abb9;
  border-radius: 50%;
}
.state .enabled {
  color: #11796f;
}
.state .enabled::before {
  background: #159584;
}
.controls {
  display: flex;
  flex-wrap: wrap;
  gap: 8px 14px;
  align-items: center;
}
.controls .el-button {
  margin: 0;
}
.controls small {
  margin: 0;
}
.controls .protected {
  display: flex;
  align-items: center;
  gap: 4px;
}
.empty {
  text-align: center;
  padding: 18px 0;
}
.warning {
  overflow-wrap: anywhere;
}
@container (max-width:730px) {
  .labels {
    display: none;
  }
  .entry {
    grid-template-columns: minmax(0, 1fr) auto;
    gap: 12px;
    padding: 18px 0;
  }
  .origin {
    justify-self: end;
  }
  .controls {
    grid-column: 1/-1;
    justify-content: space-between;
  }
  .search {
    max-width: none;
  }
  .filters button {
    padding: 8px;
  }
  .list {
    border-top: 1px solid #e5edf2;
  }
}
</style>
