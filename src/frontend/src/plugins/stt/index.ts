import type { FrontendPlugin } from "../../core/pluginRegistry";
import SttDebugPage from "./SttDebugPage.vue";
import { appStore } from "../../stores/app";

const plugin: FrontendPlugin = {
  id: "stt",
  setup(context) {
    context.registerPage({ id: "stt-debug", title: "STT 调试", component: SttDebugPage });
    context.registerCommand({
      id: "stt.debug",
      title: "打开 STT 调试",
      run: () =>
        appStore.openPage({ id: "stt-debug", title: "STT 调试", kind: "stt-debug", props: {} }),
    });
  },
};
export default plugin;
