/* Transaction History & LIFO Stack Undo Page */

let allTransactions = [];

async function loadTransactions() {
  setLoading("txLoading", true, "Loading transactions...");
  try {
    const res = await apiFetch("/api/transactions");
    const { transactions, undo_available, undo_stack_size, next_undo } = res.data;
    allTransactions = transactions;

    document.getElementById("undoStackBadge").textContent = `${undo_stack_size} in stack`;
    const undoBtn = document.getElementById("undoLastBtn");
    undoBtn.disabled = !undo_available;

    document.getElementById("undoPreviewText").textContent = undo_available && next_undo
      ? `Top of stack: ${next_undo.tx_id} (${next_undo.type}) — ${next_undo.details}`
      : "Undo stack is currently empty.";

    renderTransactionsTable();
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setLoading("txLoading", false);
  }
}

function renderTransactionsTable() {
  const filter = document.getElementById("txTypeFilter").value;
  const rows = filter
    ? allTransactions.filter((t) => t.type === filter)
    : allTransactions;

  document.getElementById("txCountLabel").textContent = `${rows.length} transaction(s)`;
  const wrap = document.getElementById("txTableWrap");
  if (!rows || rows.length === 0) {
    wrap.innerHTML = `<div class="empty-state"><strong>No transactions recorded</strong>Issue, waitlist, or return activity will appear here.</div>`;
    return;
  }

  wrap.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>TX ID</th>
            <th>Type</th>
            <th>Student</th>
            <th>Book</th>
            <th>Policy</th>
            <th>Tick &amp; Time</th>
            <th>Details</th>
          </tr>
        </thead>
        <tbody>
          ${rows.map((tx) => `
            <tr>
              <td><strong>${escapeHtml(tx.tx_id)}</strong></td>
              <td>${statusBadge(tx.type)}</td>
              <td>${escapeHtml(tx.student_id)}</td>
              <td>${escapeHtml(tx.book_id)}</td>
              <td><span class="badge badge-neutral">${escapeHtml(tx.policy || "—")}</span></td>
              <td>
                <div><span class="badge badge-neutral">Tick #${tx.tick}</span></div>
                <div style="font-size:11px;color:var(--text-muted);margin-top:2px;">${formatTimestamp(tx.timestamp)}</div>
              </td>
              <td>${escapeHtml(tx.details)}</td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

document.addEventListener("DOMContentLoaded", () => {
  loadTransactions();

  document.getElementById("txTypeFilter").addEventListener("change", renderTransactionsTable);
  document.getElementById("undoLastBtn").addEventListener("click", async () => {
    const confirmed = await confirmAction({
      title: "Undo Last Transaction",
      message: "Roll back the top transaction from the manual LIFO Stack? Inventory counts, active allocations, and waiting lists will be safely restored.",
      confirmLabel: "Undo Transaction",
      danger: true,
    });
    if (!confirmed) return;

    const btn = document.getElementById("undoLastBtn");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/transactions/undo", { method: "POST" });
      showToast(res.message, "success");
      loadTransactions();
    } catch (err) {
      showToast(err.message, "error");
      loadTransactions();
    }
  });

  window.addEventListener("libraryDataUpdated", loadTransactions);
});
