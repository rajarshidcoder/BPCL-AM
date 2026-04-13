from pydantic import BaseModel, Field
from typing import Dict, Optional
from datetime import datetime

# --- Child Schemas for the Dashboard ---
class ProjectInfo(BaseModel):
    project_id: str
    project_name: str
    start_date: Optional[datetime]
    target_date: Optional[datetime]

class SiteInfo(BaseModel):
    site_id: str
    site_name: str

class ActivityStatus(BaseModel):
    status_id: int
    status_name: str = Field(..., description="UI-friendly status: Completed, In progress, Yet to start")
    last_updated: Optional[datetime]

# --- THE MAIN DASHBOARD SCHEMA ---
class ActivityDashboardOut(BaseModel):
    project: ProjectInfo
    site: SiteInfo
    overall_site_progress: int
    activities: Dict[str, ActivityStatus]