# Vidhi runbook

For the person who runs a Vidhi installation. Commands are run in `backend/`; with Docker Compose, put `docker compose exec api` in front of them.

What has been rehearsed and what has not:

- Rehearsed: backup and restore into an empty PostgreSQL 18 database, checked file by file and seal by seal. The test suite repeats it whenever the PostgreSQL tools are present.
- Not rehearsed: point-in-time recovery, the Docker Compose stack, S3 bucket recovery, the alerts inside a real Prometheus, and everything below that depends on a cloud provider. Rehearse these before the first real client file is stored.

## Backup

A backup is one folder with the database, every stored file and a manifest of checksums.

```bash
export VIDHI_DATABASE_URL=postgresql+psycopg://postgres:...@host:5432/vidhi   # may read every row
python -m app.backup create /secure/backups
python -m app.backup check /secure/backups/vidhi-20261226T010000Z
```

- Use a superuser, or a role with `BYPASSRLS`. The application's own role sees one firm at a time, and the command refuses to run with it.
- `pg_dump` and `pg_restore` must have the same major version as the server, for example 16 for PostgreSQL 16. The command checks this and refuses others, because a dump from newer tools cannot be restored into an older server. `VIDHI_PG_BIN` names their folder. The API image does not contain them: run the command from a machine that has them and that can reach both the database and the file store.
- **The backup holds every client file unencrypted.** Keep it on encrypted storage that few people can reach, in the region agreed with the firms.
- The keys are not in the backup. Store `VIDHI_JWT_SECRET`, `VIDHI_DATA_KEY` and `VIDHI_AUDIT_KEY` in a secrets manager. Without the data key every authenticator app must be set up again. Without the audit key old seals cannot be checked.
- The command exits with an error and names each file that is missing or does not match its checksum. Do not ignore that.

Suggested: every night, kept for 30 days, plus point-in-time recovery below. Erased data stays in backups until they expire, so the retention of backups is part of what you tell firms.

## Restore

Restore into a new, empty database and a new, empty file store. The command refuses anything else, so it cannot overwrite live data.

1. Create the database, and point `VIDHI_DATABASE_URL` and `VIDHI_STORAGE_DIR` (or the bucket settings) at the new places. Use the same audit key as before.
2. `python -m app.backup restore /secure/backups/vidhi-...`. It prints the number of matters, documents and files, any file whose checksum is wrong, and any problem in the audit log. Both lists must be empty.
3. `VIDHI_APP_DB_PASSWORD=... python -m app.row_security create-role vidhi_app`.
4. If this version of Vidhi is newer than the backup: `alembic upgrade head`.
5. Start the API with the restricted role. `GET /ready` must answer 200, and `python -m app.row_security check` must pass.
6. Sign in, open a matter, open an original file. Then move the traffic.

Rehearse this every three months, and write down how long it took. That number is your real recovery time.

## Point-in-time recovery

A nightly backup can lose a day of work. To lose minutes instead, the database needs continuous archiving of its write-ahead log. With a managed PostgreSQL service, switch on point-in-time recovery and choose how many days to keep. If you run PostgreSQL yourself, use a tool made for this, such as pgBackRest or WAL-G.

For the files, switch on versioning in the bucket. Vidhi never changes a stored file, so a database restored to 14:05 finds every file it knows, provided files deleted after 14:05 can still be recovered from their versions.

After a recovery, run `python -m app.audit_seal verify --expect <number:digest>` with the last seal in the application log from before the chosen time.

## The audit log

Every minute the worker seals new events: it stores a keyed digest of each and chains the batches. The application's database role can add to the log and cannot change it.

```bash
python -m app.audit_seal verify --expect 1042:9f2c...    # the last seal in the application log
```

Send the application log to another system. Each seal is written there, and without `--expect` somebody who removes the newest events together with their seals leaves no trace. Somebody who holds both the database and the audit key can forge the log, so keep the two with different people.

## Changing keys

| Key | What happens when it changes |
|---|---|
| `VIDHI_JWT_SECRET` | Everybody is signed out. If `VIDHI_DATA_KEY` or `VIDHI_AUDIT_KEY` is not set, the effects below follow as well, so set all three from the start. |
| `VIDHI_DATA_KEY` | Authenticator apps stop working. Each person needs `python -m app.accounts disable-mfa <e-mail>` and sets theirs up again. |
| `VIDHI_AUDIT_KEY` | `verify` stops at the first seal made with another key, and cannot check a log made with two keys. Change it only if it has leaked. First run `verify` with the old key and file the result with the date, the last seal and a backup. |
| Database password | Run `create-role` again with the new password, then restart the API and the workers. |
| `ANTHROPIC_API_KEY`, SMTP, S3 | Restart. Until then AI work returns results without a model, mail fails, or files cannot be opened. |

## If client data may have leaked

1. **Contain it.** Change `VIDHI_JWT_SECRET` to end every session. Suspend the account concerned under Administration, Team. If the application itself is the way in, take it offline.
2. **Preserve evidence** before you repair anything: a backup, the application and proxy logs, and the result of `audit_seal verify`.
3. **Find out what was reached.** Administration, Audit log shows who opened which document (`document.view`), downloaded it, exported it or changed access, with a correlation id that also appears in the application log.
4. **Tell people.** Indian law sets duties to notify after a breach of personal data, and advocates owe duties to their clients. Counsel decides whom to tell and by when; have that person's number here before you need it: ____________________.
5. Write down what happened, what was reached and what was changed. Add a test for the hole.

## Erasing data

```bash
python -m app.retention delete-firm <firm id> --name "Exact name of the firm"
python -m app.retention erase-user someone@example.in
python -m app.retention orphans            # stored files without a record; add --delete to remove them
```

**These cannot be undone except from a backup.** A firm with a matter on hold cannot be deleted. Erasing a person removes their name and address from the account; their work stays with the firm. Text in which the person is mentioned, such as a document, is not changed.

A firm chooses under Administration, Retention how long questions and AI answers are kept, and after how long closed matters are listed for deletion. Client files are only ever deleted by a person.

## Alerts

The rules are in `ops/prometheus/alerts.yml`. Scrape every API instance and every worker. Run several API processes as separate instances rather than with `--workers`: each process counts for itself, and Prometheus would reach a different one each time.

### VidhiDown
`GET /ready` names the check that fails: database, schema version, file store or Redis. If the schema version fails after a release, the migration did not run.

### VidhiServerErrors
Search the application log for `ERROR`. The correlation id of a line leads to the request, the job and the audit event.

### VidhiSlow
Look at which route is slow, then at the database's load. One API process serves about 25 light requests a second (see the load test in the README); more traffic needs more instances.

### VidhiQueueStuck
Is a worker running, and does its log show loops that fail? A worker that is killed leaves its jobs to be picked up by another. Long AI jobs can also fill all `VIDHI_AI_WORKERS` threads: add a worker.

### VidhiDocumentsStuck
A worker died while reading a document. It is retried by itself after `VIDHI_INGESTION_STALE_MINUTES`. If the same document returns, it is under Administration, Ingestion jobs.

### VidhiJobsFailing
The reason is on the job and in the worker's log. If the failures share a cause, such as a full disk, repair it; people can then start their work again.

### VidhiModelFailing
Check the provider's status page and the account's limits. People still get passages and rule-based results, each marked as made without a model. Set `VIDHI_LLM_PROVIDER=offline` if it will last.

### VidhiScannerDown
New documents wait and are not opened. Restart ClamAV; it needs a few minutes and about 2 GB of memory to load its signatures. Never set `VIDHI_MALWARE_SCANNER=none` to clear the queue.

### VidhiMalwareFound
The file is quarantined: nothing was read from it and it cannot be downloaded. Tell the firm, since whoever sent the file may be infected.

### VidhiSignInThrottlingOff
Redis is unreachable. People can sign in, and guesses are not limited. Restore Redis; nothing in it needs to be recovered.

### VidhiManyFailedSignIns
In the audit log, filter by `auth.login`. One address trying many accounts is an attack: block it at the proxy. One account locked again and again may be somebody keeping a person out.

### VidhiMailFailing
Check the SMTP credentials and the sender's reputation. Tell users that reminders are not arriving. Meanwhile `python -m app.accounts reset-link <e-mail>` prints a reset link.

### VidhiAuditNotSealed
The worker makes the seals. Is it running? Its log names the reason if sealing fails. Events are not lost, but could be changed unseen until they are sealed.
