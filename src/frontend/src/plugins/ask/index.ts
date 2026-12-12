import type { FrontendPlugin } from "../../core/pluginRegistry";

const plugin: FrontendPlugin = {
  id: "ask",
  setup(context) {
    context.registerSelectionAction({
      id: "ask.ask.instant",
      title: "提问（快速）",
      run: ({ text, before, after, classId, targetPath, parentQaId }) => {
        window.dispatchEvent(
          new CustomEvent("reader:ask", {
            detail: { text, before, after, classId, targetPath, parentQaId, intensity: "instant" },
          }),
        );
      },
    });
    context.registerSelectionAction({
      id: "ask.ask.research",
      title: "提问（深度）",
      run: ({ text, before, after, classId, targetPath, parentQaId }) => {
        window.dispatchEvent(
          new CustomEvent("reader:ask", {
            detail: { text, before, after, classId, targetPath, parentQaId, intensity: "research" },
          }),
        );
      },
    });
  },
};

export default plugin;
