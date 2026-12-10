import type { FrontendPlugin } from "../../core/pluginRegistry";
import AgentLogPage from "./AgentLogPage.vue";

const plugin: FrontendPlugin = {
  id: "agent",
  setup(context) {
    context.registerPage({ id: "agent-log", title: "Agent 日志", component: AgentLogPage });
  },
};

export default plugin;
