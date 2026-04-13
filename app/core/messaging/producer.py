import json
import logging
from typing import Any, Dict
from fastapi import APIRouter, HTTPException, Body
from azure.servicebus.aio import ServiceBusClient
from azure.servicebus import ServiceBusMessage
from app.core.config import settings

logger = logging.getLogger("azure_producer")
router = APIRouter(prefix="/test-queue", tags=["Service Bus Testing"])

async def _send_to_azure(data: dict):
    """Utility to transmit JSON payloads to the Azure Service Bus Queue."""
    try:
        client = ServiceBusClient.from_connection_string(settings.AZURE_SERVICE_BUS_CONNECTION_STRING)
        async with client:
            sender = client.get_queue_sender(queue_name=settings.AZURE_SERVICE_BUS_QUEUE_NAME)
            async with sender:
                await sender.send_messages(ServiceBusMessage(json.dumps(data)))

                logger.info(f"PRODUCER_SUCCESS: Dispatched message.")
    except Exception as e:
        logger.error(f"PRODUCER_ERROR: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Service Bus Failure: {str(e)}")
@router.post("/push")
async def push_test_message(
    payload: Dict[str, Any] = Body(
        ...,
        openapi_examples={
            "1. Contractor Sync (Standard)": {
                "summary": "Tests Contractor creation with valid GA and Asset",
                "value": {
                    "messageId": "msg-001",
                    "payload": {
                        "role": "contractor",
                        "fullname": "Vikram Rathore",
                        "email": "vikram.sync@contractor.com",
                        "mobile": "9888123456",
                        "agency_name": "Rathore Infrastructure",
                        "ga_area_code": 2610,
                        "asset_type": "Steel Pipeline"
                    }
                }
            },
            "2. TPI Engineer Sync (Role Mapping)": {
                "summary": "Tests 'engineer' -> 'TPI' mapping and multi-asset linking",
                "value": {
                    "messageId": "msg-002",
                    "payload": {
                        "user_role": "engineer",
                        "first_name": "Saurabh",
                        "last_name": "Kulkarni",
                        "email": "saurabh.sync@tpi.com",
                        "mobile_number": "9045678901",
                        "agency_name": "Omega Inspections",
                        "linked_geoarea": 2646,
                        "asset_type": ["DRS Construction", "Steel Pipeline"]
                    }
                }
            },
            "3. Supervisor Sync (Unknown Asset Test)": {
                "summary": "Tests creation with an asset (MDPE) that doesn't exist in our DB",
                "value": {
                    "messageId": "msg-003",
                    "payload": {
                        "role": "supervisor",
                        "fullname": "Deepak Tyagi",
                        "email": "deepak.sync@supervisor.com",
                        "mobile": "7011223344",
                        "ga_area_code": 2540,
                        "asset_type": "MDPE pipeline"
                    }
                }
            }
        }
    )
):
    """Unified testing endpoint for simulating external system events."""
    await _send_to_azure(payload)
    return {"status": "success", "sent": payload}