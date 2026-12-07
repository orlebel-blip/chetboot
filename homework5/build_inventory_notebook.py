"""Generate the self-contained Colab artifact from the Python sources."""

from pathlib import Path
from argparse import ArgumentParser
from base64 import b64encode
import gzip
import json

import nbformat


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / 'inventory_agent_colab.ipynb'


def generate(*, exercise2=False):
    make = nbformat.v4
    cells = []

    def markdown(cell_id, text):
        cells.append(make.new_markdown_cell(text.strip(), id=cell_id))

    def code(cell_id, text):
        source = text.strip()
        compile(source, cell_id, 'exec')
        cells.append(make.new_code_cell(source, id=cell_id))

    pins = (ROOT / 'requirements.lock').read_text(encoding='utf-8').splitlines()
    if exercise2:
        pins.extend((ROOT / 'requirements-gradio.txt').read_text(encoding='utf-8').splitlines())
    markdown('intro', '''
# Inventory agent

Choose **Runtime → Run all** to initialize the notebook, then use **Run and review scenarios**. The panel waits for your reset confirmation and button clicks. Orders, supplier communications and receipts are simulated.

Add these Colab Secrets and grant this notebook access to them.

- `OPENAI_API_KEY` and `OPENAI_MODEL` (set the model value to `gpt-6-luna`)
- `SUPABASE_URL` and `SUPABASE_KEY` for the existing `club-chatbot` project and its service role
- `SUPABASE_DB_URI` for the same project's Session pooler on port `5432` with `sslmode=require` or stronger

The checkpoint schema is already migrated. Keep the connection open during the session. Save the printed thread ID to continue after a runtime restart. A scenario reset creates a new run and requires a new thread ID.
''')
    code('install', 'import subprocess\nimport sys\n\npackages = [\n' +
         ''.join(f'    {pin!r},\n' for pin in pins) +
         ']\nsubprocess.run([sys.executable, "-m", "pip", "install", "--quiet", *packages], check=True)')

    markdown('tool-heading', '## Inventory calculations and Supabase tools')
    code('inventory-service', (ROOT / 'inventory_service.py').read_text(encoding='utf-8'))
    markdown('graph-heading', '## Agent graph, PostgreSQL persistence and scenario checks')
    agent_source = (ROOT / 'inventory_agent.py').read_text(encoding='utf-8')
    local_import = 'from inventory_service import InventoryInputError, InventoryService\n'
    if agent_source.count(local_import) != 1:
        raise ValueError('Expected exactly one local import to inline')
    code('inventory-graph', agent_source.replace(local_import, ''))

    markdown('configure-heading', '## Connect using Colab Secrets')
    configure = '''
from google.colab import userdata


def colab_secret(name):
    try:
        value = userdata.get(name)
    except Exception:
        raise RuntimeError(f'Grant this notebook access to the Colab Secret {name}.') from None
    if not value:
        raise RuntimeError(f'Colab Secret {name} is empty.')
    return value


def connect_colab_session():
    return connect_session(colab_secret('SUPABASE_URL'), colab_secret('SUPABASE_KEY'),
                           colab_secret('SUPABASE_DB_URI'), colab_secret('OPENAI_MODEL'),
                           colab_secret('OPENAI_API_KEY'))


if 'session_cleanup' in globals() and session_cleanup is not None:
    session_cleanup.close()
db = inventory = graph = session_cleanup = None
db, inventory, graph, session_cleanup = connect_colab_session()
thread_id = globals().get('thread_id')
last_turn = []
print('OpenAI tool calling and the deployed inventory checkpoint schema are ready.')
'''
    if exercise2:
        configure = configure.replace('return connect_session(', 'return open_agent(')
        configure = configure.replace("if 'session_cleanup' in globals()", "if 'manager_app' in globals():\n"
                                      "    manager_app.close()\n\nif 'session_cleanup' in globals()")
    code('configure', configure)

    if exercise2:
        markdown('gradio-heading', '''
## Exercise 2 · Inventory Manager

Choose **Runtime → Run all** to set up the private dashboard.
Apply the Task 2, Task 3 and Task 5 migrations in the existing Supabase project before running this notebook.

Use **Reload dashboard** inside the private Gradio panel to reload the dashboard only.
Use the same browser profile and running Colab session to restore the conversation.
A new Gradio server starts a new browser session. All orders and receipts are simulated.
Colab's private **Open dashboard in a new tab** link may be blocked by browser storage
partitioning. The inline dashboard is the supported fallback and retains its own conversation.

Use one control surface at a time. The original Exercise 1 demonstration cells are
available below for reference and testing.
''')
        source = (ROOT / 'inventory_gradio.py').read_text(encoding='utf-8')
        source = '\n'.join(line for line in source.splitlines()
                           if not line.startswith(('from inventory_agent import ', 'from inventory_service import ')))
        code('gradio-manager', source + '''

from google.colab import output

if not db.execute("select to_regprocedure('inventory.advance_clock_with_sales(uuid,integer)') is not null as ready").fetchone()['ready']:
    raise RuntimeError('Apply migrations/20261206190000_inventory_sales_over_time.sql to the existing Supabase project first.')
if not db.execute("select to_regclass('inventory.generated_supplier_messages') is not null as ready").fetchone()['ready']:
    raise RuntimeError('Apply migrations/20261207090000_inventory_supplier_messages.sql to the existing Supabase project first.')
if not db.execute("select to_regprocedure('public.inventory_cancel_order(uuid,uuid,text)') is not null as ready").fetchone()['ready']:
    raise RuntimeError('Apply migrations/20261207120000_inventory_order_cancellation.sql to the existing Supabase project first.')

def colab_proxy_origin(port):
    # Keep proxy tokens and fragments in the browser.
    return output.eval_js(
        f"(async () => new URL(await google.colab.kernel.proxyPort({port}, {{cache: false}})).origin)()",
        timeout_sec=20,
    )

if 'manager_app' in globals():
    manager_app.close()
manager_app, manager_port = launch_colab_manager(ManagerSession(
    db, inventory, graph, colab_secret('SUPABASE_DB_URI'),
    secret_values=[colab_secret(name) for name in ('SUPABASE_URL', 'SUPABASE_KEY', 'OPENAI_API_KEY')],
), colab_proxy_origin)
output.serve_kernel_port_as_window(manager_port, anchor_text='Open dashboard in a new tab', skip_warning=True)
output.serve_kernel_port_as_iframe(manager_port, height=950)
''')

    markdown('scenario-panel-heading', '''
## Run and review scenarios

Choose a scenario, read the instructor's prompt, and confirm the inventory reset. Use **Reset Scenario**, then **Run Scenario**. The summary tracks runs from this Colab runtime. Download the evidence before disconnecting or restarting.
''')
    widget_source = (ROOT / 'inventory_widgets.py').read_text(encoding='utf-8')
    widget_source = '\n'.join(line for line in widget_source.splitlines() if not line.startswith('from inventory_agent import '))
    code('scenario-panel', widget_source + '''

from google.colab import files
from IPython.display import display

scenario_archive = globals().get('scenario_archive', {})
if 'scenario_controls' in globals():
    scenario_controls.close()
scenario_controls = scenario_panel(db, inventory, graph, colab_secret, files.download, scenario_archive,
    technical_report=lambda: technical_evidence_html(technical_archive) if 'technical_evidence_html' in globals() else '')
display(scenario_controls)
''')

    markdown('reset-heading', '## Reset a demo scenario\n\nThis resets only the inventory demo. Set the scenario explicitly to start a new run.')
    code('reset', '''
SCENARIO_TO_RESET = None  # disruption, anomaly, consolidation, budget, or injection

if SCENARIO_TO_RESET is not None:
    if SCENARIO_TO_RESET not in SCENARIOS:
        raise ValueError('Choose one of the five named scenarios.')
    inventory.reset_scenario(SCENARIO_TO_RESET, admin_database_url=colab_secret('SUPABASE_DB_URI'))
    thread_id = new_thread_id(current_demo(db))
    last_turn = []
    print('Save this thread ID:', thread_id)
''')

    markdown('scenario-heading', '## Run the scenario prompt')
    code('scenario', '''
RUN_SCENARIO = False

if RUN_SCENARIO:
    if thread_id is None:
        raise ValueError('Reset a scenario or restore an existing thread first.')
    scenario_name = thread_id.split(':', 1)[0]
    allow_replenishment, scenario_prompt = SCENARIOS[scenario_name]
    last_turn = run_turn(graph, db, thread_id, scenario_prompt, allow_replenishment=allow_replenishment)
''')

    markdown('outcome-heading', '## Inspect the outcome and acceptance checks')
    code('outcomes', '''
if thread_id is not None:
    _, outcome_run_id, _ = thread_id.split(':')
    observed = audit_outcome(db, UUID(outcome_run_id))
    print(json.dumps(observed, indent=2, default=str))
    print('Scenario checks:', scenario_checks(db, thread_id, observed, last_turn))
''')

    markdown('restore-heading', '## Restore a saved thread\n\nAfter a runtime restart, rerun setup and connect. Paste the saved thread ID here. Restoration reads the checkpoint without starting a turn.')
    code('restore', '''
SAVED_THREAD_ID = None

if SAVED_THREAD_ID is not None:
    restored = restore_conversation(graph, SAVED_THREAD_ID)
    if not restored:
        raise ValueError('No conversation exists for this thread ID.')
    thread_id = SAVED_THREAD_ID
    last_turn = restored
''')

    markdown('follow-up-heading', '## Send a follow-up on the same thread\n\nSelect replenishment only when the follow-up itself requests ordering.')
    code('follow-up', '''
FOLLOW_UP = None  # Example: "What evidence led to your supplier choice?"
FOLLOW_UP_REQUESTS_REPLENISHMENT = False

if FOLLOW_UP is not None:
    if thread_id is None:
        raise ValueError('Start or restore a thread first.')
    last_turn = run_turn(graph, db, thread_id, FOLLOW_UP,
                         allow_replenishment=FOLLOW_UP_REQUESTS_REPLENISHMENT)
''')

    markdown('receive-heading', '## Advance the clock and receive due orders')
    receive = '''
DAYS_TO_ADVANCE = None  # Set a positive integer to simulate elapsed days.

if DAYS_TO_ADVANCE is not None:
    if thread_id is None:
        raise ValueError('Start or restore a current thread first.')
    _turn_scope(db, thread_config(thread_id))
    print('Simulated date:', inventory.advance_clock(DAYS_TO_ADVANCE,
          admin_database_url=colab_secret('SUPABASE_DB_URI')))
    print('Orders received:', inventory.receive_due())
'''
    if exercise2:
        receive = receive.split("    print('Simulated date:'", 1)[0] + '''
    advance = inventory.advance_sales_clock(DAYS_TO_ADVANCE,
          admin_database_url=colab_secret('SUPABASE_DB_URI'))
    print('Simulated date:', advance['simulated_date'])
    print('Orders received:', advance['orders_received'])
    print('Units sold:', advance['units_sold'])
    print('Unmet demand:', advance['unmet_demand'])
'''
    code('receive', receive)

    markdown('close-heading', '## Close connections\n\nSet the switch to `True` when finished. Leave it `False` during Run all.')
    close = '''
CLOSE_SESSION = False

if CLOSE_SESSION and session_cleanup is not None:
    session_cleanup.close()
    db = inventory = graph = session_cleanup = None
    print('Connections closed. Keep the thread ID to restore the conversation later.')
'''
    if exercise2:
        close = close.replace('    session_cleanup.close()', "    if 'manager_app' in globals():\n"
                              "        manager_app.close()\n    session_cleanup.close()")
    code('close', close)

    close_cells = cells[-2:]
    notebook = make.new_notebook(cells=cells[:-2], metadata={
        'kernelspec': {'name': 'python3', 'display_name': 'Python 3', 'language': 'python'},
        'language_info': {'name': 'python', 'version': '3.13'},
        'colab': {'provenance': []},
    })
    base = nbformat.writes(notebook)
    section = make.new_markdown_cell('''## Technical Tests

Run all automatic checks or choose a single test. Expand its evidence row to inspect the actual result, including any error. Manual checks have their own instructions and accept an observed result only when you record evidence.

Database tests start a fresh, loopback-only PostgreSQL instance and create an empty database per test. If local PostgreSQL binaries are missing, those checks show **NOT TESTED**. In a Linux Colab runtime, install PostgreSQL with the optional setup below, then rerun the tests. This setup requires internet access and changes only the Colab runtime.

```bash
!apt-get update -qq && apt-get install -y -qq postgresql
```

Download the full report before restarting or disconnecting. Live and technical results are held in this runtime. Save hosted-restart evidence after reconnecting.
''', id='technical-heading')
    bundle_header = '#@title Load technical test files { display-mode: "form" }\n'
    ui = (ROOT / 'inventory_technical.py').read_text(encoding='utf-8') + '''

import base64
import gzip
import nbformat

_technical_assets = json.loads(gzip.decompress(base64.b64decode(TECHNICAL_BUNDLE)))
_submission = nbformat.reads(_technical_assets.pop('notebook_base'), as_version=4)
_submission.cells.append(nbformat.v4.new_code_cell(''' + repr(bundle_header) + ''' + 'TECHNICAL_BUNDLE = ' + repr(TECHNICAL_BUNDLE),
    id='technical-bundle', metadata={'cellView': 'form'}))
_submission.cells.extend(nbformat.from_dict(cell) for cell in _technical_assets.pop('notebook_tail'))
_technical_assets['inventory_agent_colab.ipynb'] = nbformat.writes(_submission)
technical_archive = globals().get('technical_archive', {})
if 'technical_controls' in globals():
    technical_controls.close()
technical_controls = technical_panel(_technical_assets, technical_archive,
    [colab_secret(name) for name in ('OPENAI_API_KEY','SUPABASE_KEY','SUPABASE_DB_URI')],
    lambda: download_scenario_report(scenario_archive, files.download, technical_evidence_html(technical_archive)))
display(technical_controls)
'''
    compile(ui, 'technical-tests', 'exec')
    panel = make.new_code_cell(ui, id='technical-tests')
    tail = [section, panel, *close_cells]
    assets = {'notebook_base': base, 'notebook_tail': tail, 'tests/__init__.py': ''}
    paths = [ROOT / name for name in ('inventory_service.py', 'inventory_agent.py', 'inventory_widgets.py',
             'inventory_technical.py', 'verify_stage1.sql')]
    paths += sorted((ROOT / 'migrations').glob('*.sql'))
    paths += sorted((ROOT / 'tests').glob('test_*.py'))
    paths = [path for path in paths if path.name != 'test_inventory_gradio.py']
    for path in paths:
        assets[path.relative_to(ROOT).as_posix()] = path.read_text(encoding='utf-8-sig')
    bundle = b64encode(gzip.compress(json.dumps(assets, ensure_ascii=False).encode(), mtime=0)).decode()
    notebook.cells.extend([make.new_code_cell(bundle_header + 'TECHNICAL_BUNDLE = ' + repr(bundle), id='technical-bundle',
                           metadata={'cellView': 'form'}), *tail])
    nbformat.validate(notebook)
    return notebook


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--exercise-2', action='store_true', help='Generate the extended Gradio notebook')
    options = parser.parse_args()
    output = ROOT / 'inventory_agent_extended_colab.ipynb' if options.exercise_2 else OUTPUT
    nbformat.write(generate(exercise2=options.exercise_2), output)
