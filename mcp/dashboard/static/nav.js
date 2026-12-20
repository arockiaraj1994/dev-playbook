(function () {
  const app = document.getElementById("app-shell");
  const sidebar = document.getElementById("sidebar");
  const main = app.querySelector(".main");
  const open = document.getElementById("sidebar-open-btn");
  const mobile = matchMedia("(max-width: 900px)");
  const menus = main.querySelectorAll(".topbar details");

  function drawer(show) {
    app.classList.toggle("sidebar-mobile-open", show);
    open.setAttribute("aria-expanded", String(show));
    if (show) sidebar.querySelector(".nav-item").focus();
    else menus.forEach(menu => { menu.open = false; });
  }
  mobile.addEventListener("change", () => drawer(false));
  open.addEventListener("click", () => drawer(!app.classList.contains("sidebar-mobile-open")));
  document.addEventListener("click", e => {
    if (open.contains(e.target)) return;
    if (!sidebar.contains(e.target)) {
      app.classList.remove("sidebar-mobile-open");
      open.setAttribute("aria-expanded", "false");
    }
    menus.forEach(menu => { if (!menu.contains(e.target)) menu.open = false; });
  });
  document.addEventListener("focusin", e => {
    if (!main.querySelector(".topbar").contains(e.target)) drawer(false);
  });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    const menu = Array.from(menus).find(item => item.open);
    if (menu) {
      menu.open = false;
      menu.querySelector("summary").focus();
    } else if (app.classList.contains("sidebar-mobile-open")) {
      drawer(false);
      open.focus();
    }
  });

  // Keep keyboard navigation in the active dialog, including editor help.
  const overlays = document.querySelectorAll(".modal-overlay, #cmd-palette");
  function syncDialogs() {
    const modal = Array.from(overlays).find(el => !el.hidden);
    if (modal?.id === "cmd-palette") app.inert = true;
    else app.inert = false;
    if (modal && main.contains(modal)) {
      for (const child of document.getElementById("workspace-main").children) child.inert = child !== modal;
      main.querySelector(".topbar").inert = true;
    } else {
      for (const child of document.getElementById("workspace-main").children) child.inert = false;
      main.querySelector(".topbar").inert = false;
    }
  }
  const observer = new MutationObserver(syncDialogs);
  overlays.forEach(el => observer.observe(el, {attributes: true, attributeFilter: ["hidden"]}));

  async function health() {
    if (document.hidden) return;
    const dot = document.getElementById("health-dot");
    const label = document.getElementById("server-health");
    try {
      const res = await fetch("/healthz", {cache:"no-store", signal: AbortSignal.timeout(5000)});
      if (!res.ok) throw new Error();
      label.textContent = "Online";
      dot.dataset.state = "online";
      const version = res.headers.get("X-Dev-Playbook-Version");
      if (version) label.textContent += " · v" + version;
    } catch {
      dot.dataset.state = "unknown";
      label.textContent = "Status unavailable";
    }
    dot.title = label.textContent;
  }
  health();
  setInterval(health, 60000);
  document.querySelectorAll(".filter-input input").forEach(el => el.setAttribute("aria-label", el.placeholder));
  const error = document.querySelector(".callout-error");
  if (error) {
    error.tabIndex = -1;
    error.setAttribute("role", "alert");
    error.focus();
  }
})();

// Both library views filter locally without sending search text to the server.
(function () {
  const query = document.getElementById("library-query");
  if (!query) return;
  const select = document.getElementById("library-status");
  const entries = document.querySelectorAll("[data-entry]");
  function filter() {
    const term = query.value.toLowerCase().trim();
    let shown = 0;
    for (const entry of entries) {
      const status = entry.dataset.health;
      const match = !select.value || (select.value === "issues" ? status !== "green" : status === select.value);
      entry.hidden = !match || !entry.dataset.entry.toLowerCase().includes(term);
      if (!entry.hidden) shown++;
    }
    document.querySelectorAll(".file-group").forEach(group => {
      group.hidden = !group.querySelector("[data-entry]:not([hidden])");
    });
    document.getElementById("no-matches").hidden = shown !== 0;
  }
  query.addEventListener("input", filter);
  select.addEventListener("change", filter);
})();
