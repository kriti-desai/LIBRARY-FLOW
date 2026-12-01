/* Book Requests & Returns Page */

async function loadRequestsPage() {
  setLoading("requestsLoading", true, "Loading requests...");
  const statusFilter = document.getElementById("requestStatusFilter").value;
  try {
    const [studentsRes, booksRes, reqsRes] = await Promise.all([
      apiFetch("/api/students"),
      apiFetch("/api/books?sort_by=book_id"),
      apiFetch(`/api/requests${statusFilter ? `?status=${encodeURIComponent(statusFilter)}` : ""}`),
    ]);

    populateRequestDropdowns(studentsRes.data.students, booksRes.data.books);
    renderRequestsTable(reqsRes.data.requests);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setLoading("requestsLoading", false);
  }
}

function populateRequestDropdowns(students, books) {
  const studentSel = document.getElementById("reqStudentSelect");
  const bookSel = document.getElementById("reqBookSelect");
  const returnSel = document.getElementById("returnPairSelect");

  if (students.length === 0) {
    studentSel.innerHTML = `<option value="">No registered students</option>`;
  } else {
    studentSel.innerHTML = students
      .map((s) => `<option value="${escapeHtml(s.student_id)}">${escapeHtml(s.student_id)} · ${escapeHtml(s.name)} (${s.borrowed_count}/${s.borrowing_limit}, P${s.priority})</option>`)
      .join("");
  }

  if (books.length === 0) {
    bookSel.innerHTML = `<option value="">No books in inventory</option>`;
  } else {
    bookSel.innerHTML = books
      .map((b) => `<option value="${escapeHtml(b.book_id)}">${escapeHtml(b.book_id)} · ${escapeHtml(b.title)} (${b.available_copies}/${b.total_copies} avail)</option>`)
      .join("");
  }

  const activeLoans = [];
  students.forEach((s) => {
    (s.borrowed_books || []).forEach((b) => {
      activeLoans.push({
        student_id: s.student_id,
        student_name: s.name,
        book_id: b.book_id,
        book_title: b.title,
      });
    });
  });

  if (activeLoans.length === 0) {
    returnSel.innerHTML = `<option value="">No active borrowed copies</option>`;
    document.getElementById("returnSubmitBtn").disabled = true;
  } else {
    returnSel.innerHTML = activeLoans
      .map((a) => `<option value="${escapeHtml(JSON.stringify([a.student_id, a.book_id]))}">${escapeHtml(a.student_name)} (${escapeHtml(a.student_id)}) — ${escapeHtml(a.book_title)} (${escapeHtml(a.book_id)})</option>`)
      .join("");
    document.getElementById("returnSubmitBtn").disabled = false;
  }
}

function renderRequestsTable(requests) {
  document.getElementById("requestsCountLabel").textContent = `${requests.length} request(s)`;
  const wrap = document.getElementById("requestsTableWrap");
  if (!requests || requests.length === 0) {
    wrap.innerHTML = `<div class="empty-state"><strong>No book requests found</strong>Submit a request using the form above.</div>`;
    return;
  }

  wrap.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Request ID</th>
            <th>Student</th>
            <th>Book</th>
            <th>Status</th>
            <th>Queue Pos</th>
            <th>Tick</th>
          </tr>
        </thead>
        <tbody>
          ${requests.map((r) => `
            <tr>
              <td><strong>${escapeHtml(r.request_id)}</strong></td>
              <td>
                <div style="font-weight:600;">${escapeHtml(r.student_name)}</div>
                <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(r.student_id)} · P${r.priority}</div>
              </td>
              <td>
                <div style="font-weight:600;">${escapeHtml(r.book_title)}</div>
                <div style="font-size:11px;color:var(--text-muted);">${escapeHtml(r.book_id)}</div>
              </td>
              <td>${statusBadge(r.status)}</td>
              <td>${r.waiting_position ? `<span class="badge badge-amber">#${r.waiting_position}</span>` : "—"}</td>
              <td><span class="badge badge-neutral">#${r.created_tick}</span></td>
            </tr>
          `).join("")}
        </tbody>
      </table>
    </div>
  `;
}

document.addEventListener("DOMContentLoaded", () => {
  loadRequestsPage();

  document.getElementById("requestForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const studentId = document.getElementById("reqStudentSelect").value;
    const bookId = document.getElementById("reqBookSelect").value;
    if (!studentId || !bookId) {
      showToast("Select both a student and a book.", "error");
      return;
    }
    const btn = document.getElementById("reqSubmitBtn");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/requests", {
        method: "POST",
        body: JSON.stringify({ student_id: studentId, book_id: bookId }),
      });
      showToast(res.message, "success");
      loadRequestsPage();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("returnForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const rawPair = document.getElementById("returnPairSelect").value;
    if (!rawPair) {
      showToast("No active borrowed copy selected.", "error");
      return;
    }
    let parsed;
    try {
      parsed = JSON.parse(rawPair);
    } catch {
      parsed = null;
    }
    if (
      !Array.isArray(parsed) ||
      parsed.length !== 2 ||
      typeof parsed[0] !== "string" ||
      typeof parsed[1] !== "string" ||
      !parsed[0] ||
      !parsed[1]
    ) {
      showToast("No active borrowed copy selected.", "error");
      return;
    }
    const [studentId, bookId] = parsed;
    const btn = document.getElementById("returnSubmitBtn");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/returns", {
        method: "POST",
        body: JSON.stringify({ student_id: studentId, book_id: bookId }),
      });
      showToast(res.message, "success");
      loadRequestsPage();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("requestStatusFilter").addEventListener("change", loadRequestsPage);
  window.addEventListener("libraryDataUpdated", loadRequestsPage);
  window.addEventListener("policyChanged", loadRequestsPage);
});
