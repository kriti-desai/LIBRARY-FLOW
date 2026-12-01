/* Student Management Page */

async function loadStudents() {
  setLoading("studentsLoading", true, "Loading students...");
  try {
    const res = await apiFetch("/api/students");
    renderStudentsTable(res.data.students);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setLoading("studentsLoading", false);
  }
}

async function searchStudents() {
  const q = document.getElementById("studentSearchInput").value.trim();
  const dept = document.getElementById("studentDeptFilter").value.trim();
  if (!q && !dept) return loadStudents();

  setLoading("studentsLoading", true, "Running Linear Search...");
  try {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (dept) params.set("department", dept);
    const res = await apiFetch(`/api/students/search?${params.toString()}`);
    renderStudentsTable(res.data.students, "Filtered via Linear Search");
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setLoading("studentsLoading", false);
  }
}

function renderStudentsTable(students, note = "") {
  document.getElementById("studentsCountLabel").textContent =
    `${students.length} student(s) ${note ? `· ${note}` : ""}`;

  const wrap = document.getElementById("studentsTableWrap");
  if (!students || students.length === 0) {
    wrap.innerHTML = `<div class="empty-state"><strong>No students found</strong>Register a student above or adjust your search filter.</div>`;
    return;
  }

  wrap.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Student ID</th>
            <th>Name</th>
            <th>Department</th>
            <th>Priority</th>
            <th>Borrowing Quota</th>
            <th>Currently Borrowed Books</th>
          </tr>
        </thead>
        <tbody>
          ${students.map((s) => {
            const atLimit = s.borrowed_count >= s.borrowing_limit;
            const borrowedHtml = s.borrowed_books.length > 0
              ? `<div class="chip-list">${s.borrowed_books.map((b) => `
                  <span class="badge badge-teal">${escapeHtml(b.book_id)} · ${escapeHtml(b.title)}</span>
                `).join("")}</div>`
              : `<span style="color:var(--text-muted);font-size:12px;">None</span>`;

            return `
              <tr>
                <td><strong>${escapeHtml(s.student_id)}</strong></td>
                <td style="font-weight:600;">${escapeHtml(s.name)}</td>
                <td><span class="badge badge-neutral">${escapeHtml(s.department)}</span></td>
                <td>${priorityBadge(s.priority)}</td>
                <td>
                  <span class="badge ${atLimit ? "badge-amber" : "badge-green"}">
                    ${s.borrowed_count} / ${s.borrowing_limit}
                  </span>
                </td>
                <td>${borrowedHtml}</td>
              </tr>
            `;
          }).join("")}
        </tbody>
      </table>
    </div>
  `;
}

document.addEventListener("DOMContentLoaded", () => {
  loadStudents();

  document.getElementById("studentForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const studentId = document.getElementById("studentIdInput").value.trim();
    const name = document.getElementById("studentNameInput").value.trim();
    const department = document.getElementById("studentDeptInput").value.trim();
    const borrowingLimit = Number(document.getElementById("studentLimitInput").value);
    const priority = Number(document.getElementById("studentPriorityInput").value);

    if (!studentId || !name || !department) {
      showToast("Student ID, name, and department are required.", "error");
      return;
    }

    const btn = document.getElementById("studentSubmitBtn");
    btn.disabled = true;
    try {
      const res = await apiFetch("/api/students", {
        method: "POST",
        body: JSON.stringify({
          student_id: studentId,
          name,
          department,
          borrowing_limit: borrowingLimit,
          priority,
        }),
      });
      showToast(res.message, "success");
      document.getElementById("studentForm").reset();
      document.getElementById("studentLimitInput").value = 3;
      document.getElementById("studentPriorityInput").value = "3";
      loadStudents();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      btn.disabled = false;
    }
  });

  document.getElementById("studentSearchBtn").addEventListener("click", searchStudents);
  document.getElementById("studentSearchInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      searchStudents();
    }
  });
  document.getElementById("studentClearSearchBtn").addEventListener("click", () => {
    document.getElementById("studentSearchInput").value = "";
    document.getElementById("studentDeptFilter").value = "";
    loadStudents();
  });
  window.addEventListener("libraryDataUpdated", loadStudents);
});
