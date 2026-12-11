import type { FrontendPlugin } from "../../core/pluginRegistry";
import PreferencePage from "./PreferencePage.vue";

const plugin: FrontendPlugin = {
  id: "preference",
  setup(context) {
    context.registerTab({
      id: "preference",
      title: "偏好",
      side: "right",
      order: 50,
      component: PreferencePage,
    });
  },
};
export default plugin;
