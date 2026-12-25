<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  Plus,
  CopyDocument,
  Delete,
  RefreshLeft,
  ArrowRight,
  Warning,
} from "@element-plus/icons-vue";
import { api } from "./api";
type Permission = {
  key: string;
  label: string;
  requires?: string;
  risk?: boolean;
};
type Group = { title: string; items: Permission[] };
type Role = {
  id: string;
  name: string;
  count: number;
  permissions: string[];
  defaults?: string[];
  revision: number;
};
const props = defineProps<{ editable: boolean; own: string }>();
const emit = defineEmits(["members", "revoked"]);
const roles = ref<Role[]>([]),
  catalog = ref<Group[]>([]),
  loading = ref(true),
  saving = ref(false),
  error = ref("");
const id = ref(""),
  name = ref(""),
  selected = ref<string[]>([]);
const role = computed(() => roles.value.find((x) => x.id === id.value));
const items = computed(() => catalog.value.flatMap((g) => g.items));
const changed = computed(() =>
  items.value.filter(
    (p) =>
      selected.value.includes(p.key) !==
      !!role.value?.permissions.includes(p.key),
  ),
);
const dirty = computed(
  () =>
    !role.value ||
    changed.value.length > 0 ||
    name.value.trim() !== role.value.name,
);
function choose(r?: Role, copy?: Role) {
  id.value = r?.id ?? "";
  name.value = r?.name ?? (copy ? copy.name.slice(0, 20) + " 副本" : "");
  selected.value = [...((r ?? copy)?.permissions ?? [])];
}
async function switchRole(r?: Role, copy?: Role) {
  if (saving.value || (r && r.id === id.value)) return;
  if (
    dirty.value &&
    !(await ElMessageBox.confirm("尚未保存的修改将丢失。", "放弃修改？", {
      confirmButtonText: "放弃修改",
      cancelButtonText: "取消",
    }).then(
      () => true,
      () => false,
    ))
  )
    return;
  choose(r, copy);
}
function locked(key: string) {
  return (
    !props.editable ||
    (["customName", "batchGrant", "reuseAccount"].includes(key) &&
      !selected.value.some((k) => k === "on" || k === "on-admin")) ||
    saving.value ||
    (id.value === props.own && ["manage", "assign", "members"].includes(key))
  );
}
function toggle(p: Permission, on: boolean) {
  if (locked(p.key)) return;
  if (on) {
    const parent = items.value.find((x) => x.key === p.requires);
    if (parent) toggle(parent, true);
    if (!selected.value.includes(p.key)) selected.value.push(p.key);
  } else {
    selected.value = selected.value.filter((k) => k !== p.key);
    if (!selected.value.some((k) => k === "on" || k === "on-admin"))
      selected.value = selected.value.filter(
        (k) => !["customName", "batchGrant", "reuseAccount"].includes(k),
      );
    for (const child of items.value.filter((x) => x.requires === p.key))
      toggle(child, false);
  }
}
async function load() {
  loading.value = true;
  try {
    const result = await api("roles");
    roles.value = result.roles;
    catalog.value = result.catalog;
    choose(roles.value.find((r) => r.id === props.own) ?? roles.value[0]);
    error.value = "";
  } catch (e: any) {
    error.value = e.message;
  } finally {
    loading.value = false;
  }
}
async function save(remove = false) {
  if (!props.editable || saving.value) return;
  const r = role.value;
  const risk = changed.value.some(
    (p) => p.risk && selected.value.includes(p.key),
  );
  const message = remove
    ? "确认删除「" + r?.name + "」？"
    : [
        r?.count ? "修改会影响 " + r.count + " 名成员，他们需要重新登录。" : "",
        r?.id === props.own ? "保存后你也需要重新登录。" : "",
        risk
          ? "新增敏感权限包括" +
            changed.value
              .filter((p) => p.risk && selected.value.includes(p.key))
              .map((p) => "「" + p.label + "」")
              .join("、") +
            "。"
          : "",
        selected.value.includes("manage") ? "权限管理员可以分配全部权限。" : "",
      ]
        .filter(Boolean)
        .join("");
  if (
    message &&
    !(await ElMessageBox.confirm(
      message,
      remove ? "删除角色" : "确认保存权限",
      {
        type: "warning",
        confirmButtonText: remove ? "删除" : "确认保存",
        cancelButtonText: "取消",
      },
    ).then(
      () => true,
      () => false,
    ))
  )
    return;
  saving.value = true;
  try {
    const result = await api("roles", {
      id: r?.id,
      revision: r?.revision,
      name: name.value.trim(),
      permissions: selected.value,
      remove,
    });
    roles.value = result.roles;
    choose(roles.value.find((x) => x.id === result.id) ?? roles.value[0]);
    ElMessage.success(
      remove
        ? "角色已删除"
        : r
          ? "权限已更新"
          : "角色已创建，可在用户管理中分配",
    );
    if (r?.id === props.own) emit("revoked");
  } catch (e: any) {
    ElMessage.error(e.message);
  } finally {
    saving.value = false;
  }
}
onMounted(load);
</script>
<template>
  <div class="heading line">
    <h1>角色权限</h1>
    <span class="push"></span>
    <el-button link @click="emit('members')"
      >用户管理<el-icon><ArrowRight /></el-icon
    ></el-button>
    <el-button
      v-if="editable"
      type="primary"
      :icon="Plus"
      :disabled="saving || !role"
      @click="switchRole()"
      >新建角色</el-button
    >
  </div>
  <p v-if="loading">正在加载角色…</p>
  <p v-else-if="error">{{ error }} <el-button @click="load">重试</el-button></p>
  <div v-else class="workspace">
    <section class="rail">
      <h3>
        项目角色 <small>{{ roles.length }}</small>
      </h3>
      <div class="choices">
        <button
          v-for="r in roles"
          :key="r.id"
          :aria-pressed="id === r.id"
          @click="switchRole(r)"
        >
          <strong>{{ r.name }}</strong><small
            >{{ r.defaults ? "内置" : "自定义" }} · {{ r.count }} 人</small
          >
          <i
            :style="{
              width: (100 * r.permissions.length) / items.length + '%',
            }"
          ></i>
        </button>
      </div>
    </section>
    <section class="editor">
      <div class="line title">
        <h3 v-if="role?.defaults || !editable">{{ role?.name }}</h3>
        <el-input
          v-else
          aria-label="角色名称"
          style="max-width: 240px"
          v-model="name"
          maxlength="24"
          placeholder="输入角色名称"
          :disabled="saving"
        />
        <small>{{ selected.length }} / {{ items.length }} 项权限</small>
        <span class="push"></span>
        <template v-if="editable && role">
          <el-button
            link
            :icon="CopyDocument"
            @click="switchRole(undefined, role)"
            >复制</el-button
          >
          <el-button
            v-if="role.defaults"
            link
            :icon="RefreshLeft"
            @click="selected = [...(role.defaults ?? [])]"
            >恢复默认</el-button
          >
          <el-button
            v-else
            link
            type="danger"
            :icon="Delete"
            :disabled="!!role.count || saving"
            :title="role.count ? '请先调整成员角色' : ''"
            @click="save(true)"
            >删除</el-button
          >
        </template>
      </div>
      <div class="guide">
        <el-icon><Warning /></el-icon>敏感权限 · 勾选操作会自动启用所需权限
      </div>
      <div v-for="g in catalog" :key="g.title" class="group">
        <h4>
          {{ g.title }}
          <small
            >{{ g.items.filter((p) => selected.includes(p.key)).length }} /
            {{ g.items.length }}</small
          >
        </h4>
        <p v-if="g.title === '临时授权'">
          先选择创建普通账号或授予 sudo
          权限，再配置重新授权、用户名和批量创建。管理 sudo 账号还需勾选「授予
          sudo 权限」。
        </p>
        <div class="checks">
          <label
            v-for="p in g.items"
            :key="p.key"
            :class="{ muted: locked(p.key) }"
          >
            <input
              type="checkbox"
              :disabled="locked(p.key)"
              :checked="selected.includes(p.key)"
              @change="toggle(p, ($event.target as HTMLInputElement).checked)"
            />
            {{ p.label
            }}<el-icon v-if="p.risk" title="敏感权限"><Warning /></el-icon>
          </label>
        </div>
      </div>
      <div v-if="editable" class="line save">
        <small v-if="!role">至少选择一项权限</small>
        <small v-else-if="dirty"
          >已调整 {{ changed.length }} 项权限 · 影响 {{ role.count }} 人</small
        >
        <small v-else>{{
          role.id === own
            ? "当前角色需保留权限管理能力"
            : role.count + " 人正在使用此角色"
        }}</small>
        <span class="push"></span>
        <el-button
          :disabled="!dirty || saving"
          @click="choose(role ?? roles[0])"
          >取消</el-button
        >
        <el-button
          type="primary"
          :loading="saving"
          :disabled="!dirty || !name.trim() || !selected.length"
          @click="save()"
          >{{ role ? "保存修改" : "创建角色" }}</el-button
        >
      </div>
    </section>
  </div>
</template>
<style scoped>
.workspace {
  display: grid;
  grid-template-columns: 206px minmax(0, 1fr);
  gap: 18px;
  align-items: start;
}
.rail {
  padding: 14px;
  min-width: 0;
}
.rail h3 {
  padding: 6px 8px 14px;
}
.rail small {
  font-weight: 400;
  margin-left: 5px;
}
.choices {
  display: grid;
  gap: 4px;
  max-height: 66vh;
  overflow: auto;
  scrollbar-gutter: stable;
}
.choices button {
  text-align: left;
  min-width: 0;
  border: none;
  border-radius: 8px;
  cursor: pointer;
  color: inherit;
  font: inherit;
  background: white;
  padding: 12px 14px;
  overflow-wrap: anywhere;
}
.choices small {
  display: block;
  margin: 5px 0 0;
  font-size: 12px;
}
.choices button:hover {
  background: #f3f8f9;
}
.choices button[aria-pressed="true"] {
  background: #e5f5f1;
  color: #09645c;
}
.choices i {
  display: block;
  background: #97b4c0;
  height: 3px;
  border-radius: 4px;
  margin-top: 10px;
}
.choices button[aria-pressed="true"] i {
  background: #148575;
}
.editor {
  min-width: 0;
  padding: 22px 24px 16px;
}
.title h3 {
  font-size: 20px;
  overflow-wrap: anywhere;
}
.guide {
  display: flex;
  align-items: center;
  gap: 5px;
  color: #617588;
  font-size: 13px;
  margin: 12px 0 16px;
}
.el-icon:not(.el-button *) {
  color: #bb631f;
  flex-shrink: 0;
}
.group {
  padding: 15px 0;
  border-top: 1px solid #e6edf2;
}
h4 {
  margin: 0 0 9px;
  font-size: 14px;
}
h4 small {
  font-size: 12px;
  font-weight: 400;
  margin-left: 6px;
}
.checks {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 185px), 1fr));
  gap: 5px 10px;
}
label {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 0;
  cursor: pointer;
  color: #31495c;
  font-size: 14px;
}
label:hover {
  color: #08786f;
}
input {
  width: 16px;
  height: 16px;
  accent-color: #11796f;
  margin: 0;
  cursor: inherit;
  flex-shrink: 0;
}
.muted {
  cursor: default;
  color: #607785;
}
.save {
  padding-top: 16px;
  border-top: 1px solid #e6edf2;
}
@media (max-width: 1040px) {
  .workspace {
    display: block;
  }
  .rail {
    margin-bottom: 12px;
    padding: 9px;
  }
  .rail h3,
  .choices i {
    display: none;
  }
  .choices {
    display: flex;
    gap: 6px;
    overflow-x: auto;
    scrollbar-gutter: auto;
  }
  .choices button {
    flex: none;
    max-width: 180px;
    padding: 10px 14px;
  }
  .editor {
    padding: 16px;
  }
  .save small {
    width: 100%;
  }
}
@media (max-width: 540px) {
  .checks {
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 6px 12px;
  }
  .checks label {
    font-size: 13px;
    line-height: 1.5;
    gap: 5px;
  }
  .title .push {
    display: none;
  }
  .title {
    gap: 8px;
  }
}
</style>
