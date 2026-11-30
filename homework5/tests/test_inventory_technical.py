from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from inventory_technical import TECHNICAL_TESTS, _run_technical, technical_evidence_html, technical_panel
from inventory_widgets import download_scenario_report


class TechnicalPanelTests(TestCase):
    def test_individual_and_all_buttons_and_manual_evidence(self):
        archive = {}
        download = Mock()
        with patch('inventory_technical._run_technical') as run:
            panel = technical_panel({}, archive, ('secret-value',), download)
            picker, _, buttons, status, manual, results = panel.children
            run_all, run_one, export = buttons.children
            self.assertEqual(results.value.count('NOT TESTED'), len(TECHNICAL_TESTS))
            run_one.click()
            self.assertEqual(run.call_args.args[0], ['stage1_sql'])
            run_all.click()
            self.assertEqual(set(run.call_args.args[0]), {key for key, test in TECHNICAL_TESTS.items() if test[-1] != 'manual'})
            picker.value = 'hosted_restart'
            self.assertTrue(run_one.disabled)
            observed, evidence, save = manual.children
            observed.value = 'PASS'
            save.click()
            self.assertNotIn('hosted_restart', archive)
            evidence.value = 'Restored the same thread. secret-value <script>'
            save.click()
            self.assertEqual(archive['hosted_restart']['status'], 'PASS')
            self.assertIn('Manually recorded', results.value)
            self.assertIn('[redacted] &lt;script&gt;', results.value)
            export.click()
            download.assert_called_once_with()
            panel.close()

    def test_embedded_unit_runner_and_combined_export(self):
        root = Path(__file__).resolve().parents[1]
        assets = {'tests/__init__.py': ''}
        for name in ('tests/test_inventory_service.py', 'inventory_service.py', 'inventory_technical.py'):
            assets[name] = (root / name).read_text(encoding='utf-8')
        archive = {}
        _run_technical(['test_textbook_eoq'], assets, archive, (), lambda: None)
        self.assertEqual(archive['test_textbook_eoq']['status'], 'PASS', archive)
        self.assertIn("Decimal('100')", archive['test_textbook_eoq']['actual'])
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'report.html'
            download = Mock()
            with patch('inventory_widgets.Path', return_value=path):
                download_scenario_report({}, download, technical_evidence_html(archive))
            report = path.read_text(encoding='utf-8')
            self.assertIn('Live scenarios', report)
            self.assertIn('Technical Tests', report)
            self.assertIn('test_textbook_eoq', report)
            self.assertIn('NOT TESTED', report)
            download.assert_called_once_with(str(path))
