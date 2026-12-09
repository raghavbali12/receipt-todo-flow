# Receipt To-Do Flow

A small local web service that prints to-do items as paper tickets on a DFR0503 USB thermal printer. Send a task over HTTP and get one ticket.

Each ticket shows a masthead, a ticket number (such as `#RB-12`), the priority, the effort size, the title, optional details, and the date and time it was printed.

## Requirements

- macOS (the run script and launch agent assume it)
- Python 3.10 or newer
- [Homebrew](https://brew.sh) and `libusb`
- A DFR0503 thermal printer connected over USB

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

The service listens on `127.0.0.1:8787`. Set `HOST` or `PORT` to change this.

## API

### `POST /print`

| Field | Required | Limit | Description |
|---|---|---|---|
| `title` | yes | 1–100 characters | The task |
| `priority` | yes | `low`, `medium` or `high` | Printed under the ticket number; any letter case |
| `effort` | no | `XS`, `S`, `M`, `L` or `XL` | Printed under the priority; any letter case |
| `details` | no | 600 characters | Extra notes; line breaks are kept |
| `ticket` | no | 16 characters | Use this number instead of the automatic one |

```bash
curl -X POST http://127.0.0.1:8787/print \
  -H 'Content-Type: application/json' \
  -d '{"title": "Buy milk", "details": "2% if they have it", "priority": "high", "effort": "S"}'
```

Response:

```json
{"printed": true, "ticket": "RB-1"}
```

A printer error returns HTTP 503. The automatic number advances only after a successful print without a `ticket` override.

Each successful print is added to a log file, one JSON record per line. If the log can't be written, the ticket still prints and the error goes to the service log.

### `GET /tickets/{number}`

Looks up a printed ticket, for example `RB-12`. The prefix is optional, so `12` works too. It returns a list, newest first, because a number reused through the `ticket` override has one entry per print. An unknown number returns HTTP 404.

```bash
curl http://127.0.0.1:8787/tickets/12
```

```json
[{"ticket": "RB-12", "printed_at": "2026-12-01T09:30:12", "title": "Buy milk", "details": "2% if they have it", "priority": "high", "effort": "S"}]
```

### `GET /tickets`

Returns the most recently printed tickets, newest first. Use `?limit=` to set how many, from 1 to 500. The default is 20.

### `GET /health`

Returns the service status and the next ticket number. It does not check the printer.

```json
{"status": "ok", "next_ticket": "RB-2"}
```

## Voice agent prompt

[`prompts/voice-to-ticket.txt`](prompts/voice-to-ticket.txt) is the system prompt for the AI agent that turns dictated voice notes into tickets. The agent runs outside this service, which does not read the file. After editing it, copy the new text into your voice workflow.

The prompt limits `details` to 600 characters, the same as `POST /print`. If your workflow's JSON schema sets its own limit, make it match.

## n8n workflow

[`n8n/receipt-todo-agent.json`](n8n/receipt-todo-agent.json) is the workflow that connects the voice shortcut to this service. A webhook receives the transcript, an AI agent turns it into tickets using the prompt above, and each ticket is posted to `POST /print`. The workflow replies with how many tickets printed.

The file is a template. It leaves out the webhook path, credentials and instance IDs from the original export.

To set it up:

1. In n8n, choose **Import from file** and select the JSON file.
2. In the **Anthropic Chat Model** node, select your Anthropic credential.
3. In the **Webhook** node, replace `REPLACE-WITH-A-RANDOM-PATH` with a long random string. The node has no authentication, so anyone who has the URL can print and use your API credits. Header authentication adds a check.
4. In the **Print Ticket** node, replace `REPLACE-WITH-SERVICE-HOST` with the address the print service listens on. This is the `HOST` value in your `.env`, such as your Tailscale IP or hostname. If you left `HOST` at the default `127.0.0.1`, use `127.0.0.1` when n8n runs directly on the Mac, or `host.docker.internal` when it runs in Docker.
5. Activate the workflow, then send your voice shortcut's request, a `POST` with `{"text": "<transcript>"}`, to the production webhook URL.

The system prompt in the **AI Agent** node is a copy of [`prompts/voice-to-ticket.txt`](prompts/voice-to-ticket.txt). When you change one, change the other.

## Configuration

Set these environment variables to override the defaults.

| Variable | Default | Description |
|---|---|---|
| `PRINTER_VENDOR_ID` | `0x0525` | USB vendor ID |
| `PRINTER_PRODUCT_ID` | `0xA4A7` | USB product ID |
| `PRINTER_IN_EP` | `0x81` | USB IN endpoint |
| `PRINTER_OUT_EP` | `0x02` | USB OUT endpoint |
| `TICKET_PREFIX` | `RB` | Prefix for ticket numbers |
| `TICKET_MASTHEAD` | `TO-DO TICKET` | Heading, cut off after 16 characters |
| `TICKET_COUNTER_FILE` | `ticket_counter.json` in the project folder | Where the last ticket number is stored |
| `TICKET_LOG_FILE` | `ticket_log.jsonl` in the project folder | Where printed tickets are recorded |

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
