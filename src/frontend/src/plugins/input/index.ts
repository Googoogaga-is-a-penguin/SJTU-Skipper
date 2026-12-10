import type { FrontendPlugin } from "../../core/pluginRegistry";
import CoursesTab from "./CoursesTab.vue";
import ClassTab from "./ClassTab.vue";
import ManualPlayPage from "./ManualPlayPage.vue";

const plugin: FrontendPlugin = {
  id: "input",
  setup(context) {
    context.registerTab({
      id: "input-courses",
      title: "课程列表",
      side: "left",
      order: 10,
      component: CoursesTab,
    });
    context.registerTab({
      id: "input-classes",
      title: "课次",
      side: "right",
      order: 5,
      component: ClassTab,
    });
    context.registerPage({ id: "manual-play", title: "手动播放", component: ManualPlayPage });
    context.registerCommand({ id: "input.manual", title: "手动播放", run: () => undefined });
  },
};

export default plugin;
