# Create a Lakehouse Job from YAML (Yandex Cloud)

Use [setup](setup.md) to configure `DataLensClientYC`. Choose a collection
and a cloud environment in the same organization. The endpoint must support
`parseLakehouseJobConfig`, `createLakehouseJob`, and `getLakehouseOperation`.
An `ENDPOINT_NOT_FOUND` error during parsing means no creation request was
sent. Check the endpoint and API availability before trying again.

## Submit and wait

The example creates a Job without running it. It assumes permission to create
the resource, wait, and print the IDs. For agent use, follow the
[operation result handling guidance](lakehouse-operations.md#authorize-result-handling-before-reads-or-inspection).

Save this configuration as `jobs/example.yaml`.

```yaml
cmd: python -m job_modules
cloud-instance-types: [c2-m8]
inputs:
  - message.txt
env:
  python:
    local-paths: [job_modules]
```

Put a line of text in `jobs/message.txt` and save this Python module as
`jobs/job_modules/__main__.py`.

```python
from pathlib import Path

print(Path("message.txt").read_text().strip())
```

Run the following from the parent directory of `jobs/` after replacing the
two IDs. Save the operation ID before waiting so you can resume later.

```python
from datalens_sdk import DataLensClientYC, EntryLocation, LakehouseJobCreated

with DataLensClientYC() as client:
    operation = (
        client.create.lakehouse_job(
            config="jobs/example.yaml",
            name="Example Job",
            location=EntryLocation.collection("<collection-id>"),
            cloud_environment_id="<cloud-environment-id>",
        )
        .description("Daily import")
        .build(timeout=120)
    )
    print(operation.id)
    completed = operation.wait(timeout=600)
    result = LakehouseJobCreated.from_operation(completed)
    print(result.job_id, result.operation_id)
```

## Local files and uploads

The service parses a nonempty UTF-8 YAML file of at most 32 KiB. Paths in
the YAML are relative to its directory and must stay within it. The SDK
snapshots inputs and packages Python modules before sending the creation
request. A prepared file must be smaller than 5 GiB. Distinct content can
total up to 10 GiB.

**Keep modules in a dedicated directory.** The SDK recursively includes
hidden files such as `.env` and `.git` in ZIP archives. It rejects symlinks
inside modules and, on Windows, junctions and other reparse points. It also
archives single Python files. Existing ZIP files are uploaded unchanged.

If the service requests missing content, the SDK uploads only those files
to signed HTTPS URLs, then repeats the same creation request with its original
idempotency key. The upload does not forward SDK credentials or follow
redirects. The default upload transport respects `HTTPS_PROXY` and `NO_PROXY`.

For custom transport behavior use `DataLensClientYC(transport=...)`. Submission
uses the SDK HTTP session directly and bypasses `post_json` and
`post_json_object` overrides. JSON-only clients cannot submit Jobs.

## Timeouts and recovery

- `build()` defaults to 600 seconds for preparation, parsing, uploads, and
  submission. Create retries transient transport errors, HTTP 429, and 5xx
  responses. The initial delay is one second and doubles up to ten seconds.
  On HTTP 429 a longer valid `Retry-After` takes precedence. If the delay
  requested by the server exhausts the budget, the SDK returns the 429 error.
  With a shared limiter this includes a longer `RateLimit-Reset`. For example,
  if five seconds remain and the reset takes 60 seconds, the SDK preserves
  the rejection and request ID even when `Retry-After` is only one second.
  This also applies if another client extends the pause during backoff
  and the limiter refuses the retry before dispatch. Once the retry is
  sent, its outcome takes precedence over the earlier rejection.
- Each `build()` call starts a new submission with a fresh key. After
  `DataLensJobTimeoutError`, check whether the Job exists before resubmitting.
  A malformed response can carry an ID in `InvalidResponseError.operation_id`.
- `operation.wait()` has its own timeout, 600 seconds by default. It returns
  a terminal operation, including when creation failed. Check `completed.error`
  or call `LakehouseJobCreated.from_operation(completed)`, which raises
  `LakehouseJobCreationError` on a terminal failure. A status request failure
  alone does not establish that the Job failed.
- After `DataLensOperationTimeoutError`, use `error.last_operation.wait()`
  while the client is open. To resume in another session, call
  `client.get.lakehouse_operation(by_id=saved_operation_id).wait()`.
  See [Lakehouse operations](lakehouse-operations.md) for polling and errors.
