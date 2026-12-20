# Dev Playbook dashboard review

[Feature #887](https://tracker.igrid.in/issues/887) · [Research and design decisions](https://tracker.igrid.in/projects/dev-agent-playbook/wiki/Dashboard_redesign)

These Chrome captures use disposable local projects and simulated activity. Counts vary slightly as the reporting window moves.

## Studio

The dashboard opens on a project. An empty installation uses a read-only example from the bundled Python template. Choose a group to browse its files, or use **List** to filter by file name and description.

[![A project map connecting a central playbook to six document groups and the task planner](studio-map.png)](studio-map.png)

### From a task to a workflow

1. Type `Fix a crash in Python boundary validation` in the example project and choose **Plan task**. The server matches the phrase “crash” and includes the Python standards and boundary validation pattern.
2. Check a step and open a reference. Return to the workflow to see that the step is still checked. Refreshing or leaving the page clears this temporary progress.
3. Select **Show on map** to see where the sources came from. **Copy task brief** copies the task and the paths for your editor.
4. Try `Assess release readiness`. When the workflow matcher declines to choose, you can select one yourself. No project code or verification scripts run.

| Workflow and checklist | Sources on the map |
|---|---|
| [![The bug-fix workflow with one step checked](studio-task.png)](studio-task.png) | [![Highlighted groups with the number of references in the plan](studio-sources.png)](studio-sources.png) |

[Dark theme](studio-dark.png) · [Phone layout](studio-phone.png)

## Earlier designs

The following captures preserve the first comparison for review. Analytics now live under **Insights → Overview**.

### Finding the next task

The previous dashboard hid setup and standards behind collapsed sections. The redesign keeps both visible and groups the call count with its trend. Recent editors are labeled by their initialization window.

| Previous dashboard | New overview |
|---|---|
| [![Dashboard before the redesign](before.png)](before.png) | [![Overview with the project count and usage chart](overview.png)](overview.png) |

### First visit and everyday use

On an empty server, the overview guides the user through creating a project and connecting an editor. Once calls arrive, the same page shows traffic. Open the data table under a chart to read exact values.

| First visit | Dark theme |
|---|---|
| [![Workspace setup and first three steps](first-run.png)](first-run.png) | [![Overview in dark mode](dark.png)](dark.png) |

### Reviewing standards

Press Ctrl+K or Command+K, type a project name, then press Enter. Filter files by path or health. Open a document to switch between formatted text and source. Administrators can edit it in the same dialog.

[![Files grouped by directory with filters and health labels](files.png)](files.png)

### On a phone

| Overview | Document reader |
|---|---|
| [![Mobile dashboard with stacked metrics](mobile.png)](mobile.png) | [![Formatted document on a narrow screen](reader.png)](reader.png) |
