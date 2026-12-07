from datetime import date, timedelta
from decimal import Decimal
from json import loads
from types import SimpleNamespace
from unittest import TestCase

import httpx
from pydantic import ValidationError
from supabase import create_client
from supabase.lib.client_options import SyncClientOptions

from inventory_service import InventoryService, eoq_units


def line(sku, quantity):
    return {'sku': sku, 'quantity': quantity}


class FakeSupabase:
    def __init__(self, snapshot):
        self.snapshot = snapshot
        self.calls = []
        self.results = {}

    def rpc(self, name, params):
        self.calls.append((name, params))
        data = self.snapshot if name == 'inventory_planning_snapshot' else self.results[name]
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=data))


def fixtures():
    products = [
        ('paper', 160, 40, 1200, 20), ('pens', 35, 30, 2000, 12),
        ('notebooks', 27, 25, 1200, 8), ('markers', 18, 20, 1000, 6),
        ('toner', 10, 15, 200, 14), ('chairs', 5, 10, 100, 7),
    ]
    suppliers = [('north', 2, 10, 20, 1000, 100), ('west', 3, 10, 20, 1000, 100),
                 ('desk', 3, 20, 30, 600, 50), ('tech', 5, 30, 60, 5000, 500)]
    offers = [('north', 'paper', '5', 20, 100, 21), ('west', 'paper', '5.60', 20, 100, 3),
              ('desk', 'pens', '1', 10, 100, 3), ('desk', 'notebooks', '3', 10, 100, 3),
              ('desk', 'markers', '2', 10, 100, 3), ('tech', 'toner', '120', 10, 20, 5),
              ('tech', 'chairs', '180', 5, 10, 5)]
    breaks = [('north', 'paper', 500, '4.80'), ('desk', 'pens', 500, '0.95'),
              ('tech', 'toner', 100, '114'), ('tech', 'chairs', 50, '171')]
    today = date(2026, 3, 1)
    sales = []
    for sku, *_, demand in products:
        for offset in range(1, 101):
            day = today - timedelta(days=offset)
            event = sku == 'pens' and day == date(2026, 2, 14)
            sales.append({'sku': sku, 'sale_date': day.isoformat(), 'units': demand + 900 * event,
                          'annotation': 'event' if event else None})
    return {
        'state': {'run_id': 'run-test', 'simulated_date': '2026-03-01', 'deadline': '2026-03-15', 'budget': '20000.00'},
        'products': [dict(sku=sku, on_hand=stock, on_order=0, safety_stock=safety, cumulative_cap=cap)
                     for sku, stock, safety, cap, _ in products],
        'suppliers': [dict(code=code, lead_days=lead, order_fee=fee, shipping_fee=shipping,
                           free_shipping_at=free, minimum_merchandise=minimum)
                      for code, lead, fee, shipping, free, minimum in suppliers],
        'offers': [dict(supplier=supplier, sku=sku, unit_price=price, pack=pack, moq=moq, effective_lead_days=lead)
                   for supplier, sku, price, pack, moq, lead in offers],
        'price_breaks': [dict(supplier=supplier, sku=sku, min_qty=qty, unit_price=price)
                         for supplier, sku, qty, price in breaks],
        'sales_history': sales, 'receipts': [], 'budget_reserved': '0.00', 'reserved_quantities': {},
        'supplier_message': {'scenario': 'disruption', 'message': 'North paper lead is 21 days.'},
    }


class InventoryTests(TestCase):
    def setUp(self):
        self.snapshot = fixtures()
        self.client = FakeSupabase(self.snapshot)
        self.service = InventoryService(self.client)

    def test_textbook_eoq(self):
        self.assertEqual(eoq_units(Decimal(1000), Decimal(10), Decimal(2)), 100)

    def test_eoq_rounding_and_discount_candidates(self):
        result = self.service.calculate_eoq('pens', 'desk', Decimal('0.10'))
        candidates = {option['quantity'] for option in result['candidates']}
        self.assertTrue(all(quantity >= 100 and quantity % 10 == 0 for quantity in candidates))
        self.assertTrue({490, 500, 630, 640}.issubset(candidates))
        self.assertIn(result['quantity'], candidates)
        self.assertEqual(self.service.order_total_cost('desk', [line('pens', 500)])['merchandise'], '475.00')

    def test_eoq_supplier_minimum_and_pack_threshold(self):
        desk = next(row for row in self.snapshot['suppliers'] if row['code'] == 'desk')
        desk['minimum_merchandise'] = 153
        result = self.service.calculate_eoq('pens', 'desk')
        self.assertEqual(min(row['quantity'] for row in result['candidates']), 160)

    def test_zero_demand(self):
        self.snapshot['sales_history'] = []
        self.assertEqual(self.service.calculate_eoq('paper', 'west')['quantity'], 0)
        self.assertIsNone(self.service.predict_stockout('paper')['stockout_date'])
        self.assertEqual(self.service.plan_orders()['orders'], [])

    def test_annotated_exclusions_and_window(self):
        normal = self.service.estimate_demand('pens')
        adjusted = self.service.estimate_demand('pens', ['2026-02-14'])
        self.assertEqual(normal['daily_demand'], Decimal('22'))
        self.assertEqual(adjusted['units'], 89 * 12)
        self.assertEqual(adjusted['days'], 90)
        self.assertEqual(adjusted['annual_demand'], Decimal(89 * 12 * 365) / 90)
        self.assertEqual(self.service.get_sales_history('pens')[0]['sales_id'], '2026-02-28')
        for sku, sales_id in [('paper', '2026-02-14'), ('pens', '2026-02-15'), ('pens', '2025-11-25')]:
            with self.subTest(sku=sku, sales_id=sales_id), self.assertRaises(ValueError):
                self.service.estimate_demand(sku, [sales_id])

    def test_missing_days_are_zero(self):
        self.snapshot['sales_history'] = [{'sku': 'pens', 'sale_date': '2026-02-28', 'units': 90, 'annotation': None},
                                          {'sku': 'pens', 'sale_date': '2026-03-01', 'units': 999, 'annotation': None}]
        self.assertEqual(self.service.estimate_demand('pens')['daily_demand'], 1)

    def test_consolidation(self):
        lines = [line(sku, 100) for sku in ('pens', 'notebooks', 'markers')]
        self.assertEqual(self.service.order_total_cost('desk', lines)['total'], '620.00')
        separate = sum(Decimal(self.service.order_total_cost('desk', [row])['total']) for row in lines)
        self.assertEqual(separate, 750)
        self.snapshot['products'] = [row for row in self.snapshot['products'] if row['sku'] in {'pens','notebooks','markers'}]
        plan = self.service.plan_orders({'pens': ['2026-02-14']})
        self.assertEqual(len(plan['orders']), 1)
        self.assertEqual({row['sku'] for row in plan['orders'][0]['lines']}, {'pens','notebooks','markers'})

    def test_invalid_quantities_and_cumulative_cap(self):
        for quantity in (0, -1, True, 100.5, 101, 80, 10000):
            with self.subTest(quantity=quantity), self.assertRaises(ValueError):
                self.service.order_total_cost('north', [line('paper', quantity)])
        self.snapshot['reserved_quantities']['paper'] = 1140
        with self.assertRaisesRegex(ValueError, 'cumulative cap'):
            self.service.order_total_cost('north', [line('paper', 100)])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            self.service.order_total_cost('north', [line('paper', 100), line('paper', 100)])

    def test_receipt_at_start_of_due_date(self):
        self.assertEqual(self.service.predict_stockout('paper')['stockout_date'], '2026-03-09')
        self.snapshot['receipts'] = [{'sku': 'paper', 'due_on': '2026-03-09', 'quantity': 100}]
        self.snapshot['products'][0]['on_order'] = 100
        self.assertEqual(self.service.predict_stockout('paper')['stockout_date'], '2026-03-14')
        self.assertEqual(self.service.reorder_point('paper', 'west')['reorder_point'], 100)
        self.assertEqual(self.service.list_inventory()[0]['inventory_position'], 260)
        self.snapshot['receipts'][0]['due_on'] = '2026-03-10'
        self.assertEqual(self.service.predict_stockout('paper')['stockout_date'], '2026-03-09')

    def test_disruption_switches_supplier_without_editing_master_data(self):
        self.snapshot['products'] = self.snapshot['products'][:1]
        plan = self.service.plan_orders()
        self.assertEqual(plan['orders'][0]['supplier'], 'west')
        self.assertEqual(plan['orders'][0]['expected_arrival'], '2026-03-04')
        self.assertEqual(plan['orders'][0]['lines'][0]['quantity'], 180)
        self.assertEqual(plan['planned_total'], '1018.00')
        self.assertFalse(plan['decisions'][0]['pre_delivery_gap'])
        self.assertEqual(self.service.get_supplier_options('paper')[0]['lead_days'], 2)
        # With no stock, even the fastest supplier leaves a gap.
        self.snapshot['products'][0]['on_hand'] = 0
        self.assertTrue(self.service.plan_orders()['decisions'][0]['pre_delivery_gap'])

    def test_budget_plan_shrinks_by_packs(self):
        plan = self.service.plan_orders({'pens': ['2026-02-14']})
        self.assertLessEqual(Decimal(plan['planned_total']), 20000)
        self.assertEqual(sum(Decimal(order['total']) for order in plan['orders']), Decimal(plan['planned_total']))
        self.snapshot['state']['budget'] = '600.00'
        self.snapshot['products'] = self.snapshot['products'][:1]
        limited = self.service.plan_orders()
        self.assertEqual(limited['orders'][0]['lines'][0]['quantity'], 100)
        self.assertEqual(limited['planned_total'], '590.00')
        self.assertGreater(limited['decisions'][0]['uncovered_quantity'], 0)

    def test_late_existing_receipt_does_not_hide_interim_stockout(self):
        self.snapshot['products'] = self.snapshot['products'][:1]
        self.snapshot['receipts'] = [{'sku': 'paper', 'due_on': '2026-03-14', 'quantity': 300}]
        decision = self.service.plan_orders()['decisions'][0]
        self.assertEqual(decision['stockout_without_new_order'], '2026-03-09')
        self.assertEqual(decision['target_quantity'], 100)
        self.assertEqual(decision['selected_quantity'], 100)
        self.assertFalse(decision['pre_delivery_gap'])

    def test_late_receipt_does_not_mask_reorder_point(self):
        self.snapshot['products'][0].update(on_hand=80, on_order=200)
        self.snapshot['receipts'] = [{'sku': 'paper', 'due_on': '2026-03-12', 'quantity': 200}]
        result = self.service.reorder_point('paper', 'west')
        self.assertEqual(result['effective_lead_days'], 3)
        self.assertEqual(result['stockout_date'], '2026-03-05')
        self.assertEqual(result['inventory_position_by_lead_time'], 80)
        self.assertEqual(result['inventory_position'], 280)
        self.assertTrue(result['should_reorder'])

    def test_budget_warning_for_receipts_late_or_after_deadline(self):
        self.snapshot['products'] = self.snapshot['products'][:1]
        self.snapshot['products'][0]['on_order'] = 200
        self.snapshot['budget_reserved'] = '19700.00'
        for due_on, uncovered in [('2026-03-12', 60), ('2026-03-16', 180)]:
            with self.subTest(due_on=due_on):
                self.snapshot['receipts'] = [{'sku': 'paper', 'due_on': due_on, 'quantity': 200}]
                plan = self.service.plan_orders()
                decision = plan['decisions'][0]
                self.assertEqual(plan['available_budget'], '300.00')
                self.assertEqual(decision['selected_quantity'], 0)
                self.assertEqual(decision['uncovered_quantity'], uncovered)
                self.assertEqual(decision['remaining_stockout'], '2026-03-09')
                self.assertTrue(decision['pre_delivery_gap'])
                self.assertIn('covers less than the deadline needs', decision['warnings'][0])
                self.assertIn(due_on, decision['warnings'][1])

    def test_structured_tools_and_validated_rpc_only(self):
        tools = {tool.name: tool for tool in self.service.model_tools()}
        self.assertEqual(len(tools), 14)
        self.assertEqual(set(tools['cancel_purchase_order'].args), {'order_id', 'reason'})
        for hidden in ('reset_scenario', 'receive_due', 'advance_clock'):
            self.assertNotIn(hidden, tools)
        tool = tools['create_purchase_order']
        self.assertEqual(set(tool.args), {'supplier', 'idempotency_key', 'lines'})
        valid = {'supplier': 'west', 'idempotency_key': 'test-key', 'lines': [line('paper', 100)]}
        forbidden = {'sql', 'client_key', 'budget', 'budget_override', 'quantity_cap', 'quantity_cap_override'}
        for model_tool in tools.values():
            self.assertTrue(forbidden.isdisjoint(model_tool.args))
            self.assertFalse(model_tool.get_input_schema().model_json_schema()['additionalProperties'])
        for field in forbidden:
            with self.subTest(field=field), self.assertRaises(ValidationError):
                tool.invoke(valid | {field: 'unrecognized input'})
        for invalid_line in [line('paper', 100.5), line('paper', '100'), line('paper', 100) | {'price': '0'}]:
            with self.assertRaises(ValidationError):
                tool.invoke(valid | {'lines': [invalid_line]})
        self.assertEqual(self.client.calls, [])
        self.client.results['inventory_create_draft'] = {'total': 590, 'merchandise': 560, 'order_fee': 10, 'shipping': 20}
        self.assertEqual(tool.invoke(valid)['total'], '590.00')
        self.assertEqual(self.client.calls[-1], ('inventory_create_draft', {
            'p_run_id': 'run-test', 'p_supplier': 'west', 'p_key': 'test-key', 'p_lines': [line('paper', 100)],
        }))

    def test_supabase_client_handles_json_and_scalar_rpc_responses(self):
        paths = []

        def handler(request):
            paths.append(request.url.path)
            if request.url.path.endswith('/inventory_planning_snapshot'):
                self.assertEqual(loads(request.content), {'p_run_id': None})
                return httpx.Response(200, json=self.snapshot)
            self.assertTrue(request.url.path.endswith('/inventory_receive_due'))
            self.assertEqual(loads(request.content), {'p_run_id': 'run-test'})
            return httpx.Response(200, json=0)

        with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
            options = SyncClientOptions(httpx_client=http_client, auto_refresh_token=False, persist_session=False)
            service = InventoryService(create_client('https://example.invalid', 'test-placeholder', options=options))
            self.assertEqual(service.receive_due(), 0)
        self.assertEqual(paths, ['/rest/v1/rpc/inventory_planning_snapshot', '/rest/v1/rpc/inventory_receive_due'])
