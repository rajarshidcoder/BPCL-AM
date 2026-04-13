import asyncio
import logging
import json
from azure.servicebus.aio import ServiceBusClient
from app.core.config import settings
from app.core.database import AsyncSessionLocal
from .processor import processor
from app.api.v1.api import api_router  # Necessary to register SQLAlchemy models

# Hide noisy internal logs
logging.getLogger("azure").setLevel(logging.WARNING)
logging.getLogger("uamqp").setLevel(logging.WARNING)
logger = logging.getLogger("azure_consumer")


async def run_sync_worker():
    """
    Highly resilient background worker.
    Handles: Blank messages, Decoding errors, and Connection retries.
    """
    conn_str = settings.AZURE_SERVICE_BUS_CONNECTION_STRING
    queue_name = settings.AZURE_SERVICE_BUS_QUEUE_NAME

    if not conn_str or conn_str.lower() == "string":
        logger.error("WORKER_STOPPED: Azure connection string is missing in .env")
        return

    while True:  # Outer loop for connection retries
        try:
            logger.info(f"WORKER_START: Connecting to {queue_name}")
            async with ServiceBusClient.from_connection_string(conn_str) as client:
                receiver = client.get_queue_receiver(queue_name=queue_name)
                async with receiver:
                    logger.info(f"WORKER_READY: Listening on {queue_name}...")
                    while True:
                        messages = await receiver.receive_messages(max_message_count=10, max_wait_time=20)

                        for msg in messages:
                            # 1. Technical Extraction & Blank Check
                            try:
                                body_bytes = b"".join(msg.body)
                                body_str = body_bytes.decode("utf-8")


                                # --- THE BLANK CHECK ---
                                if not body_str or body_str.strip() == "":
                                    logger.warning("WORKER_EMPTY_MSG: Received blank payload. Removing from queue.")
                                    await receiver.complete_message(msg)
                                    continue

                                logger.info(f"WORKER_RECEIVED: Message detected (Length: {len(body_str)})")
                            except Exception as e:
                                logger.error(f"WORKER_DECODE_FAIL: {e}. Removing corrupt message.")
                                await receiver.complete_message(msg)
                                continue
                            logger.info(f"!!! RAW PAYLOAD FROM AZURE !!! -> |{body_str}|")

                            if not body_str or body_str.strip() == "" or body_str == "{}":
                                logger.warning("WORKER_EMPTY_MSG: Removing empty JSON from queue.")
                                await receiver.complete_message(msg)
                                continue

                            # 2. Database Processing
                            async with AsyncSessionLocal() as db:
                                try:
                                    # Process JSON via our central processor
                                    await processor.process(db, body_str)

                                    # COMMIT logic: DB first, then Azure
                                    await db.commit()
                                    await receiver.complete_message(msg)
                                    logger.info("WORKER_SUCCESS: Sync committed to DB.")

                                except json.JSONDecodeError:
                                    logger.error("WORKER_JSON_ERR: Invalid JSON format. Removing from queue.")
                                    await receiver.complete_message(msg)
                                except ValueError as e:
                                    # Logic errors (e.g., missing email) - remove so it doesn't loop
                                    logger.error(f"WORKER_DATA_ERR: {e}")
                                    await db.rollback()
                                    await receiver.complete_message(msg)
                                except Exception as e:
                                    # System errors (e.g., DB Down) - abandon so it retries later
                                    logger.error(f"WORKER_SYSTEM_ERR: {e}. Retrying message later...")
                                    await db.rollback()
                                    await receiver.abandon_message(msg)

        except Exception as e:
            logger.error(f"WORKER_CONN_LOST: {e}. Reconnecting in 30s...")
            await asyncio.sleep(30)  # Wait before attempting to reconnect


if __name__ == "__main__":
    try:
        asyncio.run(run_sync_worker())
    except KeyboardInterrupt:
        logger.info("WORKER_STOPPED: Keyboard interrupt.")
