/* Shared Smart Discovery UI Components, Cards, Ratings & Similar Books Modal */

const _discoveryBookCache = new Map();
let _modalOnChangeCallback = null;
let _activeModalBookId = null;

function cacheDiscoveryBook(book) {
  if (book && book.book_id) {
    const prev = _discoveryBookCache.get(book.book_id) || {};
    _discoveryBookCache.set(book.book_id, { ...prev, ...book });
  }
}

function getCachedDiscoveryBook(bookId) {
  return _discoveryBookCache.get(bookId) || null;
}

function setDiscoveryOnChange(fn) {
  _modalOnChangeCallback = typeof fn === "function" ? fn : null;
}

function availabilityBadgeHtml(book) {
  const avail = Number(book?.available_copies ?? 0);
  const total = Number(book?.total_copies ?? 0);
  if (avail <= 0) {
    return `<span class="badge badge-red">Unavailable (0/${total})</span>`;
  }
  if (avail === 1 && total > 1) {
    return `<span class="badge badge-amber">Low Stock (1/${total})</span>`;
  }
  return `<span class="badge badge-green">Available (${avail}/${total})</span>`;
}

function difficultyBadgeHtml(difficulty, effectiveDifficulty = null, source = null) {
  const level = effectiveDifficulty || difficulty || "Unspecified";
  let cls = "badge-neutral";
  if (level === "Beginner") cls = "badge-green";
  else if (level === "Intermediate") cls = "badge-blue";
  else if (level === "Advanced") cls = "badge-amber";
  else if (level === "Expert") cls = "badge-red";

  const titleAttr =
    source === "conservative_clue"
      ? ' title="Grouped using conservative title/tag/description cues"'
      : source === "unspecified"
        ? ' title="Difficulty metadata is not specified for this title"'
        : "";
  const suffix = source === "conservative_clue" ? " · Clue" : "";
  return `<span class="badge ${cls}"${titleAttr}>${escapeHtml(level)}${escapeHtml(suffix)}</span>`;
}

function readingStatusBadgeHtml(status, isWaitlisted = false) {
  let html = `<span class="badge badge-neutral">Not Started</span>`;
  if (status === "CURRENTLY_BORROWED" || status === "BORROWED") {
    html = `<span class="badge badge-blue">Currently Borrowed</span>`;
  } else if (status === "COMPLETED_RETURNED" || status === "RETURNED") {
    html = `<span class="badge badge-teal">Completed / Returned</span>`;
  } else if (status === "WAITLISTED") {
    html = `<span class="badge badge-amber">Waitlisted</span>`;
  }
  if (isWaitlisted && status !== "WAITLISTED") {
    html += ` <span class="badge badge-amber">Waitlisted</span>`;
  }
  return html;
}

function ratingSummaryHtml(avgRating, ratingCount, myRating = null) {
  const cnt = Number(ratingCount || 0);
  let text = `<span class="discovery-rating-text">No ratings yet</span>`;
  if (cnt > 0 && avgRating !== null && avgRating !== undefined) {
    text = `<span class="discovery-rating-text"><strong>${Number(avgRating).toFixed(1)}</strong>/5 (${cnt})</span>`;
  }
  if (myRating !== null && myRating !== undefined) {
    text += ` <span class="badge badge-teal">Your rating: ${Number(myRating)}★</span>`;
  }
  return text;
}

function renderDiscoveryBookCard(book, options = {}) {
  cacheDiscoveryBook(book);
  const {
    showScore = false,
    showReasons = true,
    showReadingStatus = false,
    showPublishedYear = false,
    showFavoriteBtn = true,
    stepNumber = null,
    removeFavoriteMode = false,
  } = options;

  const bid = String(book.book_id || "");
  const isFav = Boolean(book.is_favorite || removeFavoriteMode);
  const reasons = Array.isArray(book.reasons) ? book.reasons : [];
  const tags = Array.isArray(book.tags) ? book.tags : [];
  const desc = (book.description || "").trim();

  const scoreHtml =
    showScore && typeof book.score === "number"
      ? `<span class="badge badge-teal" title="Backend relevance score">Score ${book.score.toFixed(2)}</span>`
      : "";

  const stepHtml =
    stepNumber !== null && stepNumber !== undefined
      ? `<span class="badge badge-teal">Step #${Number(stepNumber)}</span>`
      : "";

  const yearHtml =
    showPublishedYear && book.published_year
      ? `<span class="badge badge-neutral">Published ${escapeHtml(book.published_year)}</span>`
      : "";

  const favBtnLabel = removeFavoriteMode
    ? "Remove Favorite"
    : isFav
      ? "Favorited ★"
      : "Add Favorite ☆";

  const favBtnClass = removeFavoriteMode
    ? "btn-danger"
    : isFav
      ? "btn-primary"
      : "btn-secondary";

  return `
    <article class="book-card" data-book-id="${escapeHtml(bid)}">
      <div class="book-card-top">
        <div class="book-card-badges">
          ${stepHtml}
          <span class="badge badge-neutral">${escapeHtml(book.category || "General")}</span>
          ${difficultyBadgeHtml(book.difficulty, book.effective_difficulty, book.difficulty_source)}
          ${yearHtml}
        </div>
        ${scoreHtml}
      </div>

      <h3 class="book-card-title">${escapeHtml(book.title)}</h3>
      <div class="book-card-meta">
        <span>by ${escapeHtml(book.author)}</span>
        <span>·</span>
        <code>${escapeHtml(bid)}</code>
      </div>

      ${desc ? `<p class="book-card-desc">${escapeHtml(desc)}</p>` : ""}

      ${
        tags.length
          ? `<div class="chip-list" style="margin-top:8px;">${tags
              .slice(0, 5)
              .map((t) => `<span class="tag-chip">#${escapeHtml(t)}</span>`)
              .join("")}</div>`
          : ""
      }

      ${
        showReasons && reasons.length
          ? `<ul class="reason-list">${reasons
              .map((r) => `<li>${escapeHtml(r)}</li>`)
              .join("")}</ul>`
          : ""
      }

      <div class="book-card-status-row">
        ${availabilityBadgeHtml(book)}
        ${showReadingStatus ? readingStatusBadgeHtml(book.reading_status, book.is_waitlisted) : ""}
      </div>

      <div class="book-card-rating-row">
        ${ratingSummaryHtml(book.average_rating, book.rating_count, book.my_rating)}
      </div>

      <div class="book-card-actions">
        <button type="button" class="btn btn-secondary btn-sm js-book-details" data-book-id="${escapeHtml(bid)}">
          Details &amp; Similar
        </button>
        ${
          showFavoriteBtn
            ? `<button type="button" class="btn ${favBtnClass} btn-sm js-toggle-favorite" data-book-id="${escapeHtml(bid)}" data-is-fav="${isFav ? "true" : "false"}" data-remove-confirm="${removeFavoriteMode ? "true" : "false"}">${favBtnLabel}</button>`
            : ""
        }
      </div>
    </article>
  `;
}

function ensureBookDetailModalElement() {
  let backdrop = document.getElementById("bookDetailModal");
  if (backdrop) return backdrop;

  backdrop = document.createElement("div");
  backdrop.id = "bookDetailModal";
  backdrop.className = "modal-backdrop";
  backdrop.setAttribute("role", "dialog");
  backdrop.setAttribute("aria-modal", "true");
  backdrop.setAttribute("aria-labelledby", "bookDetailModalTitle");
  backdrop.innerHTML = `
    <div class="modal-card modal-card-wide">
      <div class="modal-header">
        <div>
          <h3 id="bookDetailModalTitle" class="card-title">Book Details</h3>
          <div id="bookDetailModalSubtitle" class="card-subtitle"></div>
        </div>
        <button id="bookDetailCloseBtn" type="button" class="btn btn-secondary btn-sm" aria-label="Close details">Close</button>
      </div>
      <div class="modal-body modal-body-scroll" id="bookDetailModalBody"></div>
    </div>
  `;
  document.body.appendChild(backdrop);

  backdrop.addEventListener("click", (e) => {
    if (e.target === backdrop) {
      closeBookDetailModal();
    }
  });
  document.getElementById("bookDetailCloseBtn").addEventListener("click", closeBookDetailModal);
  return backdrop;
}

function closeBookDetailModal() {
  const backdrop = document.getElementById("bookDetailModal");
  if (backdrop) backdrop.classList.remove("open");
  _activeModalBookId = null;
}

async function toggleFavoriteForBook(bookId, isCurrentlyFav, confirmRemoval = false) {
  if (isCurrentlyFav && confirmRemoval) {
    const ok = await confirmAction({
      title: "Remove Favorite",
      message: `Remove "${bookId}" from your personal favorites?`,
      confirmLabel: "Remove",
      danger: true,
    });
    if (!ok) return null;
  }

  try {
    let res;
    if (isCurrentlyFav) {
      res = await apiFetch(`/api/student/favorites/${encodeURIComponent(bookId)}`, {
        method: "DELETE",
      });
    } else {
      res = await apiFetch("/api/student/favorites", {
        method: "POST",
        body: JSON.stringify({ book_id: bookId }),
      });
    }
    const cached = getCachedDiscoveryBook(bookId);
    if (cached) {
      cacheDiscoveryBook({ ...cached, is_favorite: !isCurrentlyFav });
    }
    showToast(res.message || "Favorites updated.", "success");
    if (_modalOnChangeCallback) {
      await _modalOnChangeCallback();
    }
    if (_activeModalBookId === bookId) {
      await openBookDetailModal(bookId);
    }
    return !isCurrentlyFav;
  } catch (err) {
    showToast(err.message, "error");
    return null;
  }
}

async function submitBookRating(bookId, rating) {
  try {
    const res = await apiFetch("/api/student/ratings", {
      method: "POST",
      body: JSON.stringify({ book_id: bookId, rating: Number(rating) }),
    });
    const summary = res.data?.summary || {};
    const cached = getCachedDiscoveryBook(bookId);
    if (cached) {
      cacheDiscoveryBook({
        ...cached,
        average_rating: summary.average_rating,
        rating_count: summary.rating_count,
        my_rating: Number(rating),
      });
    }
    showToast(res.message || "Rating saved.", "success");
    if (_modalOnChangeCallback) {
      await _modalOnChangeCallback();
    }
    if (_activeModalBookId === bookId) {
      await openBookDetailModal(bookId);
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function removeBookRating(bookId) {
  const ok = await confirmAction({
    title: "Remove Your Rating",
    message: `Remove your star rating for book "${bookId}"?`,
    confirmLabel: "Remove Rating",
    danger: true,
  });
  if (!ok) return;

  try {
    const res = await apiFetch(`/api/student/ratings/${encodeURIComponent(bookId)}`, {
      method: "DELETE",
    });
    const summary = res.data?.summary || {};
    const cached = getCachedDiscoveryBook(bookId);
    if (cached) {
      cacheDiscoveryBook({
        ...cached,
        average_rating: summary.average_rating,
        rating_count: summary.rating_count,
        my_rating: null,
      });
    }
    showToast(res.message || "Rating removed.", "success");
    if (_modalOnChangeCallback) {
      await _modalOnChangeCallback();
    }
    if (_activeModalBookId === bookId) {
      await openBookDetailModal(bookId);
    }
  } catch (err) {
    showToast(err.message, "error");
  }
}

async function openBookDetailModal(bookId) {
  const backdrop = ensureBookDetailModalElement();
  const bodyEl = document.getElementById("bookDetailModalBody");
  const titleEl = document.getElementById("bookDetailModalTitle");
  const subEl = document.getElementById("bookDetailModalSubtitle");

  _activeModalBookId = bookId;
  titleEl.textContent = `Loading ${bookId}...`;
  subEl.textContent = "";
  bodyEl.innerHTML = `<span class="loading-banner"><span class="spinner"></span>Loading book details and similar recommendations...</span>`;
  backdrop.classList.add("open");

  try {
    const [simRes, rateRes, favRes] = await Promise.all([
      apiFetch(`/api/books/${encodeURIComponent(bookId)}/similar?limit=6`),
      apiFetch(`/api/books/${encodeURIComponent(bookId)}/rating`),
      apiFetch("/api/student/favorites"),
    ]);

    const source = simRes.data.source_book;
    const similar = simRes.data.similar_books || [];
    const ratingInfo = rateRes.data.rating || { average_rating: null, rating_count: 0, my_rating: null };
    const favIds = new Set(favRes.data.favorite_book_ids || []);
    const isFav = favIds.has(source.book_id);

    cacheDiscoveryBook({
      ...source,
      average_rating: ratingInfo.average_rating,
      rating_count: ratingInfo.rating_count,
      my_rating: ratingInfo.my_rating,
      is_favorite: isFav,
    });

    titleEl.textContent = source.title;
    subEl.textContent = `${source.author} · ${source.book_id}`;

    const tagsHtml = (source.tags || []).length
      ? `<div class="chip-list" style="margin-top:10px;">${source.tags
          .map((t) => `<span class="tag-chip">#${escapeHtml(t)}</span>`)
          .join("")}</div>`
      : "";

    const starButtons = [1, 2, 3, 4, 5]
      .map((val) => {
        const active = Number(ratingInfo.my_rating || 0) === val;
        return `<button type="button" class="btn ${active ? "btn-primary" : "btn-secondary"} btn-sm js-modal-rate" data-rating="${val}" aria-label="Rate ${val} out of 5 stars">${val}★</button>`;
      })
      .join("");

    const similarHtml = similar.length
      ? `<div class="similar-books-grid">${similar
          .map((sb) => {
            cacheDiscoveryBook(sb);
            const sbFav = favIds.has(sb.book_id);
            const sbReasons = Array.isArray(sb.reasons) ? sb.reasons : [];
            return `
              <div class="similar-book-card">
                <div class="book-card-top">
                  <span class="badge badge-neutral">${escapeHtml(sb.category)}</span>
                  ${availabilityBadgeHtml(sb)}
                </div>
                <div style="font-weight:600;margin-top:6px;">${escapeHtml(sb.title)}</div>
                <div style="font-size:12px;color:var(--text-muted);">${escapeHtml(sb.author)} · <code>${escapeHtml(sb.book_id)}</code></div>
                <div style="margin-top:6px;">${ratingSummaryHtml(sb.average_rating, sb.rating_count, sb.my_rating)}</div>
                ${
                  sbReasons.length
                    ? `<ul class="reason-list">${sbReasons
                        .map((r) => `<li>${escapeHtml(r)}</li>`)
                        .join("")}</ul>`
                    : ""
                }
                <div class="book-card-actions" style="margin-top:10px;">
                  <button type="button" class="btn btn-secondary btn-sm js-open-similar" data-book-id="${escapeHtml(sb.book_id)}">View</button>
                  <button type="button" class="btn ${sbFav ? "btn-primary" : "btn-secondary"} btn-sm js-toggle-favorite" data-book-id="${escapeHtml(sb.book_id)}" data-is-fav="${sbFav ? "true" : "false"}">${sbFav ? "Favorited ★" : "Favorite ☆"}</button>
                </div>
              </div>
            `;
          })
          .join("")}</div>`
      : `<div class="empty-state"><strong>No closely similar books found</strong>Additional books with matching categories, tags, or co-borrowing history will appear here automatically.</div>`;

    bodyEl.innerHTML = `
      <div class="detail-meta-strip">
        <span class="badge badge-neutral">${escapeHtml(source.category || "General")}</span>
        ${difficultyBadgeHtml(source.difficulty)}
        ${availabilityBadgeHtml(source)}
        ${source.published_year ? `<span class="badge badge-neutral">Published ${escapeHtml(source.published_year)}</span>` : ""}
        <button type="button" id="modalFavBtn" class="btn ${isFav ? "btn-primary" : "btn-secondary"} btn-sm js-toggle-favorite" data-book-id="${escapeHtml(source.book_id)}" data-is-fav="${isFav ? "true" : "false"}" style="margin-left:auto;">
          ${isFav ? "Favorited ★" : "Add to Favorites ☆"}
        </button>
      </div>

      ${source.description ? `<p class="detail-description">${escapeHtml(source.description)}</p>` : `<p class="detail-description" style="color:var(--text-muted);">No description provided in inventory.</p>`}
      ${tagsHtml}

      <div class="rating-panel">
        <div>
          <div style="font-weight:600;font-size:13px;">Library Community Rating</div>
          <div style="margin-top:4px;">${ratingSummaryHtml(ratingInfo.average_rating, ratingInfo.rating_count, ratingInfo.my_rating)}</div>
        </div>
        <div class="rating-controls">
          <span style="font-size:12px;color:var(--text-secondary);font-weight:600;">Rate this book:</span>
          <div class="toolbar-group">${starButtons}</div>
          ${
            ratingInfo.my_rating !== null && ratingInfo.my_rating !== undefined
              ? `<button type="button" id="modalRemoveRatingBtn" class="btn btn-danger btn-sm">Remove Rating</button>`
              : ""
          }
        </div>
      </div>

      <div style="margin-top:18px;">
        <h4 style="margin:0 0 10px;font-size:14px;">Similar &amp; Related Books</h4>
        ${similarHtml}
      </div>
    `;

    bodyEl.querySelectorAll(".js-modal-rate").forEach((btn) => {
      btn.addEventListener("click", () => submitBookRating(source.book_id, btn.getAttribute("data-rating")));
    });
    const removeRatingBtn = document.getElementById("modalRemoveRatingBtn");
    if (removeRatingBtn) {
      removeRatingBtn.addEventListener("click", () => removeBookRating(source.book_id));
    }
    bodyEl.querySelectorAll(".js-open-similar").forEach((btn) => {
      btn.addEventListener("click", () => openBookDetailModal(btn.getAttribute("data-book-id")));
    });
  } catch (err) {
    bodyEl.innerHTML = `<div class="scanner-alert scanner-alert-error">${escapeHtml(err.message)}</div>`;
  }
}

document.addEventListener("click", (e) => {
  const detailsBtn = e.target.closest(".js-book-details");
  if (detailsBtn) {
    const bid = detailsBtn.getAttribute("data-book-id");
    if (bid) openBookDetailModal(bid);
    return;
  }
  const favBtn = e.target.closest(".js-toggle-favorite");
  if (favBtn) {
    const bid = favBtn.getAttribute("data-book-id");
    const isFav = favBtn.getAttribute("data-is-fav") === "true";
    const confirmRemove = favBtn.getAttribute("data-remove-confirm") === "true";
    if (bid) toggleFavoriteForBook(bid, isFav, confirmRemove);
  }
});
