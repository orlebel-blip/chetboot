# Exercise 2 — Task 2: Sales Continue Over Time

Continue working in the existing homework5 directory on the exercise-2 branch, using the same Supabase project.



Save this prompt as `prompts/06_sales_over_time.md`.



Minimize token usage. Read only relevant files and avoid unnecessary repository-wide reviews.

## Requirements

Extend the simulation so that advancing the clock generates daily sales for every product, following the existing seed's base amount and weekday factors, both before and after March 15.



Follow the instructor's day convention:

- The simulated date represents today, not yet sold.
- Moving from day A to day B generates sales for days A through B−1.
- Deliveries due on a day arrive before that day's sales.
- Actual sales cannot exceed available stock.
- Record unmet demand.
- Inventory must never become negative.
- Avoid duplicate sales records.

## Acceptance criteria

1. Advancing from March 1 to March 8 without orders creates one sales row per product per day for March 1–7.
2. Paper sales must be 20, 22, 20, 20, 22, 24, and 12 reams, totaling 140. On March 8, 20 reams remain.
3. Advancing to March 10 sells the remaining 20 reams on March 8 and records 22 reams of unmet demand on March 9.
4. Deliveries can be sold on their arrival day.
5. Sales continue beyond March 15 using the same weekly pattern.
6. On March 10, `estimate_demand` uses the preceding 90 days, including the newly generated sales.
7. Add tests for these requirements. Update previous tests and demonstrations that assumed clock advancement did not generate sales. Briefly document which changed and why.

## Relevant files

- `002_inventory_seed.sql`
- `003_inventory_order_functions.sql`
- `inventory_receive_due`
- `inventory_tools.py`
- `project_stockout`
- `demand_from_sales`

## Gradio and Colab integration

Synchronize the existing Gradio dashboard with the new simulation behavior.

- Advancing the clock through the UI must execute the new sales logic.
- Automatically refresh inventory quantities, stockout indicators, simulated date, purchase orders, and relevant dashboard metrics.
- Display unmet demand clearly where appropriate.
- Preserve the existing four tabs, design, controls, Markdown rendering, and conversation persistence.
- Keep tables, labels, and controls consistently aligned.
- Fix the existing Gradio startup issue: `OSError: Cannot find empty port in range: 7860-7860`.
- Ensure safe relaunching and correct port handling with the private Colab proxy.
- Do not redesign the interface or add unrelated features.

## Constraints

- Every database change must be implemented through a new migration.
- Preserve the existing Supabase project.
- Never expose arbitrary SQL to the model.
- Reset and clock advancement remain human-only controls.
- Preserve the original 13 model-facing tools, security restrictions, and unrelated business rules.
- Do not downgrade dependencies or model versions.
- Do not modify the original Exercise 1 notebook.
- Do not start Task 3.

## Validation and delivery

Run `python -m pytest -q`.



Regenerate and validate `inventory_agent_extended_colab.ipynb`, ensuring that all updated Python code, UI changes, and required setup are included.



Ensure the notebook is ready to run directly in Google Colab without manual code editing. Clearly document any required database migration step.



Use disposable databases for destructive tests. Do not reset my active hosted simulation.



Avoid unnecessary browser automation. I will perform the manual Colab UI checks.



Provide a concise report containing:

- Changes implemented.
- Test results.
- Updated previous tests and demonstrations.
- Remaining limitations.
- Brief answers to the instructor's discussion questions:
  - How does unmet demand affect future demand estimates when sales history records actual sales rather than customer demand?
  - Is March 15 still an appropriate planning horizon when the simulation continues beyond that date?

Do not commit or push until I approve.Ensure that running the extended notebook in Google Colab automatically launches the Gradio interface and displays a clickable URL to open the dashboard in a separate browser tab. Preserve conversation persistence and the Reload dashboard button. Prefer a secure private URL. If a private standalone URL is not supported, explain the limitation before enabling public sharing. Do not downgrade dependencies or make unrelated changes.
