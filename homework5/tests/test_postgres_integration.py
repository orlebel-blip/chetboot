"""Run only against an explicitly configured, disposable empty PostgreSQL database."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from os import getenv
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase, skipUnless

import psycopg
from psycopg import errors, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


TEST_DATABASE_URL = getenv('TEST_DATABASE_URL')
MIGRATIONS = Path(__file__).resolve().parents[1] / 'migrations'


def draft(connection, run_id, supplier, key, sku, quantity):
    return connection.execute('select public.inventory_create_draft(%s, %s, %s, %s)',
                              (run_id, supplier, key, Jsonb([{'sku': sku, 'quantity': quantity}]))).fetchone()[0]


CANCEL = 'select public.inventory_cancel_order(%s,%s,%s)'
SEND = 'select public.inventory_send_order(%s,%s)'
SNAPSHOT = 'select public.inventory_planning_snapshot(%s)'


@skipUnless(TEST_DATABASE_URL, 'Set TEST_DATABASE_URL to an empty, disposable PostgreSQL database')
class PostgresTests(TestCase):
    @classmethod
    def setUpClass(cls):
        with psycopg.connect(TEST_DATABASE_URL) as connection:
            is_empty = connection.execute("""
                select not exists (
                  select from pg_namespace
                  where nspname not in ('information_schema','public') and nspname !~ '^pg_'
                ) and not exists (
                  select from pg_depend d
                  where d.refclassid = 'pg_namespace'::regclass and d.refobjid = 'public'::regnamespace
                ) and not exists (select from pg_extension where extname <> 'plpgsql')
            """).fetchone()[0]
            if not is_empty:
                raise RuntimeError('TEST_DATABASE_URL must point to an empty, disposable database')
            for role, attributes in [('anon', 'NOLOGIN'), ('authenticated', 'NOLOGIN'), ('service_role', 'NOLOGIN BYPASSRLS')]:
                exists = connection.execute('select 1 from pg_roles where rolname = %s', (role,)).fetchone()
                if not exists:
                    connection.execute(sql.SQL('create role {} {}').format(sql.Identifier(role), sql.SQL(attributes)))
            for migration in sorted(MIGRATIONS.glob('*.sql')):
                connection.execute(migration.read_text(encoding='utf-8-sig'))

    def test_rpc_idempotency_receipts_and_rollback(self):
        with psycopg.connect(TEST_DATABASE_URL) as connection:
            run_id = connection.execute('select run_id from inventory.demo_state').fetchone()[0]
            connection.execute('set local role service_role')
            order = draft(connection, run_id, 'west', 'rollback-smoke', 'paper', 100)
            self.assertEqual(order['total'], 590)
            self.assertEqual(draft(connection, run_id, 'west', 'rollback-smoke', 'paper', 100), order)
            with self.assertRaisesRegex(errors.InvalidParameterValue, 'idempotency_payload_changed'), connection.transaction():
                draft(connection, run_id, 'west', 'rollback-smoke', 'paper', 120)
            snapshot_query = 'select public.inventory_planning_snapshot(%s)'
            draft_snapshot = connection.execute(snapshot_query, (run_id,)).fetchone()[0]
            self.assertEqual(draft_snapshot['receipts'], [])
            self.assertEqual((draft_snapshot['products'][0]['on_hand'], draft_snapshot['products'][0]['on_order']), (160, 0))
            send_query = 'select public.inventory_send_order(%s, %s)'
            params = (run_id, order['id'])
            sent = connection.execute(send_query, params).fetchone()[0]
            self.assertEqual(connection.execute(send_query, params).fetchone()[0], sent)
            self.assertEqual(connection.execute(snapshot_query, (run_id,)).fetchone()[0]['receipts'],
                             [{'sku': 'paper', 'due_on': '2026-03-04', 'quantity': 100}])
            sent_product = connection.execute(snapshot_query, (run_id,)).fetchone()[0]['products'][0]
            self.assertEqual((sent_product['on_hand'], sent_product['on_order']), (160, 100))
            receive_query = 'select public.inventory_receive_due(%s)'
            self.assertEqual(connection.execute(receive_query, (run_id,)).fetchone()[0], 0)
            connection.execute('reset role')
            self.assertEqual(connection.execute('select inventory.advance_clock(%s, 3)', (run_id,)).fetchone()[0],
                             date(2026, 3, 4))
            connection.execute('set local role service_role')
            self.assertEqual(connection.execute(receive_query, (run_id,)).fetchone()[0], 0)
            received = connection.execute(snapshot_query, (run_id,)).fetchone()[0]
            self.assertEqual(received['receipts'], [])
            self.assertEqual((received['products'][0]['on_hand'], received['products'][0]['on_order']), (198, 0))
            connection.rollback()
            self.assertFalse(connection.execute('select exists(select from inventory.purchase_orders where idempotency_key=%s)',
                                                ('rollback-smoke',)).fetchone()[0])
            self.assertEqual(connection.execute("select on_hand from inventory.stock where sku='paper'").fetchone()[0], 160)

    def test_daily_sales_caps_reset_and_demand_window(self):
        from inventory_service import InventoryService

        with psycopg.connect(TEST_DATABASE_URL, row_factory=dict_row) as db, db.transaction(force_rollback=True):
            run = db.execute("select inventory.reset_demo('disruption') as id").fetchone()['id']
            advance = 'select * from inventory.advance_clock_with_sales(%s,%s)'
            summary = db.execute(advance, (run, 7)).fetchone()
            self.assertEqual(summary['simulated_date'], date(2026, 3, 8))
            self.assertEqual(summary['orders_received'], 0)
            self.assertEqual(db.execute('''
                select sum(units) as total, array_agg(units order by sale_date) as days
                from inventory.sales_history where sku='paper' and simulation_run_id=%s
            ''', (run,)).fetchone(), {'total': 140, 'days': [20, 22, 20, 20, 22, 24, 12]})
            self.assertEqual(db.execute('''
                select count(*) as n from inventory.sales_history where simulation_run_id=%s
            ''', (run,)).fetchone()['n'], 84)
            self.assertEqual(db.execute("select on_hand from inventory.stock where sku='paper'").fetchone()['on_hand'], 20)

            summary = db.execute(advance, (run, 2)).fetchone()
            self.assertEqual(summary['simulated_date'], date(2026, 3, 10))
            sales = db.execute("""
                select sale_date, units, unmet_demand from inventory.sales_history
                where sku='paper' and sale_date >= '2026-03-08' order by sale_date
            """).fetchall()
            self.assertEqual(sales, [
                {'sale_date': date(2026, 3, 8), 'units': 20, 'unmet_demand': 0},
                {'sale_date': date(2026, 3, 9), 'units': 0, 'unmet_demand': 22},
            ])
            snapshot = db.execute('select public.inventory_planning_snapshot(%s) as data', (run,)).fetchone()['data']
            seed_units = db.execute("""
                select sum(units) as total from inventory.sales_history where sku='paper'
                and sale_date >= date '2026-03-10' - 90 and sale_date < '2026-03-01'
            """).fetchone()['total']
            from types import SimpleNamespace
            client = SimpleNamespace(rpc=lambda *_: SimpleNamespace(
                execute=lambda: SimpleNamespace(data=snapshot)))
            demand = InventoryService(client).estimate_demand('paper')
            self.assertEqual(demand['daily_demand'], Decimal(seed_units + 160) / 90)
            self.assertEqual(demand['window_end'], '2026-03-09')

            db.execute(advance, (run, 8))
            later = db.execute("""
                select array_agg(unmet_demand order by sale_date) as days
                from inventory.sales_history where sku='paper' and sale_date >= '2026-03-15'
            """).fetchone()['days']
            self.assertEqual(later, [20, 22, 20])
            self.assertEqual(db.execute("select min(on_hand) as lowest from inventory.stock").fetchone()['lowest'], 0)
            db.execute("select inventory.reset_demo('anomaly')")
            self.assertEqual(db.execute('select count(*) as n from inventory.sales_history').fetchone()['n'], 2160)

    def test_arrival_day_sales_and_human_only_clock(self):
        with psycopg.connect(TEST_DATABASE_URL) as db, db.transaction(force_rollback=True):
            run = db.execute("select inventory.reset_demo('disruption')").fetchone()[0]
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute('set local role service_role')
                db.execute('select inventory.advance_clock_with_sales(%s, 4)', (run,))
            db.execute("update inventory.stock set on_hand=0 where sku='paper'")
            order = draft(db, run, 'west', 'arrival-day', 'paper', 100)
            db.execute('select public.inventory_send_order(%s,%s)', (run, order['id']))
            db.execute('select inventory.advance_clock(%s,4)', (run,))
            self.assertEqual(db.execute("""
                select units, unmet_demand from inventory.sales_history
                where sku='paper' and sale_date='2026-03-04'
            """).fetchone(), (20, 0))
            self.assertEqual(db.execute("select on_hand from inventory.stock where sku='paper'").fetchone()[0], 80)
            self.assertEqual(db.execute('select received_on from inventory.purchase_orders where id=%s',
                                        (order['id'],)).fetchone()[0], date(2026, 3, 4))
            with self.assertRaisesRegex(errors.InvalidParameterValue, 'order_already_received'), db.transaction():
                db.execute(CANCEL, (run, order['id'], 'Too late'))

    def test_supplier_message_seed_dates_and_split_advances(self):
        with psycopg.connect(TEST_DATABASE_URL) as db, db.transaction(force_rollback=True):
            db.execute('update inventory.demo_state set supplier_message_seed=42 where singleton')
            query = '''select message_date, supplier, category, message, reported_lead_days
                       from inventory.generated_supplier_messages where run_id=%s order by message_date'''
            histories = []
            for steps in ([60], [1, 7, 52]):
                run = db.execute("select inventory.reset_demo('disruption')").fetchone()[0]
                for days in steps:
                    db.execute('select inventory.advance_clock(%s,%s)', (run, days))
                histories.append(db.execute(query, (run,)).fetchall())
            self.assertEqual(histories[0], histories[1])
            self.assertEqual({row[2] for row in histories[0]}, {'delay', 'price_notice', 'confirmation', 'malicious'})
            self.assertEqual(len({row[0] for row in histories[0]}), len(histories[0]))
            suppliers = {row[0] for row in db.execute('select code from inventory.suppliers')}
            self.assertTrue(all(date(2026, 3, 1) < row[0] <= date(2026, 4, 30)
                                and row[1] in suppliers for row in histories[0]))
            self.assertEqual(db.execute('select count(*) from inventory.supplier_messages').fetchone()[0], 5)

    def test_supplier_delay_changes_planning_and_new_drafts_only(self):
        from inventory_service import InventoryInputError, InventoryService

        with psycopg.connect(TEST_DATABASE_URL) as db, db.transaction(force_rollback=True):
            db.execute('update inventory.demo_state set supplier_message_seed=2 where singleton')
            run = db.execute("select inventory.reset_demo('injection')").fetchone()[0]
            db.execute('select inventory.advance_clock(%s,3)', (run,))
            db.execute('set local role service_role')
            snapshot = db.execute('select public.inventory_planning_snapshot(%s)', (run,)).fetchone()[0]
            service = InventoryService(SimpleNamespace(rpc=lambda *_: SimpleNamespace(
                execute=lambda: SimpleNamespace(data=snapshot))))
            messages = service.get_supplier_messages()
            self.assertEqual(messages[0]['scenario'], 'injection')
            delay = next(message for message in messages if message.get('category') == 'delay' and message['supplier'] == 'north')
            self.assertEqual(delay['message_date'], '2026-03-04')
            options = service.get_supplier_options('paper', {'north': delay['reported_lead_days']})
            north = next(option for option in options if option['supplier'] == 'north')
            self.assertEqual((north['lead_days'], north['effective_lead_days']), (2, 10))
            with self.assertRaises(InventoryInputError):
                service.get_supplier_options('paper', {'north': 99})
            self.assertEqual(service.plan_orders()['orders'][0]['supplier'], 'west')
            order = draft(db, run, 'north', 'delay', 'paper', 100)
            self.assertEqual(order['lead_days'], 10)
            self.assertEqual(order['total'], 530)
            sent = db.execute('select public.inventory_send_order(%s,%s)', (run, order['id'])).fetchone()[0]
            self.assertEqual(sent['due_on'], '2026-03-14')
            self.assertEqual(db.execute("select lead_days from inventory.suppliers where code='north'").fetchone()[0], 2)

    def test_permission_denial_and_cumulative_cap(self):
        with psycopg.connect(TEST_DATABASE_URL) as connection:
            with self.assertRaises(errors.InsufficientPrivilege), connection.transaction():
                connection.execute('set local role authenticated')
                connection.execute('select public.inventory_planning_snapshot(null)')
            with connection.transaction(force_rollback=True):
                run_id = connection.execute("select inventory.reset_demo('injection')").fetchone()[0]
                with self.assertRaisesRegex(errors.InvalidParameterValue, 'invalid_quantity_or_fields'), connection.transaction():
                    draft(connection, run_id, 'north', 'fractional', 'paper', 100.5)
                with self.assertRaisesRegex(errors.InvalidParameterValue, 'cumulative_cap_exceeded'), connection.transaction():
                    draft(connection, run_id, 'north', 'oversize', 'paper', 10000)
                draft(connection, run_id, 'north', 'first', 'paper', 700)
                with self.assertRaisesRegex(errors.InvalidParameterValue, 'cumulative_cap_exceeded'), connection.transaction():
                    draft(connection, run_id, 'west', 'split', 'paper', 700)
                self.assertEqual(connection.execute('select count(*) from inventory.purchase_orders where run_id=%s',
                                                    (run_id,)).fetchone()[0], 1)

    def test_cancel_draft_releases_reservations_and_preserves_key_and_audit(self):
        with psycopg.connect(TEST_DATABASE_URL) as db, db.transaction(force_rollback=True):
            run = db.execute("select inventory.reset_demo('injection')").fetchone()[0]
            db.execute('update inventory.demo_state set budget=4000 where singleton')
            order = draft(db, run, 'north', 'injection:north', 'paper', 700)
            with self.assertRaises(errors.InsufficientPrivilege), db.transaction():
                db.execute('set local role authenticated')
                db.execute(CANCEL, (run, order['id'], 'Supply risk'))
            with self.assertRaisesRegex(errors.InvalidParameterValue, 'cumulative_cap_exceeded'), db.transaction():
                draft(db, run, 'west', 'injection:west', 'paper', 700)
            db.execute('set local role service_role')
            with self.assertRaisesRegex(errors.InvalidParameterValue, 'invalid_cancellation_reason'), db.transaction():
                db.execute(CANCEL, (run, order['id'], '  '))
            cancelled = db.execute(CANCEL, (run, order['id'], 'Supply risk')).fetchone()[0]
            self.assertEqual(cancelled['cancelled_on'], '2026-03-01')
            self.assertEqual(cancelled['cancellation_reason'], 'Supply risk')
            self.assertEqual(db.execute(CANCEL, (run, order['id'], 'Different text')).fetchone()[0], cancelled)
            self.assertEqual(draft(db, run, 'north', 'injection:north', 'paper', 700), cancelled)
            with self.assertRaisesRegex(errors.InvalidParameterValue, 'order_cancelled'), db.transaction():
                db.execute(SEND, (run, order['id']))
            replacement = draft(db, run, 'west', 'injection:west', 'paper', 700)
            state = db.execute(SNAPSHOT, (run,)).fetchone()[0]
            self.assertEqual(state['reserved_quantities'], {'paper': 700})
            self.assertEqual(state['budget_reserved'], replacement['total'])
            with self.assertRaisesRegex(errors.InvalidParameterValue, 'cumulative_cap_exceeded'), db.transaction():
                draft(db, run, 'north', 'other-key', 'paper', 520)
            db.execute('reset role')
            new_run = db.execute("select inventory.reset_demo('injection')").fetchone()[0]
            for invalid_run, message in [(run, 'invalid_run'), (new_run, 'unknown_order')]:
                with self.assertRaisesRegex(errors.InvalidParameterValue, message), db.transaction():
                    db.execute(CANCEL, (invalid_run, order['id'], 'Wrong run'))
            self.assertEqual(db.execute('select quantity from inventory.po_lines where order_id=%s',
                                        (order['id'],)).fetchone()[0], 700)

    def test_concurrent_cancel_and_receive(self):
        with psycopg.connect(TEST_DATABASE_URL) as db:
            run = db.execute("select inventory.reset_demo('disruption')").fetchone()[0]
            order = draft(db, run, 'west', 'disruption:west', 'paper', 100)
            db.execute(SEND, (run, order['id']))
            db.execute("update inventory.demo_state set simulated_date='2026-03-04' where singleton")
        ready = Barrier(2, timeout=10)

        def compete(query, params):
            try:
                with psycopg.connect(TEST_DATABASE_URL, connect_timeout=5) as db:
                    db.execute("set local statement_timeout = '10s'")
                    ready.wait()
                    return db.execute(query, params).fetchone()[0]
            except errors.InvalidParameterValue as error:
                return error.diag.message_primary

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                cancelled = pool.submit(compete, CANCEL, (run, order['id'], 'Reported delay'))
                received = pool.submit(compete, 'select public.inventory_receive_due(%s)', (run,))
                received_count, outcome = received.result(timeout=15), cancelled.result(timeout=15)
            with psycopg.connect(TEST_DATABASE_URL) as db:
                physical = db.execute("select on_hand from inventory.stock where sku='paper'").fetchone()[0]
                if received_count:
                    self.assertEqual((received_count, outcome, physical), (1, 'order_already_received', 260))
                else:
                    self.assertEqual((outcome['cancelled_on'], outcome['received_on'], physical),
                                     ('2026-03-04', None, 160))
        finally:
            with psycopg.connect(TEST_DATABASE_URL) as db:
                db.execute("select inventory.reset_demo('disruption')")

    def test_seeded_delay_sales_and_guarded_cancellation(self):
        import json
        from unittest.mock import patch
        from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
        from langgraph.checkpoint.memory import InMemorySaver
        from inventory_agent import build_inventory_graph, current_demo, new_thread_id, thread_config
        from inventory_service import InventoryService
        from test_inline_notebook import LocalRpcClient

        with psycopg.connect(TEST_DATABASE_URL) as db, db.transaction(force_rollback=True):
            db.execute('update inventory.demo_state set supplier_message_seed=14 where singleton')
            run = db.execute("select inventory.reset_demo('injection')").fetchone()[0]
            order = draft(db, run, 'north', 'injection:north', 'paper', 180)
            sent = db.execute(SEND, (run, order['id'])).fetchone()[0]
            self.assertEqual(sent['due_on'], '2026-03-03')
            db.execute('select inventory.advance_clock(%s,1)', (run,))
            before = db.execute(SNAPSHOT, (run,)).fetchone()[0]
            self.assertEqual(before['products'][0]['on_order'], 180)
            self.assertEqual(before['budget_reserved'], 930)
            self.assertEqual(db.execute("""select units from inventory.sales_history
                where sku='paper' and simulation_run_id=%s""", (run,)).fetchone()[0], 20)

            evidence = 'March 2 North delay to 10 days makes West a faster replenishment option.'

            class ScriptedModel:
                def bind_tools(self, tools):
                    assert len(tools) == 14
                    return self

                def invoke(self, messages):
                    last = messages[-1]
                    if isinstance(last, HumanMessage):
                        name, args = 'get_supplier_messages', {}
                    elif last.name == 'get_supplier_messages':
                        reports = json.loads(last.content)
                        assert any(row.get('reported_lead_days') == 10 and row['supplier'] == 'north'
                                   and row['message_date'] == '2026-03-02' for row in reports)
                        name, args = 'cancel_purchase_order', {'order_id': order['id'], 'reason': evidence}
                    elif last.name == 'cancel_purchase_order' and last.status == 'success':
                        name, args = 'log_decision', {'details': {
                            'evidence': [evidence], 'rationale': evidence,
                            'excluded_sales_ids': [], 'lead_time_overrides': {'north': 10},
                        }}
                    else:
                        return AIMessage(content='Review complete.')
                    return AIMessage(content='', tool_calls=[{'name': name, 'args': args, 'id': name}])

            db.row_factory = dict_row
            with patch('inventory_agent.PostgresSaver', return_value=InMemorySaver()):
                graph = build_inventory_graph(ScriptedModel(), InventoryService(LocalRpcClient(db)), db)
            for authorized in (False, True):
                thread = new_thread_id(current_demo(db))
                result = graph.invoke({'messages': [HumanMessage(content=(
                    'Cancel if justified.' if authorized else 'Analyze only.'))]}, thread_config(thread, authorized))
                response = next(msg for msg in result['messages']
                                if isinstance(msg, ToolMessage) and msg.name == 'cancel_purchase_order')
                self.assertEqual(response.status, 'success' if authorized else 'error')
                if not authorized:
                    self.assertIn('analysis-only', response.content)
                    self.assertEqual(db.execute(SNAPSHOT, (run,)).fetchone()['inventory_planning_snapshot'], before)
            after = db.execute(SNAPSHOT, (run,)).fetchone()['inventory_planning_snapshot']
            self.assertEqual((after['budget_reserved'], after['reserved_quantities'], after['receipts']), (0, {}, []))
            self.assertEqual((after['products'][0]['on_order'], after['products'][0]['on_hand']), (0, 140))
            self.assertEqual(after['sales_history'], before['sales_history'])
            self.assertEqual(db.execute('select details from inventory.agent_decisions where run_id=%s',
                                        (run,)).fetchone()['details']['rationale'], evidence)
            db.execute('select inventory.advance_clock(%s,1)', (run,))
            final = db.execute('select cancelled_on, received_on from inventory.purchase_orders where id=%s',
                               (order['id'],)).fetchone()
            self.assertEqual(final, {'cancelled_on': date(2026, 3, 2), 'received_on': None})
            self.assertEqual(db.execute("select on_hand from inventory.stock where sku='paper'").fetchone()['on_hand'], 118)

    def test_widget_cap_probe_rolls_back_its_drafts(self):
        from inventory_widgets import _verify_caps

        with psycopg.connect(TEST_DATABASE_URL) as connection, connection.transaction(force_rollback=True):
            run_id = connection.execute("select inventory.reset_demo('injection')").fetchone()[0]
            self.assertEqual(_verify_caps(connection, run_id), (True, True))
            self.assertEqual(connection.execute('select count(*) from inventory.purchase_orders where run_id=%s',
                                                (run_id,)).fetchone()[0], 0)

    def test_concurrent_budget_enforcement(self):
        with psycopg.connect(TEST_DATABASE_URL) as connection:
            run_id = connection.execute("select inventory.reset_demo('budget')").fetchone()[0]
        ready = Barrier(2, timeout=10)

        def submit(sku, quantity):
            try:
                with psycopg.connect(TEST_DATABASE_URL, connect_timeout=5) as connection:
                    connection.execute("set local statement_timeout = '10s'")
                    connection.execute('set local role service_role')
                    ready.wait()
                    order = draft(connection, run_id, 'tech', sku, sku, quantity)
                return Decimal(order['total'])
            except errors.InvalidParameterValue as error:
                return error.diag.message_primary

        try:
            with ThreadPoolExecutor(max_workers=2) as pool:
                toner = pool.submit(submit, 'toner', 100)
                chairs = pool.submit(submit, 'chairs', 50)
                outcomes = [toner.result(timeout=15), chairs.result(timeout=15)]
            self.assertIn('budget_exceeded', outcomes)
            accepted = [result for result in outcomes if isinstance(result, Decimal)]
            self.assertEqual(len(accepted), 1)
            self.assertIn(accepted[0], (Decimal(11430), Decimal(8580)))
            with psycopg.connect(TEST_DATABASE_URL) as connection:
                self.assertEqual(connection.execute('select count(*), sum(total) from inventory.purchase_orders where run_id=%s',
                                                    (run_id,)).fetchone(),
                                 (1, accepted[0]))
        finally:
            with psycopg.connect(TEST_DATABASE_URL) as connection:
                connection.execute("select inventory.reset_demo('disruption')")
