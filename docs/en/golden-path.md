# Golden Path Guide

Language - [English](golden-path.md) | [Português (BR)](../pt-br/golden-path.md)

The platform provides two explicit, executable Golden Paths unified under `python -m bb`. Run every `python -m bb` command from the repository root, because `bb` is a package of this repository and is not installed.

## Consumer Golden Path - Adopting Building Blocks

1. **Discover** - Query existing capabilities before writing code via `python -m bb discover --query "<need>"`, in Portuguese with `python -m bb discover --query "<necessidade>" --locale pt-BR`, or MCP server `python -m catalog mcp`.
2. **Initialize** - Generate a runnable product and the starter configs of the three messaging blocks with `python -m bb init-product <name> --dir <path>`. It refuses to overwrite an existing product unless `--force` is given.
3. **Validate** - Verify all configuration files against block contracts with `python -m bb validate <config_dir>`.
4. **Run Locally** - Start the complete local ecosystem around your product with `python -m bb up --dir <path> --free-ports`. Without `--dir` the command runs the challenge product, and `--decision <file>` chooses its decision module. [Send a Sample Event](#send-a-sample-event) shows how to publish a message, watch it flow and stop the stack.
5. **Provision Cloud Infrastructure** - Compose block Terraform modules using `profile = "dev"`, `profile = "standard"`, or `profile = "production"` as shown in [infra/examples/full-stack/main.tf](../../infra/examples/full-stack/main.tf) and verify with `python -m bb tf-check`.

## Send a Sample Event

`python -m bb up` prints one line per process with its address, then a `workdir` line and the notice that everything is ready. With `--free-ports` the ports change on every start, so copy the address shown on the `local-transport` line and use it as `<transport-url>`.

- **Publish** - Save the script below as `publish_sample.py` and, in a second terminal, run `python publish_sample.py <transport-url>`. It sends one CloudEvents message through `POST /v1/topics/{topic}/messages`, the publish route of the [transport contract](transport-contract.md). The topic `demo.requests` and the type `example.demo.requested.v1` are the ones generated for a product initialized as `demo`. For another name, read `inputs[0].topic` and `inputs[0].event_type` in `config/ingestion.json`. The answer is status 202 with the number of subscriptions that received the message.
- **Observe** - Open `<transport-url>/v1/topics` in a browser, or call `GET /v1/topics` with any HTTP client. Each topic reports how many messages it received. After the sample, `demo.requests` and `demo.decided` count one message each, and so do the topics that `distributor` and `communication` publish to. The `audit` subscription that the runtime creates on those last topics keeps the final events in `pending`, because no local process consumes them. A `dead` count above zero on any other subscription points at the block that failed to handle the message.
- **Stop** - Press Ctrl+C in the terminal that runs `python -m bb up`. Every process is stopped and the temporary folder shown on the `workdir` line is removed, so messages and idempotency records do not survive to the next start.

```python
import json
import sys
import urllib.request

event = {
    "specversion": "1.0",
    "id": "sample-1",
    "source": "/manual",
    "type": "example.demo.requested.v1",
    "data": {"id": "sample-1", "email": "reader@example.com"},
}
request = urllib.request.Request(
    sys.argv[1] + "/v1/topics/demo.requests/messages",
    data=json.dumps(event).encode("utf-8"),
    headers={"Content-Type": "application/json"},
)
with urllib.request.urlopen(request) as response:
    print(response.status, response.read().decode("utf-8"))
```

## Producer Golden Path - Creating New Building Blocks

1. **Scaffold** - Run `python -m bb scaffold <block_name> --shape event-driven-capability`.
2. **Define Contracts** - Author OpenAPI, AsyncAPI, and JSON Schema contracts under `contracts/`.
3. **Implement Inside Hexagonal Layers** - Keep `domain/` pure, define `ports/`, write `application/` tests first, then wire `adapters/` in `bootstrap.py`.
4. **Verify All 16 Fitness Functions** - Run `python -m bb verify` and `python -m bb test`.
5. **Document Bilingually** - Complete English and Brazilian Portuguese `README` and `SPEC` files plus `i18n.pt-BR` in `block.json`.

## What Each Command Proves

- `python -m bb verify` is static analysis. It reads files, descriptors, contracts, imports and documents of each block and does not run any block.
- `python -m bb test` proves behaviour. It runs the suite of every block, tool and package it discovers and fails when a suite is missing or runs zero tests.
- `python challenge/acceptance` proves the composition. It starts the real processes and checks the events that reach each destination.
- `python -m bb tf-check` formats, validates and tests the Terraform modules without applying them to a cloud account.

Each proof has a limit that is worth knowing.

- The verifier guards against accidental coupling, not deliberate obfuscation: code written to hide an import from static analysis can get past it. The verifier CLI stops with an error after a time limit instead of hanging, and the flag `--timeout` sets that limit, as the [verifier guide](../../tools/verifier/README.md) describes.
- The regular expression safety check applied to configuration is a conservative static budget, not a guarantee, and configuration is treated as trusted input written by the operator.
- The acceptance run probes the decision rules at the boundary amounts of each channel, at amounts far from the boundaries and at amounts drawn from a seed for that run, so it shows agreement at those points and not for every possible amount.

## Product Contract

`python -m bb up --dir <path>` and the acceptance run treat the product as a black box that honours four points.

- **Package** - The product directory holds a package named `product`, started as `python -m product`, and a `config/` folder with one configuration file per messaging block.
- **Address** - The process binds `PRODUCT_HOST`, default `127.0.0.1`, and `PRODUCT_PORT`, default `8200`. Port `0` asks the operating system for a free port.
- **Listening line** - After binding, the process writes one JSON line to standard output containing `"message": "listening"` and the integer `port`. The runtime reads the real port from this line, so a product that never prints it is reported as not started.
- **Health** - `GET /health` answers 200 while the product can take requests. The runtime polls it before it starts the blocks that call the product.

## Environment Variables

Every variable overrides the matching configuration value. The descriptor `block.json` of each block lists its own under `configuration.environment_variables`.

| Variables | Read by | Meaning |
| --- | --- | --- |
| `CATALOG_CONFIG`, `CATALOG_ROOTS`, `CATALOG_HOST`, `CATALOG_PORT` | `catalog` | Configuration file path, bind address and backend selection of that process |
| `IDEMPOTENCY_CONFIG`, `IDEMPOTENCY_HOST`, `IDEMPOTENCY_PORT`, `IDEMPOTENCY_DATA`, `IDEMPOTENCY_STORAGE_BACKEND`, `IDEMPOTENCY_DYNAMODB_TABLE` | `idempotency` | Configuration file path, bind address and backend selection of that process |
| `INGESTION_CONFIG`, `INGESTION_HOST`, `INGESTION_PORT`, `INGESTION_TRANSPORT_BACKEND` | `ingestion` | Configuration file path, bind address and backend selection of that process |
| `DISTRIBUTOR_CONFIG`, `DISTRIBUTOR_HOST`, `DISTRIBUTOR_PORT`, `DISTRIBUTOR_TRANSPORT_BACKEND` | `distributor` | Configuration file path, bind address and backend selection of that process |
| `COMMUNICATION_CONFIG`, `COMMUNICATION_HOST`, `COMMUNICATION_PORT`, `COMMUNICATION_TRANSPORT_BACKEND` | `communication` | Configuration file path, bind address and backend selection of that process |
| `TRANSPORT_HOST`, `TRANSPORT_PORT`, `TRANSPORT_DATA` | `tools/local-transport` | Configuration file path, bind address and backend selection of that process |
| `TRANSPORT_URL` | `ingestion`, `distributor`, `communication` | Base URL of the HTTP transport when the backend is the local one |
| `AWS_REGION`, `AWS_ENDPOINT_URL` | `ingestion`, `distributor`, `communication` | Region and endpoint override of the optional cloud adapter |
| `PRODUCT_HOST`, `PRODUCT_PORT` | the product | Bind address of the product process |
| `TF_CMD` | `python -m bb tf-check` | Path of the Terraform binary when `terraform` is not on `PATH` |
| `BB_DEBUG` | `python -m bb` | When set, `bb` shows the traceback of an unexpected internal error; otherwise the error is one line and the exit code is 70 |
