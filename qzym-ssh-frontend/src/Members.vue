<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api, date } from "./api";
const props = defineProps<{
  me: string;
  myName: string;
  editable: boolean;
}>();
function memberName(row: any) {
  return row.id === props.me
    ? props.myName
    : row.nickname || row.logtoName || row.name || row.username || "未设置昵称";
}
const local = ref<any[]>([]),
  remote = ref<any[]>([]),
  warning = ref(""),
  query = ref(""),
  busy = ref(false),
  filter = ref(""),
  page = ref(1);
const emit = defineEmits(["roles"]);
const allowed = ref<Record<string, number>>({});
const roles = ref<Record<string, string>>({});
const descriptions = ref<Record<string, string>>({});
const members = computed(() => {
  const map = new Map<string, any>();
  for (const u of local.value) map.set(u.id, { ...u });
  for (const u of remote.value)
    map.set(u.id, { role: "disabled", ...map.get(u.id), ...u });
  return [...map.values()].filter(
    (u) =>
      (!filter.value || filter.value === u.role) &&
      [
        u.id,
        u.nickname,
        u.logtoName,
        memberName(u),
        u.name,
        u.username,
        u.primaryEmail,
      ]
        .join(" ")
        .toLowerCase()
        .includes(query.value.trim().toLowerCase()),
  );
});
async function load() {
  if (busy.value) return;
  busy.value = true;
  warning.value = "";
  try {
    const result = await api("roles");
    const labels = new Map<string, string>(
      result.catalog.flatMap((g: any) =>
        g.items.map((p: any) => [p.key, p.label]),
      ),
    );
    roles.value = Object.fromEntries(
      result.roles.map((r: any) => [r.id, r.name]),
    );
    roles.value.disabled = "禁止访问";
    allowed.value = Object.fromEntries(
      result.roles
        .filter((r: any) => r.assignable)
        .map((r: any) => [r.id, r.revision]),
    );
    descriptions.value.disabled = "禁止登录此项目，保留 Logto 账号";
    for (const r of result.roles)
      descriptions.value[r.id] = r.permissions
        .map((key: string) => labels.get(key))
        .join("、");
    local.value = await api("members");
    const all: any[] = [];
    const seen = new Set();
    for (let n = 1; ; n++) {
      const batch = await api("directory?page=" + n);
      if (!batch.length) break;
      if (seen.has(batch[0].id)) throw Error("目录分页异常，请重新同步");
      seen.add(batch[0].id);
      all.push(...batch);
      if (batch.length < 50) break;
    }
    remote.value = all;
  } catch (e: any) {
    remote.value = [];
    warning.value = e.message;
  } finally {
    busy.value = false;
  }
}
async function change(row: any, role: string) {
  if (row.role === role || busy.value) return;
  try {
    await ElMessageBox.confirm(
      "将 " +
        memberName(row) +
        "（" +
        row.id +
        "）设为「" +
        roles.value[role] +
        "」？" +
        descriptions.value[role] +
        "。保存后该账号需重新登录。",
      "修改项目权限",
      { type: "warning" },
    );
    busy.value = true;
    await api("role", { id: row.id, role, revision: allowed.value[role] });
    local.value = await api("members");
    ElMessage.success("权限已更新");
  } catch (e: any) {
    if (e.message) ElMessage.error(e.message);
  } finally {
    busy.value = false;
  }
}
onMounted(load);
</script>
<template>
  <div class="line heading">
    <h1>用户管理</h1>
    <span class="push"></span
    ><el-button @click="emit('roles')">角色权限</el-button>
  </div>
  <section>
    <div class="line">
      <h3>Logto 用户 · {{ members.length }}</h3>
      <span class="push"></span>
      <el-input
        clearable
        placeholder="昵称、用户名、邮箱或 ID"
        style="width: 220px"
        v-model="query"
        @input="page = 1"
      />
      <el-select
        clearable
        placeholder="全部角色"
        v-model="filter"
        style="width: 144px"
        @change="page = 1"
        ><el-option
          v-for="(label, key) in roles"
          :label="label"
          :value="key"
          :key="key"
      /></el-select>
      <el-button :loading="busy" @click="load">同步目录</el-button>
    </div>
    <p>未授权用户默认禁止登录。这里的角色只影响 SSH 管理中心。</p>
    <el-alert
      v-if="warning"
      type="warning"
      :closable="false"
      :title="'当前仅显示本地成员。' + warning"
    />
    <el-table :data="members.slice((page - 1) * 20, page * 20)">
      <el-table-column label="账号" min-width="165"
        ><template #default="{ row }">
          <strong>{{ memberName(row) }}</strong>
          <el-tag v-if="row.id === me" size="small">自己</el-tag>
          <div v-if="row.username && row.username !== memberName(row)">
            <small>{{ row.username }}</small>
          </div></template
        ></el-table-column
      >
      <el-table-column label="邮箱" prop="primaryEmail" min-width="172" />
      <el-table-column label="最近登录本项目" min-width="170"
        ><template #default="{ row }">{{
          row.lastLogin ? date(row.lastLogin) : "—"
        }}</template></el-table-column
      >
      <el-table-column label="项目角色" width="156" fixed="right"
        ><template #default="{ row }">
          <el-tag v-if="row.isSuspended" type="danger">Logto 已停用</el-tag>
          <el-select
            :disabled="
              !editable ||
              busy ||
              row.id === me ||
              (row.role !== 'disabled' && !allowed[row.role])
            "
            :model-value="row.role"
            @change="(v: string) => change(row, v)"
          >
            <el-option
              v-for="(label, key) in roles"
              :key="key"
              :label="label"
              :value="key"
              :disabled="
                key !== 'disabled' && (row.isSuspended || !allowed[key])
              "
            /> </el-select></template></el-table-column
    ></el-table>
    <div v-if="members.length > 20" class="line">
      <el-button :disabled="page <= 1" @click="page--">上一页</el-button
      >{{ page }} / {{ Math.ceil(members.length / 20)
      }}<el-button :disabled="page * 20 >= members.length" @click="page++"
        >下一页</el-button
      >
    </div>
  </section>
</template>
