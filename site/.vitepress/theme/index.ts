import DefaultTheme from "vitepress/theme";
import { nextTick, onMounted, watch } from "vue";
import { useRoute } from "vitepress";
import type { Theme } from "vitepress";
import ApiPlayground from "./components/ApiPlayground.vue";
import HomePage from "./components/HomePage.vue";
import "./style.css";

// On narrow screens, tables of three or more columns become one card per row; each cell is
// labelled with its column name, read from the header.
function stackTables() {
  for (const table of document.querySelectorAll<HTMLTableElement>(".vp-doc table")) {
    const heads = [...table.querySelectorAll("thead th")].map((th) => th.textContent?.trim() ?? "");
    if (heads.length < 3) continue;
    table.classList.add("ok-stack");
    for (const row of table.querySelectorAll("tbody tr")) {
      [...row.children].forEach((cell, i) => cell.setAttribute("data-label", heads[i] ?? ""));
    }
  }
}

export default {
  extends: DefaultTheme,
  setup() {
    const route = useRoute();
    onMounted(stackTables);
    watch(
      () => route.path,
      () => nextTick(stackTables),
    );
  },
  enhanceApp({ app }) {
    app.component("ApiPlayground", ApiPlayground);
    app.component("HomePage", HomePage);
  },
} satisfies Theme;
