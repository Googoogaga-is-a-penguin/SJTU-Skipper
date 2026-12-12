import { reactive } from "vue";
export interface TocEntry {
  id: string;
  title: string;
  level: number;
}
export const readerNavigation = reactive({ pageId: "", title: "", items: [] as TocEntry[] });
export function jumpToHeading(id: string): void {
  document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" });
}
