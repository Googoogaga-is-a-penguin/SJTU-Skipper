import type { FrontendPlugin } from "../../core/pluginRegistry";
import QueuePage from "./QueuePage.vue";

const plugin: FrontendPlugin = {
  id: "scheduler",
  setup(context) {
    context.registerTab({
      id: "scheduler",
      title: "任务队列",
      side: "right",
      order: 10,
      component: QueuePage,
    });
    context.registerCommand({ id: "scheduler.queue", title: "打开任务队列", run: () => undefined });
  },
};

export default plugin;
