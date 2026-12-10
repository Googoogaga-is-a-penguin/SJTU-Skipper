import type { FrontendPlugin } from "../../core/pluginRegistry";
import LlmSettingsSection from "./LlmSettingsSection.vue";

const plugin: FrontendPlugin = {
  id: "llm",
  setup(context) {
    context.registerSettingsSection({
      id: "llm",
      title: "大语言模型",
      component: LlmSettingsSection,
      order: 20,
    });
  },
};
export default plugin;
