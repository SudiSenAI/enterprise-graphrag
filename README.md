# RCC company graph

Production version of the `RCC_Company_Graph` Colab notebook: it reads the 17 company workbooks, builds the knowledge
graph in Neo4j, and answers cross-team and revenue questions over an HTTP API with a source cell behind every edge.

The graph is unchanged: 54 node labels, 59 relation types, 219 legal triples, and the same node IDs.
`tests/golden/ontology.json` pins this contract.

## How it works

```mermaid
flowchart LR
  subgraph pipeline [Pipeline: Step Functions, one Fargate task per stage]
    build[build<br/>read, map, reconcile] --> extract[extract<br/>local text models] --> publish[publish<br/>load, embed, verify, switch]
  end
  google[17 Google workbooks] --> build
  pdf[PDFs in S3] --> build
  build & extract & publish <--> s3[(S3<br/>revisions, checkpoints)]
  publish --> neo4j[(Neo4j)]
  caller[Caller] -->|API key| api[Query API<br/>FastAPI + LangGraph]
  api --> neo4j
  api --> embedder[Embedder<br/>BGE]
  s3 -->|live revision| api
```

| Service | Image | Role |
|---|---|---|
| `api` | `app` | Routes a question to one operation: calculation, graph pattern, path search, or source discovery. Read-only. |
| `embedder` | `ml` | Keeps the BGE model warm and turns questions into vectors. |
| `build` | `app` | Reads the workbooks, applies the adapters, resolves one revenue amount per session. |
| `extract` | `ml` | Turns free text into claims. A claim is kept only if its exact words are in the source. |
| `publish` | `ml` | Loads a new revision beside the live one, embeds and verifies it, then switches. |

```
src/rcc_graph/
  core/        text rules, ontology, validated records, in-memory graph
  ingest/      Google client, xlsx parsing, and adapters/ (one module per business area)
  finance/     one amount per session, calculator, HTML audit
  extraction/  local text models and the grounding rules for their claims
  embedding/   what is embedded, the BGE encoder, the embedder client
  graphdb/     Neo4j client, revision loader, vector index
  retrieval/   question router, graph patterns, LangGraph workflow
  storage/     S3 or local objects, snapshots, live pointer, publisher lease
  pipeline/    build, extract, publish, rollback
  services/    query API and embedder
infra/terraform/   AWS stack (modules/ per concern)
```

## Run it locally

Needs Python 3.9+ and Docker with about 8 GB of memory and 20 GB of free disk. The first build downloads roughly
6 GB of model weights.

1. Create `.env` with random local secrets. The command prints your API key once.

   ```
   python scripts/create_env.py
   ```

   `.env` is git-ignored and never enters an image. `.env.example` explains every variable.

2. Start the services, then load the graph snapshot (about two minutes):

   ```
   docker compose up -d --build
   docker compose run --rm -v "/path/to/RCC_Company_Graph.zip:/seed.zip:ro" pipeline seed /seed.zip
   ```

3. Ask. Interactive documentation is at http://localhost:8000/docs.

   ```
   curl -X POST http://localhost:8000/v1/ask -H "X-API-Key: YOUR_KEY" -H "Content-Type: application/json" -d "{\"question\": \"What is the total revenue for DIT?\"}"
   ```

To build from the live sheets instead, set `RCC_GOOGLE_SERVICE_ACCOUNT_JSON` and `RCC_CUSTOMER_KEY`, share the 17
workbooks with the service account as Viewer, and run `docker compose run --rm pipeline run`.

| Endpoint | Purpose |
|---|---|
| `POST /v1/ask` | A question in plain English |
| `POST /v1/calculate` | Revenue, YTD return and growth with explicit dates |
| `POST /v1/trace` | One named graph pattern with filters |
| `POST /v1/paths` | Shortest business paths between two names |
| `GET /v1/audit` | The DIT revenue audit as HTML |
| `GET /v1/sources`, `/v1/sources/{ref}` | Input freshness; the sheet and cell behind a reference such as `B01.T003.R1026` |
| `GET /v1/schema` | Labels, relations and patterns |
| `POST /v1/admin/refresh` | Start a pipeline run (admin key, AWS only) |

## When something fails

| Failure | What happens |
|---|---|
| Google quota, timeout or 5xx | Exponential backoff with full jitter, up to 7 attempts. Quota errors wait out the 60-second window. |
| Export too large or misaligned | Falls back to reading each tab through the Sheets API |
| A workbook is unreadable, or is edited during the read | The build stops, nothing is published, and Step Functions retries |
| A tab or header is renamed and records vanish | Publishing is refused when nodes, edges or tabs drop by more than 20% |
| A pipeline task dies | Each stage retries 3 times with backoff and resumes from its checkpoint. Finished model calls are cached. |
| Two runs publish at once | A lease in S3 admits one. The live pointer moves by compare-and-swap. |
| Neo4j is down | Circuit breaker opens. Calculations and path search still answer; graph patterns return 503 with `Retry-After`. |
| Neo4j lost its data | Graph answers return 503, never an empty result. The next run restores the revision from S3. |
| Embedder is down | Keyword search still answers, marked `"degraded": ["embedder"]` |
| A bad revision was published | `rcc rollback <version>` |
| API overload | Requests above the limit get 503 at once instead of queueing |

There is one retry layer per dependency; library retries are off where `resilience.py` is used, so attempts never multiply.

## Deploy to AWS

Needs Terraform 1.11+, Docker and the AWS CLI. Commands run from `infra/terraform` unless noted.
Neo4j Community cannot be clustered, so it runs on one self-healing instance. For a managed database, set
`neo4j_mode = "aura"`.

1. **Settings.** Copy `environments/prod.tfvars.example` to `prod.tfvars` and `backend.hcl.example` to `backend.hcl`,
   then fill them in. The state bucket must already exist. `IMAGE_TAG` below is any new tag, normally the git commit.

   ```
   terraform init -backend-config=environments/backend.hcl
   ```

2. **Registries and secrets first**, because the services need both to start:

   ```
   terraform apply -var-file=environments/prod.tfvars -var image_tag=IMAGE_TAG -target=module.storage -target=module.secrets
   ```

3. **Images**, from the repository root. `REGISTRY` is the host part of the `repositories` output.

   ```
   aws ecr get-login-password | docker login --username AWS --password-stdin REGISTRY
   docker build --platform linux/amd64 --target app -t REGISTRY/rcc-prod/app:IMAGE_TAG .
   docker build --platform linux/amd64 --target ml -t REGISTRY/rcc-prod/ml:IMAGE_TAG .
   docker push REGISTRY/rcc-prod/app:IMAGE_TAG
   docker push REGISTRY/rcc-prod/ml:IMAGE_TAG
   ```

4. **Secret values.** Terraform generates the Neo4j password and the customer key without storing them in its state.
   Enter the other two yourself; `api-keys.json` holds a list of entries from `rcc new-api-key`.

   ```
   aws secretsmanager put-secret-value --secret-id rcc-prod/google-service-account --secret-string file://service-account.json
   aws secretsmanager put-secret-value --secret-id rcc-prod/api-keys --secret-string file://api-keys.json
   ```

   If you already used `RCC_CUSTOMER_KEY` in Colab, put that value into `rcc-prod/customer-key` before the first live
   run. For Aura, put its password into `rcc-prod/neo4j-password`.

5. **Everything else:**

   ```
   terraform apply -var-file=environments/prod.tfvars -var image_tag=IMAGE_TAG
   ```

6. **First graph**, from the snapshot. `BUCKET` and `STATE_MACHINE_ARN` are Terraform outputs.

   ```
   aws s3 cp RCC_Company_Graph.zip s3://BUCKET/inbox/snapshots/seed.zip
   aws stepfunctions start-execution --state-machine-arn STATE_MACHINE_ARN --input "{\"force\": false, \"snapshot_key\": \"inbox/snapshots/seed.zip\"}"
   ```

Later releases repeat steps 3 and 5 with a new tag. ECS rolls back by itself if new tasks do not become healthy.

### Operations

- **Schedule:** daily at 05:15 New York time, when few people edit the sheets. A run with no source changes ends early.
- **Roll back the graph:** run the `publish` task definition with the command `rcc rollback VERSION`. Versions are in
  `active.json`. Scheduled runs then stay idle until a source changes.
- **Rotate the Neo4j password:** run `ALTER CURRENT USER SET PASSWORD FROM 'old' TO 'new'` in Neo4j, then update the secret and
  redeploy. The secret alone only applies to an empty database.
- **Never rotate the customer key:** every Customer and Sale ID depends on it.
- **PDFs:** put searchable PDFs under `inbox/pdfs/` in the bucket.
- **Backup:** S3 holds the last 10 revisions, with versioning. The Neo4j volume is a copy and needs no backup.
- **Alarms** go to `alarm_emails`: failed runs, two days without a successful run, API errors, latency and capacity,
  and Neo4j instance health.

## Differences from the notebook

- **A trailing question mark no longer breaks product questions.** One schedule cell contains `DIT?`, which is its own
  product in the graph. The notebook matched it for "…revenue for DIT?" and found nothing. The node is still there; the
  router just ignores it when the plain name exists.
- **Text extraction tries TinyLlama, then Qwen.** The supplied snapshot was built that way, but the notebook runs only
  one. On the snapshot's 27 text-derived facts, TinyLlama alone reproduced 7 and the pair reproduced 25.
- **Source changes are checked on a schedule**, not before every question.
- **The data cut uses New York time.** A server in UTC would otherwise be a day ahead every evening.
- **Old revisions are pruned** from Neo4j (3 kept) instead of accumulating.

## Tests

```
uv sync --extra ml
uv run pytest
```

| Variable | Enables |
|---|---|
| `RCC_TEST_NEO4J_URI`, `RCC_TEST_NEO4J_PASSWORD` | Publishing and crash-recovery tests. **Deletes everything in that database.** |
| `RCC_NOTEBOOK` (with `uv sync --extra ml --group notebook`) | Side-by-side comparison with the notebook's own code |
| `RCC_SNAPSHOT`, `RCC_AUDIT_HTML` | The real snapshot must reproduce the real audit byte for byte |
| `RCC_TEST_ML=1` | Checks on the real embedding model |

`ci/github-actions.yml` runs all checks on GitHub. Move it to `.github/workflows/ci.yml` to turn it on.

The notebook, snapshot and audit are confidential, so `.gitignore` keeps them out of the repository.
