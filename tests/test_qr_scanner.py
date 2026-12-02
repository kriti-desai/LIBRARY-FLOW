"""
Tests for Step 1: QR Camera Scanner (backend parsing, validation, read-only lookup,
page rendering, and frontend JS scanner/duplicate/camera-error/cleanup logic).
"""

import concurrent.futures
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from app import create_app
from services import (
    BorrowingLimitError,
    ConflictError,
    DuplicateError,
    LibraryService,
    NotFoundError,
    ValidationError,
    parse_book_scan_payload,
)


class TestQRScannerBackend(unittest.TestCase):
    ADMIN_USER = "testadmin"
    ADMIN_PASS = "AdminPass123!"

    def _login_admin(self, app_instance):
        client = app_instance.test_client()
        resp = client.post(
            "/api/auth/login",
            json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS},
        )
        self.assertEqual(resp.status_code, 200)
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "scanner_test_data.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.client = self._login_admin(self.app)

        # Seed two books and a student + request for realistic availability/waiting state
        self.client.post(
            "/api/books",
            json={
                "book_id": "B101",
                "title": "Introduction to Algorithms",
                "author": "Thomas H. Cormen",
                "category": "Algorithms",
                "total_copies": 2,
            },
        )
        self.client.post(
            "/api/books",
            json={
                "book_id": "CS::101",
                "title": "Operating Systems",
                "author": "Silberschatz",
                "category": "Systems",
                "total_copies": 1,
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S201",
                "name": "Aarav Sharma",
                "department": "CSE",
                "borrowing_limit": 3,
                "priority": 1,
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S202",
                "name": "Diya Patel",
                "department": "CSE",
                "borrowing_limit": 3,
                "priority": 2,
            },
        )
        # Borrow CS::101 and waitlist S202
        self.client.post("/api/requests", json={"student_id": "S201", "book_id": "CS::101"})
        self.client.post("/api/requests", json={"student_id": "S202", "book_id": "CS::101"})

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_qr_payload_parsing_and_validation(self) -> None:
        parsed = parse_book_scan_payload("LIBRARY-FLOW:BOOK:B101", source="qr")
        self.assertEqual(parsed["book_id"], "B101")
        self.assertEqual(parsed["format"], "qr")

        # Case-insensitive prefix + whitespace trimming + "::" inside book_id
        parsed_special = parse_book_scan_payload("  library-flow:book: CS::101  ", source="qr")
        self.assertEqual(parsed_special["book_id"], "CS::101")
        self.assertEqual(parsed_special["format"], "qr")

        # Manual fallback accepts both raw ID and full QR payload
        manual_raw = parse_book_scan_payload("B101", source="manual")
        self.assertEqual(manual_raw["book_id"], "B101")
        self.assertEqual(manual_raw["format"], "manual")

        manual_qr = parse_book_scan_payload("LIBRARY-FLOW:BOOK:B101", source="manual")
        self.assertEqual(manual_qr["book_id"], "B101")
        self.assertEqual(manual_qr["format"], "qr")

        # Invalid payloads
        invalid_cases = [
            ("", "qr"),
            ("   ", "manual"),
            ("LIBRARY-FLOW:BOOK:", "qr"),
            ("LIBRARY-FLOW:BOOK:   ", "manual"),
            ("LIBRARY-FLOW:STUDENT:S201", "qr"),
            ("LIBRARY-FLOW:STUDENT:S201", "manual"),
            ("https://example.com/book/B101", "qr"),
            ("B101", "qr"),
            ("B101\nEXTRA", "manual"),
            ("X" * 300, "qr"),
            (12345, "qr"),
        ]
        for payload, source in invalid_cases:
            with self.assertRaises(ValidationError, msg=f"Expected failure for {payload!r} ({source})"):
                parse_book_scan_payload(payload, source=source)

    def test_scan_page_and_navigation_render(self) -> None:
        resp = self.client.get("/scan")
        self.assertEqual(resp.status_code, 200)
        html = resp.get_data(as_text=True)
        self.assertIn("Camera QR Scanner", html)
        self.assertIn("Start Scanner", html)
        self.assertIn("Stop Scanner", html)
        self.assertIn("Switch Camera", html)
        self.assertIn("Manual Book-ID Fallback", html)
        self.assertIn("scanner.js", html)

        books_resp = self.client.get("/books")
        self.assertEqual(books_resp.status_code, 200)
        self.assertIn("/scan", books_resp.get_data(as_text=True))

    def test_scan_existing_book_returns_details_and_prevents_duplicates(self) -> None:
        before_books = self.client.get("/api/books").get_json()["data"]["count"]
        before_tx = self.client.get("/api/transactions").get_json()["data"]["count"]

        for _ in range(3):
            resp = self.client.post(
                "/api/books/scan",
                json={"payload": "LIBRARY-FLOW:BOOK:CS::101", "source": "qr"},
            )
            self.assertEqual(resp.status_code, 200)
            data = resp.get_json()["data"]
            self.assertTrue(data["registered"])
            self.assertEqual(data["book_id"], "CS::101")
            self.assertEqual(data["format"], "qr")
            self.assertEqual(data["book"]["title"], "Operating Systems")
            self.assertEqual(data["book"]["total_copies"], 1)
            self.assertEqual(data["book"]["available_copies"], 0)
            self.assertEqual(data["book"]["issued_copies"], 1)
            self.assertEqual(data["book"]["waiting_count"], 1)
            self.assertEqual(data["book"]["availability_status"], "Exhausted")

        # Manual fallback lookup
        manual_resp = self.client.post(
            "/api/books/scan",
            json={"payload": "B101", "source": "manual"},
        )
        self.assertEqual(manual_resp.status_code, 200)
        self.assertEqual(manual_resp.get_json()["data"]["book"]["availability_status"], "Available")

        # Repeated scans must NOT create duplicate books or mutate transactions
        after_books = self.client.get("/api/books").get_json()["data"]["count"]
        after_tx = self.client.get("/api/transactions").get_json()["data"]["count"]
        self.assertEqual(before_books, after_books)
        self.assertEqual(before_tx, after_tx)

    def test_scan_unknown_book_reports_not_registered_without_inserting(self) -> None:
        before_books = self.client.get("/api/books").get_json()["data"]["count"]

        resp_qr = self.client.post(
            "/api/books/scan",
            json={"payload": "LIBRARY-FLOW:BOOK:B999", "source": "qr"},
        )
        self.assertEqual(resp_qr.status_code, 404)
        body_qr = resp_qr.get_json()
        self.assertFalse(body_qr["ok"])
        self.assertEqual(body_qr["error_type"], "NotFoundError")
        self.assertIn("not registered", body_qr["error"].lower())

        resp_manual = self.client.post(
            "/api/books/scan",
            json={"payload": "UNKNOWN-BOOK", "source": "manual"},
        )
        self.assertEqual(resp_manual.status_code, 404)

        # Inventory must remain completely unchanged
        after_books = self.client.get("/api/books").get_json()["data"]["count"]
        self.assertEqual(before_books, after_books)

        svc = LibraryService(store_path=self.store_path)
        with self.assertRaises(NotFoundError):
            svc.get_book("B999")

    def test_scan_endpoint_validation_and_method_guards(self) -> None:
        self.assertEqual(self.client.get("/api/books/scan").status_code, 405)
        self.assertEqual(
            self.client.post("/api/books/scan", data="bad", content_type="application/json").status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/books/scan", json={"payload": "BAD-QR", "source": "qr"}).status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/books/scan", json={"payload": "B101", "source": "invalid"}).status_code,
            400,
        )


class TestQRScannerIssueAndReturn(unittest.TestCase):
    ADMIN_USER = "testadmin"
    ADMIN_PASS = "AdminPass123!"

    def _login_admin(self, app_instance):
        client = app_instance.test_client()
        resp = client.post(
            "/api/auth/login",
            json={"username": self.ADMIN_USER, "password": self.ADMIN_PASS},
        )
        self.assertEqual(resp.status_code, 200)
        client.environ_base["HTTP_X_CSRF_TOKEN"] = resp.get_json()["data"]["csrf_token"]
        return client

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.store_path = Path(self.temp_dir.name) / "scanner_step2_data.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.client = self._login_admin(self.app)

        # Books: B101 (2 copies), B102 (1 copy), B103 (1 copy, will be exhausted)
        self.client.post(
            "/api/books",
            json={
                "book_id": "B101",
                "title": "Introduction to Algorithms",
                "author": "Thomas H. Cormen",
                "category": "Algorithms",
                "total_copies": 2,
            },
        )
        self.client.post(
            "/api/books",
            json={
                "book_id": "B102",
                "title": "Operating System Concepts",
                "author": "Abraham Silberschatz",
                "category": "Systems",
                "total_copies": 1,
            },
        )
        self.client.post(
            "/api/books",
            json={
                "book_id": "B103",
                "title": "Design Patterns",
                "author": "Erich Gamma",
                "category": "Software Eng",
                "total_copies": 1,
            },
        )

        # Students: S201 (limit 2), S202 (limit 1), S203 (limit 3)
        self.client.post(
            "/api/students",
            json={
                "student_id": "S201",
                "name": "Aarav Sharma",
                "department": "CSE",
                "borrowing_limit": 2,
                "priority": 2,
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S202",
                "name": "Diya Patel",
                "department": "ECE",
                "borrowing_limit": 1,
                "priority": 1,
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S203",
                "name": "Kabir Nair",
                "department": "IT",
                "borrowing_limit": 3,
                "priority": 3,
            },
        )

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _snapshot_state(self) -> dict:
        return {
            "books": self.client.get("/api/books").get_json()["data"]["books"],
            "students": self.client.get("/api/students").get_json()["data"]["students"],
            "requests": self.client.get("/api/requests").get_json()["data"]["requests"],
            "transactions": self.client.get("/api/transactions").get_json()["data"]["transactions"],
            "waiting": self.client.get("/api/waiting-lists").get_json()["data"]["entries"],
        }

    def test_successful_issue_and_return_and_undo_consistency(self) -> None:
        # Issue B102 to S201 via QR scan
        issue_resp = self.client.post(
            "/api/books/scan/issue",
            json={
                "payload": "LIBRARY-FLOW:BOOK:B102",
                "student_id": "S201",
                "source": "qr",
            },
        )
        self.assertEqual(issue_resp.status_code, 201)
        issue_data = issue_resp.get_json()["data"]
        self.assertEqual(issue_data["action"], "ISSUE")
        self.assertEqual(issue_data["book_id"], "B102")
        self.assertEqual(issue_data["student"]["student_id"], "S201")
        self.assertEqual(issue_data["student"]["name"], "Aarav Sharma")
        self.assertEqual(issue_data["book"]["available_copies"], 0)
        self.assertEqual(issue_data["transaction"]["type"], "ISSUE")

        # Duplicate issue of same book to same student is rejected (409)
        dup_issue = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B102", "student_id": "S201", "source": "qr"},
        )
        self.assertEqual(dup_issue.status_code, 409)
        self.assertEqual(dup_issue.get_json()["error_type"], "DuplicateError")

        # Return B102 in Return mode WITHOUT supplying student_id (single active loan)
        return_resp = self.client.post(
            "/api/books/scan/return",
            json={"payload": "LIBRARY-FLOW:BOOK:B102", "source": "qr"},
        )
        self.assertEqual(return_resp.status_code, 200)
        ret_data = return_resp.get_json()["data"]
        self.assertEqual(ret_data["action"], "RETURN")
        self.assertEqual(ret_data["student"]["student_id"], "S201")
        self.assertEqual(ret_data["book"]["available_copies"], 1)
        self.assertEqual(ret_data["transaction"]["type"], "RETURN")

        # Duplicate return is rejected (409) without modifying inventory
        snap_before = self._snapshot_state()
        dup_return = self.client.post(
            "/api/books/scan/return",
            json={"payload": "LIBRARY-FLOW:BOOK:B102", "source": "qr"},
        )
        self.assertEqual(dup_return.status_code, 409)
        self.assertEqual(dup_return.get_json()["error_type"], "ConflictError")
        self.assertEqual(self._snapshot_state(), snap_before)

        # Undo the return via existing Undo endpoint -> B102 becomes issued to S201 again
        undo_resp = self.client.post("/api/transactions/undo")
        self.assertEqual(undo_resp.status_code, 200)
        scan_after_undo = self.client.post(
            "/api/books/scan", json={"payload": "LIBRARY-FLOW:BOOK:B102", "source": "qr"}
        ).get_json()["data"]["book"]
        self.assertEqual(scan_after_undo["available_copies"], 0)
        self.assertEqual(scan_after_undo["issued_copies"], 1)

    def test_issue_validation_unknown_book_unknown_student_unavailable_and_limit(self) -> None:
        # Exhaust B103 by issuing to S202 (who also reaches borrowing limit 1/1)
        r_ok = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B103", "student_id": "S202", "source": "qr"},
        )
        self.assertEqual(r_ok.status_code, 201)

        snap = self._snapshot_state()

        # 1. Unknown book
        r_unknown_book = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B999", "student_id": "S201", "source": "qr"},
        )
        self.assertEqual(r_unknown_book.status_code, 404)
        self.assertEqual(self._snapshot_state(), snap)

        # 2. Unknown student
        r_unknown_student = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S999", "source": "qr"},
        )
        self.assertEqual(r_unknown_student.status_code, 404)
        self.assertEqual(self._snapshot_state(), snap)

        # 3. Missing student ID
        r_missing_student = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "   ", "source": "qr"},
        )
        self.assertEqual(r_missing_student.status_code, 400)
        self.assertEqual(self._snapshot_state(), snap)

        # 4. Unavailable book (B103 has 0 available copies -> must fail and NOT waitlist S201)
        r_unavailable = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B103", "student_id": "S201", "source": "qr"},
        )
        self.assertEqual(r_unavailable.status_code, 409)
        self.assertEqual(r_unavailable.get_json()["error_type"], "ConflictError")
        self.assertEqual(self._snapshot_state(), snap)

        # 5. Borrowing limit exceeded (S202 has limit=1 and already holds B103)
        r_limit = self.client.post(
            "/api/books/scan/issue",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S202", "source": "qr"},
        )
        self.assertEqual(r_limit.status_code, 400)
        self.assertEqual(r_limit.get_json()["error_type"], "BorrowingLimitError")
        self.assertEqual(self._snapshot_state(), snap)

    def test_return_validation_unissued_unknown_and_multi_copy_disambiguation(self) -> None:
        snap_initial = self._snapshot_state()

        # Unknown book in Return mode
        r_unknown = self.client.post(
            "/api/books/scan/return",
            json={"payload": "LIBRARY-FLOW:BOOK:B999", "source": "qr"},
        )
        self.assertEqual(r_unknown.status_code, 404)
        self.assertEqual(self._snapshot_state(), snap_initial)

        # Registered book not currently issued
        r_not_issued = self.client.post(
            "/api/books/scan/return",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "source": "qr"},
        )
        self.assertEqual(r_not_issued.status_code, 409)
        self.assertIn("not currently issued", r_not_issued.get_json()["error"].lower())
        self.assertEqual(self._snapshot_state(), snap_initial)

        # Issue both copies of B101 to S201 and S203, plus waitlist S202 via standard request
        self.assertEqual(
            self.client.post(
                "/api/books/scan/issue",
                json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S201", "source": "qr"},
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.post(
                "/api/books/scan/issue",
                json={"payload": "LIBRARY-FLOW:BOOK:B101", "student_id": "S203", "source": "qr"},
            ).status_code,
            201,
        )
        self.assertEqual(
            self.client.post("/api/requests", json={"student_id": "S202", "book_id": "B101"}).status_code,
            201,
        )

        # Return B101 without student_id when 2 copies are issued -> requires disambiguation
        r_ambiguous = self.client.post(
            "/api/books/scan/return",
            json={"payload": "LIBRARY-FLOW:BOOK:B101", "source": "qr"},
        )
        self.assertEqual(r_ambiguous.status_code, 409)
        body_ambig = r_ambiguous.get_json()
        self.assertTrue(body_ambig["details"]["requires_student_selection"])
        borrower_ids = {b["student_id"] for b in body_ambig["details"]["active_borrowers"]}
        self.assertEqual(borrower_ids, {"S201", "S203"})

        # Disambiguated return from S203 -> succeeds and automatically reallocates to waitlisted S202
        r_disambig = self.client.post(
            "/api/books/scan/return",
            json={"payload": "B101", "student_id": "S203", "source": "manual"},
        )
        self.assertEqual(r_disambig.status_code, 200)
        ret_data = r_disambig.get_json()["data"]
        self.assertEqual(ret_data["student"]["student_id"], "S203")
        self.assertEqual(ret_data["reallocated_to"]["student_id"], "S202")

        # Persistence check across app restart
        app2 = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        b101 = self._login_admin(app2).post(
            "/api/books/scan", json={"payload": "LIBRARY-FLOW:BOOK:B101", "source": "qr"}
        ).get_json()["data"]["book"]
        self.assertEqual(b101["available_copies"], 0)
        self.assertEqual(b101["issued_copies"], 2)

    def test_concurrent_qr_issue_for_last_copy_thread_safety(self) -> None:
        svc = LibraryService(store_path=self.store_path)

        def try_issue(sid: str):
            try:
                return ("ok", svc.issue_book_by_scan("LIBRARY-FLOW:BOOK:B102", sid, source="qr"))
            except (ConflictError, DuplicateError, BorrowingLimitError) as exc:
                return ("err", type(exc).__name__)

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(try_issue, "S201")
            f2 = pool.submit(try_issue, "S203")
            outcomes = [f1.result(), f2.result()]

        ok_count = sum(1 for tag, _ in outcomes if tag == "ok")
        err_count = sum(1 for tag, _ in outcomes if tag == "err")
        self.assertEqual(ok_count, 1)
        self.assertEqual(err_count, 1)
        self.assertEqual(svc.get_book("B102")["available_copies"], 0)
        self.assertEqual(len(svc.get_active_allocations(book_id="B102")), 1)


class TestQRScannerFrontendJS(unittest.TestCase):
    def test_scanner_js_parsing_duplicate_guard_camera_errors_and_cleanup(self) -> None:
        node_bin = shutil.which("node")
        if node_bin is None:
            self.skipTest("Node.js not available in environment")

        root = Path(__file__).resolve().parent.parent
        js_driver = r"""
const vm = require("vm");
const fs = require("fs");

function makeElement(id) {
  return {
    id,
    value: "",
    textContent: "",
    innerHTML: "",
    disabled: false,
    title: "",
    style: {},
    className: "",
    classList: {
      _set: new Set(),
      add(c) { this._set.add(c); },
      remove(c) { this._set.delete(c); },
      contains(c) { return this._set.has(c); },
      toggle(c, force) {
        const shouldAdd = force !== undefined ? Boolean(force) : !this._set.has(c);
        if (shouldAdd) this._set.add(c); else this._set.delete(c);
        return shouldAdd;
      },
    },
    listeners: {},
    srcObject: null,
    readyState: 4,
    videoWidth: 640,
    videoHeight: 480,
    play: async () => {},
    pause: () => {},
    appendChild: () => {},
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); },
  };
}

const elements = {};
const ids = [
  "activeModeBadge", "activeModeBanner", "issueStudentPanel",
  "issueStudentSelect", "issueStudentIdInput", "selectedStudentSummary",
  "manualModeTag", "scannerStateBadge", "startScannerBtn", "stopScannerBtn",
  "switchCameraBtn", "scanNextBtn", "cameraSelect", "cameraErrorBox",
  "scannerViewport", "scannerVideo", "scannerCanvas", "scannerReticle",
  "scannerHint", "manualLookupForm", "manualBookInput", "manualLookupBtn",
  "clearScanResultBtn", "scanResultWrap", "scanHistoryCount",
  "clearHistoryBtn", "scanHistoryWrap"
];
ids.forEach((id) => { elements[id] = makeElement(id); });
const modeButtons = ["inspect", "issue", "return"].map((mode) => {
  const btn = makeElement(`mode-${mode}`);
  btn.attrs = { "data-mode": mode };
  btn.getAttribute = (k) => btn.attrs[k] || null;
  btn.setAttribute = (k, v) => { btn.attrs[k] = v; };
  return btn;
});

let stoppedTrackCount = 0;
let getUserMediaCalls = 0;
let nextGetUserMediaError = null;
const windowListeners = {};
const docListeners = {};
const fetchCalls = [];
let mockDevices = [
  { kind: "videoinput", deviceId: "cam-front", label: "Front Camera" },
  { kind: "videoinput", deviceId: "cam-back", label: "Back Camera" },
];

const sandbox = {
  console,
  JSON,
  Array,
  Object,
  String,
  Number,
  Boolean,
  Date,
  Set,
  Promise,
  setInterval: () => 42,
  clearInterval: () => {},
  setTimeout: () => {},
  encodeURIComponent,
  jsQR: () => null,
  window: {
    isSecureContext: true,
    addEventListener(type, fn) { (windowListeners[type] ||= []).push(fn); },
    dispatchEvent() {},
  },
  navigator: {
    mediaDevices: {
      enumerateDevices: async () => mockDevices,
      getUserMedia: async () => {
        getUserMediaCalls += 1;
        if (nextGetUserMediaError) {
          const e = nextGetUserMediaError;
          nextGetUserMediaError = null;
          throw e;
        }
        return {
          getTracks: () => [{ stop: () => { stoppedTrackCount += 1; } }],
          getVideoTracks: () => [{ getSettings: () => ({ deviceId: "cam-front" }) }],
        };
      },
    },
  },
  document: {
    hidden: false,
    getElementById: (id) => elements[id] || makeElement(id),
    querySelectorAll: (sel) => (sel === ".mode-btn" ? modeButtons : []),
    addEventListener(type, fn) { (docListeners[type] ||= []).push(fn); },
    createElement: () => ({ className: "", textContent: "", remove() {} }),
  },
  fetch: async (url, options = {}) => {
    fetchCalls.push({ url, options });
    if (url === "/api/students") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          data: {
            students: [
              { student_id: "S201", name: "Aarav", department: "CSE", borrowed_count: 0, borrowing_limit: 3 }
            ]
          }
        }),
      };
    }
    const req = JSON.parse(options.body || "{}");
    if (url === "/api/books/scan/issue") {
      if (req.student_id === "S201" && req.payload === "LIBRARY-FLOW:BOOK:B101") {
        return {
          ok: true,
          status: 201,
          json: async () => ({
            ok: true,
            message: "Issued B101",
            data: {
              action: "ISSUE",
              book_id: "B101",
              borrow_duration_days: 14,
              due_date: "2026-12-15",
              due_at: "2026-12-15T12:00:00+00:00",
              student: { student_id: "S201", name: "Aarav", borrowed_count: 1, borrowing_limit: 3 },
              book: { book_id: "B101", title: "Intro <Algorithms>", total_copies: 2, available_copies: 1, issued_copies: 1 },
              allocation: { allocation_id: "ALLOC-0001", due_at: "2026-12-15T12:00:00+00:00" },
              transaction: { tx_id: "TX-0001", details: "Issued B101" }
            }
          }),
        };
      }
      return { ok: false, status: 409, json: async () => ({ ok: false, error: "Cannot issue", error_type: "ConflictError" }) };
    }
    if (url === "/api/books/scan/return") {
      if (req.payload === "LIBRARY-FLOW:BOOK:B101" && !req.student_id) {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            ok: true,
            message: "Returned B101",
            data: {
              action: "RETURN",
              book_id: "B101",
              student: { student_id: "S201", name: "Aarav" },
              book: { book_id: "B101", title: "Intro <Algorithms>", total_copies: 2, available_copies: 2, issued_copies: 0, waiting_count: 0 },
              reallocated_to: null,
              transaction: { tx_id: "TX-0002", details: "Returned B101" }
            }
          }),
        };
      }
      return { ok: false, status: 409, json: async () => ({ ok: false, error: "Not issued", error_type: "ConflictError" }) };
    }
    if (req.payload === "LIBRARY-FLOW:BOOK:B101" || req.payload === "B101") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ok: true,
          data: {
            registered: true,
            book_id: "B101",
            format: req.payload.startsWith("LIBRARY-FLOW") ? "qr" : "manual",
            raw_payload: req.payload,
            book: {
              book_id: "B101",
              title: "Intro <Algorithms>",
              author: "Cormen",
              category: "Algorithms",
              total_copies: 2,
              available_copies: 1,
              issued_copies: 1,
              waiting_count: 0,
              request_count: 3,
              availability_status: "Low Stock",
            },
          },
        }),
      };
    }
    return {
      ok: false,
      status: 404,
      json: async () => ({
        ok: false,
        error_type: "NotFoundError",
        error: "Book 'B999' is not registered in the library inventory.",
      }),
    };
  },
};

vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.API_JS_PATH, "utf-8"), sandbox);
vm.runInContext(fs.readFileSync(process.env.SCANNER_JS_PATH, "utf-8"), sandbox);
const scannerState = vm.runInContext("scannerState", sandbox);

(async () => {
  // 1. Trigger DOMContentLoaded: camera MUST NOT auto-start
  await Promise.all((docListeners.DOMContentLoaded || []).map((fn) => fn()));
  if (getUserMediaCalls !== 0) {
    throw new Error("Camera must not start automatically before Start Scanner is clicked");
  }

  // 2. Client-side QR parsing & validation
  const okQr = sandbox.parseClientBookScan("LIBRARY-FLOW:BOOK:B101", "qr");
  if (!okQr.ok || okQr.bookId !== "B101" || okQr.format !== "qr") {
    throw new Error("Valid QR parsing failed");
  }
  const badQr = sandbox.parseClientBookScan("https://evil.test", "qr");
  if (badQr.ok) {
    throw new Error("Non-LIBRARY-FLOW QR must be rejected");
  }
  const okManual = sandbox.parseClientBookScan("B101", "manual");
  if (!okManual.ok || okManual.bookId !== "B101" || okManual.format !== "manual") {
    throw new Error("Manual fallback parsing failed");
  }

  // 3. Camera error mapping
  const permErr = sandbox.mapCameraError({ name: "NotAllowedError" }, true);
  if (!permErr.title.includes("Permission")) {
    throw new Error("NotAllowedError mapping mismatch");
  }
  const insecureErr = sandbox.mapCameraError(null, false);
  if (!insecureErr.title.includes("HTTPS")) {
    throw new Error("Insecure context mapping mismatch");
  }

  // 4. Start Scanner -> active stream, Switch Camera -> stops old stream and starts new one
  await sandbox.startScanner();
  if (getUserMediaCalls !== 1 || !scannerState.stream) {
    throw new Error("startScanner failed to activate stream");
  }
  await sandbox.switchCamera();
  if (getUserMediaCalls !== 2 || stoppedTrackCount < 1) {
    throw new Error("switchCamera must stop previous stream and start next camera");
  }

  // 5. Duplicate scan suppression & processing lock
  await sandbox.processBookLookup("LIBRARY-FLOW:BOOK:B101", "qr");
  const countAfterFirst = fetchCalls.length;
  // Immediate duplicate scan of same code (even lowercase prefix) must be suppressed
  await sandbox.processBookLookup("library-flow:book:B101", "qr");
  if (fetchCalls.length !== countAfterFirst) {
    throw new Error("Duplicate QR scan within cooldown should be suppressed");
  }
  // While isProcessingScan is true, even a different QR must wait
  scannerState.isProcessingScan = true;
  await sandbox.processBookLookup("LIBRARY-FLOW:BOOK:B999", "qr");
  scannerState.isProcessingScan = false;
  if (fetchCalls.length !== countAfterFirst) {
    throw new Error("Scan while isProcessingScan=true must be ignored");
  }
  // Different code after processing completes works & renders unregistered warning
  await sandbox.processBookLookup("LIBRARY-FLOW:BOOK:B999", "qr");
  if (fetchCalls.length !== countAfterFirst + 1) {
    throw new Error("Different QR code should trigger lookup");
  }
  if (!elements.scanResultWrap.innerHTML.includes("Book Not Registered")) {
    throw new Error("Unregistered book UI state missing");
  }

  // 6. XSS escaping check on matched book title
  await sandbox.processBookLookup("B101", "manual");
  if (elements.scanResultWrap.innerHTML.includes("<Algorithms>")) {
    throw new Error("Book title was not HTML-escaped");
  }
  if (!elements.scanResultWrap.innerHTML.includes("&lt;Algorithms&gt;")) {
    throw new Error("Expected escaped title in scanResultWrap");
  }

  // 7. Page exit cleanup stops active camera stream
  const tracksBeforeExit = stoppedTrackCount;
  (windowListeners.pagehide || []).forEach((fn) => fn());
  if (stoppedTrackCount <= tracksBeforeExit || scannerState.stream !== null) {
    throw new Error("pagehide must stop active camera stream");
  }

  // 8. Permission error during startScanner displays inline alert gracefully
  nextGetUserMediaError = { name: "NotAllowedError" };
  await sandbox.startScanner();
  if (elements.cameraErrorBox.style.display !== "block" || !elements.cameraErrorBox.innerHTML.includes("Permission")) {
    throw new Error("Camera permission error box was not displayed");
  }

  // 9. Step 2: Explicit Issue & Return modes, student requirement, and deliberate rescan lock
  if (scannerState.mode !== "inspect") {
    throw new Error("Default scanner mode must be inspect");
  }
  sandbox.setScannerMode("issue");
  if (elements.issueStudentPanel.style.display !== "block") {
    throw new Error("Issue mode must display student panel");
  }
  const beforeMissingStudentCalls = fetchCalls.length;
  await sandbox.processBookLookup("LIBRARY-FLOW:BOOK:B101", "qr");
  if (fetchCalls.length !== beforeMissingStudentCalls) {
    throw new Error("Issue mode must not call API without selected student");
  }

  // Restart camera, select student, issue book -> must lock until deliberate rescan
  await sandbox.startScanner();
  scannerState.selectedStudentId = "S201";
  const beforeIssueCalls = fetchCalls.filter((c) => c.url === "/api/books/scan/issue").length;
  await sandbox.processBookLookup("LIBRARY-FLOW:BOOK:B101", "qr");
  const afterIssueCalls = fetchCalls.filter((c) => c.url === "/api/books/scan/issue").length;
  if (afterIssueCalls !== beforeIssueCalls + 1 || !scannerState.awaitingDeliberateRescan) {
    throw new Error("Successful camera issue must record 1 call and require deliberate rescan");
  }
  if (!elements.scanResultWrap.innerHTML.includes("Book Issued Successfully") || !elements.scanResultWrap.innerHTML.includes("2026-12-15")) {
    throw new Error("Issue confirmation UI or due date missing");
  }
  // Immediate follow-up camera scan (even different book) must wait until unlocked
  await sandbox.processBookLookup("LIBRARY-FLOW:BOOK:B102", "qr");
  if (fetchCalls.filter((c) => c.url === "/api/books/scan/issue").length !== afterIssueCalls) {
    throw new Error("Follow-up scan before deliberate rescan unlock should be blocked");
  }
  sandbox.unlockForNextScan();

  // Switch to Return mode -> student panel hidden, no student selection required
  sandbox.setScannerMode("return");
  if (elements.issueStudentPanel.style.display !== "none") {
    throw new Error("Return mode must hide student panel");
  }
  scannerState.selectedStudentId = "";
  const beforeReturnCalls = fetchCalls.filter((c) => c.url === "/api/books/scan/return").length;
  await sandbox.processBookLookup("LIBRARY-FLOW:BOOK:B101", "qr");
  if (fetchCalls.filter((c) => c.url === "/api/books/scan/return").length !== beforeReturnCalls + 1) {
    throw new Error("Return mode failed to call /api/books/scan/return");
  }
  if (!elements.scanResultWrap.innerHTML.includes("Book Returned Successfully")) {
    throw new Error("Return confirmation UI missing");
  }

  sandbox.stopScanner({ silent: true });
  console.log("JS_SCANNER_OK");
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
        env = {
            **os.environ,
            "API_JS_PATH": str(root / "static" / "js" / "api.js"),
            "SCANNER_JS_PATH": str(root / "static" / "js" / "scanner.js"),
        }
        proc = subprocess.run(
            [node_bin, "-e", js_driver],
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Node JS scanner verification failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("JS_SCANNER_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
