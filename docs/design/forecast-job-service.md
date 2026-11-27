# Forecast Job Service

**Superseded for the beta.** This page records the durable queue option. The beta sends forecast inputs directly to a [private forecast API](forecast-worker.md) and receives the result on the same call. Revisit this option if accepted forecasts need to survive the original request or a process restart.

## 1. Problem statement

When a user requests a forecast, the analysis service selects the trading dates and the version of daily prices the forecast will use. The worker may start later, after a price refresh. The job service needs to make the forecast available to the worker and protect that exact price snapshot until the worker and chart have captured the inputs they need. An accepted job must have both a runnable queue entry and the record that protects its assigned history. If either write fails, the request fails admission and neither record should remain.

## 2. Queue decision

Use **Procrastinate**, a Python task-queue library backed by PostgreSQL. It uses the database already planned for price history and supports creating a queue entry on the application's existing connection. This gives queue admission and snapshot protection the same transaction without a separate broker or a custom queue implementation. A user forecast request triggers admission, and the CPU worker runs the queued task. The analysis service owns date selection, Procrastinate handles delivery to the worker, and the worker owns the forecast calculation. [Procrastinate overview](https://procrastinate.readthedocs.io/en/stable/) · [External transaction support](https://procrastinate.readthedocs.io/en/stable/howto/production/external_connection.html)

## 3. Forecast admission

The queued design's worker request contains the application's `job_id`, the assigned `snapshot_id`, the ordered `selected_dates`, and method and preprocessing versions. The application keeps its job ID across the pin, worker request, and result. Procrastinate's queue ID is internal. Personal inputs stay outside this payload.

Compute the fixed deadline once when admission begins, before waiting for the admission lock. It covers that wait, queue time, execution, and any automatic retry. Store it as durable job metadata alongside the typed worker request. The analysis service can stop waiting sooner. Within one short PostgreSQL transaction, take the queue-wide admission lock, then take the existing per-ticker lock. The admission lock serializes forecast admissions across tickers. Check the queue limit, the time remaining, and whether the assigned snapshot can still be protected before writing the pin or task.

Count outstanding forecasts in PostgreSQL, including running jobs and delayed retries. The outstanding count enforces the queue cap. For the time check, estimate the wait by counting only ready jobs ahead and running work ahead. Charge each counted job its full, fixed runtime budget for its job class. Add the incoming job's runtime budget and a safety margin, then compare the total with the time left before its deadline using the database clock. The queue cap bounds the count. Runtime budgets, the margin, the queue cap, and the deadline duration remain open pending benchmarks. Use the same budget for jobs in a class and derive queue counts from PostgreSQL for each check.

Check expiry first. Report it if the request has already reached its deadline or the remaining budget is too short for the job even with an empty queue. Otherwise, return overload when the queue is full or its estimated wait leaves too little time for a new forecast. Once admitted, a job that can no longer fit an attempt within its deadline ends as expired. These checks may reject a job that happens to finish faster than the estimate.

On admission, write the snapshot *pin*, which records the job ID, ticker, snapshot ID, and expiry. Refresh and cleanup use it to preserve the close values that belong to the assigned snapshot, including older values replaced by a new publication. Submit the Procrastinate task using the same database connection, then commit. A commit makes both writes visible. A rollback leaves neither. Return the application job handle after commit. [External transaction support](https://procrastinate.readthedocs.io/en/stable/howto/production/external_connection.html)

```mermaid
sequenceDiagram
    participant A as Analysis service
    participant J as Forecast job service
    participant D as PostgreSQL
    participant Q as Procrastinate
    A->>J: Submit typed request with job ID, snapshot ID, and fixed dates
    J->>D: Begin transaction, take admission lock, then lock ticker
    J->>D: Check queue capacity, time budget, and snapshot
    alt Checks pass
        J->>D: Write snapshot pin for application job ID
        J->>Q: Submit task on the same database connection
        Q->>D: Insert task in the open transaction
        alt Both writes succeed and transaction commits
            J->>D: Commit pin and task together
            J-->>A: Return accepted job handle
        else Write or commit fails
            J->>D: Roll back the transaction
            J-->>A: Return a typed admission error
        end
    else A check fails
        J->>D: Roll back the transaction
        J-->>A: Return overload, expiry, or snapshot error
    end
```

For example, a job assigned snapshot `42` and dates Tuesday through Friday keeps those inputs if snapshot `43` is published before the worker starts. If submission fails after the pin is written, the rollback removes the pin and leaves the worker with no task for that request.

## 4. Job states and worker concurrency

The app validates a request before submission. The first saved job state is **queued**, after admission commits. Procrastinate tracks queue execution. The app applies its own deadline and checks for a committed result during recovery. [Procrastinate job states](https://procrastinate.readthedocs.io/en/stable/discussions.html#what-are-the-different-states-of-a-job-and-how-do-they-go-from-one-to-another)

| App term | Procrastinate state | Meaning |
|---|---|---|
| Queued | `todo` | Waiting for a worker. A retry can have a time before which it is ineligible. |
| Running | `doing` | A worker has claimed the job. |
| Succeeded | `succeeded` | The worker completed the job and recorded its result. |
| Failed | `failed` | The job ended with an execution failure. |
| Expired | App outcome | The job reached its deadline or the time left was too short for another attempt. |

Give forecasts equal priority. Claim eligible committed jobs in original creation order. A delayed retry is ineligible until its scheduled time. When it becomes ready, it takes its original place among the other eligible jobs. For example, job A was created before B and C. If A is waiting for a retry when B is claimed, B runs. If A becomes ready before the next claim, it goes ahead of C. Each job stays within its original deadline. [Procrastinate job ordering](https://procrastinate.readthedocs.io/en/stable/discussions.html#about-locks)

At claim, check that the runtime budget plus margin fits before the original deadline. An eligible worker reads the exact pinned snapshot and selected dates. Publish a result only if the claim is still current and the database deadline has time left. Check both conditions as part of the write so an obsolete claim or late worker cannot publish. A valid `unavailable` response can complete normally. [Worker result](forecast-worker.md#result)

Allow one automatic retry in total for a recognized temporary failure or recovery after a worker crash. The job service initiates crash recovery using Procrastinate's stalled-job check, which uses worker heartbeats to identify workers that have stopped checking in. Before retrying, check whether the job already has a committed result and reconcile it if present. With no committed result, retry only if the one retry is unused and the remaining time covers any delay, work ahead, the fixed runtime budget, and the safety margin. Estimate work ahead from PostgreSQL in the job's original queue position. Keep the same job ID, pin, selected dates, and deadline. A permanent execution error or an exhausted retry allowance ends the job. The browser's **Retry** starts a fresh authorized request. [Procrastinate retry strategies](https://procrastinate.readthedocs.io/en/stable/howto/advanced/retry.html) · [Procrastinate stalled jobs](https://procrastinate.readthedocs.io/en/stable/howto/production/retry_stalled_jobs.html) · [Interrupted forecast](component-interactions.md#interrupted-forecast)

Recovery and cleanup must retire expired queue entries so they stop counting against the cap, including delayed retries and stalled jobs that no worker will complete. Check for a committed result before retiring a stalled job as expired.

```mermaid
flowchart LR
    Validated["Validated forecast request"] -->|"Admission commits"| Queued["Queued"]
    Queued -->|"Claim oldest ready job"| Claim["Check remaining time"]
    Claim -->|"Attempt fits"| Running["Read pinned snapshot and run forecast"]
    Claim -->|"Attempt would exceed deadline"| Expired["Expired"]
    Running -->|"Current claim commits result before deadline"| Finished["Result ready"]
    Running -->|"Deadline passes before result commits"| Expired
    Running -->|"Permanent execution error"| Failed["Failed"]
    Running -->|"Temporary error or stalled worker"| Recovery["Check for a committed result"]
    Recovery -->|"Result committed"| Finished
    Recovery -->|"Retry available and fits"| Queued
    Recovery -->|"Retry available but would exceed deadline"| Expired
    Recovery -->|"Retry already used"| Failed
```

Start with one worker process and Procrastinate concurrency set to `1`. The deployment controls the number of worker processes, and Procrastinate controls how many jobs each process can run at once. Two workers with concurrency `1` can run two different jobs at the same time. Each process keeps its forecast inputs and intermediate values in its own memory. A Python thread semaphore limits access within one process. Use PostgreSQL and Procrastinate's claim operation to coordinate across worker processes. [Procrastinate concurrency](https://procrastinate.readthedocs.io/en/stable/howto/production/concurrency.html) · [Python threading](https://docs.python.org/3/library/threading.html)

## 5. Result handoff and lifetime

Keep the separate forecast worker and the bounded PostgreSQL queue. The analysis service waits by job ID while the original chat request is open. The worker publishes the forecast for that request, and the analysis service uses it to send the chart data to the browser.

Keep each result for a short time after publication. The time to live (TTL) clears unread results even if the API stops or the stream disconnects. The normal path reads the result once. Browser **Retry** goes through the normal access and quota checks and creates a fresh job. [Interrupted forecast](component-interactions.md#interrupted-forecast)

```mermaid
sequenceDiagram
    participant A as Analysis service
    participant J as Forecast job service
    participant W as Forecast worker
    A->>J: Submit forecast and receive job ID
    W->>J: Publish short-lived result for job ID
    alt Original request is still waiting
        A->>J: Read result by job ID
        J-->>A: Return result for chart delivery
    else Request ended before reading
        Note over J: Result expires after its TTL
    end
```

Redis is a candidate for storing the short-lived result. Choose the result store, expiry duration, and write and acknowledgment order together. The chart must have access to the exact closes from the assigned snapshot when the pin is released. [Chart handoff review](design-review.md#db-02--the-worker-can-finish-before-the-chart-is-safe-to-build--high)

## 6. Verification and open decisions

- Against PostgreSQL, submit a forecast and inspect the pin and task from a separate connection. Verify that neither is visible before commit, both are visible after commit, and the worker can read the assigned snapshot after a newer one is published.
- Force submission to fail after the pin write. Also roll back after both writes have run. Verify in each case that neither record is visible to another connection and that the service returns an error instead of a job handle.
- Use concurrent admissions for different tickers with one forecast slot left. Verify that only one request creates a pin and task. Include a delayed retry in the outstanding count and check that its delay excludes it from the ready count. Hold the admission lock until a request expires, then release it. Verify separate overload and expiry outcomes and that neither creates a pin or task. Verify that retiring an expired queued or stalled job frees capacity.
- Enqueue A, B, and C in order. Make A fail temporarily and delay its retry. Verify that B can claim while A is delayed, then that A is claimed before C once A is ready. In a separate PostgreSQL check, run two worker processes and verify that they cannot both claim the same queued job.
- Use controlled deadlines to exercise expiry at claim, before retry, and at result publication. Check that a late or obsolete claim cannot publish. Make a temporary failure and stalled-worker recovery occur on the same job and verify they share one retry allowance. Verify that a permanent error or a valid unavailable response uses none.
- Stop the worker before a result commits. If recovery can retry, verify that it uses the original job ID, snapshot, dates, and deadline even after a price refresh. Stop the worker after a result commits but before the queue records completion. Verify that recovery reconciles the committed result without repeating the forecast or publishing a duplicate.
- Let a result publish after the API stops waiting. Verify that the result expires without a reader. Verify that a subsequent user **Retry** creates a fresh job through the normal access and quota checks.
- If this option is revisited, settle result storage, the expiry duration, queue acknowledgment, and successful pin release.
