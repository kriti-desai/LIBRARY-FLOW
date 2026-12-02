/* Book Inventory Page */

let editingBookId = null;
const booksById = new Map();

async function loadBooks() {
  setLoading("booksLoading", true, "Loading inventory...");
  const sortBy = document.getElementById("bookSortBy").value;
  const reverse = document.getElementById("bookSortDir").value;
  const algorithm = document.getElementById("bookSortAlgo").value;

  try {
    const res = await apiFetch(
      `/api/books?sort_by=${encodeURIComponent(sortBy)}&reverse=${reverse}&algorithm=${encodeURIComponent(algorithm)}`
    );
    renderBooksTable(res.data.books, `Sorted via ${algorithm === "bubble" ? "Bubble Sort" : "Merge Sort"}`);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setLoading("booksLoading", false);
  }
}

async function searchBooks() {
  const q = document.getElementById("bookSearchInput").value.trim();
  const mode = document.getElementById("bookSearchMode").value;
  if (!q) {
    return loadBooks();
  }
  setLoading("booksLoading", true, "Searching...");
  try {
    const res = await apiFetch(`/api/books/search?q=${encodeURIComponent(q)}&mode=${encodeURIComponent(mode)}`);
    const label = mode === "binary" ? "Exact lookup via Binary Search" : "Keyword search";
    renderBooksTable(res.data.books, label);
  } catch (err) {
    showToast(err.message, "error");
  } finally {
    setLoading("booksLoading", false);
  }
}

function renderBooksTable(books, metaNote = "") {
  const countEl = document.getElementById("booksCountLabel");
  countEl.textContent = `${books.length} book(s) ${metaNote ? `· ${metaNote}` : ""}`;

  booksById.clear();
  if (Array.isArray(books)) {
    books.forEach((b) => booksById.set(String(b.book_id), b));
  }

  const wrap = document.getElementById("booksTableWrap");
  if (!books || books.length === 0) {
    wrap.innerHTML = `<div class="empty-state"><strong>No books found</strong>Add a new book above or adjust your search query.</div>`;
    return;
  }

  wrap.innerHTML = `
    <div class="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Book ID</th>
            <th>Title &amp; Author</th>
            <th>Category</th>
            <th>Total</th>
            <th>Available</th>
            <th>Demand</th>
            <th>Status</th>
            <th style="text-align:right;">Actions</th>
          </tr>
        </thead>
        <tbody>
          ${books.map((b) => {
            let statusHtml = `<span class="badge badge-green">Available</span>`;
            if (b.available_copies === 0) {
              statusHtml = `<span class="badge badge-red">Exhausted</span>`;
            } else if (b.available_copies === 1 && b.total_copies > 1) {
              statusHtml = `<span class="badge badge-amber">Low Stock</span>`;
            }
            return `
              <tr>
                <td><strong>${escapeHtml(b.book_id)}</strong></td>
                <td>
                  <div style="font-weight:600;">${escapeHtml(b.title)}</div>
                  <div style="font-size:12px;color:var(--text-muted);">${escapeHtml(b.author)}</div>
                  ${
                    (b.tags || []).length
                      ? `<div class="chip-list" style="margin-top:4px;">${b.tags
                          .slice(0, 3)
                          .map((t) => `<span class="tag-chip">#${escapeHtml(t)}</span>`)
                          .join("")}</div>`
                      : ""
                  }
                </td>
                <td>
                  <span class="badge badge-neutral">${escapeHtml(b.category)}</span>
                  ${b.difficulty ? `<span class="badge badge-blue" style="margin-left:4px;">${escapeHtml(b.difficulty)}</span>` : ""}
                </td>
                <td>${b.total_copies}</td>
                <td><strong>${b.available_copies}</strong></td>
                <td><span class="badge badge-teal">${b.request_count} reqs</span></td>
                <td>${statusHtml}</td>
                <td style="text-align:right;white-space:nowrap;">
                  <button class="btn btn-secondary btn-sm js-edit-book" type="button" data-book-id="${escapeHtml(b.book_id)}">Edit</button>
                  <button class="btn btn-danger btn-sm js-delete-book" type="button" data-book-id="${escapeHtml(b.book_id)}">Delete</button>
                </td>
              </tr>
            `;
          }).join("")}
        </tbody>
      </table>
    </div>
  `;
}

function startEditBook(book) {
  editingBookId = book.book_id;
  document.getElementById("bookFormHeading").textContent = `Edit Book · ${book.book_id}`;
  document.getElementById("bookIdInput").value = book.book_id;
  document.getElementById("bookIdInput").disabled = true;
  document.getElementById("bookTitleInput").value = book.title;
  document.getElementById("bookAuthorInput").value = book.author;
  document.getElementById("bookCategoryInput").value = book.category;
  document.getElementById("bookCopiesInput").value = book.total_copies;
  const diffEl = document.getElementById("bookDifficultyInput");
  if (diffEl) diffEl.value = book.difficulty || "";
  const yearEl = document.getElementById("bookYearInput");
  if (yearEl) yearEl.value = book.published_year || "";
  const tagsEl = document.getElementById("bookTagsInput");
  if (tagsEl) tagsEl.value = Array.isArray(book.tags) ? book.tags.join(", ") : "";
  const descEl = document.getElementById("bookDescriptionInput");
  if (descEl) descEl.value = book.description || "";
  document.getElementById("bookSubmitBtn").textContent = "Save Changes";
  document.getElementById("cancelEditBtn").style.display = "inline-flex";
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function resetBookForm() {
  editingBookId = null;
  document.getElementById("bookFormHeading").textContent = "Add New Book";
  document.getElementById("bookForm").reset();
  document.getElementById("bookIdInput").disabled = false;
  document.getElementById("bookCopiesInput").value = 2;
  document.getElementById("bookSubmitBtn").textContent = "Add Book";
  document.getElementById("cancelEditBtn").style.display = "none";
}

async function deleteBook(bookId) {
  const confirmed = await confirmAction({
    title: `Delete Book ${bookId}`,
    message: `Are you sure you want to remove book "${bookId}" from the Singly Linked List and Hash Table?`,
    confirmLabel: "Delete Book",
    danger: true,
  });
  if (!confirmed) return;

  try {
    const res = await apiFetch(`/api/books/${encodeURIComponent(bookId)}`, { method: "DELETE" });
    showToast(res.message, "success");
    if (editingBookId === bookId) resetBookForm();
    loadBooks();
  } catch (err) {
    showToast(err.message, "error");
  }
}

document.addEventListener("DOMContentLoaded", () => {
  loadBooks();

  document.getElementById("booksTableWrap").addEventListener("click", (e) => {
    const editBtn = e.target.closest(".js-edit-book");
    if (editBtn) {
      const bookId = editBtn.getAttribute("data-book-id");
      const book = bookId !== null ? booksById.get(bookId) : null;
      if (book) startEditBook(book);
      return;
    }

    const deleteBtn = e.target.closest(".js-delete-book");
    if (deleteBtn) {
      const bookId = deleteBtn.getAttribute("data-book-id");
      if (bookId !== null) deleteBook(bookId);
    }
  });

  document.getElementById("bookForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const bookId = document.getElementById("bookIdInput").value.trim();
    const title = document.getElementById("bookTitleInput").value.trim();
    const author = document.getElementById("bookAuthorInput").value.trim();
    const category = document.getElementById("bookCategoryInput").value.trim();
    const totalCopies = Number(document.getElementById("bookCopiesInput").value);
    const difficulty = (document.getElementById("bookDifficultyInput")?.value || "").trim() || null;
    const rawYear = (document.getElementById("bookYearInput")?.value || "").trim();
    const publishedYear = rawYear ? Number(rawYear) : null;
    const tags = (document.getElementById("bookTagsInput")?.value || "")
      .split(",")
      .map((t) => t.trim())
      .filter(Boolean);
    const description = (document.getElementById("bookDescriptionInput")?.value || "").trim();

    if (!title || !author || !category || (!editingBookId && !bookId)) {
      showToast("Please complete all required book fields.", "error");
      return;
    }
    if (!Number.isInteger(totalCopies) || totalCopies < 1) {
      showToast("Total copies must be an integer >= 1.", "error");
      return;
    }
    if (rawYear && !Number.isInteger(publishedYear)) {
      showToast("Published year must be a valid integer year.", "error");
      return;
    }

    const submitBtn = document.getElementById("bookSubmitBtn");
    submitBtn.disabled = true;
    try {
      if (editingBookId) {
        const res = await apiFetch(`/api/books/${encodeURIComponent(editingBookId)}`, {
          method: "PUT",
          body: JSON.stringify({
            title,
            author,
            category,
            total_copies: totalCopies,
            difficulty,
            published_year: publishedYear,
            tags,
            description,
          }),
        });
        showToast(res.message, "success");
      } else {
        const res = await apiFetch("/api/books", {
          method: "POST",
          body: JSON.stringify({
            book_id: bookId,
            title,
            author,
            category,
            total_copies: totalCopies,
            difficulty,
            published_year: publishedYear,
            tags,
            description,
          }),
        });
        showToast(res.message, "success");
      }
      resetBookForm();
      loadBooks();
    } catch (err) {
      showToast(err.message, "error");
    } finally {
      submitBtn.disabled = false;
    }
  });

  document.getElementById("cancelEditBtn").addEventListener("click", resetBookForm);
  document.getElementById("bookSearchBtn").addEventListener("click", searchBooks);
  document.getElementById("bookSearchInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      searchBooks();
    }
  });
  document.getElementById("bookClearSearchBtn").addEventListener("click", () => {
    document.getElementById("bookSearchInput").value = "";
    loadBooks();
  });

  ["bookSortBy", "bookSortDir", "bookSortAlgo"].forEach((id) => {
    document.getElementById(id).addEventListener("change", loadBooks);
  });
  window.addEventListener("libraryDataUpdated", loadBooks);
});
