import type { FrontendPlugin } from "../../core/pluginRegistry";
import VlmDebugPage from "./VlmDebugPage.vue";
import { appStore } from "../../stores/app";

const plugin: FrontendPlugin = {
  id: "vlm",
  setup(context) {
    context.registerPage({ id: "vlm-debug", title: "VLM 调试", component: VlmDebugPage });
    context.registerCommand({
      id: "vlm.debug",
      title: "打开 VLM 调试",
      run: () =>
        appStore.openPage({ id: "vlm-debug", title: "VLM 调试", kind: "vlm-debug", props: {} }),
    });
  },
};
export default plugin;
