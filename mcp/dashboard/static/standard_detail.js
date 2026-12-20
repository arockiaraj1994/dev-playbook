/* standard_detail.js - popup file viewer (Formatted/Source/Edit) for the
 * standards detail page. Each file row's detail markup lives in an inert
 * <template>; clicking the row clones it into a single shared #file-modal.
 * Vendored libs (marked, DOMPurify, CodeMirror) are loaded as plain scripts
 * before this file and expose globals: window.marked, window.DOMPurify,
 * window.CodeMirror.
 */
(function () {
  "use strict";

  function b64ToUtf8(b64) {
    if (!b64) return "";
    try {
      var binary = atob(b64);
      var bytes = new Uint8Array(binary.length);
      for (var i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
      return new TextDecoder("utf-8").decode(bytes);
    } catch (e) {
      console.error("standard_detail: failed to decode base64 content", e);
      return "";
    }
  }

  function utf8ToB64(str) {
    var bytes = new TextEncoder().encode(str);
    var binary = "";
    for (var i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
    return btoa(binary);
  }

  if (window.DOMPurify) {
    // Let hand-typed annotation wrappers survive sanitization.
    window.DOMPurify.setConfig({ ADD_ATTR: ["data-annotation"] });
  }

  function renderFormatted(card, container) {
    var bodyMd = b64ToUtf8(card.dataset.bodyB64 || "");
    if (!window.marked || !window.DOMPurify || !window.DOMPurify.isSupported) {
      container.textContent = bodyMd;
      return;
    }
    container.innerHTML = window.DOMPurify.sanitize(window.marked.parse(bodyMd));
  }

  function renderSource(card, pre) {
    pre.textContent = b64ToUtf8(card.dataset.rawB64 || "");
  }

  function csrfToken(body) {
    var form = body.querySelector('form[action$="/delete"] input[name="_csrf"]');
    return form ? form.value : "";
  }

  function initEditor(card, mount) {
    if (!window.CodeMirror) return null;
    var raw = b64ToUtf8(card.dataset.rawB64 || "");
    var mode = card.dataset.kind === "script" ? "shell" : "markdown";
    return window.CodeMirror(mount, {
      value: raw,
      mode: mode,
      lineNumbers: true,
      lineWrapping: true,
      // Let keyboard users move between the editor and the save controls.
      extraKeys: { Tab: false, "Shift-Tab": false },
      theme: "default",
    });
  }

  var modal = document.getElementById("file-modal");
  var modalTitle = document.getElementById("file-modal-title");
  var modalBody = modal ? modal.querySelector(".modal-body") : null;
  var lastFocus = null;

  var dirty = false;
  var saving = false;
  function activateTabs(card, body) {
    var tabs = body.querySelectorAll(".sd-tab");
    var panels = {
      formatted: body.querySelector(".sd-panel-formatted"),
      source: body.querySelector(".sd-panel-source"),
      edit: body.querySelector(".sd-panel-edit"),
    };
    var rendered = { formatted: false, source: false, edit: false };
    var cmInstance = null;

    function activate(tabName) {
      tabs.forEach(function (t) {
        const selected = t.dataset.tab === tabName;
        t.classList.toggle("is-active", selected);
        t.setAttribute("aria-selected", String(selected));
        t.tabIndex = selected ? 0 : -1;
      });
      Object.keys(panels).forEach(function (name) {
        var panel = panels[name];
        if (!panel) return;
        panel.hidden = name !== tabName;
        panel.classList.toggle("is-active", name === tabName);
      });

      if (!rendered[tabName]) {
        if (tabName === "formatted" && panels.formatted) {
          renderFormatted(card, panels.formatted);
        } else if (tabName === "source" && panels.source) {
          renderSource(card, panels.source.querySelector("pre"));
        } else if (tabName === "edit" && panels.edit) {
          var mount = panels.edit.querySelector(".sd-editor-mount");
          cmInstance = initEditor(card, mount);
          if (cmInstance) {
            cmInstance.getInputField().setAttribute("aria-label", "Document source");
            cmInstance.getScrollerElement().tabIndex = 0;
            cmInstance.getScrollerElement().setAttribute("role", "region");
            cmInstance.getScrollerElement().setAttribute("aria-label", "Document scroll area");
            cmInstance.on("change", () => {
              dirty = cmInstance.getValue() !== b64ToUtf8(card.dataset.rawB64);
              status.textContent = dirty ? "Unsaved changes" : "";
            });
          } else {
            status.textContent = "Editor unavailable. Reload the page to retry.";
            saveBtn.disabled = true;
          }
        }
        rendered[tabName] = true;
      }
      if (tabName === "edit" && cmInstance) {
        setTimeout(function () { cmInstance.refresh(); }, 0);
      }
    }

    tabs.forEach(function (tab, index) {
      const panel = panels[tab.dataset.tab];
      tab.id = "view-" + tab.dataset.tab;
      panel.id = tab.id + "-panel";
      tab.setAttribute("role", "tab");
      tab.setAttribute("aria-controls", panel.id);
      panel.setAttribute("role", "tabpanel");
      panel.setAttribute("aria-labelledby", tab.id);
      panel.tabIndex = 0;
      tab.addEventListener("keydown", e => {
        const next = {ArrowLeft: (index + tabs.length - 1) % tabs.length,
          ArrowRight: (index + 1) % tabs.length, Home: 0, End: tabs.length - 1}[e.key];
        if (next === undefined) return;
        e.preventDefault();
        activate(tabs[next].dataset.tab);
        tabs[next].focus();
      });
      tab.addEventListener("click", function (e) {
        e.preventDefault();
        activate(tab.dataset.tab);
      });
    });

    var initialTab = body.querySelector(".sd-tab.is-active");
    if (initialTab) activate(initialTab.dataset.tab);

    if (panels.edit) {
      var saveBtn = panels.edit.querySelector(".sd-save");
      var cancelBtn = panels.edit.querySelector(".sd-cancel");
      var status = panels.edit.querySelector(".sd-save-status");

      if (cancelBtn) {
        cancelBtn.addEventListener("click", function () {
          if (cmInstance) cmInstance.setValue(b64ToUtf8(card.dataset.rawB64 || ""));
          status.textContent = "";
          status.className = "sd-save-status";
          activate(tabs[0].dataset.tab);
          tabs[0].focus();
        });
      }

      if (saveBtn) {
        saveBtn.addEventListener("click", function () {
          if (!cmInstance) return;
          var content = cmInstance.getValue();
          var project = card.dataset.project;
          var path = card.dataset.path;
          var version = parseInt(card.dataset.version, 10);

          status.textContent = "Saving…";
          status.className = "sd-save-status";
          saving = true;
          saveBtn.disabled = cancelBtn.disabled = true;
          cmInstance.setOption("readOnly", true);

          fetch("/dashboard/api/standards/" + encodeURIComponent(project) + "/file", {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "X-CSRF-Token": csrfToken(body),
            },
            body: JSON.stringify({ path: path, content: content, expected_version: version }),
          })
            .then(function (resp) {
              return resp.json().then(function (data) {
                return { ok: resp.ok, status: resp.status, data: data };
              });
            })
            .then(function (result) {
              if (!result.ok) {
                if (result.status === 409) {
                  status.textContent =
                    "Someone else changed this file (now at version " +
                    result.data.current_version +
                    "). Reload the page to see the latest version before retrying.";
                } else {
                  status.textContent = "Save failed: " + (result.data.error || result.status);
                }
                status.className = "sd-save-status is-error";
                return;
              }
              // Update the row's dataset so Source/Formatted/Edit reflect the
              // save next time this file is opened, without a full page reload.
              card.dataset.version = String(result.data.version);
              card.dataset.rawB64 = utf8ToB64(content);
              card.dataset.bodyB64 = utf8ToB64(result.data.raw_body || "");
              dirty = false;
              status.textContent = "Saved.";
              card.dataset.health = result.data.indicator;
              const badge = card.querySelector(".badge");
              badge.className = "badge " + result.data.indicator;
              badge.textContent = {green:"Healthy",amber:"Review",red:"Action needed"}[result.data.indicator];
              const summary = card.querySelector(".doc-summary");
              if (summary) summary.textContent = result.data.summary;
              modal.dataset.saved = "yes";
              status.className = "sd-save-status is-ok";
              rendered.formatted = false;
              rendered.source = false;
              activate("edit");
            })
            .catch(function (err) {
              status.textContent = "Save failed: " + err.message;
              status.className = "sd-save-status is-error";
            })
            .finally(() => {
              saving = false;
              saveBtn.disabled = cancelBtn.disabled = false;
              cmInstance.setOption("readOnly", false);
            });
        });
      }
    }
  }

  function openModal(card, trigger) {
    var template = card.querySelector(".file-detail-template");
    if (!modal || !modalBody || !template) return;

    lastFocus = trigger || document.activeElement;
    modalBody.innerHTML = "";
    modalBody.appendChild(document.importNode(template.content, true));
    if (modalTitle) modalTitle.textContent = card.dataset.path || "";

    activateTabs(card, modalBody);

    modal.hidden = false;
    var closeBtn = modal.querySelector(".modal-close");
    if (closeBtn) closeBtn.focus();
  }

  function closeModal() {
    if (!modal || modal.hidden || saving) return;
    if (dirty && !confirm("Discard unsaved changes?")) return;
    dirty = false;
    modal.hidden = true;
    modalBody.innerHTML = "";
    if (modal.dataset.saved) {
      // Render the updated server-side scan, badges and document metadata together.
      location.reload();
      return;
    }
    const trigger = lastFocus;
    queueMicrotask(() => trigger?.focus());
    lastFocus = null;
  }

  document.querySelectorAll(".file-card[data-project] .file-summary").forEach(function (btn) {
    btn.addEventListener("click", function () {
      openModal(btn.closest(".file-card"), btn);
    });
  });

  const requestedPath = new URLSearchParams(location.search).get("file");
  if (requestedPath) {
    const file = Array.from(document.querySelectorAll(".file-card")).find(
      el => el.dataset.path === requestedPath
    );
    file?.querySelector(".file-summary")?.click();
  }

  window.addEventListener("beforeunload", e => {
    if (dirty) { e.preventDefault(); e.returnValue = ""; }
  });
  if (modal) {
    var backdrop = modal.querySelector(".modal-backdrop");
    var closeBtn = modal.querySelector(".modal-close");
    if (backdrop) backdrop.addEventListener("click", closeModal);
    if (closeBtn) closeBtn.addEventListener("click", closeModal);
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !modal.hidden) closeModal();
    });
  }
})();
