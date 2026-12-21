"""Unit tests for plan parsing and analyzer findings on 12 saved EXPLAIN JSON plans."""

from __future__ import annotations

from typing import Any

from app.engine.analyzer import analyze
from app.engine.plans import from_explain_json, iter_nodes

# 12 realistic PostgreSQL EXPLAIN (FORMAT JSON) plans covering every finding type & negative cases.
SAVED_PLANS: dict[str, dict[str, Any]] = {
    # 1. Seq Scan on large table (99.9% filtered out)
    "01_seq_scan_large": {
        "Plan": {
            "Node Type": "Seq Scan",
            "Relation Name": "orders",
            "Alias": "orders",
            "Startup Cost": 0.0,
            "Total Cost": 4077.0,
            "Plan Rows": 5,
            "Actual Startup Time": 0.05,
            "Actual Total Time": 48.2,
            "Actual Rows": 5,
            "Actual Loops": 1,
            "Filter": "(customer_id = 105)",
            "Rows Removed by Filter": 99995,
        },
        "Planning Time": 0.2,
        "Execution Time": 48.3,
    },
    # 2. Explicit Sort (significant time share over Seq Scan)
    "02_explicit_sort": {
        "Plan": {
            "Node Type": "Sort",
            "Startup Cost": 8200.0,
            "Total Cost": 8250.0,
            "Plan Rows": 20000,
            "Actual Startup Time": 30.0,
            "Actual Total Time": 45.0,
            "Actual Rows": 20000,
            "Actual Loops": 1,
            "Sort Key": ["created_at DESC"],
            "Sort Method": "quicksort",
            "Sort Space Type": "Memory",
            "Plans": [
                {
                    "Node Type": "Seq Scan",
                    "Relation Name": "orders",
                    "Startup Cost": 0.0,
                    "Total Cost": 4077.0,
                    "Plan Rows": 20000,
                    "Actual Startup Time": 0.1,
                    "Actual Total Time": 25.0,
                    "Actual Rows": 20000,
                    "Actual Loops": 1,
                }
            ],
        },
        "Execution Time": 46.0,
    },
    # 3. Sort spilling to disk (external merge Disk)
    "03_sort_disk_spill": {
        "Plan": {
            "Node Type": "Sort",
            "Startup Cost": 50000.0,
            "Total Cost": 52000.0,
            "Plan Rows": 250000,
            "Actual Startup Time": 410.0,
            "Actual Total Time": 520.0,
            "Actual Rows": 250000,
            "Actual Loops": 1,
            "Sort Key": ["total_cents DESC"],
            "Sort Method": "external merge",
            "Sort Space Type": "Disk",
            "Plans": [
                {
                    "Node Type": "Seq Scan",
                    "Relation Name": "orders",
                    "Startup Cost": 0.0,
                    "Total Cost": 12000.0,
                    "Plan Rows": 250000,
                    "Actual Startup Time": 0.1,
                    "Actual Total Time": 120.0,
                    "Actual Rows": 250000,
                    "Actual Loops": 1,
                }
            ],
        },
        "Execution Time": 525.0,
    },
    # 4. Bad row estimate (under-estimated by >10x)
    "04_bad_row_estimate_under": {
        "Plan": {
            "Node Type": "Index Scan",
            "Relation Name": "orders",
            "Index Name": "idx_orders_status",
            "Startup Cost": 0.43,
            "Total Cost": 45.0,
            "Plan Rows": 100,
            "Actual Startup Time": 0.05,
            "Actual Total Time": 65.0,
            "Actual Rows": 90000,
            "Actual Loops": 1,
            "Index Cond": "(status = 'paid'::text)",
        },
        "Execution Time": 66.0,
    },
    # 5. Bad row estimate (over-estimated by >10x)
    "05_bad_row_estimate_over": {
        "Plan": {
            "Node Type": "Seq Scan",
            "Relation Name": "orders",
            "Startup Cost": 0.0,
            "Total Cost": 1500.0,
            "Plan Rows": 5000,
            "Actual Startup Time": 0.1,
            "Actual Total Time": 10.0,
            "Actual Rows": 10,
            "Actual Loops": 1,
            "Filter": "(status = 'rare'::text)",
            "Rows Removed by Filter": 4990,
        },
        "Execution Time": 10.2,
    },
    # 6. Costly Nested Loop with inner Seq Scan
    "06_costly_nested_loop": {
        "Plan": {
            "Node Type": "Nested Loop",
            "Startup Cost": 0.0,
            "Total Cost": 90000.0,
            "Plan Rows": 5000,
            "Actual Startup Time": 1.0,
            "Actual Total Time": 850.0,
            "Actual Rows": 5000,
            "Actual Loops": 1,
            "Plans": [
                {
                    "Node Type": "Seq Scan",
                    "Relation Name": "orders",
                    "Startup Cost": 0.0,
                    "Total Cost": 1000.0,
                    "Plan Rows": 5000,
                    "Actual Startup Time": 0.1,
                    "Actual Total Time": 20.0,
                    "Actual Rows": 5000,
                    "Actual Loops": 1,
                },
                {
                    "Node Type": "Seq Scan",
                    "Relation Name": "order_items",
                    "Startup Cost": 0.0,
                    "Total Cost": 15.0,
                    "Plan Rows": 1,
                    "Actual Startup Time": 0.05,
                    "Actual Total Time": 0.15,
                    "Actual Rows": 1,
                    "Actual Loops": 5000,
                    "Filter": "(order_id = orders.id)",
                },
            ],
        },
        "Execution Time": 855.0,
    },
    # 7. Hash join spilling to disk (Hash Batches > 1)
    "07_hash_join_spill": {
        "Plan": {
            "Node Type": "Hash Join",
            "Startup Cost": 5000.0,
            "Total Cost": 22000.0,
            "Plan Rows": 100000,
            "Actual Startup Time": 80.0,
            "Actual Total Time": 320.0,
            "Actual Rows": 100000,
            "Actual Loops": 1,
            "Plans": [
                {
                    "Node Type": "Seq Scan",
                    "Relation Name": "order_items",
                    "Startup Cost": 0.0,
                    "Total Cost": 6000.0,
                    "Plan Rows": 100000,
                    "Actual Startup Time": 0.1,
                    "Actual Total Time": 60.0,
                    "Actual Rows": 100000,
                    "Actual Loops": 1,
                },
                {
                    "Node Type": "Hash",
                    "Hash Batches": 8,
                    "Startup Cost": 3000.0,
                    "Total Cost": 3000.0,
                    "Plan Rows": 100000,
                    "Actual Startup Time": 70.0,
                    "Actual Total Time": 70.0,
                    "Actual Rows": 100000,
                    "Actual Loops": 1,
                    "Plans": [
                        {
                            "Node Type": "Seq Scan",
                            "Relation Name": "orders",
                            "Startup Cost": 0.0,
                            "Total Cost": 3000.0,
                            "Plan Rows": 100000,
                            "Actual Startup Time": 0.1,
                            "Actual Total Time": 30.0,
                            "Actual Rows": 100000,
                            "Actual Loops": 1,
                        }
                    ],
                },
            ],
        },
        "Execution Time": 325.0,
    },
    # 8. Index Only Scan with high heap fetches
    "08_heap_fetches": {
        "Plan": {
            "Node Type": "Index Only Scan",
            "Relation Name": "orders",
            "Index Name": "idx_orders_customer_created",
            "Startup Cost": 0.43,
            "Total Cost": 120.0,
            "Plan Rows": 5000,
            "Actual Startup Time": 0.05,
            "Actual Total Time": 18.0,
            "Actual Rows": 5000,
            "Actual Loops": 1,
            "Heap Fetches": 4200,
        },
        "Execution Time": 18.5,
    },
    # 9. Clean fast Index Scan (should raise zero findings)
    "09_clean_index_scan": {
        "Plan": {
            "Node Type": "Index Scan",
            "Relation Name": "customers",
            "Index Name": "idx_customers_email",
            "Startup Cost": 0.29,
            "Total Cost": 8.31,
            "Plan Rows": 1,
            "Actual Startup Time": 0.02,
            "Actual Total Time": 0.03,
            "Actual Rows": 1,
            "Actual Loops": 1,
            "Index Cond": "(email = 'user_500@example.com'::text)",
        },
        "Execution Time": 0.06,
    },
    # 10. Tiny table Seq Scan (500 rows — should NOT raise seq_scan_large_table)
    "10_tiny_table_seq_scan": {
        "Plan": {
            "Node Type": "Seq Scan",
            "Relation Name": "tiny_lookup",
            "Startup Cost": 0.0,
            "Total Cost": 10.25,
            "Plan Rows": 1,
            "Actual Startup Time": 0.01,
            "Actual Total Time": 0.08,
            "Actual Rows": 1,
            "Actual Loops": 1,
            "Filter": "(code = 'CODE_0100'::text)",
            "Rows Removed by Filter": 499,
        },
        "Execution Time": 0.1,
    },
    # 11. Low selectivity Seq Scan (90% kept — should NOT raise seq_scan_large_table)
    "11_low_selectivity_seq_scan": {
        "Plan": {
            "Node Type": "Seq Scan",
            "Relation Name": "orders",
            "Startup Cost": 0.0,
            "Total Cost": 4077.0,
            "Plan Rows": 90000,
            "Actual Startup Time": 0.05,
            "Actual Total Time": 35.0,
            "Actual Rows": 90000,
            "Actual Loops": 1,
            "Filter": "(status = 'paid'::text)",
            "Rows Removed by Filter": 10000,
        },
        "Execution Time": 36.0,
    },
    # 12. Estimate-only S1 plan (analyze=False, table_row_estimates supplied)
    "12_estimate_only_s1": {
        "Plan": {
            "Node Type": "Limit",
            "Startup Cost": 4077.06,
            "Total Cost": 4077.07,
            "Plan Rows": 5,
            "Plans": [
                {
                    "Node Type": "Sort",
                    "Startup Cost": 4077.06,
                    "Total Cost": 4077.07,
                    "Plan Rows": 5,
                    "Sort Key": ["created_at DESC"],
                    "Plans": [
                        {
                            "Node Type": "Seq Scan",
                            "Relation Name": "orders",
                            "Startup Cost": 0.0,
                            "Total Cost": 4077.0,
                            "Plan Rows": 5,
                            "Filter": "(customer_id = 105)",
                        }
                    ],
                }
            ],
        },
        "Planning Time": 0.25,
    },
}


def _finding_types(name: str, estimates: dict[str, int] | None = None) -> set[str]:
    plan = from_explain_json(SAVED_PLANS[name])
    return {f.type for f in analyze(plan, table_row_estimates=estimates)}


def test_all_12_saved_plans_produce_expected_findings() -> None:
    assert len(SAVED_PLANS) == 12

    assert "seq_scan_large_table" in _finding_types("01_seq_scan_large")
    assert "explicit_sort" in _finding_types("02_explicit_sort")

    p3 = _finding_types("03_sort_disk_spill")
    assert "explicit_sort" in p3
    assert "sort_disk_spill" in p3

    assert "bad_row_estimate" in _finding_types("04_bad_row_estimate_under")
    assert "bad_row_estimate" in _finding_types("05_bad_row_estimate_over")
    assert "costly_nested_loop" in _finding_types("06_costly_nested_loop")
    assert "hash_join_spill" in _finding_types("07_hash_join_spill")
    assert "heap_fetches" in _finding_types("08_heap_fetches")

    # Negative / clean cases
    assert _finding_types("09_clean_index_scan") == set()
    assert _finding_types("10_tiny_table_seq_scan") == set()
    assert _finding_types("11_low_selectivity_seq_scan") == set()

    # Estimate-only plan uses table_row_estimates
    p12 = _finding_types("12_estimate_only_s1", estimates={"orders": 100_000})
    assert "seq_scan_large_table" in p12
    assert "explicit_sort" in p12


def test_plan_time_shares_and_node_paths() -> None:
    plan = from_explain_json(SAVED_PLANS["03_sort_disk_spill"])
    assert plan.analyzed is True
    nodes = iter_nodes(plan.root)
    assert [n.node_path for n in nodes] == ["0", "0.0"]
    # Sort exclusive time ~400ms out of 525ms -> ~76%
    assert nodes[0].time_share_pct > 70.0
    assert nodes[1].time_share_pct > 20.0
    assert nodes[0].sort_space_type == "Disk"


def test_seq_scan_message_mentions_rows_read_and_kept() -> None:
    plan = from_explain_json(SAVED_PLANS["01_seq_scan_large"])
    findings = analyze(plan)
    assert len(findings) == 1
    msg = findings[0].message
    assert "100,000" in msg
    assert "5" in msg
    assert "orders" in msg
