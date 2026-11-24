# Forecast Job Service

## 1. Problem statement

When a user requests a forecast, the analysis service selects the trading dates and the version of daily prices the forecast will use. The worker may start later, after a price refresh. The job service needs to make the forecast available to the worker and protect that exact price snapshot until the worker and chart have captured the inputs they need. An accepted job must have both a runnable queue entry and the record that protects its assigned history. If either write fails, the request fails admission and neither record should remain. [Component interactions](component-interactions.md#forecast-only-flow) · [Snapshot storage](database-design.md#5-read-a-forecasts-exact-inputs)

## 2. Queue decision

Use **Procrastinate**, a Python task-queue library backed by PostgreSQL. It uses the database already planned for price history and supports creating a queue entry on the application's existing connection. This gives queue admission and snapshot protection the same transaction without a separate broker or a custom queue implementation. A user forecast request triggers admission, and the CPU worker runs the queued task. The analysis service owns date selection, Procrastinate handles delivery to the worker, and the worker owns the forecast calculation. [Procrastinate overview](https://procrastinate.readthedocs.io/en/stable/) · [External transaction support](https://procrastinate.readthedocs.io/en/stable/howto/production/external_connection.html)

## 3. Forecast admission

Use the existing typed worker request. It contains the application's `job_id`, the assigned `snapshot_id`, the ordered `selected_dates`, and method and preprocessing versions. The application keeps its job ID across the pin, worker request, and result. Procrastinate's queue ID is internal. Personal inputs stay outside this payload. [Forecast worker request and result](forecast-worker.md#4-worker-request-and-result)

Within one short PostgreSQL transaction, take the existing per-ticker lock and check that the assigned snapshot can still be protected. Write the snapshot *pin*, a record that tells refresh and cleanup which history an accepted job still needs. Submit the Procrastinate task using the same database connection, then commit. A commit makes both writes visible. A rollback leaves neither. Return the application job handle after commit. The worker reads the pinned snapshot and uses the exact dates in the submitted request. [Snapshot storage](database-design.md#5-read-a-forecasts-exact-inputs) · [External transaction support](https://procrastinate.readthedocs.io/en/stable/howto/production/external_connection.html)

```mermaid
sequenceDiagram
    participant A as Analysis service
    participant J as Forecast job service
    participant D as PostgreSQL
    participant Q as Procrastinate
    participant W as Forecast worker
    A->>J: Submit typed request with job ID, snapshot ID, and fixed dates
    J->>D: Begin transaction, lock ticker, and check snapshot
    J->>D: Write snapshot pin for application job ID
    J->>Q: Submit task on the same database connection
    Q->>D: Insert task in the open transaction
    alt Both writes succeed and transaction commits
        J->>D: Commit pin and task together
        J-->>A: Return accepted job handle
        W->>Q: Claim the next eligible committed task
        Q-->>W: Return the claimed task with fixed inputs
        W->>D: Read pinned history for the job ID and snapshot ID
        D-->>W: Return dated closes for that snapshot
    else Admission fails before commit
        J->>D: Roll back the transaction
        J-->>A: Return a typed admission error
    end
```

For example, a job assigned snapshot `42` and dates Tuesday through Friday keeps those inputs if snapshot `43` is published before the worker starts. If submission fails after the pin is written, the rollback removes the pin and leaves the worker with no task for that request.

## 4. Job states and worker concurrency

The app validates a request before submission. The first saved job state is **queued**, after admission commits. Use the Procrastinate job state as the source for the app's job status. [Procrastinate job states](https://procrastinate.readthedocs.io/en/stable/discussions.html#what-are-the-different-states-of-a-job-and-how-do-they-go-from-one-to-another)

| App term | Procrastinate state | Meaning |
|---|---|---|
| Queued | `todo` | Waiting for a worker. A retry can have a time before which it is ineligible. |
| Running | `doing` | A worker has claimed the job. |
| Succeeded | `succeeded` | The worker completed the job and recorded its result. |
| Failed | `failed` | The job ended with an execution failure. |

```mermaid
flowchart LR
    Validated["Validated forecast request"] -->|"Admission commits"| Queued["Queued"]
    Queued -->|"Worker claims the job"| Running["Running"]
    Running -->|"Result recorded"| Succeeded["Succeeded"]
    Running -->|"Execution fails and retry policy allows it"| Queued
    Running -->|"Execution fails and no retry is allowed"| Failed["Failed"]
```

Give forecasts equal priority. A claim takes the oldest eligible committed job, which gives first-in, first-out order for ready jobs. Each forecast request creates its own job. Completed jobs stay in their final state until cleanup. An automatic retry keeps the same job and its assigned inputs. Each daily close refresh gets its own scheduled run. [Procrastinate claim logic](https://raw.githubusercontent.com/procrastinate-org/procrastinate/main/procrastinate/sql/schema.sql#L250-L263) · [Scheduled jobs](scheduled-jobs.md)

Job state describes execution. The worker's result describes the forecast itself. A job can finish normally with a valid `unavailable` response. [Worker result](forecast-worker.md#result)

Start with one worker process and Procrastinate concurrency set to `1`. The deployment controls the number of worker processes, and Procrastinate controls how many jobs each process can run at once. Two workers with concurrency `1` can run two different jobs at the same time. Each process keeps its forecast inputs and intermediate values in its own memory. A Python thread semaphore limits access within one process. Use PostgreSQL and Procrastinate's claim operation to coordinate across worker processes. [Procrastinate concurrency](https://procrastinate.readthedocs.io/en/stable/howto/production/concurrency.html) · [Python threading](https://docs.python.org/3/library/threading.html)

## 5. Verification and open decisions

- Against PostgreSQL, submit a forecast and inspect the pin and task from a separate connection. Verify that neither is visible before commit, both are visible after commit, and the worker can read the assigned snapshot after a newer one is published.
- Force submission to fail after the pin write. Also roll back after both writes have run. Verify in each case that neither record is visible to another connection and that the service returns an error instead of a job handle.
- Enqueue two equal-priority jobs and verify the worker claims them in order. In a separate PostgreSQL check, run two worker processes and verify that they cannot both claim the same queued job.
- Define retries, stalled-worker recovery, job deadlines, and queue limits in the next lifecycle checkpoint. Decide how the API retrieves results and how long to retain them. Define the precise pin release point with the chart handoff so the assigned prices remain available when needed. [Execution plan](../execution-plan.md#forecast-job-service-design-order)
