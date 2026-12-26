<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { api } from "./api";

const props = defineProps<{ users: string[]; initialUser: string }>();
type Mode = "panel" | "text" | "off";
type Display = {
  username: string;
  uid: number;
  original: Mode;
  mode: Mode | "original";
  text: string;
};
const labels = { panel: "QZYM 动态面板", text: "仅显示文本", off: "不显示" };
const username = ref("");
const saved = ref<Display>();
const mode = ref<Mode>("off");
const text = ref("");
const saving = ref(false);
const error = ref("");
const effective = computed(() =>
  saved.value?.mode === "original" ? saved.value.original : saved.value?.mode,
);
const message = computed(() => mode.value === "off" ? "" : text.value);
const changed = computed(() =>
  mode.value !== effective.value || message.value !== saved.value?.text,
);

function apply(item: Display) {
  saved.value = item;
  mode.value = item.mode === "original" ? item.original : item.mode;
  text.value = item.text;
}
let request = 0;
async function load() {
  const current = ++request;
  saved.value = undefined;
  error.value = "";
  if (!username.value) return;
  try {
    const item = await api("loginDisplay?username=" + encodeURIComponent(username.value));
    if (current === request) apply(item);
  } catch (e: any) {
    if (current === request) error.value = e.message;
  }
}
watch(username, load);
watch(() => props.users, (users) => {
  if (!users.includes(username.value))
    username.value = [props.initialUser, "root"].find((u) => users.includes(u)) || users[0] || "";
}, { immediate: true });

async function save(reset: boolean) {
  const item = saved.value;
  if (!item || saving.value) return;
  saving.value = true;
  try {
    const next = reset ? item.original : mode.value;
    const payload = {
      username: item.username,
      uid: item.uid,
      mode: reset ? "original" : next,
      text: reset ? "" : message.value,
    };
    await ElMessageBox.confirm(
      `${item.username} 下次登录时将${next === "off" ? "不显示 QZYM 内容" : "使用" + labels[next]}。${reset ? "将清除该账号的自定义设置。" : ""}`,
      reset ? "恢复原始显示" : "保存登录显示",
      { confirmButtonText: "确认", cancelButtonText: "取消" },
    );
    if (item !== saved.value) return;
    const result = await api("loginDisplay", payload);
    if (item === saved.value) apply(result);
    ElMessage.success(reset ? "已恢复原始显示" : "已保存登录显示");
  } catch (e: any) {
    if (e.message) ElMessage.error(e.message);
  } finally {
    saving.value = false;
  }
}
</script>

<template>
  <section class="login-display">
    <h3>SSH 登录显示</h3>
    <p>仅影响所选账号新开的 SSH 交互式 Bash 终端。</p>
    <el-form label-position="top" :disabled="saving" @submit.prevent>
      <el-form-item label="主机账号">
        <el-select v-model="username" filterable aria-label="登录显示账号">
          <el-option v-for="name in users" :key="name" :value="name" :label="name" />
        </el-select>
      </el-form-item>
      <template v-if="saved">
        <el-form-item label="显示方式">
          <el-select v-model="mode" aria-label="登录显示方式">
            <el-option v-for="(label, key) in labels" :key="key" :value="key" :label="label" />
          </el-select>
        </el-form-item>
        <el-form-item v-if="mode !== 'off'" :label="mode === 'panel' ? '面板前的提示语（可选）' : '登录文本'">
          <el-input
            v-model="text" type="textarea" :rows="4" maxlength="1500"
            show-word-limit placeholder="输入多行纯文本，请勿填写密码或密钥"
          />
        </el-form-item>
        <p v-if="mode === 'panel'">
          显示系统、资源、本次登录和维护信息。仅 root 可见容器、上次登录及其他在线终端。
        </p>
        <p>原始显示 · {{ labels[saved.original] }}</p>
        <div class="line">
          <el-button type="primary" :disabled="!changed || (mode === 'text' && !text.trim())" @click="save(false)">保存显示</el-button>
          <el-button :disabled="saved.mode === 'original' && !changed" @click="save(true)">恢复原始</el-button>
        </div>
      </template>
      <p v-else-if="error">{{ error }} <el-button link type="primary" @click="load">重试</el-button></p>
      <p v-else>{{ users.length ? "正在读取登录显示…" : "暂无可用的 Bash 账号" }}</p>
    </el-form>
  </section>
</template>
