import json
import logging
from typing import Any, Dict, List
from sqlalchemy.ext.asyncio import AsyncSession
#
# from app.modules.geographical_area.service import service as geo_area_service
from app.modules.contractors.service import service as contractor_service
from app.modules.geoarea.service import service
from app.modules.tpi_engineers.service import service as tpi_service
from app.modules.supervisor.service import service as supervisor_service

logger = logging.getLogger("sync_processor")


class SyncProcessor:
    async def process(self, db: AsyncSession, message_body: str):
        try:
            raw_json = json.loads(message_body)
            data = raw_json.get("payload", raw_json)

            role_raw = data.get("role") or data.get("user_role")
            role = str(role_raw).upper() if role_raw else "UNKNOWN"

            email = data.get('email')
            logger.info(f"SYNC_PROCESSOR: Processing {role} | {email}")

            if ("geo_area_code" in data or "ga_area_code" in data) and not role_raw:
                logger.info(f"SYNC_PROCESSOR: Routing to GeographicalArea Service")
                await service.upsert_from_sync(db, data)

            elif role != "UNKNOWN":
                normalized = self._normalize(data, role)

                CONTRACTOR_ROLES = {"CONTRACTOR", "ASSET-CONTRACTOR"}
                TPI_ROLES = {"TPI_ENGINEER", "TPI-ENGINEER", "ENGINEER", "TPI"}
                SUPERVISOR_ROLES = {"SUPERVISOR", "ASSET-SUPERVISOR"}

                if role in CONTRACTOR_ROLES:
                    await contractor_service.upsert_from_sync(db, normalized)
                elif role in TPI_ROLES:
                    await tpi_service.upsert_from_sync(db, normalized)
                elif role in SUPERVISOR_ROLES:
                    await supervisor_service.upsert_from_sync(db, normalized)
                else:
                    logger.warning(f"SYNC_DISCARD: Unhandled role '{role}' for {email}")
            else:
                logger.error(f"SYNC_INVALID: Missing role or identifying keys. Body: {message_body}")

        except Exception as e:
            logger.error(f"PROCESSOR_FAIL: {str(e)}")
            raise e

    def _normalize(self, data: dict, role: str) -> dict:
        name = data.get("fullname") or data.get("full_name")
        if not name:
            first = data.get("first_name", "")
            last = data.get("last_name", "")
            name = f"{first} {last}".strip() or "Unnamed User"

        asset_raw = data.get("asset_type") or data.get("asset_types") or []
        if isinstance(asset_raw, str):
            asset_list = [asset_raw]
        elif isinstance(asset_raw, list):
            asset_list = asset_raw
        else:
            asset_list = []

        normalized = {
            "role": role,
            "email": data.get("email"),
            "full_name": name,
            "mobile_number": str(data.get("mobile_number") or data.get("mobile") or ""),
            "agency_name": data.get("agency_name") or "External Sync",
            "geo_area_code": data.get("ga_area_code") or data.get("geo_area_code") or data.get("linked_geoarea"),
            "asset_types": asset_list
        }

        logger.debug(f"NORMALIZED_PAYLOAD: {normalized}")
        return normalized


processor = SyncProcessor()
# import json
# import logging
# from typing import Any, Dict
# from sqlalchemy.ext.asyncio import AsyncSession
#
# from app.modules.geoarea.service import service
# from app.modules.contractors.service import service as contractor_service
# from app.modules.tpi_engineers.service import service as tpi_service
# from app.modules.supervisor.service import service as supervisor_service
#
# logger = logging.getLogger("sync_processor")
#
#
# class SyncProcessor:
#     """Logic engine for unwrapping and normalizing external system data into internal services."""
#
#     async def process(self, db: AsyncSession, message_body: str):
#         """Processes incoming JSON string and routes to the appropriate upsert service."""
#         try:
#             raw_json = json.loads(message_body)
#             data = raw_json.get("payload", raw_json)
#
#             role_raw = data.get("role") or data.get("user_role")
#             role = str(role_raw).upper() if role_raw else "UNKNOWN"
#
#             logger.info(f"SYNC_PROCESSOR: Processing {role} | {data.get('email')}")
#
#             if "geo_area_code" in data and not role_raw:
#                 await service.upsert_from_sync(db, data)
#
#
#             elif role != "UNKNOWN":
#
#                 normalized = self._normalize(data, role)
#
#                 #  CONTRACTOR ROLES
#
#                 CONTRACTOR_ROLES = {
#                     "CONTRACTOR",
#                     "ASSET-CONTRACTOR",
#                 }
#
#                 #  TPI ROLES
#
#                 TPI_ROLES = {
#                     "TPI_ENGINEER",
#                     "TPI-ENGINEER",
#                     "ENGINEER",
#                 }
#
#                 #  SUPERVISOR ROLES
#                 SUPERVISOR_ROLES = {
#                     "SUPERVISOR",
#                     "ASSET-SUPERVISOR",
#                 }
#                 if role in CONTRACTOR_ROLES:
#                     await contractor_service.upsert_from_sync(db, normalized)
#                 elif role in TPI_ROLES:
#                     await tpi_service.upsert_from_sync(db, normalized)
#                 elif role in SUPERVISOR_ROLES:
#                     await supervisor_service.upsert_from_sync(db, normalized)
#                 else:
#                     logger.warning(f"SYNC_DISCARD: Unhandled role '{role}'")
#             else:
#                 logger.error("SYNC_INVALID: Missing role or identifying keys.")
#
#         except Exception as e:
#             logger.error(f"PROCESSOR_FAIL: {str(e)}")
#             raise e
#
#     def _normalize(self, data: dict, role: str) -> dict:
#         """Standardizes messy input keys into a clean dictionary for internal services."""
#         name = data.get("fullname") or data.get("full_name")
#         if not name:
#             first = data.get("first_name", "")
#             last = data.get("last_name", "")
#             name = f"{first} {last}".strip() or "Unnamed User"
#
#         return {
#             "role": role,
#             "email": data.get("email"),
#             "full_name": name,
#             "mobile_number": str(data.get("mobile_number") or data.get("mobile") or ""),
#             "agency_name": data.get("agency_name") if data.get("agency_name") else "External Sync",
#             "geo_area_code": data.get("linked_geoarea") or data.get("geo_area_code"),
#             "asset_types": [data.get("asset_type")] if data.get("asset_type") else []
#         }
#
#
# processor = SyncProcessor()