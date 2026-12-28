"""Create the two topics. Safe to re-run.

    python -m kafka_transport.topics
"""

from confluent_kafka import KafkaError, KafkaException
from confluent_kafka.admin import AdminClient, NewTopic

from kafka_transport.settings import Settings, load_settings

# Keep every message, so a replay from offset 0 is always possible.
KEEP_FOREVER = {"retention.ms": "-1", "retention.bytes": "-1"}


def create_topics(settings: Settings) -> None:
    admin = AdminClient({"bootstrap.servers": settings.bootstrap})
    wanted = [
        NewTopic(settings.topic, num_partitions=3, replication_factor=1, config=KEEP_FOREVER),
        NewTopic(settings.rejected_topic, num_partitions=1, replication_factor=1, config=KEEP_FOREVER),
    ]
    for name, future in admin.create_topics(wanted, request_timeout=30).items():
        try:
            future.result()
            print(f"created topic {name}")
        except KafkaException as exc:
            if exc.args[0].code() != KafkaError.TOPIC_ALREADY_EXISTS:
                raise
            print(f"topic {name} already exists")


if __name__ == "__main__":
    create_topics(load_settings())
