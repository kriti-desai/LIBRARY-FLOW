/* Algorithm Comparison Page & Chart.js Visualizations */

let chartServed = null;
let chartWait = null;
let chartUtil = null;
let chartFairness = null;

async function initComparisonPage() {
  try {
    const [scenariosRes, historyRes] = await Promise.all([
      apiFetch("/api/simulation/scenarios"),
      apiFetch("/api/simulation/history"),
    ]);

    const sel = document.getElementById("compScenarioSelect");
    const opts = [`<option value="">-- Generate New Scenario --</option>`];
    scenariosRes.data.scenarios.forEach((s) => {
      opts.push(`<option value="${escapeHtml(s.scenario_id)}">${escapeHtml(s.scenario_id)} · seed ${s.seed} (${s.requests.length} reqs)</option>`);
    });
    sel.innerHTML = opts.join("");

    // Load latest saved comparison automatically if available
    const latestComp = historyRes.data.history.find((h) => h.mode === "COMPARISON");
    if (latestComp) {
      renderComparison(latestComp);
    }
  } catch {
    // Ignore init errors
  }
}

function renderComparison(comp) {
  document.getElementById("compEmptyState").style.display = "none";
  document.getElementById("compResultsWrap").style.display = "block";

  const s = comp.summary || {};
  document.getElementById("winnerStrip").innerHTML = `
    <div class="winner-box">
      <div class="winner-box-label">Best Average Wait</div>
      <div class="winner-box-value">${escapeHtml(s.best_avg_wait_strategy || "—")}</div>
    </div>
    <div class="winner-box">
      <div class="winner-box-label">Lowest Max Wait</div>
      <div class="winner-box-value">${escapeHtml(s.lowest_max_wait_strategy || "—")}</div>
    </div>
    <div class="winner-box">
      <div class="winner-box-label">Most Requests Served</div>
      <div class="winner-box-value">${escapeHtml(s.most_served_strategy || "—")}</div>
    </div>
    <div class="winner-box">
      <div class="winner-box-label">Highest Fairness Index</div>
      <div class="winner-box-value">${escapeHtml(s.highest_fairness_strategy || "—")}</div>
    </div>
  `;

  const sc = comp.scenario_summary || {};
  document.getElementById("compMetaLabel").textContent =
    `Scenario ${comp.scenario_id || ""} · Seed ${comp.seed} · ${sc.num_students || 0} students · ${sc.num_books || 0} books (${sc.total_copies || 0} copies) · ${sc.num_requests || 0} requests over ${sc.duration || 0} ticks`;

  const rows = comp.comparison_table || [];
  document.getElementById("compTableBody").innerHTML = rows.map((r) => `
    <tr>
      <td><strong>${escapeHtml(r.strategy)}</strong></td>
      <td><span class="badge badge-green">${r.requests_served}</span></td>
      <td><span class="badge badge-amber">${r.requests_waiting}</span></td>
      <td><strong>${r.average_waiting_time}</strong></td>
      <td>${r.max_waiting_time}</td>
      <td><span class="badge badge-teal">${r.book_utilization_pct}%</span></td>
      <td><strong>${r.jain_fairness_index}</strong></td>
    </tr>
  `).join("");

  renderComparisonCharts(rows);
}

function renderComparisonCharts(rows) {
  if (typeof Chart === "undefined") return;
  const labels = rows.map((r) => r.strategy);

  if (chartServed) chartServed.destroy();
  chartServed = new Chart(document.getElementById("compServedChart"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Requests Served",
          data: rows.map((r) => r.requests_served),
          backgroundColor: "#0f766e",
          borderRadius: 6,
        },
        {
          label: "Requests Waiting",
          data: rows.map((r) => r.requests_waiting),
          backgroundColor: "#fbbf24",
          borderRadius: 6,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom" } },
      scales: { y: { beginAtZero: true, ticks: { precision: 0 } } },
    },
  });

  if (chartWait) chartWait.destroy();
  chartWait = new Chart(document.getElementById("compWaitChart"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Average Waiting Time",
          data: rows.map((r) => r.average_waiting_time),
          backgroundColor: "#14b8a6",
          borderRadius: 6,
        },
        {
          label: "Maximum Waiting Time",
          data: rows.map((r) => r.max_waiting_time),
          backgroundColor: "#94a3b8",
          borderRadius: 6,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { position: "bottom" } },
      scales: { y: { beginAtZero: true } },
    },
  });

  if (chartUtil) chartUtil.destroy();
  chartUtil = new Chart(document.getElementById("compUtilChart"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Book Utilization (%)",
          data: rows.map((r) => r.book_utilization_pct),
          backgroundColor: ["#0f766e", "#0d9488", "#16a34a"],
          borderRadius: 6,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { y: { beginAtZero: true, max: 100 } },
    },
  });

  if (chartFairness) chartFairness.destroy();
  chartFairness = new Chart(document.getElementById("compFairnessChart"), {
    type: "bar",
    data: {
      labels,
      datasets: [
        {
          label: "Jain Fairness Index (0–1)",
          data: rows.map((r) => r.jain_fairness_index),
          backgroundColor: ["#64748b", "#0d9488", "#16a34a"],
          borderRadius: 6,
        },
      ],
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      plugins: { legend: { display: false } },
      scales: { y: { beginAtZero: true, max: 1 } },
    },
  });
}

document.addEventListener("DOMContentLoaded", () => {
  initComparisonPage();

  document.getElementById("comparisonForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const savedId = document.getElementById("compScenarioSelect").value;
    const payload = savedId
      ? { scenario_id: savedId }
      : {
          num_students: Number(document.getElementById("compStudents").value),
          num_books: Number(document.getElementById("compBooks").value),
          copies_per_book: Number(document.getElementById("compCopies").value),
          num_requests: Number(document.getElementById("compRequests").value),
          duration: Number(document.getElementById("compDuration").value),
          seed: Number(document.getElementById("compSeed").value),
          arrival_pattern: "front_loaded",
          demand_distribution: "skewed",
        };

    setLoading("compLoading", true, "Comparing FIFO, PRIORITY & FAIRNESS...");
    const btn = document.getElementById("runComparisonBtn");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/simulation/compare", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      showToast(res.message, "success");
      renderComparison(res.data.comparison);
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      setLoading("compLoading", false);
    }
  });

  window.addEventListener("libraryDataUpdated", () => {
    document.getElementById("compResultsWrap").style.display = "none";
    document.getElementById("compEmptyState").style.display = "block";
    initComparisonPage();
  });
});
