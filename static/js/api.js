/* Shared API Client, CSRF Helpers, UI Helpers, Modals & Global Policy Selector */

function getCsrfToken() {
  if (typeof document === "undefined" || typeof document.querySelector !== "function") {
    return "";
  }
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.getAttribute("content") || "" : "";
}

async function apiFetch(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const headers = {
    "Content-Type": "application/json",
    ...(options.headers || {}),
  };
  if (["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf && !headers["X-CSRF-Token"]) {
      headers["X-CSRF-Token"] = csrf;
    }
  }
  const config = {
    ...options,
    headers,
  };
  const response = await fetch(url, config);
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    throw new Error(`Unexpected server response (${response.status}).`);
  }
  if (!response.ok || !payload.ok) {
    throw new Error(payload?.error || `Request failed with status ${response.status}.`);
  }
  return payload;
}

function escapeHtml(value) {
  if (value === null || value === undefined) return "";
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function showToast(message, type = "info") {
  const container = document.getElementById("toastContainer");
  if (!container) return;
  const toast = document.createElement("div");
  toast.className = `toast ${type === "success" ? "toast-success" : type === "error" ? "toast-error" : ""}`;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => {
    toast.remove();
  }, 3800);
}

function formatTimestamp(isoString) {
  if (!isoString) return "—";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  });
}

function setLoading(elOrId, isLoading, label = "Loading...") {
  const el = typeof elOrId === "string" ? document.getElementById(elOrId) : elOrId;
  if (!el) return;
  if (isLoading) {
    el.innerHTML = `<span class="loading-banner"><span class="spinner"></span>${escapeHtml(label)}</span>`;
    el.style.display = "inline-flex";
  } else {
    el.innerHTML = "";
    el.style.display = "none";
  }
}

function confirmAction({ title, message, confirmLabel = "Confirm", danger = true }) {
  return new Promise((resolve) => {
    const backdrop = document.getElementById("confirmModal");
    const titleEl = document.getElementById("confirmModalTitle");
    const msgEl = document.getElementById("confirmModalMessage");
    const okBtn = document.getElementById("confirmModalOk");
    const cancelBtn = document.getElementById("confirmModalCancel");

    titleEl.textContent = title || "Confirm Action";
    msgEl.textContent = message || "Are you sure you want to proceed?";
    okBtn.textContent = confirmLabel;
    okBtn.className = `btn ${danger ? "btn-danger" : "btn-primary"}`;

    const cleanup = (result) => {
      backdrop.classList.remove("open");
      okBtn.removeEventListener("click", onOk);
      cancelBtn.removeEventListener("click", onCancel);
      resolve(result);
    };
    const onOk = () => cleanup(true);
    const onCancel = () => cleanup(false);

    okBtn.addEventListener("click", onOk);
    cancelBtn.addEventListener("click", onCancel);
    backdrop.classList.add("open");
  });
}

function priorityBadge(priority) {
  const p = Number(priority);
  if (p === 1) return `<span class="badge badge-red">P1 · High</span>`;
  if (p === 2) return `<span class="badge badge-amber">P2 · Medium</span>`;
  return `<span class="badge badge-neutral">P${p || 3} · Standard</span>`;
}

function statusBadge(status) {
  switch (status) {
    case "ALLOCATED":
    case "ISSUE":
      return `<span class="badge badge-green">${escapeHtml(status)}</span>`;
    case "WAITING":
    case "WAITLIST":
      return `<span class="badge badge-amber">${escapeHtml(status)}</span>`;
    case "RETURNED":
    case "RETURN":
      return `<span class="badge badge-teal">${escapeHtml(status)}</span>`;
    case "CANCELLED":
    case "UNDO":
      return `<span class="badge badge-neutral">${escapeHtml(status)}</span>`;
    default:
      return `<span class="badge badge-blue">${escapeHtml(status)}</span>`;
  }
}

// Sidebar mobile toggle, unread notifications badge & global policy synchronization
async function refreshNavUnreadBadge() {
  const badge = document.getElementById("navUnreadBadge");
  if (!badge || typeof document === "undefined" || !document.body) return;
  const role = document.body.getAttribute("data-user-role") || "";
  if (!role) return;

  try {
    let count = 0;
    if (role === "ADMIN") {
      const res = await apiFetch("/api/reminders/status");
      count = Number(res.data?.summary?.unread_notifications || 0);
    } else if (role === "STUDENT") {
      const res = await apiFetch("/api/student/notifications");
      count = Number(res.data?.unread_count || 0);
    }
    if (count > 0) {
      badge.textContent = count > 99 ? "99+" : String(count);
      badge.style.display = "inline-flex";
    } else {
      badge.style.display = "none";
    }
  } catch {
    // Ignore if unavailable
  }
}

document.addEventListener("DOMContentLoaded", async () => {
  const sidebar = document.getElementById("sidebar");
  const menuToggle = document.getElementById("menuToggle");
  if (menuToggle && sidebar) {
    menuToggle.addEventListener("click", () => {
      sidebar.classList.toggle("open");
    });
  }

  refreshNavUnreadBadge();
  window.addEventListener("libraryDataUpdated", refreshNavUnreadBadge);
  window.addEventListener("notificationsUpdated", refreshNavUnreadBadge);

  const policySelect = document.getElementById("globalPolicySelect");
  if (policySelect) {
    try {
      const res = await apiFetch("/api/policy");
      policySelect.value = res.data.policy;
    } catch {
      // Ignore if endpoint unavailable
    }

    policySelect.addEventListener("change", async () => {
      try {
        const res = await apiFetch("/api/policy", {
          method: "PUT",
          body: JSON.stringify({ policy: policySelect.value }),
        });
        showToast(res.message || `Policy switched to ${res.data.policy}`, "success");
        window.dispatchEvent(new CustomEvent("policyChanged", { detail: res.data.policy }));
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  const seedBtn = document.getElementById("seedDemoBtn");
  if (seedBtn) {
    seedBtn.addEventListener("click", async () => {
      try {
        seedBtn.disabled = true;
        const res = await apiFetch("/api/system/seed-demo", { method: "POST" });
        showToast(res.message, res.data.seeded ? "success" : "info");
        if (res.data.seeded) {
          window.dispatchEvent(new CustomEvent("libraryDataUpdated"));
        }
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        seedBtn.disabled = false;
      }
    });
  }

  const resetBtn = document.getElementById("resetDataBtn");
  if (resetBtn) {
    resetBtn.addEventListener("click", async () => {
      const confirmed = await confirmAction({
        title: "Reset Library Data",
        message: "This will permanently clear all books, students, requests, waiting queues, transactions, and simulation history.",
        confirmLabel: "Reset All Data",
        danger: true,
      });
      if (!confirmed) return;
      try {
        resetBtn.disabled = true;
        const res = await apiFetch("/api/system/reset", { method: "POST" });
        showToast(res.message, "success");
        window.dispatchEvent(new CustomEvent("libraryDataUpdated"));
      } catch (err) {
        showToast(err.message, "error");
      } finally {
        resetBtn.disabled = false;
      }
    });
  }
});
