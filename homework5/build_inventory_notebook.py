"""Generate the self-contained Colab artifact from the Python sources."""

from pathlib import Path

import nbformat


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / 'inventory_agent_colab.ipynb'


def generate():
    make = nbformat.v4
    cells = []

    def markdown(cell_id, text):
        cells.append(make.new_markdown_cell(text.strip(), id=cell_id))

    def code(cell_id, text):
        source = text.strip()
        compile(source, cell_id, 'exec')
        cells.append(make.new_code_cell(source, id=cell_id))

    pins = [line for line in (ROOT / 'requirements.txt').read_text(encoding='utf-8').splitlines()
            if line and not line.startswith('nbformat==')]
    markdown('intro', '''
# Inventory agent

Run setup, the two application code cells, and the connection cell. Then choose a scenario below or restore a saved thread. Orders, supplier communications and receipts are simulated.

Add these Colab Secrets and grant this notebook access to them.

- `OPENAI_API_KEY` and `OPENAI_MODEL` for a model that supports tool calling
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
    local_import = 'from inventory_service import InventoryService\n'
    if agent_source.count(local_import) != 1:
        raise ValueError('Expected exactly one local import to inline')
    code('inventory-graph', agent_source.replace(local_import, ''))

    markdown('configure-heading', '## Connect using Colab Secrets')
    code('configure', '''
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
    url = colab_secret('SUPABASE_URL')
    key = colab_secret('SUPABASE_KEY')
    dsn = colab_secret('SUPABASE_DB_URI')
    check_project_settings(url, dsn)
    model = connect_model(colab_secret('OPENAI_MODEL'), colab_secret('OPENAI_API_KEY'))
    connection = None
    client = None
    try:
        connection = open_checkpoint_connection(dsn)
        try:
            service, client = connect_inventory(url, key)
            service.list_inventory()
            graph = build_inventory_graph(model, service, connection)
        except Exception:
            raise RuntimeError('Could not initialize the inventory RPC client. Check SUPABASE_URL and the service-role key.') from None
    except Exception:
        if connection is not None:
            connection.close()
        if client is not None:
            client.postgrest.aclose()
        model.root_client.close()
        raise
    return connection, service, client, model, graph


db, inventory, supabase_client, model, graph = connect_colab_session()
thread_id = None
last_turn = []
print('OpenAI tool calling and the deployed inventory checkpoint schema are ready.')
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
    code('receive', '''
DAYS_TO_ADVANCE = None  # Set a positive integer to simulate elapsed days.

if DAYS_TO_ADVANCE is not None:
    if thread_id is None:
        raise ValueError('Start or restore a current thread first.')
    _turn_scope(db, thread_config(thread_id))
    print('Simulated date:', inventory.advance_clock(DAYS_TO_ADVANCE,
          admin_database_url=colab_secret('SUPABASE_DB_URI')))
    print('Orders received:', inventory.receive_due())
''')

    markdown('close-heading', '## Close connections')
    code('close', '''
db.close()
supabase_client.postgrest.aclose()
model.root_client.close()
print('Connections closed. Keep the thread ID to restore the conversation later.')
''')

    notebook = make.new_notebook(cells=cells, metadata={
        'kernelspec': {'name': 'python3', 'display_name': 'Python 3', 'language': 'python'},
        'language_info': {'name': 'python', 'version': '3.12'},
        'colab': {'provenance': []},
    })
    nbformat.validate(notebook)
    return notebook


if __name__ == '__main__':
    nbformat.write(generate(), OUTPUT)
