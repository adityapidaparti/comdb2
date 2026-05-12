# Antithesis Run Status Polling Notes

Target run name: `comdb2 cluster — bank workload (exe.dev)`

Tenant: `honey-whale`

Snouty version observed:

```sh
/home/exedev/.local/bin/snouty --version
```

Output:

```text
snouty 0.3.6
```

## Observed `snouty api` Surface

This command works and is the top-level API help output:

```sh
/home/exedev/.local/bin/snouty api --help
```

Observed output:

```text
Access raw API endpoints

Usage: snouty api <COMMAND>

Commands:
  webhook  Send a raw webhook request
  help     Print this message or the help of the given subcommand(s)

Options:
  -h, --help  Print help
```

This sub-help also works:

```sh
/home/exedev/.local/bin/snouty api webhook --help
```

Observed shape:

```text
Usage: snouty api webhook [OPTIONS] --webhook <WEBHOOK> [ARGS]...

Arguments:
  [ARGS]...
          Parameters as `--key value` pairs

Options:
  -w, --webhook <WEBHOOK>
          Webhook endpoint name (e.g., basic_test, basic_k8s_test)

      --stdin
          Read parameters from stdin (JSON or Moment.from format)
```

The documented working API command shape is:

```sh
/home/exedev/.local/bin/snouty api webhook -w <webhook-name> --stdin
/home/exedev/.local/bin/snouty api webhook -w <webhook-name> --key value
```

I did not call a webhook endpoint while checking run status, because `webhook` sends raw webhook requests and can launch Antithesis work. It is not a read-only run-list or run-status endpoint.

## Unsupported Commands Checked

These commands do not exist in snouty v0.3.6:

```sh
/home/exedev/.local/bin/snouty api runs --help
/home/exedev/.local/bin/snouty api run --help
/home/exedev/.local/bin/snouty api status --help
/home/exedev/.local/bin/snouty api report --help
/home/exedev/.local/bin/snouty api triage --help
/home/exedev/.local/bin/snouty api get --help
```

Each returned exit code 2 with an error like:

```text
error: unrecognized subcommand 'runs'

Usage: snouty api <COMMAND>

For more information, try '--help'.
```

The generated bash completions also list only `webhook` and `help` under `snouty api`.

## Status Polling Gap

I could not list recent runs for tenant `honey-whale`, fetch the latest run named `comdb2 cluster — bank workload (exe.dev)`, read its status, read finding counts, or fetch a triage report URL through `snouty api`, because no observed `snouty api` subcommand exposes those read operations.

No working `snouty api` command was observed for:

- listing runs
- filtering runs by test name
- fetching run status
- fetching finding counts
- fetching triage report metadata or URL

## Auth Caveats

The requested legacy credentials files exist:

- `~/.antithesis-username`
- `~/.antithesis-password`

`check-run.sh` reads both files, strips newlines, exports `ANTITHESIS_USERNAME` and `ANTITHESIS_PASSWORD`, and defaults `ANTITHESIS_TENANT` to `honey-whale`.

Snouty `run --help` says `ANTITHESIS_API_KEY` is preferred, while `ANTITHESIS_USERNAME` and `ANTITHESIS_PASSWORD` are legacy credentials. I did not reach a run-status API auth check because the relevant `snouty api` endpoint does not exist.

## Script JSON Shape

Because no run-status endpoint exists, `check-run.sh` produces a real diagnostic JSON object and exits nonzero instead of mocking status data:

```json
{
  "status": null,
  "duration": null,
  "findings": {
    "new": null,
    "ongoing": null,
    "resolved": null
  },
  "triageUrl": null,
  "targetRunName": "comdb2 cluster — bank workload (exe.dev)",
  "tenant": "honey-whale",
  "error": "snouty api v0.3.6 exposes only webhook; no observed snouty api endpoint can list runs, fetch run status, or fetch triage reports"
}
```

## Sample Output

Command:

```sh
./antithesis/scripts/check-run.sh
```

Exit code: `2`

Output:

```json
{"status":null,"duration":null,"findings":{"new":null,"ongoing":null,"resolved":null},"triageUrl":null,"targetRunName":"comdb2 cluster — bank workload (exe.dev)","tenant":"honey-whale","error":"snouty api v0.3.6 exposes only webhook; no observed snouty api endpoint can list runs, fetch run status, or fetch triage reports"}
```
