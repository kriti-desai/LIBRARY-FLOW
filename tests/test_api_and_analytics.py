"""
Comprehensive Phase 4 tests covering Flask startup, all REST API endpoints,
AnalyticsService, HTML page rendering, and end-to-end persistence.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from app import create_app


class TestFlaskAppAndAPIPhase4(unittest.TestCase):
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
        self.store_path = Path(self.temp_dir.name) / "api_test_data.json"
        self.app = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        self.client = self._login_admin(self.app)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    # ------------------------------------------------------------------
    # 1. Flask Startup & All 8 Frontend Page Routes
    # ------------------------------------------------------------------
    def test_all_frontend_pages_render(self) -> None:
        routes = [
            "/",
            "/books",
            "/students",
            "/requests",
            "/waiting-queue",
            "/simulation",
            "/comparison",
            "/transactions",
        ]
        for route in routes:
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200, f"Failed rendering {route}")
            html = resp.get_data(as_text=True)
            self.assertIn("LIBRARY FLOW", html)

    # ------------------------------------------------------------------
    # 2. Books, Students, Requests, Waiting Queue, Returns, Undo & Analytics
    # ------------------------------------------------------------------
    def test_full_library_api_workflow_and_analytics(self) -> None:
        # Add books
        r = self.client.post(
            "/api/books",
            json={
                "book_id": "B101",
                "title": "Introduction to Algorithms",
                "author": "Cormen",
                "category": "Algorithms",
                "total_copies": 1,
            },
        )
        self.assertEqual(r.status_code, 201)
        self.client.post(
            "/api/books",
            json={
                "book_id": "B102",
                "title": "Operating Systems",
                "author": "Silberschatz",
                "category": "Systems",
                "total_copies": 2,
            },
        )

        # Update book
        r = self.client.put(
            "/api/books/B102", json={"title": "OS Concepts", "total_copies": 3}
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["data"]["book"]["title"], "OS Concepts")

        # Search books (keyword + binary search)
        r = self.client.get("/api/books/search?q=B101&mode=binary")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["data"]["search_mode"], "binary_search")
        self.assertEqual(r.get_json()["data"]["count"], 1)

        # Bubble sort endpoint support
        r = self.client.get("/api/books?sort_by=title&algorithm=bubble")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["data"]["sort_algorithm"], "bubble")

        # Register students
        self.client.post(
            "/api/students",
            json={
                "student_id": "S1",
                "name": "Aarav",
                "department": "CSE",
                "borrowing_limit": 2,
                "priority": 3,
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S2",
                "name": "Diya",
                "department": "ECE",
                "borrowing_limit": 2,
                "priority": 1,
            },
        )
        self.client.post(
            "/api/students",
            json={
                "student_id": "S3",
                "name": "Kabir",
                "department": "CSE",
                "borrowing_limit": 2,
                "priority": 2,
            },
        )

        # Search students (Linear Search)
        r = self.client.get("/api/students/search?department=CSE")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["data"]["count"], 2)
        self.assertEqual(r.get_json()["data"]["search_algorithm"], "linear_search")

        # Set PRIORITY policy
        r = self.client.put("/api/policy", json={"policy": "PRIORITY"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["data"]["policy"], "PRIORITY")

        # Submit requests: S1 gets B101, S3 & S2 wait
        r1 = self.client.post(
            "/api/requests", json={"student_id": "S1", "book_id": "B101"}
        )
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r1.get_json()["data"]["status"], "ALLOCATED")
        req1_id = r1.get_json()["data"]["request"]["request_id"]

        r2 = self.client.post(
            "/api/requests", json={"student_id": "S3", "book_id": "B101"}
        )
        self.assertEqual(r2.get_json()["data"]["status"], "WAITING")
        r3 = self.client.post(
            "/api/requests", json={"student_id": "S2", "book_id": "B101"}
        )
        self.assertEqual(r3.get_json()["data"]["status"], "WAITING")
        # Under PRIORITY, S2 (P1) is position #1 ahead of S3 (P2)
        self.assertEqual(r3.get_json()["data"]["waiting_position"], 1)

        # Request status endpoint
        r_stat = self.client.get(f"/api/requests/{req1_id}")
        self.assertEqual(r_stat.status_code, 200)
        self.assertEqual(r_stat.get_json()["data"]["request"]["status"], "ALLOCATED")

        # Waiting list endpoints
        r_wl = self.client.get("/api/waiting-lists")
        self.assertEqual(r_wl.status_code, 200)
        self.assertEqual(r_wl.get_json()["data"]["count"], 2)

        r_wl_book = self.client.get("/api/waiting-lists/B101")
        self.assertEqual(r_wl_book.status_code, 200)
        self.assertEqual(
            [e["student_id"] for e in r_wl_book.get_json()["data"]["entries"]],
            ["S2", "S3"],
        )

        # Demand sorting endpoint
        r_dem = self.client.get("/api/books/demand")
        self.assertEqual(r_dem.status_code, 200)
        self.assertEqual(r_dem.get_json()["data"]["books"][0]["book_id"], "B101")

        # Dashboard analytics endpoint
        r_dash = self.client.get("/api/dashboard")
        self.assertEqual(r_dash.status_code, 200)
        summary = r_dash.get_json()["data"]["summary"]
        self.assertEqual(summary["total_books"], 2)
        self.assertEqual(summary["total_copies"], 4)
        self.assertEqual(summary["available_copies"], 3)
        self.assertEqual(summary["issued_copies"], 1)
        self.assertEqual(summary["registered_students"], 3)
        self.assertEqual(summary["waiting_students"], 2)

        # Return B101 from S1 -> automatically reallocates to S2 (P1)
        r_ret = self.client.post(
            "/api/returns", json={"student_id": "S1", "book_id": "B101"}
        )
        self.assertEqual(r_ret.status_code, 200)
        self.assertEqual(r_ret.get_json()["data"]["reallocated_to"]["student_id"], "S2")

        # Transaction history & Undo
        r_tx = self.client.get("/api/transactions")
        self.assertEqual(r_tx.status_code, 200)
        self.assertTrue(r_tx.get_json()["data"]["undo_available"])

        r_undo = self.client.post("/api/transactions/undo")
        self.assertEqual(r_undo.status_code, 200)
        # After undo, S2 is back in waiting list ahead of S3 and S1 holds B101 again
        r_wl_after = self.client.get("/api/waiting-lists/B101")
        self.assertEqual(
            [e["student_id"] for e in r_wl_after.get_json()["data"]["entries"]],
            ["S2", "S3"],
        )

        # Delete unborrowed book B102 succeeds; deleting B101 fails with 409
        self.assertEqual(self.client.delete("/api/books/B101").status_code, 409)
        self.assertEqual(self.client.delete("/api/books/B102").status_code, 200)

    # ------------------------------------------------------------------
    # 3. Simulation & Comparison API + Validation + Persistence
    # ------------------------------------------------------------------
    def test_simulation_and_comparison_api_endpoints(self) -> None:
        # Generate & save scenario
        r_scn = self.client.post(
            "/api/simulation/scenarios",
            json={
                "num_students": 10,
                "num_books": 5,
                "copies_per_book": 2,
                "num_requests": 30,
                "duration": 30,
                "arrival_pattern": "front_loaded",
                "demand_distribution": "skewed",
                "seed": 101,
            },
        )
        self.assertEqual(r_scn.status_code, 201)
        scenario_id = r_scn.get_json()["data"]["scenario"]["scenario_id"]

        r_list_scn = self.client.get("/api/simulation/scenarios")
        self.assertEqual(r_list_scn.status_code, 200)
        self.assertEqual(r_list_scn.get_json()["data"]["count"], 1)

        # Run single simulation
        r_run = self.client.post(
            "/api/simulation/run",
            json={"scenario_id": scenario_id, "policy": "FAIRNESS"},
        )
        self.assertEqual(r_run.status_code, 201)
        sim_id = r_run.get_json()["data"]["simulation"]["sim_id"]

        # Run 3-way comparison on same scenario
        r_comp = self.client.post(
            "/api/simulation/compare", json={"scenario_id": scenario_id}
        )
        self.assertEqual(r_comp.status_code, 201)
        comp = r_comp.get_json()["data"]["comparison"]
        self.assertEqual(len(comp["comparison_table"]), 3)
        self.assertIn("FIFO", comp["strategies"])
        self.assertIn("PRIORITY", comp["strategies"])
        self.assertIn("FAIRNESS", comp["strategies"])

        # History & detail endpoints
        r_hist = self.client.get("/api/simulation/history")
        self.assertEqual(r_hist.status_code, 200)
        self.assertEqual(r_hist.get_json()["data"]["count"], 2)

        r_detail = self.client.get(f"/api/simulation/history/{sim_id}")
        self.assertEqual(r_detail.status_code, 200)
        self.assertEqual(r_detail.get_json()["data"]["simulation"]["sim_id"], sim_id)

        # Persistence check: new Flask app instance loads persisted simulation history
        app2 = create_app(
            {
                "TESTING": True,
                "STORE_PATH": str(self.store_path),
                "ADMIN_USERNAME": self.ADMIN_USER,
                "ADMIN_PASSWORD": self.ADMIN_PASS,
            }
        )
        r_hist2 = self._login_admin(app2).get("/api/simulation/history")
        self.assertEqual(r_hist2.get_json()["data"]["count"], 2)

    def test_error_handling_and_seed_demo_reset(self) -> None:
        # Invalid JSON / missing fields / 404
        self.assertEqual(
            self.client.post("/api/books", data="not json", content_type="application/json").status_code,
            400,
        )
        self.assertEqual(
            self.client.post("/api/books", json={"book_id": "X", "total_copies": "abc"}).status_code,
            400,
        )
        self.assertEqual(self.client.get("/api/books/search?q=MISSING&mode=binary").get_json()["data"]["count"], 0)
        self.assertEqual(self.client.get("/api/requests/NOPE").status_code, 404)
        self.assertEqual(self.client.post("/api/transactions/undo").status_code, 400)

        # Seed demo & reset endpoints
        r_seed = self.client.post("/api/system/seed-demo")
        self.assertEqual(r_seed.status_code, 200)
        self.assertTrue(r_seed.get_json()["data"]["seeded"])

        r_dash = self.client.get("/api/dashboard")
        self.assertEqual(r_dash.get_json()["data"]["summary"]["total_books"], 6)
        self.assertEqual(r_dash.get_json()["data"]["summary"]["registered_students"], 6)

        r_reset = self.client.post("/api/system/reset")
        self.assertEqual(r_reset.status_code, 200)
        r_dash2 = self.client.get("/api/dashboard")
        self.assertEqual(r_dash2.get_json()["data"]["summary"]["total_books"], 0)

    def test_return_dropdown_special_ids_and_collision_safety(self) -> None:
        # 1. Verify backend API supports "::" and special-character IDs and
        #    returns the exact loan when S1 holds both "A" and "A::B".
        cases = [
            ("S201", "B101"),
            ("CSE::2026", "B102"),
            ("S202", "CS::101"),
            ("CSE::01", "CS::202"),
            ('S&"1<>', "B'&<>\"2"),
            ("S1", "A"),
            ("S1", "A::B"),
        ]

        for bid in dict.fromkeys(b for _, b in cases):
            resp = self.client.post(
                "/api/books",
                json={
                    "book_id": bid,
                    "title": f"Title {bid}",
                    "author": "Author",
                    "category": "CS",
                    "total_copies": 2,
                },
            )
            self.assertEqual(resp.status_code, 201)

        for sid in dict.fromkeys(s for s, _ in cases):
            resp = self.client.post(
                "/api/students",
                json={
                    "student_id": sid,
                    "name": f"Name {sid}",
                    "department": "CSE",
                    "borrowing_limit": 5,
                    "priority": 2,
                },
            )
            self.assertEqual(resp.status_code, 201)

        for sid, bid in cases:
            req_resp = self.client.post("/api/requests", json={"student_id": sid, "book_id": bid})
            self.assertEqual(req_resp.status_code, 201)
            self.assertEqual(req_resp.get_json()["data"]["status"], "ALLOCATED")

        # Return S1's "A::B" loan; "A" must remain actively borrowed by S1
        ret_ab = self.client.post("/api/returns", json={"student_id": "S1", "book_id": "A::B"})
        self.assertEqual(ret_ab.status_code, 200)
        self.assertEqual(ret_ab.get_json()["data"]["returned_allocation"]["book_id"], "A::B")

        students = self.client.get("/api/students").get_json()["data"]["students"]
        s1_entry = next(s for s in students if s["student_id"] == "S1")
        self.assertEqual([b["book_id"] for b in s1_entry["borrowed_books"]], ["A"])

        # 2. Execute static/js/requests.js directly in Node with an HTML-decoding DOM stub
        node_bin = shutil.which("node")
        if node_bin is not None:
            root = Path(__file__).resolve().parent.parent

            js_driver = r"""
const vm = require("vm");
const fs = require("fs");

const decodeHtml = (s) =>
  s.replace(/&(amp|lt|gt|quot|#39);/g, (_, e) => ({ amp: "&", lt: "<", gt: ">", quot: '"', "#39": "'" }[e]));

function makeSelect() {
  const el = {
    _innerHTML: "",
    options: [],
    value: "",
    disabled: false,
    listeners: {},
    addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); },
    set innerHTML(html) {
      this._innerHTML = html;
      this.options = [];
      const re = /<option\s+value="([^"]*)"[^>]*>([\s\S]*?)<\/option>/g;
      let m;
      while ((m = re.exec(html)) !== null) {
        this.options.push({ value: decodeHtml(m[1]), text: decodeHtml(m[2]) });
      }
      this.value = this.options.length > 0 ? this.options[0].value : "";
    },
    get innerHTML() { return this._innerHTML; },
  };
  return el;
}

const elements = {
  reqStudentSelect: makeSelect(),
  reqBookSelect: makeSelect(),
  returnPairSelect: makeSelect(),
  requestStatusFilter: makeSelect(),
  requestsCountLabel: { textContent: "" },
  requestsTableWrap: { innerHTML: "" },
  requestsLoading: { innerHTML: "", style: {} },
  reqSubmitBtn: { disabled: false },
  returnSubmitBtn: { disabled: false },
  requestForm: { listeners: {}, addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); } },
  returnForm: { listeners: {}, addEventListener(t, fn) { (this.listeners[t] ||= []).push(fn); } },
};

const apiCalls = [];
const toasts = [];
const sandbox = {
  console,
  JSON,
  Array,
  Object,
  String,
  Number,
  Promise,
  setTimeout: () => {},
  encodeURIComponent,
  CustomEvent: function(name, opts) { return { name, opts }; },
  window: { addEventListener() {}, dispatchEvent() {} },
  document: {
    getElementById: (id) => elements[id] || { value: "", textContent: "", innerHTML: "", style: {}, disabled: false, addEventListener() {} },
    addEventListener(t, fn) { if (t === "DOMContentLoaded") this._domReady = fn; },
    createElement: () => ({ className: "", textContent: "", remove() {} }),
  },
  fetch: async () => ({ ok: true, status: 200, json: async () => ({ ok: true, data: { students: [], books: [], requests: [], policy: "FIFO" } }) }),
};
vm.createContext(sandbox);
vm.runInContext(fs.readFileSync(process.env.API_JS_PATH, "utf-8"), sandbox);
vm.runInContext(fs.readFileSync(process.env.REQ_JS_PATH, "utf-8"), sandbox);
sandbox.showToast = (msg, type) => toasts.push({ msg, type });
sandbox.apiFetch = async (url, options = {}) => {
  apiCalls.push({ url, options });
  return { ok: true, message: "ok", data: { students: [], books: [], requests: [] } };
};

// Prevent async background reload from overwriting test-populated dropdowns
sandbox.loadRequestsPage = async () => {};
// Trigger DOMContentLoaded to attach #returnForm submit handler
sandbox.document._domReady();

(async () => {
  // Empty placeholder check
  sandbox.populateRequestDropdowns([], []);
  if (elements.returnPairSelect.value !== "" || !elements.returnSubmitBtn.disabled) {
    throw new Error("Empty placeholder state mismatch");
  }
  const beforeCalls = apiCalls.length;
  await elements.returnForm.listeners.submit[0]({ preventDefault() {} });
  if (apiCalls.length !== beforeCalls) {
    throw new Error("Empty placeholder must not trigger /api/returns");
  }

  // Populate with normal, ::, HTML-special, and collision loans
  const testLoans = JSON.parse(process.env.TEST_CASES_JSON);
  const studentMap = new Map();
  for (const [sid, bid] of testLoans) {
    if (!studentMap.has(sid)) {
      studentMap.set(sid, {
        student_id: sid,
        name: `Name ${sid}`,
        borrowing_limit: 5,
        priority: 2,
        borrowed_count: 0,
        borrowed_books: [],
      });
    }
    const st = studentMap.get(sid);
    st.borrowed_books.push({ book_id: bid, title: `Title ${bid}` });
    st.borrowed_count = st.borrowed_books.length;
  }
  const books = Array.from(new Set(testLoans.map(([, b]) => b))).map((bid) => ({
    book_id: bid,
    title: `Title ${bid}`,
    available_copies: 1,
    total_copies: 2,
  }));

  sandbox.populateRequestDropdowns(Array.from(studentMap.values()), books);

  if (elements.returnPairSelect.options.length !== testLoans.length) {
    throw new Error(`Expected ${testLoans.length} options, got ${elements.returnPairSelect.options.length}`);
  }

  // Select each option in turn and submit #returnForm
  for (let i = 0; i < testLoans.length; i++) {
    const [expectedSid, expectedBid] = testLoans[i];
    const opt = elements.returnPairSelect.options[i];
    const expectedDisplay = `Name ${expectedSid} (${expectedSid}) — Title ${expectedBid} (${expectedBid})`;
    if (opt.text !== expectedDisplay) {
      throw new Error(`Display mismatch: got ${opt.text}, expected ${expectedDisplay}`);
    }
    elements.returnPairSelect.value = opt.value;
    const prevLen = apiCalls.length;
    await elements.returnForm.listeners.submit[0]({ preventDefault() {} });
    const postCalls = apiCalls.slice(prevLen).filter((c) => c.url === "/api/returns");
    if (postCalls.length !== 1) {
      throw new Error(`Expected 1 /api/returns call, got ${postCalls.length}`);
    }
    const body = JSON.parse(postCalls[0].options.body);
    if (body.student_id !== expectedSid || body.book_id !== expectedBid) {
      throw new Error(`Mismatch for case ${i}: expected (${expectedSid}, ${expectedBid}), got (${body.student_id}, ${body.book_id})`);
    }
  }
  console.log("JS_DROPDOWN_OK:" + testLoans.length);
})().catch((err) => {
  console.error(err);
  process.exit(1);
});
"""
            env = {
                **os.environ,
                "API_JS_PATH": str(root / "static" / "js" / "api.js"),
                "REQ_JS_PATH": str(root / "static" / "js" / "requests.js"),
                "TEST_CASES_JSON": json.dumps(cases),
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
                f"Node JS verification failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
            )
            self.assertIn(f"JS_DROPDOWN_OK:{len(cases)}", proc.stdout)


if __name__ == "__main__":
    unittest.main()
