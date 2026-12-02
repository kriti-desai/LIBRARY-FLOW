"""Comprehensive unit tests for all manual DSA implementations in `dsa/`."""

import unittest

from dsa import (
    HashTable,
    PriorityQueue,
    Queue,
    SinglyLinkedList,
    Stack,
    binary_search,
    bubble_sort,
    linear_search,
    merge_sort,
)
from dsa.searching import binary_search_item, linear_search_all, linear_search_item


class TestSinglyLinkedList(unittest.TestCase):
    def test_append_prepend_and_traversal(self) -> None:
        ll = SinglyLinkedList()
        self.assertTrue(ll.is_empty())
        self.assertEqual(len(ll), 0)

        ll.append({"book_id": "B002", "title": "Algorithms"})
        ll.prepend({"book_id": "B001", "title": "Data Structures"})
        ll.append({"book_id": "B003", "title": "Operating Systems"})

        self.assertFalse(ll.is_empty())
        self.assertEqual(len(ll), 3)
        ids = [b["book_id"] for b in ll.to_list()]
        self.assertEqual(ids, ["B001", "B002", "B003"])

    def test_find_and_update(self) -> None:
        ll = SinglyLinkedList()
        ll.append({"book_id": "B001", "available": 3})
        ll.append({"book_id": "B002", "available": 1})

        found = ll.find_by_key("book_id", "B002")
        self.assertIsNotNone(found)
        self.assertEqual(found["available"], 1)
        self.assertIsNone(ll.find_by_key("book_id", "B999"))

        updated = ll.update(
            lambda b: b["book_id"] == "B001",
            lambda b: {**b, "available": b["available"] - 1},
        )
        self.assertTrue(updated)
        self.assertEqual(ll.find_by_key("book_id", "B001")["available"], 2)
        self.assertFalse(ll.update(lambda b: b["book_id"] == "B999", lambda b: b))

    def test_delete_head_middle_tail(self) -> None:
        ll = SinglyLinkedList()
        for bid in ("B001", "B002", "B003", "B004"):
            ll.append({"book_id": bid})

        # Delete middle
        removed = ll.delete(lambda b: b["book_id"] == "B002")
        self.assertEqual(removed["book_id"], "B002")
        self.assertEqual([b["book_id"] for b in ll], ["B001", "B003", "B004"])

        # Delete head
        removed = ll.delete(lambda b: b["book_id"] == "B001")
        self.assertEqual(removed["book_id"], "B001")
        self.assertEqual(ll.head.data["book_id"], "B003")

        # Delete tail
        removed = ll.delete(lambda b: b["book_id"] == "B004")
        self.assertEqual(removed["book_id"], "B004")
        self.assertEqual(ll.tail.data["book_id"], "B003")

        # Delete last remaining node
        removed = ll.delete(lambda b: b["book_id"] == "B003")
        self.assertEqual(removed["book_id"], "B003")
        self.assertTrue(ll.is_empty())
        self.assertIsNone(ll.head)
        self.assertIsNone(ll.tail)
        self.assertIsNone(ll.delete(lambda b: True))


class TestQueue(unittest.TestCase):
    def test_fifo_operations_and_empty_errors(self) -> None:
        q = Queue()
        self.assertTrue(q.is_empty())
        with self.assertRaises(IndexError):
            q.dequeue()
        with self.assertRaises(IndexError):
            q.peek()

        q.enqueue("S001")
        q.enqueue("S002")
        q.enqueue("S003")

        self.assertEqual(len(q), 3)
        self.assertEqual(q.peek(), "S001")
        self.assertEqual(q.dequeue(), "S001")
        self.assertEqual(q.dequeue(), "S002")
        self.assertEqual(q.dequeue(), "S003")
        self.assertTrue(q.is_empty())

    def test_contains_position_and_remove_matching(self) -> None:
        q = Queue()
        q.enqueue({"student_id": "S001", "book_id": "B001"})
        q.enqueue({"student_id": "S002", "book_id": "B001"})
        q.enqueue({"student_id": "S003", "book_id": "B001"})

        self.assertTrue(q.contains(lambda r: r["student_id"] == "S002"))
        self.assertFalse(q.contains(lambda r: r["student_id"] == "S999"))
        self.assertEqual(q.position_of(lambda r: r["student_id"] == "S002"), 2)
        self.assertEqual(q.position_of(lambda r: r["student_id"] == "S999"), -1)

        removed = q.remove_matching(lambda r: r["student_id"] == "S002")
        self.assertEqual(removed["student_id"], "S002")
        self.assertEqual([r["student_id"] for r in q.to_list()], ["S001", "S003"])
        self.assertEqual(q.position_of(lambda r: r["student_id"] == "S003"), 2)

        q.enqueue_front({"student_id": "S000", "book_id": "B001"})
        self.assertEqual(
            [r["student_id"] for r in q.to_list()], ["S000", "S001", "S003"]
        )
        self.assertEqual(q.peek()["student_id"], "S000")


class TestPriorityQueue(unittest.TestCase):
    def test_priority_and_fifo_tie_breaking(self) -> None:
        pq = PriorityQueue()
        with self.assertRaises(IndexError):
            pq.pop()
        with self.assertRaises(IndexError):
            pq.peek()

        pq.push("Regular-1", priority=3)
        pq.push("Urgent-1", priority=1)
        pq.push("Medium-1", priority=2)
        pq.push("Urgent-2", priority=1)
        pq.push("Regular-2", priority=3)

        self.assertEqual(pq.peek(), "Urgent-1")
        snapshot = pq.to_sorted_list()
        self.assertEqual(
            snapshot,
            ["Urgent-1", "Urgent-2", "Medium-1", "Regular-1", "Regular-2"],
        )
        # Snapshot must be non-destructive
        self.assertEqual(len(pq), 5)

        drained = [pq.pop() for _ in range(len(pq))]
        self.assertEqual(drained, snapshot)
        self.assertTrue(pq.is_empty())

    def test_resize_and_rebalance_fairness(self) -> None:
        pq = PriorityQueue(initial_capacity=2)
        for i in range(25, 0, -1):
            pq.push({"id": i, "wait": 26 - i, "base": 3}, priority=3)
        self.assertEqual(len(pq), 25)

        # Simulate fairness aging: items with larger `wait` get lower (better) score
        pq.rebalance(lambda item: item["base"] - 0.5 * item["wait"])
        top_item = pq.pop()
        self.assertEqual(top_item["id"], 1)  # wait=25 -> lowest effective score

    def test_remove_matching_maintains_heap(self) -> None:
        pq = PriorityQueue()
        for score, label in [(5, "E"), (1, "A"), (3, "C"), (2, "B"), (4, "D")]:
            pq.push(label, priority=score)

        removed = pq.remove_matching(lambda x: x == "B")
        self.assertEqual(removed, "B")
        self.assertEqual(pq.to_sorted_list(), ["A", "C", "D", "E"])


class TestStack(unittest.TestCase):
    def test_lifo_operations(self) -> None:
        stack = Stack()
        self.assertTrue(stack.is_empty())
        with self.assertRaises(IndexError):
            stack.pop()
        with self.assertRaises(IndexError):
            stack.peek()

        stack.push({"tx": 1, "action": "ISSUE"})
        stack.push({"tx": 2, "action": "RETURN"})
        stack.push({"tx": 3, "action": "ISSUE"})

        self.assertEqual(len(stack), 3)
        self.assertEqual(stack.peek()["tx"], 3)
        self.assertEqual([t["tx"] for t in stack.to_list()], [3, 2, 1])

        self.assertEqual(stack.pop()["tx"], 3)
        self.assertEqual(stack.pop()["tx"], 2)
        self.assertEqual(stack.pop()["tx"], 1)
        self.assertTrue(stack.is_empty())


class TestHashTable(unittest.TestCase):
    def test_put_get_update_delete_and_rehash(self) -> None:
        ht = HashTable(initial_capacity=5)
        self.assertTrue(ht.is_empty())

        # Insert enough keys to force collisions and multiple rehashes
        for i in range(40):
            ht.put(f"B{i:03d}", {"book_id": f"B{i:03d}", "copies": i})

        self.assertEqual(len(ht), 40)
        self.assertGreater(ht.bucket_count(), 5)
        self.assertLessEqual(ht.load_factor(), HashTable.MAX_LOAD_FACTOR)

        self.assertIn("B015", ht)
        self.assertEqual(ht.get("B015")["copies"], 15)
        self.assertIsNone(ht.get("B999"))

        # Update existing key
        ht.put("B015", {"book_id": "B015", "copies": 99})
        self.assertEqual(ht.get("B015")["copies"], 99)
        self.assertEqual(len(ht), 40)

        # Delete existing & non-existing keys
        self.assertTrue(ht.delete("B015"))
        self.assertFalse(ht.delete("B015"))
        self.assertNotIn("B015", ht)
        self.assertEqual(len(ht), 39)

        ht.clear()
        self.assertEqual(len(ht), 0)
        self.assertEqual(ht.keys(), [])


class TestSearchingAndSorting(unittest.TestCase):
    def test_merge_sort_and_bubble_sort(self) -> None:
        books = [
            {"book_id": "B003", "title": "OS", "request_count": 5},
            {"book_id": "B001", "title": "DSA", "request_count": 12},
            {"book_id": "B004", "title": "Networks", "request_count": 5},
            {"book_id": "B002", "title": "DBMS", "request_count": 8},
        ]

        # Sort by demand descending using Merge Sort (and check stability on ties)
        by_demand_merge = merge_sort(
            books, key=lambda b: b["request_count"], reverse=True
        )
        self.assertEqual(
            [b["book_id"] for b in by_demand_merge],
            ["B001", "B002", "B003", "B004"],
        )

        # Bubble sort ascending by request_count
        by_demand_bubble = bubble_sort(books, key=lambda b: b["request_count"])
        self.assertEqual(
            [b["book_id"] for b in by_demand_bubble],
            ["B003", "B004", "B002", "B001"],
        )

        # Edge cases
        self.assertEqual(merge_sort([]), [])
        self.assertEqual(bubble_sort([42]), [42])

    def test_binary_search_on_sorted_books(self) -> None:
        books = [
            {"book_id": "B010", "title": "Compilers"},
            {"book_id": "B002", "title": "DBMS"},
            {"book_id": "B007", "title": "AI"},
            {"book_id": "B001", "title": "DSA"},
        ]
        sorted_books = merge_sort(books, key=lambda b: b["book_id"])

        idx = binary_search(sorted_books, "B007", key=lambda b: b["book_id"])
        self.assertEqual(idx, 2)
        self.assertEqual(sorted_books[idx]["title"], "AI")

        self.assertEqual(
            binary_search(sorted_books, "B001", key=lambda b: b["book_id"]), 0
        )
        self.assertEqual(
            binary_search(sorted_books, "B010", key=lambda b: b["book_id"]), 3
        )
        self.assertEqual(
            binary_search(sorted_books, "B999", key=lambda b: b["book_id"]), -1
        )
        self.assertEqual(binary_search([], "B001"), -1)
        self.assertIsNotNone(
            binary_search_item(sorted_books, "B002", key=lambda b: b["book_id"])
        )

    def test_linear_search_for_students(self) -> None:
        students = [
            {"student_id": "S101", "name": "Aarav", "department": "CSE"},
            {"student_id": "S102", "name": "Diya", "department": "ECE"},
            {"student_id": "S103", "name": "Kabir", "department": "CSE"},
        ]

        idx = linear_search(students, "S102", key=lambda s: s["student_id"])
        self.assertEqual(idx, 1)
        self.assertEqual(
            linear_search(students, "S999", key=lambda s: s["student_id"]), -1
        )

        student = linear_search_item(students, "S103", key=lambda s: s["student_id"])
        self.assertEqual(student["name"], "Kabir")

        cse_students = linear_search_all(
            students, predicate=lambda s: s["department"] == "CSE"
        )
        self.assertEqual([s["student_id"] for s in cse_students], ["S101", "S103"])


if __name__ == "__main__":
    unittest.main()
