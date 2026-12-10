import type { FrontendPlugin } from "../../core/pluginRegistry";
import ReaderPage from "./ReaderPage.vue";

const plugin: FrontendPlugin = {
  id: "reader",
  setup(context) {
    context.registerTab({
      id: "reader",
      title: "目录",
      side: "right",
      order: 15,
      component: ReaderPage,
    });
  },
};

export default plugin;
