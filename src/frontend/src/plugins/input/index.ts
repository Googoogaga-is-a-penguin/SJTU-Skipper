import { Play, RefreshCw } from "@lucide/vue";
import { appStore } from "../../stores/app";
import ClassPlayerPage from "./ClassPlayerPage.vue";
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
      order: 10,
      component: ClassTab,
    });
    context.registerPage({
      id: "manual-play",
      title: "手动播放",
      icon: Play,
      component: ManualPlayPage,
      menu: "course",
    });
    context.registerPage({
      id: "class-player",
      title: "课次",
      icon: Play,
      component: ClassPlayerPage,
    });
    context.registerCommand({
      id: "input.manual",
      title: "手动播放",
      icon: Play,
      description: "从文件或 URL 打开媒体来源．",
      run: () =>
        appStore.openPage({ id: "manual-play", title: "手动播放", kind: "manual-play", props: {} }),
    });
    context.registerCommand({
      id: "input.refresh",
      title: "刷新课程列表",
      icon: RefreshCw,
      description: "重新加载课程列表和已展开课程的课次．",
      run: () => {
        window.dispatchEvent(new Event("input:refresh"));
      },
    });
  },
};

export default plugin;
