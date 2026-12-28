# Kafka transport (Redpanda, local)

The load step of this pipeline, done over Kafka: one message per event keyed by `event_id`, two
consumer groups (local Postgres and BigQuery), and a dead-letter topic, `events.rejected`.
It is run by hand. The Friday run does not use it and was not changed.

## Why Kafka isn't needed here

This project has about 477 rows, loaded once a week from one source. The existing loader does that
in one transaction. Kafka adds a server, topics, offsets and more ways to fail. I built it to learn.

**When it would be worth it:** events arriving all day, several systems reading the same data at
their own speed, sudden bursts, or a need to replay history.

**How Pub/Sub compares:** Pub/Sub is Google Cloud's managed messaging service, with no server to
run. Instead of committing offsets, a reader acknowledges each message. It has built-in dead-letter
topics, can replay within a retention window, and can write straight into BigQuery. On GCP it would
be my first choice. Kafka makes sense if you need it to run anywhere or your team already uses it.

## Run it

From the project root, with Docker Desktop running and `KAFKA_PG_URL` in `.env`
(see [.env.example](.env.example); create the `memphis_kafka` database first):

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-kafka.txt
```

```powershell
docker compose -f kafka_transport/docker-compose.yml up -d
```

```powershell
.\.venv\Scripts\python.exe -m kafka_transport.topics
```

```powershell
.\.venv\Scripts\python.exe -m kafka_transport.produce
```

```powershell
.\.venv\Scripts\python.exe -m kafka_transport.consume --sink postgres --until-caught-up
```

```powershell
.\.venv\Scripts\python.exe -m kafka_transport.consume --sink bigquery --until-caught-up
```

```powershell
.\.venv\Scripts\python.exe -m kafka_transport.compare postgres bigquery
```

## See the lag

Stop the consumers, publish again, then:

```powershell
docker exec mtsn-redpanda rpk group describe events-to-postgres events-to-bigquery
```

`TOTAL-LAG` is the number of messages not yet handled. Run the consumers again and it returns to 0.
A group appears only after it has run once.

## Replay from offset 0

With that consumer stopped:

```powershell
docker exec mtsn-redpanda rpk group seek events-to-postgres --to start
```

## Rejected messages

```powershell
docker exec mtsn-redpanda rpk topic consume events.rejected --offset start:end
```

Each carries the original bytes and headers with the reason, consumer group and source position.
Each group reports its own rejects, so one bad message appears once per group, and again on replay.

## Tests

`test_validate.py` needs nothing running. The acceptance tests need Redpanda and
`TEST_DATABASE_URL` (a local database):

```powershell
$env:KAFKA_IT = "1"
```

```powershell
.\.venv\Scripts\python.exe -m pytest kafka_transport/tests -v
```

Setting `KAFKA_BQ_IT` to `1` also runs the replay, kill and poison tests against the BigQuery
dataset `star_kafka_test`, which they empty first.

## Limits

- Events removed from the source are not marked inactive: a consumer never sees "the whole file".
- One broker, no password, reachable only from this computer.
- A message that passes the checks but that the database refuses stops that consumer until fixed.

## Undo

These delete data for good.

```powershell
docker compose -f kafka_transport/docker-compose.yml down -v
```

Then uninstall `confluent-kafka`, drop the `memphis_kafka` database and the `star_kafka` and
`star_kafka_test` datasets, and delete this folder, `requirements-kafka.txt` and the `KAFKA_` lines
in `.env`.
