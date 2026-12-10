import type { FrontendPlugin } from "../../core/pluginRegistry";
import SettingsPage from "./SettingsPage.vue";

const plugin: FrontendPlugin = {
  id: "settings",
  setup(context) {
    context.registerPage({ id: "settings", title: "设置", component: SettingsPage });
  },
};
export default plugin;
