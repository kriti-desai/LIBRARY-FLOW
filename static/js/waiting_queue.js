/* Waiting Queue Page */

async function loadWaitingQueue() {
  setLoading("waitingLoading", true, "Loading waiting queue...");
  const selectedBookId = document.getElementById("waitingBookFilter").value;
  try {
    const [booksRes, queueRes] = await Promise.all([
      apiFetch("/api/books?sort_by=book_id"),
      selectedBookId
        ? apiFetch(`/api/waiting-lists/${encodeURIComponent(selectedBookId)}`)
        : apiFetch("/api/waiting-lists"),
    ]);

    populateBookFilter(booksRes.data.books, selectedBookId);

    const policy = queueRes.data.policy;
    document.getElementById("waitingPolicySelect").value = policy;
    const globalSelect = document.getElementById("globalPolicySelect");
    if (globalSelect) globalSelect.value = policy;

    const structureName = policy === "FIFO" ? "Linked FIFO Queue" : "Binary Min-Heap PriorityQueue";
    document.getElementById("waitingPolicyNote").textContent = `${policy} · ${structureName}`;

    renderWaitingTable(queueRes.data.entries, policy);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setLoading("waitingLoading", false);
  }
}

function populateBookFilter(books, selectedBookId) {
  const select = document.getElementById("waitingBookFilter");
  const options = [`<option value="">All Books with Waiting Students</option>`];
  books.forEach((b) => {
    const selected = b.book_id === selectedBookId ? "selected" : "";
    options.push(`<option value="${escapeHtml(b.book_id)}" ${selected}>${escapeHtml(b.book_id)} · ${escapeHtml(b.title)}</option>`);
  });
  select.innerHTML = options.join("");
}

function renderWaitingTable(entries, policy) {
  const wrap = document.getElementById("waitingTableWrap");
  if (!entries || entries.length === 0) {
    wrap.innerHTML = `<div class="empty-state"><strong>No students currently waiting</strong>All requested books with available copies have been allocated.</div>`;
    return;
  }

  wrap.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Position</th>
            <th>Book Title</th>
            <th>Student</th>
            <th>Department</th>
            <th>Priority</th>
            <th>Waiting Duration</th>
            <th>${policy === "FAIRNESS" ? "Effective Score" : "Enqueue Tick"}</th>
          </tr>
        </thead>
        <tbody>
          ${entries.map((e) => `
            <tr>
              <td><span class="badge badge-teal">#${e.position}</span></td>
              <td>
                <div style="font-weight:600;">${escapeHtml(e.book_title)}</div>
                <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(e.book_id)}</div>
              </td>
              <td>
                <div style="font-weight:600;">${escapeHtml(e.student_name)}</div>
                <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(e.student_id)}</div>
              </td>
              <td><span class="badge badge-neutral">${escapeHtml(e.department || "—")}</span></td>
              <td>${priorityBadge(e.base_priority)}</td>
              <td><span class="badge badge-amber">${e.wait_ticks} ticks</span></td>
              <td>
                ${policy === "FAIRNESS"
                  ? `<span class="badge badge-green">${e.effective_priority}</span>`
                  : `<span class="badge badge-neutral">Tick #${e.enqueue_tick}</span>`}
              </td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

document.addEventListener("DOMContentLoaded", () => {
  loadWaitingQueue();

  document.getElementById("waitingBookFilter").addEventListener("change", loadWaitingQueue);
  document.getElementById("refreshWaitingBtn").addEventListener("click", loadWaitingQueue);

  document.getElementById("waitingPolicySelect").addEventListener("change", async (e) => {
    try {
      const res = await apiFetch("/api/policy", {
        method: "PUT",
        body: JSON.stringify({ policy: e.target.value }),
      });
      showToast(res.message, "success");
      loadWaitingQueue();
    } catch (err) {
      showToast(err.message, "error");
    }
  });

  window.addEventListener("policyChanged", loadWaitingQueue);
  window.addEventListener("libraryDataUpdated", loadWaitingQueue);
});
