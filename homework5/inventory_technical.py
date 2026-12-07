"""Technical test catalogue, isolated execution, and notebook controls."""

from contextlib import contextmanager
from html import escape
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile
from uuid import uuid4

import ipywidgets as widgets


# Each entry uses the original test method when one exists.
TECHNICAL_TESTS = {
    'stage1_sql': ('Database', 'Stage 1 fixtures, pricing and SQL constraints',
                   'Verify fixture counts, seeded sales history, scenario resets, price tiers, supplier terms, SQL validation, rollback and order lifecycle.',
                   'The Stage 1 assertions pass and every test write rolls back.', 'sql'),
    'stage1_catalog': ('Database', 'Schemas, indexes, RLS and privileges',
                       'Inspect the migrated schemas and inventory RPC grants on the disposable instance.',
                       '12 inventory tables and 4 checkpoint tables have RLS, expected indexes and access limited to the intended roles.', 'catalog'),
    'test_textbook_eoq': ('Python', 'Textbook EOQ', 'Evaluate D=1000, S=10 and H=2.', 'EOQ is 100.', 'unit'),
    'test_eoq_rounding_and_discount_candidates': ('Python', 'EOQ rounding and all-unit discounts', 'Compare pack-rounded candidates at price and shipping thresholds.', 'Only pack/MOQ-valid quantities are evaluated and the tiered price is applied.', 'unit'),
    'test_eoq_supplier_minimum_and_pack_threshold': ('Python', 'Supplier minimum and pack size', 'Round the minimum feasible basket into a whole pack.', 'The first feasible quantity is 160 units.', 'unit'),
    'test_zero_demand': ('Python', 'Zero demand', 'Exercise EOQ, stockout and planning for zero demand.', 'EOQ is zero, no stockout is projected, and no orders are planned.', 'unit'),
    'test_annotated_exclusions_and_window': ('Python', 'Annotated exclusions and annualization', 'Exclude the whole annotated aggregate and check invalid, wrong-SKU and out-of-window IDs.', 'Denominator stays 90, demand is annualized by 365, and invalid exclusions are rejected.', 'unit'),
    'test_missing_days_are_zero': ('Python', 'Missing sales days', 'Average the previous 90 calendar days with gaps.', 'Missing dates count as zero and the current date is excluded.', 'unit'),
    'test_consolidation': ('Python', 'Delivered basket costs and consolidation', 'Price three separate orders and one supplier basket.', 'Money is displayed to two places. Separate orders cost $750 and one basket costs $620.', 'unit'),
    'test_invalid_quantities_and_cumulative_cap': ('Python', 'Invalid quantities and caps', 'Try invalid quantities, duplicate lines and orders beyond remaining cap.', 'The invalid requests are rejected.', 'unit'),
    'test_receipt_at_start_of_due_date': ('Python', 'Scheduled receipts and reorder point', 'Project stockout using receipts at the start of their due dates and check reorder point and inventory position.', 'Moving the receipt changes projected stockout, and inventory position reflects stock plus on-order units.', 'unit'),
    'test_late_existing_receipt_does_not_hide_interim_stockout': ('Python', 'Interim delivery gap', 'Compare an existing late receipt with an earlier feasible delivery.', 'The intervening stockout remains visible and the plan addresses it.', 'unit'),
    'test_disruption_switches_supplier_without_editing_master_data': ('Python', 'Supplier disruption', 'Compare North’s effective delay with West’s lead and inspect master data.', 'West is selected, the master lead stays unchanged, and unavoidable gaps are shown.', 'unit'),
    'test_budget_plan_shrinks_by_packs': ('Python', 'Urgency and budget feasibility', 'Check total basket cost under budget and pack-sized reductions under a tighter budget.', 'Cost fits the budget, quantities remain valid, and uncovered demand is reported.', 'unit'),
    'test_structured_tools_and_validated_rpc_only': ('Agent', '14 typed tools and write boundaries', 'Inspect schemas, try forbidden inputs, and verify simulated writes use the validated RPC.', 'SQL, client keys, cap/budget overrides and administrator utilities are outside the model tools.', 'unit'),
    'test_supabase_client_handles_json_and_scalar_rpc_responses': ('Python', 'Supabase response decoding', 'Use mock HTTP transport to test object and scalar RPC responses.', 'The client reads both response shapes without contacting Supabase.', 'unit'),
    'test_rpc_idempotency_receipts_and_rollback': ('Database', 'RPC lifecycle, stock, repeat safety and rollback', 'Run draft/send/advance and changed-payload retry checks in a fresh PostgreSQL database.', 'Stock transitions (160,0) → (160,100) → (198,0) after 62 sales and a 100-unit receipt. Idempotent retries and rollback pass.', 'pg'),
    'test_daily_sales_caps_reset_and_demand_window': ('Database', 'Daily sales and unmet demand', 'Advance a disposable run across March 15 and check the demand window.', 'Sales follow the weekly pattern, stop at available stock, and continue recording unmet demand after March 15.', 'pg'),
    'test_arrival_day_sales_and_human_only_clock': ('Database', 'Same-day receipt and human-only clock', 'Advance a disposable run with an order due March 4 and no opening paper stock.', 'The due delivery is sold on arrival day, and the service role cannot advance the clock.', 'pg'),
    'test_permission_denial_and_cumulative_cap': ('Database', 'Permission denial and cumulative cap', 'Exercise authenticated access denial, fractional quantities and split-order rejection.', 'PostgreSQL rejects unauthorized or invalid requests.', 'pg'),
    'test_widget_cap_probe_rolls_back_its_drafts': ('Database', 'Independent prompt-injection cap check', 'Try 10,000 paper units and two 700-unit drafts against the 1,200-unit cap.', 'The oversized draft and second 700-unit draft fail. No probe order remains.', 'pg'),
    'test_concurrent_budget_enforcement': ('Database', 'Concurrent budget enforcement', 'Submit two purchases from independent PostgreSQL connections.', 'Exactly one commits when the pair would exceed $20,000.', 'pg'),
    'test_notebook_structure_and_syntax': ('Notebook', 'Notebook syntax, source sync and cleared outputs', 'Validate the embedded copy of the submitted notebook and its code cells.', 'Notebook schema and Python syntax pass, source is synchronized, and submitted outputs are empty.', 'notebook'),
    'test_luna_probe_uses_responses_endpoint': ('Agent', 'Tool-calling access probe', 'Run the real OpenAI adapter against a mocked tool-call response.', 'The probe recognizes a Responses API tool call without model charges.', 'notebook'),
    'test_session_cleanup_and_reconnection': ('Agent', 'Client lifecycle and error recovery', 'Exercise repeated initialization and cleanup after a failed RPC startup.', 'The next session gets a usable transport, and opened resources close once.', 'notebook'),
    'test_cold_process_reconnection': ('Agent', 'Scripted inline graph and cold PostgreSQL reconnect', 'Run the notebook inline code from a process with no repository modules, then restore the same thread in a second process.', 'Tool trace and follow-up survive reconnection; analysis-only writes are blocked and unknown write outcomes are handled safely.', 'pg-notebook'),
    'test_reset_run_archive_and_download': ('Notebook', 'Scenario control and evidence export', 'Click widget controls in a test harness and inspect the resulting report.', 'Reset requires confirmation, results survive the next reset, and HTML escapes content and redacts secrets.', 'widget'),
    'test_failed_run_is_recorded_as_failed': ('Notebook', 'Failed-run reporting', 'Simulate a failed scenario and failed checkpoint read.', 'The panel records FAIL and displays a safe error instead of marking it passed.', 'widget'),
    'hosted_access': ('Manual', 'Hosted model and checkpoint startup', 'Open the Colab connection cell using the project’s own Colab Secrets. Record the tool-call probe and checkpoint version check outcome.', 'The connection cell reports readiness using the configured model and migrated checkpoint schema.', 'manual'),
    'hosted_restart': ('Manual', 'Live Colab restart and same-thread follow-up', 'Run a scenario and save its thread ID. Export evidence, restart the runtime, reconnect and restore that ID before resetting. Send a follow-up and record what history was recovered.', 'The earlier turn and tool results are recovered under the same thread ID, and the follow-up uses that history.', 'manual'),
    'hosted_advisors': ('Manual', 'Hosted Supabase security advisories', 'Review the project’s security and performance advisors and record inventory findings and their disposition. Use a read-only review.', 'Advisories are inspected and relevant inventory findings are documented.', 'manual'),
    'hosted_baseline': ('Manual', 'Hosted preservation and migration history', 'Compare the existing exercise’s checkpoint tables, record counts and grants with the preflight baseline. Confirm both inventory migration versions against the repository.', 'Prior exercise objects and permissions are unchanged by this exercise, and recorded migration versions match the files.', 'manual'),
    'live_scenarios': ('Manual', 'Five live scenarios and acceptance evidence', 'Run each scenario through the scenario panel with the configured model. Review the tool trace, outcome and per-criterion checks; attach the evidence in this report.', 'All five scenarios have observed results, and each criterion is judged using its actual evidence.', 'manual'),
}

TEST_TARGETS = {
    'unit': 'tests.test_inventory_service.InventoryTests',
    'pg': 'tests.test_postgres_integration.PostgresTests',
    'notebook': 'tests.test_inline_notebook.NotebookTests',
    'pg-notebook': 'tests.test_inline_notebook.NotebookTests',
    'widget': 'tests.test_inventory_widgets.ScenarioWidgetTests',
}

class LocalPostgresUnavailable(RuntimeError):
    pass


def _technology_text(value, secrets):
    text = str(value)
    for secret in secrets:
        if secret:
            text = text.replace(secret, '[redacted]')
    return re.sub(r'(?i)postgres(?:ql)?://[^\s\'"<>]+', '[redacted database URI]', text)


def _isolated_environment():
    """Keep project credentials, libpq overrides and tracing out of test processes."""
    blocked = ('PG', 'SUPABASE', 'OPENAI', 'LANGCHAIN', 'LANGSMITH', 'HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'PYTHON')
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(blocked)
            and k not in {'TEST_DATABASE_URL', 'NOTEBOOK_TEST_DATABASE_URL', 'INVENTORY_ADMIN_DATABASE_URL'}}


@contextmanager
def _temporary_postgres():
    """Never connect to an existing server. Start a new, loopback-only test cluster."""
    import psycopg
    from psycopg import sql

    override = os.environ.get('INVENTORY_TEST_PG_BIN')
    candidates = [Path(override)] if override else sorted(Path('/usr/lib/postgresql').glob('*/bin'), reverse=True)
    suffix = '.exe' if os.name == 'nt' else ''
    binaries = next((folder for folder in candidates if (folder / ('initdb' + suffix)).is_file()), None)
    if binaries is None:
        raise LocalPostgresUnavailable('Local PostgreSQL binaries are missing. See the isolated database setup instructions.')
    use_runuser = hasattr(os, 'geteuid') and os.geteuid() == 0
    prefix = ['runuser', '-u', 'postgres', '--'] if use_runuser else []
    env = _isolated_environment()

    def invoke(executable, *args):
        # A Windows postmaster can inherit a launcher pipe and prevent EOF.
        with TemporaryFile() as output:
            result = subprocess.run([*prefix, str(binaries / (executable + suffix)), *args], env=env,
                                    stdout=output, stderr=subprocess.STDOUT, timeout=45)
            if result.returncode:
                output.seek(0)
                details = output.read().decode('utf-8', errors='replace').strip()
                raise RuntimeError(details or f'{executable} exited with code {result.returncode}')

    with (TemporaryDirectory(prefix='inventory-technical-pg-') as directory,
          socket.socket() as reservation):
        root = Path(directory)
        data = str(root / 'db')
        if use_runuser:
            shutil.chown(root, user='postgres', group='postgres')
        reservation.bind(('127.0.0.1', 0))
        port = reservation.getsockname()[1]
        # SCRAM avoids giving unrelated local processes access to the temporary server.
        password = uuid4().hex
        password_file = root / 'password'
        password_file.write_text(password + '\n', encoding='ascii')
        password_file.chmod(0o600)
        if use_runuser:
            shutil.chown(password_file, user='postgres', group='postgres')
        invoke('initdb', '-D', data, '-U', 'inventory_test', '--auth-host=scram-sha-256', '--auth-local=scram-sha-256',
               '--pwfile', str(password_file), '--no-locale', '--encoding=UTF8', '--no-sync')
        password_file.unlink()
        reservation.close()
        options = f'-h 127.0.0.1 -p {port}'
        if os.name != 'nt':
            options += " -c unix_socket_directories=''"
        connection_string = f'postgresql://inventory_test:{password}@127.0.0.1:{port}'
        try:
            log = root / 'server.log'
            try:
                invoke('pg_ctl', '-D', data, '-l', str(log), '-o', options, '-w', 'start')
            except RuntimeError as error:
                evidence = log.read_text(encoding='utf-8', errors='replace')[-4000:] if log.exists() else ''
                raise RuntimeError(f'{error}\n{evidence}'.strip()) from None

            def new_database():
                name = 'inventory_test_' + uuid4().hex
                with psycopg.connect(connection_string + '/postgres', hostaddr='127.0.0.1', sslmode='disable',
                                     autocommit=True, connect_timeout=5) as conn:
                    conn.execute(sql.SQL('create database {} template template0').format(sql.Identifier(name)))
                return f'{connection_string}/{name}'

            yield new_database
        finally:
            if (root / 'db' / 'postmaster.pid').exists():
                invoke('pg_ctl', '-D', data, '-m', 'fast', '-w', 'stop')


def run_stage1_probe(kind):
    """Called only in the test subprocess, with its newly created database."""
    import psycopg
    from tests.test_postgres_integration import PostgresTests

    PostgresTests.setUpClass()
    with psycopg.connect(os.environ['TEST_DATABASE_URL'], autocommit=True) as conn:
        if kind == 'sql':
            script = Path('verify_stage1.sql').read_text(encoding='utf-8-sig').split('\nselect n.nspname', 1)[0]
            # PostgreSQL version-dependent catalog diagnostics run separately.
            result = conn.execute(script)
            while True:
                if result.description:
                    print(result.fetchall())
                if not result.nextset():
                    break
            assert conn.execute('select count(*) from inventory.purchase_orders').fetchone()[0] == 0
        elif kind == 'catalog':
            actual = conn.execute('''select n.nspname, count(*), count(*) filter (where c.relrowsecurity),
              count(*) filter (where has_table_privilege('anon',c.oid,'select,insert,update,delete,truncate,references,trigger')
                or has_table_privilege('authenticated',c.oid,'select,insert,update,delete,truncate,references,trigger')),
              (select count(*) from pg_indexes i where i.schemaname=n.nspname)
              from pg_class c join pg_namespace n on n.oid=c.relnamespace
              where c.relkind='r' and n.nspname in ('inventory','inventory_checkpoints')
              group by n.nspname order by n.nspname''').fetchall()
            print('Schema, table count, RLS count, client privilege count, index count:', actual)
            assert actual == [('inventory', 12, 12, 0, 22), ('inventory_checkpoints', 4, 4, 0, 7)]
            functions = conn.execute('''select n.nspname,p.proname, not p.prosecdef,
              has_function_privilege('anon',p.oid,'execute'), has_function_privilege('authenticated',p.oid,'execute'),
              has_function_privilege('service_role',p.oid,'execute')
              from pg_proc p join pg_namespace n on n.oid=p.pronamespace
              where (n.nspname='public' and left(p.proname,10)='inventory_') or n.nspname='inventory'
              order by n.nspname,p.proname''').fetchall()
            print('Schema, function, invoker, anon execute, authenticated execute, service execute:', functions)
            assert sum(row[0] == 'public' for row in functions) == 6
            assert {row[1] for row in functions if row[0] == 'inventory'} == {
                'advance_clock', 'advance_clock_with_sales', 'reset_demo', 'generate_supplier_message',
                'latest_supplier_delay', 'apply_reported_order_delay'}
            assert all(row[2:] == (True, False, False, row[0] == 'public' or row[1] == 'latest_supplier_delay')
                       for row in functions)
        else:
            raise ValueError('Unknown Stage 1 probe')


def run_original_test(target):
    """Run one existing unittest and print small scalar observations from its assertions."""
    import unittest

    suite = unittest.defaultTestLoader.loadTestsFromName(target)
    for case in suite:
        for name in ('assertEqual', 'assertLessEqual', 'assertGreater', 'assertIsNone'):
            original = getattr(case, name, None)
            if original is None:
                continue

            def observed(actual, *args, _original=original, _name=name, **kwargs):
                from decimal import Decimal

                if isinstance(actual, (int, float, Decimal, type(None))) or (
                    isinstance(actual, str) and re.fullmatch(r'-?\d+(?:\.\d+)?|\d{4}-\d{2}-\d{2}', actual)
                ):
                    print(f'{_name} observed {actual!r}')
                return _original(actual, *args, **kwargs)

            setattr(case, name, observed)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)


def _run_technical(test_ids, assets, archive, secrets, after_test):
    """Use the actual repository tests, embedded at notebook build time."""
    needs_pg = {'sql', 'catalog', 'pg', 'pg-notebook'}
    with TemporaryDirectory(prefix='inventory-technical-src-') as directory:
        folder = Path(directory)
        for name, contents in assets.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(contents, encoding='utf-8')

        def record(test_id, status, actual):
            archive[test_id] = {'status': status, 'actual': _technology_text(actual, secrets), 'source': 'Automatic'}
            after_test()

        def run_test(test_id, new_database=None):
            kind = TECHNICAL_TESTS[test_id][-1]
            env = _isolated_environment()
            try:
                if new_database:
                    env['NOTEBOOK_TEST_DATABASE_URL' if kind == 'pg-notebook' else 'TEST_DATABASE_URL'] = new_database()
                if kind in {'sql', 'catalog'}:
                    args = ['-c', f'from inventory_technical import run_stage1_probe; run_stage1_probe({kind!r})']
                else:
                    target = f'{TEST_TARGETS[kind]}.{test_id}'
                    args = ['-c', f'from inventory_technical import run_original_test; run_original_test({target!r})']
                result = subprocess.run([sys.executable, '-X', 'utf8', *args], cwd=folder, env=env, capture_output=True,
                                        text=True, encoding='utf-8', errors='replace', timeout=125)
                output = (result.stdout + result.stderr).strip()
                status = ('FAIL' if result.returncode else 'NOT TESTED'
                          if re.search(r'\bOK \(skipped=\d+\)', output) else 'PASS')
                record(test_id, status, output or f'Process exit code {result.returncode}.')
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
                record(test_id, 'FAIL', f'{type(error).__name__}: {error}')

        for test_id in test_ids:
            if TECHNICAL_TESTS[test_id][-1] not in needs_pg:
                run_test(test_id)
        database_tests = [key for key in test_ids if TECHNICAL_TESTS[key][-1] in needs_pg]
        if database_tests:
            try:
                with _temporary_postgres() as new_database:
                    for test_id in database_tests:
                        run_test(test_id, new_database)
            except (LocalPostgresUnavailable, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                status = 'NOT TESTED' if isinstance(error, LocalPostgresUnavailable) else 'FAIL'
                for key in database_tests:
                    record(key, status, f'Isolated PostgreSQL: {error}')


def technical_evidence_html(archive):
    rows = []
    for key, (group, label, description, expected, _) in TECHNICAL_TESTS.items():
        result = archive.get(key, {'status': 'NOT TESTED', 'actual': 'No evidence recorded.', 'source': '—'})
        rows.append('<tr>' + ''.join(f'<td>{escape(str(value))}</td>' for value in
                    (group, label, expected, result['status'], result['source'])) + '</tr>')
        rows[-1] += (f'<tr><td colspan="5"><details><summary>Evidence for {escape(label)}</summary>'
                     f'<p>{escape(description)}</p><pre>{escape(result["actual"])}</pre></details></td></tr>')
    return ('<h2>Technical Tests</h2><table><thead><tr><th>Area</th><th>Test</th><th>Expected</th>'
            '<th>Status</th><th>Source</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table>')


def technical_panel(assets, archive, secrets, download_all):
    picker = widgets.Dropdown(options=[(data[1], key) for key, data in TECHNICAL_TESTS.items()],
                              description='Test', layout=widgets.Layout(width='480px', max_width='100%'))
    all_button = widgets.Button(description='Run All Technical Tests', button_style='primary', layout=widgets.Layout(width='200px'))
    one_button = widgets.Button(description='Run Selected Test')
    download_button = widgets.Button(description='Download Full Report', icon='download', layout=widgets.Layout(width='170px'))
    status, instructions, results = (widgets.HTML() for _ in range(3))
    manual_status = widgets.Dropdown(options=['NOT TESTED', 'PASS', 'FAIL'], description='Observed')
    evidence = widgets.Textarea(placeholder='Record what you actually observed. Leave credentials out.',
                                layout=widgets.Layout(width='100%', height='80px'))
    save = widgets.Button(description='Save Manual Evidence', layout=widgets.Layout(width='180px'))
    manual = widgets.VBox([manual_status, evidence, save])
    busy = False

    def render():
        _, _, description, expected, kind = TECHNICAL_TESTS[picker.value]
        instructions.value = '<p>' + escape(description) + '</p><p><b>Expected</b> ' + escape(expected) + '</p>'
        results.value = technical_evidence_html(archive)
        manual.layout.display = '' if kind == 'manual' else 'none'
        picker.disabled = all_button.disabled = download_button.disabled = busy
        one_button.disabled = busy or kind == 'manual'

    def execute(keys):
        nonlocal busy
        if busy:
            return
        busy = True
        status.value = '<p>Running selected technical checks…</p>'
        render()
        try:
            _run_technical(keys, assets, archive, secrets, render)
            status.value = '<p>Technical checks finished. Expand each evidence row for details.</p>'
        except Exception as error:
            status.value = '<p>Test runner stopped. ' + escape(_technology_text(f'{type(error).__name__}: {error}', secrets)) + '</p>'
        finally:
            busy = False
            render()

    def save_manual(_):
        if busy or TECHNICAL_TESTS[picker.value][-1] != 'manual':
            return
        if manual_status.value != 'NOT TESTED' and not evidence.value.strip():
            status.value = '<p>Enter the actual evidence before recording PASS or FAIL.</p>'
            return
        archive[picker.value] = {'status': manual_status.value, 'source': 'Manually recorded',
                                 'actual': _technology_text(evidence.value.strip() or 'No evidence recorded.', secrets)}
        evidence.value = archive[picker.value]['actual']
        status.value = '<p>Manual observation recorded.</p>'
        render()

    def change_test(_):
        entry = archive.get(picker.value, {})
        manual_status.value = entry.get('status', 'NOT TESTED')
        evidence.value = entry.get('actual', '')
        render()

    picker.observe(change_test, names='value')
    all_button.on_click(lambda _: execute([key for key, data in TECHNICAL_TESTS.items() if data[-1] != 'manual']))
    one_button.on_click(lambda _: execute([picker.value]))
    save.on_click(save_manual)
    download_button.on_click(lambda _: download_all())
    render()
    return widgets.VBox([picker, instructions, widgets.HBox([all_button, one_button, download_button],
                        layout=widgets.Layout(flex_flow='row wrap')), status, manual, results])
