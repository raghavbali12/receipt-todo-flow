# Receipt To-Do Flow

Say a to-do out loud and get it as a paper ticket on a small thermal printer.

An audio transcription goes to an n8n workflow. A Claude agent turns the messy transcript into structured tickets, and a small FastAPI service prints each one on a USB receipt printer.

I was inspired by task-tracking that I use at work through [Jira](https://www.atlassian.com/software/jira). I find it easier to have a unit of work that I can track the status of and making it a physical system takes away the dependence on screens and other distractions.
I also wanted to make it as easy as possible to capture tasks, so that there were less barriers to using the system. The idea is to turn messey, unstructured thoughts into actionable to-do tasks.

## Demo

Dictated text:

```
I need to go and schedule my dentist appointment I should probably do it next week maybe starting Monday I should call them and see if this is they have any opportunities or any openings for that point this is pretty high priority I'm having some tooth pain so I definitely need to make sure I get it done as soon as possible.
```

![A dictated to-do printing as a ticket](docs/demo.gif)

## How it works

```mermaid
flowchart LR
    A["iPhone Shortcut<br/>or Pebble Index 01 ring"] -- "POST transcript" --> B["n8n webhook"]
    B --> C["AI Agent<br/>Claude + structured output"]
    C -- "tickets[]" --> D["Split Out Tickets"]
    D -- "POST /print, one per ticket" --> E["Print service<br/>FastAPI on macOS"]
    E -- "ESC/POS over USB" --> F["DFR0503<br/>thermal printer"]
    E --> G[("ticket_log.jsonl")]
    E <--> H2[("ticket_counter.json")]
    E -- "result per ticket" --> H["Summarize results"] --> I["Webhook reply<br/>Printed 2 of 2 ticket(s)"]
```

1. **Capture.** Any source can send the raw speech-to-text transcript to an n8n webhook, as `{"text": ...}` or `{"transcription": ...}`.
2. **Understand.** An n8n AI Agent node calls Claude with the system prompt stored in [the workflow](n8n/receipt-todo-agent.json). A Structured Output Parser holds the reply to a JSON schema: a list of tickets, each with a title, details, priority and a T-shirt effort size.
3. **Print.** Each ticket is posted to the print service, which renders it with `python-escpos` and sends it to the printer over USB.
4. **Report back.** The workflow counts what printed and replies to the caller, such as "Printed 2 of 2 ticket(s)", and names any ticket that failed.

## Design choices

- **One ticket per goal.** The prompt groups the steps of one errand into a single ticket ("Buy groceries" with a list) and only splits unrelated goals. Self-corrections like "Thursday, no, Friday" keep the final version, and the model is told never to invent details.
- **Schema-checked output.** The agent's reply goes through a JSON schema before anything prints, and the service validates it again with Pydantic. If the agent fails, the workflow returns an error instead of printing garbage.
- **Fits the paper.** The prompt keeps titles to 32 characters, one printed line, and asks for plain ASCII because the printer can't render emoji or smart quotes.
- **Safe ticket numbers.** A lock allows one print job at a time. The counter only advances after a successful print and is saved with an atomic file swap, so a printer error never uses up a number.
- **Printed tickets are searchable.** Each print is appended to a JSON Lines log, which the `GET /tickets` endpoints read. A failed log write never turns a printed ticket into an error.
- **Local by default.** The service binds to `127.0.0.1` unless you change it in `.env`. The webhook path and the Anthropic credential stay in n8n, and the workflow file here is a template with placeholders.

## Tech stack

Python, FastAPI, Pydantic, python-escpos and PyUSB for the service; n8n with its LangChain AI Agent node and Claude for the voice pipeline; launchd to keep it running on macOS.

## Requirements

- macOS (the run script and launch agent assume it)
- Python 3.10 or newer
- [Homebrew](https://brew.sh) and `libusb`
- A [DFR0503 thermal printer](https://www.dfrobot.com/product-1799.html) connected over USB

## Setup

```bash
brew install libusb
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Run

```bash
./run.sh
```

The service listens on `127.0.0.1:8787`. To change this or any other setting, copy [`.env.example`](.env.example) to `.env` and edit it. `run.sh` loads it at start.

## API

### `POST /print`

| Field      | Required | Limit                       | Description                                      |
| ---------- | -------- | --------------------------- | ------------------------------------------------ |
| `title`    | yes      | 1–100 characters            | The task                                         |
| `priority` | yes      | `low`, `medium` or `high`   | Printed under the ticket number; any letter case |
| `effort`   | no       | `XS`, `S`, `M`, `L` or `XL` | Printed under the priority; any letter case      |
| `details`  | no       | 600 characters              | Extra notes; line breaks are kept                |
| `ticket`   | no       | 16 characters               | Use this number instead of the automatic one     |

```bash
curl -X POST http://127.0.0.1:8787/print \
  -H 'Content-Type: application/json' \
  -d '{"title": "Buy milk", "details": "2% if they have it", "priority": "high", "effort": "S"}'
```

Response:

```json
{ "printed": true, "ticket": "RB-1" }
```

A printer error returns HTTP 503. The automatic number advances only after a successful print without a `ticket` override.

Each successful print is added to a log file, one JSON record per line. If the log can't be written, the ticket still prints and the error goes to the service log.

### `GET /tickets/{number}`

Looks up a printed ticket, for example `RB-12`. The prefix is optional, so `12` works too. It returns a list, newest first, because a number reused through the `ticket` override has one entry per print. An unknown number returns HTTP 404.

```bash
curl http://127.0.0.1:8787/tickets/12
```

```json
[
  {
    "ticket": "RB-12",
    "printed_at": "2026-12-01T09:30:12",
    "title": "Buy milk",
    "details": "2% if they have it",
    "priority": "high",
    "effort": "S"
  }
]
```

### `GET /tickets`

Returns the most recently printed tickets, newest first. Use `?limit=` to set how many, from 1 to 500. The default is 20.

### `GET /health`

Returns the service status and the next ticket number. It does not check the printer.

```json
{ "status": "ok", "next_ticket": "RB-2" }
```

## n8n workflow

[`n8n/receipt-todo-agent.json`](n8n/receipt-todo-agent.json) is the workflow that connects the voice shortcut to this service. A webhook receives the transcript, an AI agent turns it into tickets, and each ticket is posted to `POST /print`. The workflow replies with how many tickets printed.

The file is a template. It leaves out the webhook path, credentials and instance IDs from the original export.

To set it up:

1. In n8n, choose **Import from file** and select the JSON file.
2. In the **Anthropic Chat Model** node, select your Anthropic credential.
3. In the **Webhook** node, replace `REPLACE-WITH-A-RANDOM-PATH` with a long random string. The node has no authentication, so anyone who has the URL can print and use your API credits. Header authentication adds a check.
4. In the **Print Ticket** node, replace `REPLACE-WITH-SERVICE-HOST` with the address the print service listens on. This is the `HOST` value in your `.env`, such as your Tailscale IP or hostname. If you left `HOST` at the default `127.0.0.1`, use `127.0.0.1` when n8n runs directly on the Mac, or `host.docker.internal` when it runs in Docker.
5. Activate the workflow, then send your voice shortcut's request, a `POST` with `{"text": "<transcript>"}`, to the production webhook URL. The workflow also accepts `{"transcription": "<transcript>"}`.

To change how notes become tickets, edit the system prompt in the **AI Agent** node. The prompt limits `details` to 600 characters, the same as `POST /print`. If the workflow's JSON schema sets its own limit, make it match.

## Configuration

Set these environment variables to override the defaults.

| Variable              | Default                                     | Description                            |
| --------------------- | ------------------------------------------- | -------------------------------------- |
| `PRINTER_VENDOR_ID`   | `0x0525`                                    | USB vendor ID                          |
| `PRINTER_PRODUCT_ID`  | `0xA4A7`                                    | USB product ID                         |
| `PRINTER_IN_EP`       | `0x81`                                      | USB IN endpoint                        |
| `PRINTER_OUT_EP`      | `0x02`                                      | USB OUT endpoint                       |
| `TICKET_PREFIX`       | `RB`                                        | Prefix for ticket numbers              |
| `TICKET_MASTHEAD`     | `TO-DO TICKET`                              | Heading, cut off after 16 characters   |
| `TICKET_COUNTER_FILE` | `ticket_counter.json` in the project folder | Where the last ticket number is stored |
| `TICKET_LOG_FILE`     | `ticket_log.jsonl` in the project folder    | Where printed tickets are recorded     |

## Start at login

[`local.receipt-todo-flow.plist`](local.receipt-todo-flow.plist) is a launchd agent that starts the service at login and restarts it if it exits.

The agent expects the project at `$HOME/Projects/receipt-todo-flow`. If yours is elsewhere, edit the path under `ProgramArguments`. Then, from the project folder:

```bash
cp local.receipt-todo-flow.plist ~/Library/LaunchAgents/
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/local.receipt-todo-flow.plist
```

To stop and remove it:

```bash
launchctl bootout gui/$(id -u)/local.receipt-todo-flow
rm ~/Library/LaunchAgents/local.receipt-todo-flow.plist
```

Logs are written to `/tmp/receipt-todo-flow.log`.

## Security

The API has no authentication. It is only reachable from your own machine by default. If you set `HOST=0.0.0.0`, anyone on your network can print to it.

## Networking

The print service and n8n both run on an M4 Mac mini that is part of a Tailscale network (tailnet). Any device on the tailnet that your access rules allow can call the n8n webhook, using the Mac's Tailscale IP or its MagicDNS name.

## Integration use cases

I utilize this flow to create a real-world kanban board to track various tasks I need to do:

<img src="docs/Kanban_board.jpg" alt="A physical kanban task-tracking board" width="500">

To print tickets, I use two methods of ingestion:

1. iPhone Shortcut
2. [Pebble Index 01](https://repebble.com/index) webhook

For both of these cases, I simply speak whats on my mind as a stream of consciousness, and the workflow parses them for action items and prints tickets for them. I then take these tickets and put them on my kanban board with different color push pins for priority (red: high, yellow: medium, blue: low).

## License

[MIT](LICENSE)
