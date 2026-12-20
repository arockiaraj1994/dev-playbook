/* Work with one snapshot of the selected project. Only explicit requests run
   the matcher. Task text and progress live in this tab, outside the URL. */
(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const {project, sample} = byId("studio").dataset;
  const {docs, groups, missing, issues} = JSON.parse(byId("catalog").textContent);
  const form = byId("task-form");
  const task = form.elements.task;
  const modes = document.querySelectorAll("[data-mode]");
  const nodes = document.querySelectorAll("[data-group]");
  const compact = matchMedia("(max-width:950px)");
  const checked = new Map();
  if (/Mac|iPhone|iPad/.test(navigator.platform)) byId("task-key").textContent = "⌘ + Enter";
  let previous = "map";
  let activeGroup = "";
  let opened = "";
  let brief = "";
  let plannedTask = "";
  let request = null;
  const labels = new Map(Array.from(nodes, node => [node, node.querySelector("small").cloneNode(true)]));
  function trace(sources) {
    nodes.forEach(node => {
      const key = node.dataset.group;
      const count = groups[key].paths.filter(path => sources.has(path)).length;
      node.classList.toggle("in-plan", !!count);
      document.querySelector(".branch." + key).classList.toggle("in-plan", !!count);
      const label = labels.get(node).cloneNode(true);
      if (count) label.textContent = count + " in plan";
      node.querySelector("small").replaceWith(label);
    });
  }

  function element(tag, label, style) {
    const el = document.createElement(tag);
    el.textContent = label;
    if (style) el.className = style;
    return el;
  }

  byId("project-choice")?.addEventListener("change", e => {
    location.assign("/dashboard/?project=" + encodeURIComponent(e.target.value));
  });

  function mode(name) {
    for (const view of ["list", "map", "reading"]) byId(view).hidden = name !== view;
    for (const btn of modes) btn.setAttribute("aria-pressed", btn.dataset.mode === name);
    if (name !== "reading") {
      previous = name;
      opened = "";
      document.querySelectorAll(".source-row[aria-current]").forEach(row => row.removeAttribute("aria-current"));
    }
    byId("go-back").querySelector("span").textContent = "Back to " + previous;
  }
  modes.forEach(btn => btn.addEventListener("click", () => mode(btn.dataset.mode)));
  byId("go-back").addEventListener("click", () => {
    mode(previous);
    document.querySelector('[data-mode="' + previous + '"]').focus();
  });

  function desk(showPlanner) {
    byId("planner").hidden = !showPlanner;
    byId("group-panel").hidden = showPlanner;
    byId("planner-tab").setAttribute("aria-pressed", showPlanner);
    byId("files-tab").setAttribute("aria-pressed", !showPlanner);
    byId("desk").scrollTop = 0;
    nodes.forEach(node => {
      const selected = !showPlanner && node.dataset.group === activeGroup;
      node.setAttribute("aria-pressed", selected);
      document.querySelector(".branch." + node.dataset.group).classList.toggle("selected", selected);
    });
  }

  function fileRow(path, reason) {
    const doc = docs[path];
    const button = element("button", "", "source-row");
    button.type = "button";
    button.dataset.path = path;
    button.append(element("strong", path));
    if (reason || doc.description) button.append(element("small", reason || doc.description));
    if (doc.errors.length) button.append(element("small", doc.errors.join(" · "), "problem"));
    if (path === opened) button.setAttribute("aria-current", "true");
    button.addEventListener("click", () => read(path));
    return button;
  }

  function renderList() {
    const list = byId("all-files");
    const query = byId("list").querySelector("input").value.trim().toLowerCase();
    list.replaceChildren();
    for (const group of Object.values(groups)) {
      const paths = group.paths.filter(path =>
        [path, docs[path].title, docs[path].description].join(" ").toLowerCase().includes(query));
      if (!paths.length) continue;
      list.append(element("h3", group.label), ...paths.map(path => fileRow(path)));
    }
    if (!list.childElementCount) list.append(element("p", "No matching documents. Try a different term."));
  }
  byId("list").querySelector("input").addEventListener("input", renderList);
  renderList();

  function explore(key, focus = true) {
    const group = groups[key];
    activeGroup = key;
    if (request) reset();
    desk(false);
    const panel = byId("group-panel");
    const heading = panel.querySelector("h2");
    const copy = panel.querySelector("p");
    const files = byId("group-files");
    files.replaceChildren();
    if (group) {
      heading.textContent = group.label;
      copy.textContent = group.paths.length ? "Choose a document to read it here." : "No documents in this group yet.";
      for (const path of group.paths) {
        files.append(fileRow(path));
        if (key === "workflows") {
          const use = element("button", "Use this workflow", "text-action");
          use.setAttribute("aria-label", "Use this workflow · " + path);
          use.addEventListener("click", () => run(path));
          files.append(use);
        }
      }
    } else {
      heading.textContent = "Document checks";
      copy.textContent = "These checks cover structure and metadata. They do not run project scripts.";
      for (const path of missing) files.append(element("p", "Missing required file · " + path, "problem"));
      for (const path of Object.keys(docs)) if (docs[path].errors.length) files.append(fileRow(path));
      if (!issues) files.append(element("h3", "All " + Object.keys(docs).length + " documents passed."));
      const browse = element("button", "Browse all files", "text-action");
      browse.addEventListener("click", () => {
        mode("list");
        byId("list").querySelector("input").focus();
      });
      files.append(browse);
    }
    if (focus) heading.focus({preventScroll:true});
    if (compact.matches && focus) byId("desk").scrollIntoView({block:"start"});
  }
  nodes.forEach(node => node.addEventListener("click", () => explore(node.dataset.group)));
  byId("show-checks").onclick = byId("project-summary").onclick = () => explore("");
  byId("planner-tab").onclick = () => desk(true);
  byId("files-tab").onclick = () => explore(activeGroup, false);
  byId("choose-workflow")?.addEventListener("click", () => explore("workflows"));

  // Turn numbered steps into a temporary checklist without rewriting the file.
  function checklist(body, path) {
    const items = Array.from(body.querySelectorAll(":scope > ol > li"));
    const meter = byId("progress");
    meter.hidden = !items.length;
    if (!items.length) return;
    const done = checked.get(path) || new Set();
    checked.set(path, done);
    function update() {
      meter.querySelector("progress").max = items.length;
      meter.querySelector("progress").value = done.size;
      meter.querySelector("span").textContent = done.size + " of " + items.length + " checked in this tab";
    }
    items.forEach((item, index) => {
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.checked = done.has(index);
      checkbox.setAttribute("aria-label", "Step " + (index + 1) + " " + item.textContent.trim());
      checkbox.onchange = () => {
        if (checkbox.checked) done.add(index);
        else done.delete(index);
        update();
      };
      item.prepend(checkbox);
    });
    update();
  }

  function read(path, planning = false) {
    const doc = docs[path];
    if (!doc) return;
    opened = path;
    mode("reading");
    document.querySelectorAll(".source-row").forEach(row => {
      if (row.dataset.path === path) row.setAttribute("aria-current", "true");
      else row.removeAttribute("aria-current");
    });
    const heading = byId("document-head").querySelector("h2");
    heading.textContent = path;
    const link = byId("open-document");
    link.hidden = sample === "1";
    if (!link.hidden) link.href = "/dashboard/standards/" + encodeURIComponent(project) + "?file=" + encodeURIComponent(path);
    const body = byId("document-body");
    body.replaceChildren();
    byId("progress").hidden = true;
    if (doc.kind === "markdown" && window.marked && window.DOMPurify?.isSupported) {
      body.append(DOMPurify.sanitize(marked.parse(doc.body), {
        RETURN_DOM_FRAGMENT:true, USE_PROFILES:{html:true}, SANITIZE_NAMED_PROPS:true,
        FORBID_TAGS:["img","video","audio","style","form","input","button","source"],
        FORBID_ATTR:["style"]
      }));
      for (const anchor of body.querySelectorAll("a[href]")) {
        const href = anchor.getAttribute("href");
        if (/^https?:\/\//i.test(href)) {
          anchor.rel = "noopener noreferrer";
          anchor.target = "_blank";
        } else {
          const local = href.replace(/^\.\//, "");
          if (Object.hasOwn(docs, local)) {
            anchor.onclick = e => { e.preventDefault(); read(local); };
          } else anchor.removeAttribute("href");
        }
      }
      for (const code of body.querySelectorAll("code")) {
        const ref = code.textContent.replace(/^\.\//, "");
        if (code.closest("pre,a") || !Object.hasOwn(docs, ref) || ref === path) continue;
        const jump = element("button", code.textContent, "inline-doc");
        jump.onclick = () => read(ref);
        code.replaceChildren(jump);
      }
      if (path.startsWith("workflows/")) {
        if (planning) {
          // The planner already shows the matching phrase. Keep the full
          // original accessible by opening the file through Documents.
          for (const title of body.querySelectorAll(":scope > h2")) {
            if (title.textContent.trim() === "Triggers" && title.nextElementSibling?.tagName === "TABLE") {
              title.nextElementSibling.remove();
              title.remove();
            }
          }
        }
        checklist(body, path);
      }
    } else body.append(element("pre", doc.body));
    heading.focus({preventScroll:true});
    byId("reading").scrollTop = 0;
    if (compact.matches) byId("reading").scrollIntoView({block:"start"});
  }

  function reset() {
    if (brief) trace(new Set());
    request?.abort();
    request = null;
    form.querySelector("button").disabled = false;
    byId("result").hidden = true;
    byId("starter").hidden = false;
    byId("plan-message").textContent = "";
    byId("copy-state").textContent = "";
    brief = "";
  }
  async function run(workflow = "") {
    reset();
    desk(true);
    const intent = task.value.trim();
    const message = byId("plan-message");
    const data = new FormData(form);
    if (!intent && !workflow) {
      message.textContent = "Describe a task or choose a workflow below.";
      return;
    }
    if (workflow) data.set("workflow", workflow);
    const controller = new AbortController();
    request = controller;
    form.querySelector("button").disabled = true;
    message.textContent = "Checking project workflows…";
    try {
      const response = await fetch(form.action, {method:"POST", body:data, signal:controller.signal});
      if (!response.ok || response.redirected) throw new Error();
      const plan = await response.json();
      if (request !== controller) return;
      if (!plan.workflow) {
        message.textContent = "No single workflow matches. Try a more specific task or choose a workflow.";
        mode("map");
        return;
      }
      const doc = docs[plan.workflow];
      if (!doc || doc.version !== plan.version || Object.keys(plan.sources).some(path => !Object.hasOwn(docs, path))) {
        message.textContent = "The playbook changed. Reload the page to get the latest documents.";
        return;
      }
      message.textContent = "";
      byId("starter").hidden = true;
      byId("result").hidden = false;
      byId("match-name").textContent = doc.title || plan.workflow;
      byId("why").textContent = plan.trigger ? "Matched “" + plan.trigger + "” in your task." : "You selected this workflow.";
      if (plannedTask !== intent) checked.clear();
      plannedTask = intent;
      const refs = Object.entries(plan.sources);
      trace(new Set(Object.keys(plan.sources)));
      byId("sources").replaceChildren(...refs.map(([path, reason]) => fileRow(path, reason)));
      brief = ["Project: " + project + (sample === "1" ? " (read-only example)" : ""),
        "Task: " + (intent || doc.title || plan.workflow), "Workflow: " + plan.workflow,
        "Read these project standards before starting:", ...refs.map(([path, why]) => "- " + path + " (" + why + ")")].join("\n");
      read(plan.workflow, true);
    } catch (error) {
      if (error.name !== "AbortError") message.textContent = "Could not load this workflow. Check your session and retry.";
    } finally {
      if (request === controller) {
        request = null;
        form.querySelector("button").disabled = false;
      }
    }
  }

  form.onsubmit = e => { e.preventDefault(); run(); };
  task.oninput = () => {
    if (!byId("result").hidden) mode("map");
    reset();
  };
  task.onkeydown = e => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      form.requestSubmit();
    }
  };
  document.querySelectorAll(".preset").forEach(button => {
    button.onclick = () => run(button.dataset.workflow);
  });
  byId("trace-plan").onclick = () => {
    mode("map");
    if (compact.matches) byId("map").scrollIntoView({block:"start"});
    byId("map").querySelector(".in-plan.node")?.focus({preventScroll:true});
  };
  byId("reset-task").onclick = () => {
    reset();
    checked.clear();
    task.value = "";
    mode("map");
    task.focus();
  };
  byId("copy-brief").onclick = async () => {
    const status = byId("copy-state");
    try {
      await navigator.clipboard.writeText(brief);
      status.textContent = "Task and document paths copied.";
    } catch {
      const fallback = element("textarea", brief);
      fallback.readOnly = true;
      fallback.setAttribute("aria-label", "Copy the task brief manually");
      status.replaceChildren("Select and copy the brief below.", fallback);
      fallback.select();
    }
  };
})();
