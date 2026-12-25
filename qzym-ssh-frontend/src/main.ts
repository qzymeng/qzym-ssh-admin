import { createApp } from "vue";
import {
  ElButton,
  ElTable,
  ElTableColumn,
  ElAlert,
  ElTag,
  ElIcon,
  ElInput,
  ElInputNumber,
  ElSwitch,
  ElSelect,
  ElOption,
  ElSlider,
  ElForm,
  ElFormItem,
  ElDialog,
  ElDropdown,
  ElDropdownMenu,
  ElDropdownItem,
  ElProgress,
  ElConfigProvider,
} from "element-plus";
import { h } from "vue";
import zhCn from "element-plus/es/locale/lang/zh-cn";
import "element-plus/dist/index.css";
import App from "./App.vue";
import "./style.css";
const app = createApp({
  render: () => h(ElConfigProvider, { locale: zhCn }, () => h(App)),
});
for (const component of [
  ElButton,
  ElTable,
  ElTableColumn,
  ElAlert,
  ElTag,
  ElIcon,
  ElInput,
  ElInputNumber,
  ElSwitch,
  ElSelect,
  ElOption,
  ElSlider,
  ElForm,
  ElFormItem,
  ElDialog,
  ElDropdown,
  ElDropdownMenu,
  ElDropdownItem,
  ElProgress,
])
  app.use(component);
app.mount("#app");
