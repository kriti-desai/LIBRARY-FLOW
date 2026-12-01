/* Batch Simulation Page */

let lastSimulationTimeline = [];

function getSimConfigFromForm() {
  return {
    num_students: Number(document.getElementById("simStudents").value),
    num_books: Number(document.getElementById("simBooks").value),
    copies_per_book: Number(document.getElementById("simCopies").value),
    num_requests: Number(document.getElementById("simRequests").value),
    duration: Number(document.getElementById("simDuration").value),
    arrival_pattern: document.getElementById("simArrivalPattern").value,
    demand_distribution: document.getElementById("simDemandDist").value,
    min_borrow_duration: Number(document.getElementById("simMinBorrow").value),
    max_borrow_duration: Number(document.getElementById("simMaxBorrow").value),
    seed: Number(document.getElementById("simSeed").value),
  };
}

async function loadSavedScenarios() {
  try {
    const res = await apiFetch("/api/simulation/scenarios");
    const sel = document.getElementById("savedScenarioSelect");
    const options = [`<option value="">-- Run from current config --</option>`];
    res.data.scenarios.forEach((s) => {
      options.push(
        `<option value="${escapeHtml(s.scenario_id)}">${escapeHtml(s.scenario_id)} · seed ${s.seed} (${s.requests.length} reqs)</option>`
      );
    });
    sel.innerHTML = options.join("");
  } catch {
    // Ignore silently on load
  }
}

function renderSimulationResult(simRecord) {
  const result = simRecord.result || simRecord;
  const m = result.metrics;
  document.getElementById("simResultsSection").style.display = "block";

  document.getElementById("simServed").textContent = m.requests_served;
  document.getElementById("simTotalMeta").textContent = `of ${m.total_requests} requests (${result.strategy})`;
  document.getElementById("simWaiting").textContent = m.requests_waiting;
  document.getElementById("simRejectedMeta").textContent = `${m.requests_rejected} rejected`;
  document.getElementById("simAvgWait").textContent = m.average_waiting_time;
  document.getElementById("simMaxWait").textContent = m.max_waiting_time;
  document.getElementById("simUtil").textContent = `${m.book_utilization_pct}%`;
  document.getElementById("simFairness").textContent = m.fairness.jain_fairness_index;

  lastSimulationTimeline = result.timeline || [];
  document.getElementById("simTimelineSubtitle").textContent =
    `${lastSimulationTimeline.length} simulated events · Strategy: ${result.strategy}`;
  renderTimelineTable();
}

function renderTimelineTable() {
  const filter = document.getElementById("simEventFilter").value;
  const events = filter
    ? lastSimulationTimeline.filter((e) => e.event === filter)
    : lastSimulationTimeline;

  const wrap = document.getElementById("simTimelineWrap");
  if (!events || events.length === 0) {
    wrap.innerHTML = `<div class="empty-state"><strong>No timeline events</strong>Try increasing requests or changing the event filter.</div>`;
    return;
  }

  wrap.innerHTML = `
    <div class="table-wrap" style="max-height:420px;overflow-y:auto;">
      <table>
        <thead>
          <tr>
            <th>Tick</th>
            <th>Event</th>
            <th>Student</th>
            <th>Book</th>
            <th>Outcome / Reallocation</th>
          </tr>
        </thead>
        <tbody>
          ${events.map((e) => `
            <tr>
              <td><span class="badge badge-neutral">Tick ${e.tick}</span></td>
              <td>${statusBadge(e.event)}</td>
              <td><strong>${escapeHtml(e.student_id)}</strong></td>
              <td>${escapeHtml(e.book_id)}</td>
              <td>
                ${e.event === "RETURN"
                  ? (e.reallocated_to
                      ? `<span class="badge badge-green">Reallocated → ${escapeHtml(e.reallocated_to)}</span>`
                      : `<span class="badge badge-neutral">Returned to shelf</span>`)
                  : (e.event === "WAITLIST"
                      ? `<span class="badge badge-amber">Queued (P${e.priority})</span>`
                      : `<span class="badge badge-teal">Allocated (P${e.priority})</span>`)}
              </td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

document.addEventListener("DOMContentLoaded", () => {
  loadSavedScenarios();

  document.getElementById("generateScenarioBtn").addEventListener("click", async () => {
    setLoading("simLoading", true, "Generating scenario...");
    try {
      const res = await apiFetch("/api/simulation/scenarios", {
        method: "POST",
        body: JSON.stringify(getSimConfigFromForm()),
      });
      showToast(res.message, "success");
      await loadSavedScenarios();
      document.getElementById("savedScenarioSelect").value = res.data.scenario.scenario_id;
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      setLoading("simLoading", false);
    }
  });

  document.getElementById("simulationForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const policy = document.getElementById("simPolicy").value;
    const savedScenarioId = document.getElementById("savedScenarioSelect").value;
    const payload = savedScenarioId
      ? { policy, scenario_id: savedScenarioId }
      : { policy, ...getSimConfigFromForm() };

    setLoading("simLoading", true, `Running ${policy} simulation...`);
    const btn = document.getElementById("runSimulationBtn");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/simulation/run", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      showToast(res.message, "success");
      renderSimulationResult(res.data.simulation);
      loadSavedScenarios();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
      setLoading("simLoading", false);
    }
  });

  document.getElementById("simEventFilter").addEventListener("change", renderTimelineTable);

  window.addEventListener("libraryDataUpdated", () => {
    lastSimulationTimeline = [];
    document.getElementById("simResultsSection").style.display = "none";
    loadSavedScenarios();
  });
});
