# Exercise 2 Task 4 run log

- The reorder-point check flagged paper with 80 reams on hand, a three-day lead, and 200 reams due March 12. The projected stockout was March 5.
- With 160 reams on hand and $300 remaining, a 200-ream delivery due March 12 or March 16 triggered a deadline coverage warning and a March 9 shortage. The uncovered planning quantities were 60 and 180 reams, respectively.
- Validation completed with 41 tests passed, zero failed, zero skipped, and 18 passing subtests on disposable databases. The regenerated extended notebook passed structure and syntax validation. Live Colab rendering is pending. No database migration is required.

## Disruption regression requires instructor clarification

**Status: Unmet.** The instructor expects 520 reams from West for $2,937. The [recorded Exercise 1 Colab run](stage4_report.md#run-status) ordered 180 reams from West for $1,018, which matches Task 4.

- The [original notebook](inventory_agent_colab.ipynb) and [current planner](inventory_service.py) use the same coverage formula. The [scenario seed](migrations/20261129091345_inventory_stage1.sql) starts March 1 with 160 reams, 40 reams of safety stock, and historical demand averaging 20 reams per day. With no incoming orders, inclusive coverage through March 15 gives `15 × 20 + 40 − 160 = 180` reams, already a multiple of West's 20-ream pack. North's reported 21-day lead misses the deadline. West's three-day lead gives a March 4 arrival.
- The [seed and pricing function](migrations/20261129091345_inventory_stage1.sql) give West a $5.60 unit price, a $10 order fee, and free shipping at $1,000 in merchandise. The total for 180 reams is `180 × $5.60 + $10 = $1,018`. At 520 reams it would be `520 × $5.60 + $10 = $2,922`, $15 below the expected total.

The business rules, seed data, coverage formula, and supplier pricing were preserved. The instructor's reference fixture and its coverage and pricing breakdown are needed to reconcile the expectation.

### Reference comparison

The [instructor's reference planner](https://github.com/ronihorowitz/tools-use-inventory-example/blob/main/inventory_tools.py) starts at the feasible economic order quantity (EOQ) recommendation and uses deadline coverage as the first floor when reducing quantities to fit the budget. Our planner starts at deadline coverage. Its separate EOQ tool does not set the planned quantity. Both approaches fit the original [Stage 2](prompt2.docx) and [Stage 4](prompt4.docx) instructions, which require an urgency-first heuristic and selection of West based on North's reported delay, without prescribing an exact Disruption quantity or total.

The expected reference result can be reconstructed with a $25 West order fee and a 25% holding rate. Annual demand of 7,300 and unit price of $5.60 give `√(2 × 7,300 × 25 ÷ (5.60 × 0.25)) ≈ 510.60`, rounded up to 520 in packs of 20. With free shipping, `520 × $5.60 + $25 = $2,937`. The reference planner was verified, but its seed file was inaccessible, so those pricing and holding-rate inputs remain inferred. The exact Task 4 numerical criterion remains **unmet pending instructor clarification**.
