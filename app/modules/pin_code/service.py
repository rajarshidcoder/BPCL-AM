import csv
import codecs
import logging
from fastapi import UploadFile, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text
from .models import PincodeMaster
 
logger = logging.getLogger(__name__)
 
class PincodeService:
    async def get_details(self, db: AsyncSession, pincode: str) -> PincodeMaster | None:
        """Fetch City/State by Pincode"""
        query = select(PincodeMaster).where(PincodeMaster.pincode == pincode).limit(1)
        result = await db.execute(query)
        return result.scalar_one_or_none()
 
    async def bulk_import_from_csv(self, db: AsyncSession, file: UploadFile):
        """
        Parses your specific India Post CSV format.
        Mapping:
        - 'pincode' -> pincode
        - 'district' -> city
        - 'statename' -> state
        """
        logger.info("Starting Pincode Import...")
        count = 0
        try:
            # decode bytes to string
            csv_reader = csv.DictReader(codecs.iterdecode(file.file, 'utf-8'))
            for row in csv_reader:
                # 1. Validation: Ensure keys exist
                if not row.get('pincode') or not row.get('district'):
                    continue
 
                # 2. Logic: Create object
                # We use .strip() to remove accidental spaces
                obj = PincodeMaster(
                    pincode=row['pincode'].strip(),
                    city=row['district'].strip(),   # Map 'district' to 'city'
                    state=row['statename'].strip(), # Map 'statename' to 'state'
                    created_by=1
                )
                db.add(obj)
                count += 1
                # 3. Batch Flush (Performance)
                if count % 1000 == 0:
                    await db.flush()
            await db.commit()
            logger.info(f"Import Complete. Added {count} pincodes.")
            return count
 
        except Exception as e:
            await db.rollback()
            raise HTTPException(400, f"CSV Error: {str(e)}")
 
pincode_service = PincodeService()