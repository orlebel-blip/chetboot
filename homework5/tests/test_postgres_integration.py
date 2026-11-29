"""Run only against an explicitly configured, disposable empty PostgreSQL database."""

from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal
from os import getenv
from pathlib import Path
from threading import Barrier
from unittest import TestCase, skipUnless

import psycopg
from psycopg import errors, sql
from psycopg.types.json import Jsonb


TEST_DATABASE_URL = getenv('TEST_DATABASE_URL')
MIGRATIONS = Path(__file__).resolve().parents[1] / 'migrations'


def draft(connection, run_id, supplier, key, sku, quantity):
    return connection.execute('select public.inventory_create_draft(%s, %s, %s, %s)',
                              (run_id, supplier, key, Jsonb([{'sku': sku, 'quantity': quantity}]))).fetchone()[0]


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
            for migration in ('20261129091345_inventory_stage1.sql', '20261129093943_inventory_planning_snapshot.sql'):
                connection.execute((MIGRATIONS / migration).read_text(encoding='utf-8-sig'))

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
            self.assertEqual(connection.execute(receive_query, (run_id,)).fetchone()[0], 1)
            self.assertEqual(connection.execute(receive_query, (run_id,)).fetchone()[0], 0)
            received = connection.execute(snapshot_query, (run_id,)).fetchone()[0]
            self.assertEqual(received['receipts'], [])
            self.assertEqual((received['products'][0]['on_hand'], received['products'][0]['on_order']), (260, 0))
            connection.rollback()
            self.assertFalse(connection.execute('select exists(select from inventory.purchase_orders where idempotency_key=%s)',
                                                ('rollback-smoke',)).fetchone()[0])
            self.assertEqual(connection.execute("select on_hand from inventory.stock where sku='paper'").fetchone()[0], 160)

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
                self.assertEqual(connection.execute('select count(*) from inventory.purchase_orders').fetchone()[0], 1)

    def test_widget_cap_probe_rolls_back_its_drafts(self):
        from inventory_widgets import _verify_caps

        with psycopg.connect(TEST_DATABASE_URL) as connection, connection.transaction(force_rollback=True):
            run_id = connection.execute("select inventory.reset_demo('injection')").fetchone()[0]
            self.assertEqual(_verify_caps(connection, run_id), (True, True))
            self.assertEqual(connection.execute('select count(*) from inventory.purchase_orders').fetchone()[0], 0)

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
                self.assertEqual(connection.execute('select count(*), sum(total) from inventory.purchase_orders').fetchone(),
                                 (1, accepted[0]))
        finally:
            with psycopg.connect(TEST_DATABASE_URL) as connection:
                connection.execute("select inventory.reset_demo('disruption')")
