from pydantic import BaseModel, ConfigDict
 
class PincodeBase(BaseModel):
    pincode: str
    city: str
    state: str
 
class PincodeCreate(PincodeBase):
    """Used for bulk creation"""
    pass
 
class PincodeOut(PincodeBase):
    """What the frontend receives"""
    model_config = ConfigDict(from_attributes=True)
    id: int