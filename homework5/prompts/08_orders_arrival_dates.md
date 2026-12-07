# Exercise 2 — Task 4: Orders Count From the Day They Arrive

Continue in the existing `homework5` directory on the `exercise-2` branch, using the same Supabase project.

Save this prompt as `prompts/08_orders_arrival_dates.md`.

Minimize token usage. Inspect only relevant files and reuse existing logic.

## Goal

Fix `reorder_point` and `plan_orders` in `inventory_tools.py` so that incoming orders count toward available inventory only from their expected arrival date.

Reuse the existing date-aware logic in `project_stockout` wherever appropriate.

Do not treat future deliveries as currently available stock or allow late deliveries to hide earlier shortages.

## Instructor acceptance tests

Implement and verify all of the following:

1. **Reorder point**
   - Paper on hand: 80 reams.
   - Existing sent order: 200 reams arriving March 12.
   - Lead time: 3 days.
   - Projected stockout: March 5.
   - `reorder_point` must report that paper is below its reorder point.
2. **Order planning with a late delivery**
   - Paper on hand: 160 reams.
   - Existing sent order: 200 reams arriving March 12.
   - Remaining budget: $300.
   - `plan_orders` must warn that the planned quantity covers less than the deadline needs.
3. **Delivery after the deadline**
   - The same warning must appear when the existing order arrives after March 15.
4. **Regression without incoming orders**
   - In the Disruption scenario, with North's reported delay and no incoming orders, the plan must still propose exactly 520 reams from West for $2,937.
5. All previous tests must continue to pass.

## Planning behavior

- Respect the existing day convention: deliveries arrive before that day's sales.
- Account for incoming quantities according to their arrival dates.
- Preserve existing demand calculations, budget constraints, supplier restrictions, pack sizes, and quantity caps.
- Do not double-count incoming orders.
- Distinguish between insufficient coverage through the deadline and shortages that occur before a delivery can arrive.
- Clearly report unavoidable pre-delivery shortages rather than implying that a later delivery resolves them retroactively.
- Do not hardcode the acceptance-test results.

## Gradio and Colab

- Ensure the existing dashboard and agent use the corrected tool logic.
- Preserve the existing Inventory Position display as a descriptive metric, but do not use it alone to determine time-dependent shortages.
- Make relevant shortage and coverage warnings clear in agent responses and existing dashboard sections where applicable.
- Preserve the current design, alignment, four tabs, supplier messages, and conversation persistence.
- Preserve the clickable dashboard link, private iframe, Reload dashboard button, and available-port handling.
- Regenerate and validate the extended Colab notebook.

Do not redesign the interface or introduce unrelated features.

## Constraints

- Preserve Tasks 1–3 and all 13 model-facing tools.
- Preserve existing tool contracts wherever possible.
- Do not modify the original Exercise 1 notebook.
- Do not downgrade dependencies or model versions.
- Avoid database changes unless genuinely necessary. Any required database change must use a new migration.
- Never expose arbitrary SQL to the model.
- Reset and clock advancement must remain human-only controls.
- Preserve all existing security rules.
- Do not enable public sharing.

## Validation

Add focused tests for all instructor acceptance criteria.

Run `python -m pytest -q`, regenerate the extended notebook, and validate it.

Use disposable databases if required. Do not modify hosted Supabase without approval.

Provide a concise report containing:

- Changes made.
- Actual versus expected results for each acceptance test.
- Total passed, failed, and skipped tests.
- Notebook validation status.
- Whether a database migration is required.
- Simple instructions for manual verification in Colab.
- Remaining limitations.

Briefly answer the instructor's discussion questions:

- Which mistake costs more here: protecting too much inventory or too little?
- How should the agent report shortages that cannot be covered before an order arrives?

Avoid unnecessary browser automation and repeated test runs. I will perform the manual UI checks.

Do not commit, push, or start Task 5 until I approve.
