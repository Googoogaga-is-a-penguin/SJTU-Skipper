import type { FrontendPlugin } from "../../core/pluginRegistry";
import LearningPage from "./LearningPage.vue";

const plugin: FrontendPlugin = {
  id: "learning",
  setup(context) {
    context.registerTab({
      id: "learning",
      title: "学情",
      side: "right",
      order: 15,
      component: LearningPage,
    });
  },
};
export default plugin;
