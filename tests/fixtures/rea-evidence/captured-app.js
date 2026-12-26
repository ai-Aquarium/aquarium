
const ROUTES = [
  { path: "/", name: "Issues" },
  { path: "/issues/:id", name: "IssueDetail" },
  { path: "/analytics", name: "Analytics" },
];

async function fetchProjects() {
  const res = await fetch("/api/projects");
  return res.json();
}
async function fetchIssues(status) {
  const qs = status ? "?status=" + encodeURIComponent(status) : "";
  const res = await fetch("/api/issues" + qs);
  return res.json();
}
async function createIssue(payload) {
  const res = await fetch("/api/issues", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  return res.json();
}
async function fetchIssue(id) {
  const res = await fetch("/api/issues/" + id);
  return res.json();
}
async function updateIssue(id, patch) {
  const res = await fetch("/api/issues/" + id, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(patch),
  });
  return res.json();
}
async function deleteIssue(id) {
  const res = await fetch("/api/issues/" + id, { method: "DELETE" });
  return res.json();
}
async function fetchStats() {
  const res = await fetch("/api/stats");
  return res.json();
}

function navigate(path) {
  history.pushState({}, "", path);
  render();
}

async function render() {
  const root = document.getElementById("root");
  const path = location.pathname;
  if (path === "/analytics") {
    const stats = await fetchStats();
    root.innerHTML = `
      <nav><a href="/" id="nav-issues">Issues</a> <a href="/analytics" id="nav-analytics">Analytics</a></nav>
      <main><h1>Analytics</h1><p data-testid="total">Total: ${stats.total}</p><p>Open: ${stats.open}</p></main>
    `;
  } else if (path.startsWith("/issues/")) {
    const id = path.split("/")[2];
    const issue = await fetchIssue(id);
    root.innerHTML = `
      <nav><a href="/" id="nav-issues">Issues</a> <a href="/analytics" id="nav-analytics">Analytics</a></nav>
      <main>
        <h1>${issue.title}</h1>
        <p>Status: <span id="issue-status">${issue.status}</span></p>
        <button id="close-btn">Mark Closed</button>
      </main>
    `;
    document.getElementById("close-btn").onclick = async () => {
      await updateIssue(id, { status: "closed" });
      render();
    };
  } else {
    const [projs, list] = await Promise.all([fetchProjects(), fetchIssues("")]);
    root.innerHTML = `
      <nav><a href="/" id="nav-issues">Issues</a> <a href="/analytics" id="nav-analytics">Analytics</a></nav>
      <main>
        <h1>PulseBoard Issues</h1>
        <p>Projects: ${projs.length}</p>
        <form id="new-issue-form">
          <input id="issue-title" name="title" placeholder="Issue title" />
          <button type="submit" id="create-btn">Create Issue</button>
        </form>
        <ul id="issue-list">${list.map(i => `<li><a class="issue-link" href="/issues/${i.id}">${i.title}</a> [${i.status}]</li>`).join("")}</ul>
      </main>
    `;
    document.getElementById("new-issue-form").onsubmit = async (e) => {
      e.preventDefault();
      const title = document.getElementById("issue-title").value.trim();
      if (!title) return;
      await createIssue({ project_id: 1, title, status: "open", priority: "medium" });
      render();
    };
  }
  document.querySelectorAll("a").forEach(a => {
    a.onclick = (e) => { e.preventDefault(); navigate(a.getAttribute("href")); };
  });
}

window.addEventListener("popstate", render);
window.addEventListener("DOMContentLoaded", render);
window.__ROUTES__ = ROUTES;
window.__DELETE_ISSUE__ = deleteIssue;
