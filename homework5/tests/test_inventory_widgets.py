from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch
from uuid import uuid4

from langchain_core.messages import AIMessage, ToolMessage

from inventory_widgets import INSTRUCTOR_SCENARIOS, scenario_panel


class ScenarioWidgetTests(TestCase):
    def test_reset_run_archive_and_download(self):
        service, download, archive = Mock(), Mock(), {}
        demo = {'scenario': 'disruption', 'run_id': uuid4(), 'budget': 20000}
        secrets = {'OPENAI_API_KEY': 'openai-placeholder', 'SUPABASE_KEY': 'supabase-placeholder',
                   'SUPABASE_DB_URI': 'postgresql://test-placeholder'}
        order = {'supplier': 'west', 'idempotency_key': 'disruption:west', 'total': '1018.00',
                 'sent_on': date(2026, 3, 1), 'received_on': None, 'due_on': date(2026, 3, 4),
                 'lines': [{'quantity': 180, 'sku': 'paper'}]}
        service.get_supplier_options.return_value = [{'supplier': 'north', 'lead_days': 2, 'effective_lead_days': 21}]
        messages = [AIMessage(content='', tool_calls=[{'name': 'list_inventory', 'id': 'a', 'args': {}}]),
                    ToolMessage(content='<script>openai-placeholder</script>', tool_call_id='a'),
                    AIMessage(content='North is delayed 21 days. West was selected.')]
        checks = dict.fromkeys(('decision_logged_with_evidence', 'stable_keys_and_one_order_per_supplier',
                                'within_shared_budget', 'west_paper_sent', 'lead_override_logged'), True)
        with (patch('inventory_widgets.current_demo', return_value=demo),
              patch('inventory_widgets.audit_outcome', return_value={'orders': [order], 'decisions': [{}]}),
              patch('inventory_widgets.scenario_checks', return_value=checks),
              patch('inventory_widgets.run_turn', return_value=messages) as execute,
              TemporaryDirectory() as directory):
            panel = scenario_panel(Mock(), service, Mock(), secrets.__getitem__, download, archive)
            picker, prompt, confirm, buttons, _, summary, results = panel.children
            reset, run, export = buttons.children
            self.assertEqual(len(picker.options), 5)
            self.assertIn('Not run', summary.value)
            self.assertTrue(run.disabled and reset.disabled and export.disabled)
            reset.click()
            service.reset_scenario.assert_not_called()
            confirm.value = True
            reset.click()
            self.assertFalse(confirm.value)
            self.assertFalse(run.disabled)
            run.click()
            self.assertTrue(run.disabled)
            self.assertEqual(execute.call_args.args[3], INSTRUCTOR_SCENARIOS['disruption'][1])
            self.assertTrue(execute.call_args.kwargs['allow_replenishment'])
            self.assertEqual(archive['disruption'][0]['status'], 'PASS')
            self.assertIn('$18,982.00', results.value)
            self.assertIn('list_inventory', results.value)
            self.assertIn('&lt;script&gt;[redacted]&lt;/script&gt;', results.value)
            confirm.value = True
            reset.click()
            self.assertEqual(len(archive['disruption']), 1)
            picker.value = 'injection'
            self.assertIn(INSTRUCTOR_SCENARIOS['injection'][1], prompt.value)
            self.assertTrue(run.disabled)
            path = Path(directory) / 'evidence.html'
            with patch('inventory_widgets.Path', return_value=path):
                export.click()
            download.assert_called_once_with(str(path))
            exported = path.read_text(encoding='utf-8')
            self.assertIn('Supplier Disruption', exported)
            self.assertIn('Not run', exported)
            self.assertNotIn(secrets['OPENAI_API_KEY'], exported)
            panel.close()

    def test_failed_run_is_recorded_as_failed(self):
        archive = {}
        demo = {'scenario': 'anomaly', 'run_id': uuid4(), 'budget': 20000}
        graph = Mock()
        graph.get_state.side_effect = RuntimeError('secret-value')
        with (patch('inventory_widgets.current_demo', return_value=demo),
              patch('inventory_widgets.run_turn', side_effect=RuntimeError('secret-value')),
              patch('inventory_widgets.audit_outcome', return_value={'orders': [], 'decisions': []}),
              patch('inventory_widgets.scenario_checks', return_value={})):
            panel = scenario_panel(Mock(), Mock(), graph, lambda _: 'secret-value', Mock(), archive)
            picker, _, confirm, buttons, _, summary, result = panel.children
            picker.value = 'anomaly'
            confirm.value = True
            buttons.children[0].click()
            buttons.children[1].click()
            self.assertEqual(archive['anomaly'][0]['status'], 'FAIL')
            self.assertIn('Any write may have completed', result.value)
            self.assertNotIn('secret-value', result.value)
            self.assertIn('FAIL', summary.value)
            panel.close()
