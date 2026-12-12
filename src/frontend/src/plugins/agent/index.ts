import { ScrollText } from "@lucide/vue";
import type { FrontendPlugin } from "../../core/pluginRegistry";
import AgentLog from "../../components/AgentLog.vue";

const plugin: FrontendPlugin = {
  id: "agent",
  setup(context) {
    context.registerPage({
      id: "agent-log",
      title: "Agent 日志",
      icon: ScrollText,
      component: AgentLog,
    });
  },
};

export default plugin;
