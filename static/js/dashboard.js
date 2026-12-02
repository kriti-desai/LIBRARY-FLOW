/* Dashboard Analytics & Charts */

let demandChartInstance = null;
let allocationChartInstance = null;

async function loadDashboard() {
  setLoading("dashboardLoading", true, "Refreshing analytics...");
  try {
    const res = await apiFetch("/api/dashboard");
    const { summary, most_requested_books, high_demand_books, allocation_distribution, recent_transactions } = res.data;

    document.getElementById("kpiTotalBooks").textContent = summary.total_books;
    document.getElementById("kpiTotalCopies").textContent = summary.total_copies;
    document.getElementById("kpiAvailableCopies").textContent = summary.available_copies;
    document.getElementById("kpiIssuedCopies").textContent = summary.issued_copies;
    document.getElementById("kpiStudents").textContent = summary.registered_students;
    document.getElementById("kpiWaiting").textContent = summary.waiting_students;
    document.getElementById("kpiAvgWaitMeta").textContent = `Avg wait: ${summary.average_waiting_ticks} ticks`;
    document.getElementById("kpiTotalReqsBadge").textContent = `${summary.total_requests} requests`;
    document.getElementById("kpiServedBadge").textContent = `${summary.requests_served} served`;

    renderDemandChart(most_requested_books);
    renderAllocationChart(allocation_distribution.by_status);
    renderHighDemandTable(high_demand_books);
    renderRecentTransactions(recent_transactions);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setLoading("dashboardLoading", false);
  }
}

function renderDemandChart(books) {
  const canvas = document.getElementById("demandChart");
  const emptyEl = document.getElementById("demandChartEmpty");
  if (!books || books.length === 0 || books.every((b) => b.request_count === 0)) {
    canvas.style.display = "none";
    emptyEl.style.display = "block";
    if (demandChartInstance) {
      demandChartInstance.destroy();
      demandChartInstance = null;
    }
    return;
  }
  canvas.style.display = "block";
  emptyEl.style.display = "none";

  const labels = books.map((b) => b.title.length > 22 ? `${b.title.slice(0, 20)}…` : b.title);
  const requestsData = books.map((b) => b.request_count);
  const availableData = books.map((b) => b.available_copies);

  if (demandChartInstance) demandChartInstance.destroy();
  if (typeof Chart === "undefined") return;

  demandChartInstance = new Chart(canvas, {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Total Requests",
          data: requestsData,
          backgroundColor: "#0f766e",
          hoverBackgroundColor: "#06b6d4",
          borderRadius: 8,
        },
        {
          label: "Available Copies",
          data: availableData,
          backgroundColor: "#38bdf8",
          hoverBackgroundColor: "#0284c7",
          borderRadius: 8,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom" } },
      scales: {
        y: { beginAtZero: true, ticks: { precision: 0 }, grid: { color: "rgba(148,163,184,0.16)" } },
        x: { grid: { display: false } },
      },
    },
  });
}

function renderAllocationChart(byStatus) {
  const canvas = document.getElementById("allocationChart");
  const emptyEl = document.getElementById("allocationChartEmpty");
  const total = (byStatus.allocated || 0) + (byStatus.waiting || 0) + (byStatus.returned || 0);

  if (total === 0) {
    canvas.style.display = "none";
    emptyEl.style.display = "block";
    if (allocationChartInstance) {
      allocationChartInstance.destroy();
      allocationChartInstance = null;
    }
    return;
  }
  canvas.style.display = "block";
  emptyEl.style.display = "none";

  if (allocationChartInstance) allocationChartInstance.destroy();
  if (typeof Chart === "undefined") return;

  allocationChartInstance = new Chart(canvas, {
    type: "doughnut",
    data: {
      labels: ["Active Allocated", "Currently Waiting", "Returned"],
      datasets: [
        {
          data: [byStatus.allocated, byStatus.waiting, byStatus.returned],
          backgroundColor: ["#06b6d4", "#1e3a8a", "#2dd4bf"],
          borderWidth: 3,
          borderColor: "#ffffff",
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      cutout: "64%",
      plugins: { legend: { position: "bottom" } },
    },
  });
}

function renderHighDemandTable(books) {
  const wrap = document.getElementById("highDemandWrap");
  if (!books || books.length === 0) {
    wrap.innerHTML = `<div class="empty-state"><strong>No high-demand bottlenecks</strong>All books currently have healthy copy availability relative to demand.</div>`;
    return;
  }
  wrap.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Book</th>
            <th>Available / Total</th>
            <th>Requests</th>
          </tr>
        </thead>
        <tbody>
          ${books.map((b) => `
            <tr>
              <td>
                <strong>${escapeHtml(b.title)}</strong>
                <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(b.book_id)} · ${escapeHtml(b.category)}</div>
              </td>
              <td>
                <span class="badge ${b.available_copies === 0 ? "badge-red" : "badge-amber"}">
                  ${b.available_copies} / ${b.total_copies}
                </span>
              </td>
              <td><strong>${b.request_count}</strong></td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

function renderRecentTransactions(transactions) {
  const wrap = document.getElementById("recentTxWrap");
  if (!transactions || transactions.length === 0) {
    wrap.innerHTML = `<div class="empty-state"><strong>No transactions recorded</strong>Issue, waitlist, or return activity will appear here.</div>`;
    return;
  }
  wrap.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Type</th>
            <th>Details</th>
            <th>Tick</th>
          </tr>
        </thead>
        <tbody>
          ${transactions.map((tx) => `
            <tr>
              <td>${statusBadge(tx.type)}</td>
              <td>
                <div>${escapeHtml(tx.details)}</div>
                <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(tx.tx_id)} · ${formatTimestamp(tx.timestamp)}</div>
              </td>
              <td><span class="badge badge-neutral">#${tx.tick}</span></td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

document.addEventListener("DOMContentLoaded", () => {
  loadDashboard();
  document.getElementById("refreshDashboardBtn").addEventListener("click", loadDashboard);
  window.addEventListener("libraryDataUpdated", loadDashboard);
  window.addEventListener("policyChanged", loadDashboard);
});
