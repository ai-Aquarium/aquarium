(function () {
  const app = document.getElementById("app");

  async function api(path, opts) {
    const res = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json" } }, opts));
    if (!res.ok) throw new Error("API error " + res.status);
    return res.json();
  }

  async function renderTasks() {
    const data = await api("/api/tasks");
    app.innerHTML =
      '<section class="card"><h2>Tasks</h2>' +
      '<form id="new-task-form"><input id="task-title" placeholder="New task title" required /> ' +
      '<button type="submit">Add Task</button></form>' +
      '<ul id="task-list">' +
      data.tasks
        .map(
          (t) =>
            '<li><a href="#/tasks/' +
            t.id +
            '">' +
            t.title +
            '</a> <span class="status-pill">' +
            t.status +
            "</span></li>"
        )
        .join("") +
      "</ul></section>";

    document.getElementById("new-task-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const input = document.getElementById("task-title");
      await api("/api/tasks", {
        method: "POST",
        body: JSON.stringify({ title: input.value, status: "open" }),
      });
      input.value = "";
      renderTasks();
    });
  }

  async function renderTaskDetail(id) {
    const task = await api("/api/tasks/" + id);
    app.innerHTML =
      '<section class="card"><h2>' +
      task.title +
      '</h2><p>Status: <strong id="detail-status">' +
      task.status +
      '</strong></p><button id="toggle-done">Mark Done</button> ' +
      '<a href="#/tasks">Back to Tasks</a></section>';

    document.getElementById("toggle-done").addEventListener("click", async () => {
      await api("/api/tasks/" + id, {
        method: "PATCH",
        body: JSON.stringify({ status: task.status === "done" ? "open" : "done" }),
      });
      renderTaskDetail(id);
    });
  }

  async function renderAnalytics() {
    const stats = await api("/api/analytics");
    app.innerHTML =
      '<section class="card"><h2>Analytics</h2>' +
      '<p>Total: <span id="stat-total">' +
      stats.total +
      '</span> | Open: <span id="stat-open">' +
      stats.open +
      '</span> | Done: <span id="stat-done">' +
      stats.done +
      "</span></p></section>";
  }

  function route() {
    const hash = window.location.hash || "#/tasks";
    if (hash.startsWith("#/tasks/")) {
      renderTaskDetail(hash.slice("#/tasks/".length));
    } else if (hash === "#/analytics") {
      renderAnalytics();
    } else {
      renderTasks();
    }
  }

  window.addEventListener("hashchange", route);
  route();
})();
