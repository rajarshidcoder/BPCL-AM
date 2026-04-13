"""Notification templates for In-App + SMS + Email channels."""

from dataclasses import dataclass, field
from typing import Dict, List, Optional

from .constants import DLT_TEMPLATES


# ---------------------------------------------------------------------------
# HTML email helper
# ---------------------------------------------------------------------------

def _html(body_text: str) -> str:
    """Wrap plain-text email body lines into a clean HTML email."""
    lines = body_text.strip().split("\n")
    html_lines = "".join(f"<p>{line}</p>" if line.strip() else "<br/>" for line in lines)
    return f"""<!DOCTYPE html>
<html>
<body style="font-family:Arial,sans-serif;font-size:14px;color:#333;margin:0;padding:20px;">
  <div style="max-width:600px;margin:auto;background:#fff;border:1px solid #e0e0e0;border-radius:6px;padding:30px;">
    {html_lines}
    <hr style="margin-top:30px;border:none;border-top:1px solid #eee;"/>
    <p style="font-size:12px;color:#999;">This is an auto-generated notification from BPCL. Please do not reply to this email.</p>
  </div>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Dataclass
# ---------------------------------------------------------------------------

@dataclass
class NotificationTemplate:
    """Unified template for all notification channels."""

    key: str
    dlt_id: Optional[str]
    in_app_template: str
    sms_variables: List[str]
    email_subject: str
    email_template: str
    role_email_templates: Dict[str, str] = field(default_factory=dict)

    def format_in_app(self, context: dict) -> str:
        return self.in_app_template.format(**context)

    def extract_sms_variables(self, context: dict) -> Dict[str, str]:
        params: Dict[str, str] = {}
        for idx, var in enumerate(self.sms_variables, start=1):
            params[str(idx)] = str(context.get(var, "N/A"))
        return params

    def format_email(self, context: dict, role: str = None) -> str:
        """Format HTML email body — uses role-specific template if available."""
        if role and self.role_email_templates:
            raw = self.role_email_templates.get(role, self.email_template)
        else:
            raw = self.email_template
        plain = raw.format(**context)
        return _html(plain)

    def format_email_subject(self, context: dict) -> str:
        return self.email_subject.format(**context)


TEMPLATES = {

    # ==================== PROJECT MANAGEMENT

     "PROJECT_CREATED_ACTOR": NotificationTemplate(
        key="PROJECT_CREATED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_CREATED_ACTOR"),
        in_app_template="Project successfully created\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="Project Created - {project_id}",
        email_template="You have created a Project for Asset {asset}, Project {project_id}. Team BPCL"
    ),

    "PROJECT_CREATED_RECEIVER": NotificationTemplate(
        key="PROJECT_CREATED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_CREATED_RECEIVER"),
        in_app_template="A new project has been created by {creator_name}\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Project approval pending for Asset : {asset}, Project ID: {project_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending project approval request for Asset : {asset}, Project ID: {project_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL"
    ),

    "PROJECT_APPROVED_ACTOR": NotificationTemplate(
        key="PROJECT_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_APPROVED_ACTOR"),
        in_app_template="Project approved\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="Project Approved - {project_id}",
        email_template="You have approved Project for Asset {asset}, Project {project_id}. Team BPCL"
    ),

    "PROJECT_APPROVED_RECEIVER": NotificationTemplate(
    key="PROJECT_APPROVED_RECEIVER",
    dlt_id=DLT_TEMPLATES.get("PROJECT_APPROVED_RECEIVER"),
    in_app_template="Project approved\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
    sms_variables=["asset", "project_id", "date"],
    email_subject="BPCL | Project for Asset : {asset}, Project ID: {project_id} approved by TM",
    email_template="Dear {recipient_name},\n\nYour create project request for Asset : {asset}, Project ID: {project_id} has been approved by BPCL TM.\n\nRegards,\nTeam BPCL"
    ),

    "PROJECT_REJECTED_ACTOR": NotificationTemplate(
        key="PROJECT_REJECTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_REJECTED_ACTOR"),
        in_app_template="Project rejected\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="Project Rejected - {project_id}",
        email_template="You have rejected Project for Asset {asset}, Project {project_id}. Team BPCL"
    ),

    "PROJECT_REJECTED_RECEIVER": NotificationTemplate(
        key="PROJECT_REJECTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_REJECTED_RECEIVER"),
        in_app_template="Project rejected\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Project rejected for Asset : {asset}, Project ID: {project_id}",
        email_template="Dear {recipient_name},\n\nYour create project request for Asset : {asset}, Project ID: {project_id} has been rejected by BPCL TM.\n\nRegards,\nTeam BPCL",
    ),

    # Row 6 (TPI) + Row 7 (Contractor) — same template key, different body per role
    "PROJECT_ASSIGNED_RECEIVER": NotificationTemplate(
        key="PROJECT_ASSIGNED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_ASSIGNED_RECEIVER"),
        in_app_template="You have been assigned a new project\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Project assigned for Asset : {asset}, Project ID: {project_id}",
        # Default (TPI)
        email_template="Dear {recipient_name},\n\nYou have been assigned a new project for Asset : {asset}, Project ID: {project_id}.\n\nRegards,\nTeam BPCL",
        role_email_templates={
            # Contractor gets extra sentence per spec row 7
            "CONTRACTOR": "Dear {recipient_name},\n\nYou have been assigned a new project for Asset : {asset}, Project ID: {project_id}. Please proceed with the supervisor assignment and construction activities.\n\nRegards,\nTeam BPCL",
        },
    ),

    "PROJECT_REWORK_ACTOR": NotificationTemplate(
        key="PROJECT_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_REWORK_ACTOR"),
        in_app_template="Project creation - sent for rework\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="BPCL | Create project rework required for Asset : {asset}, Project ID: {project_id}",
        email_template="Project creation sent for rework. Asset {asset}, Project {project_id}.\nPlease review the remarks and resubmit the updated details.\n\nTeam BPCL",
    ),

    "PROJECT_REWORK_RECEIVER": NotificationTemplate(
        key="PROJECT_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_REWORK_RECEIVER"),
        in_app_template="Project creation - sent for rework\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="BPCL | Create project rework required for Asset : {asset}, Project ID: {project_id}",
        email_template="Dear {recipient_name},\n\nYour create project request for Asset : {asset}, Project ID: {project_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "PROJECT_RESUBMITTED_ACTOR": NotificationTemplate(
        key="PROJECT_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_RESUBMITTED_ACTOR"),
        in_app_template="Project creation - rework submitted\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="BPCL | Project submitted - {project_id}",
        email_template="Project details rework submitted\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}.\n\nTeam BPCL",
    ),

    "PROJECT_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="PROJECT_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_RESUBMITTED_RECEIVER"),
        in_app_template="Project creation - rework submitted\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="BPCL | Project approval pending for Asset : {asset}, Project ID: {project_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending project approval request for Asset : {asset}, Project ID: {project_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "PROJECT_COMPLETED_ACTOR": NotificationTemplate(
        key="PROJECT_COMPLETED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_COMPLETED_ACTOR"),
        in_app_template="Project completed\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="Project Completed - {project_id}",
        email_template="Project for Asset {asset}, Project ID: {project_id} has been fully completed on {date}.\n\nTeam BPCL",
    ),

    "PROJECT_COMPLETED_RECEIVER": NotificationTemplate(
        key="PROJECT_COMPLETED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_COMPLETED_RECEIVER"),
        in_app_template="Project completed\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id"],
        email_subject="Project Completed - {project_id}",
        email_template="Project for Asset {asset}, Project ID: {project_id} has been fully completed on {date}.\n\nTeam BPCL",
    ),
    "PROJECT_UPDATE_SUBMITTED_ACTOR": NotificationTemplate(
    key="PROJECT_UPDATE_SUBMITTED_ACTOR",
    dlt_id=DLT_TEMPLATES.get("PROJECT_UPDATE_SUBMITTED_ACTOR"),
    in_app_template="Project details update - sent for approval\nFor Asset: {asset}, Project ID: {project_id}, on Date: {date}",
    sms_variables=["asset", "project_id", "date"],
    email_subject="BPCL | Project details update submitted for Asset: {asset}, Project ID: {project_id}",
    email_template="You have submitted a project details update request for Asset: {asset}, Project ID: {project_id} on Date: {date}.\n\nRegards,\nTeam BPCL",
),

    "PROJECT_UPDATE_SUBMITTED_RECEIVER": NotificationTemplate(
        key="PROJECT_UPDATE_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_UPDATE_SUBMITTED_RECEIVER"),
        in_app_template="Project details update - approval required\nFor Asset: {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Approval required for project details update for Asset: {asset}, Project ID: {project_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending project details approval request for Asset: {asset}, Project ID: {project_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "PROJECT_UPDATE_REWORK_ACTOR": NotificationTemplate(
        key="PROJECT_UPDATE_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_UPDATE_REWORK_ACTOR"),
        in_app_template="Project details update - sent for rework\nFor Asset: {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Project details update rework required for Asset: {asset}, Project ID: {project_id}",
        email_template="You have sent the project details update for rework for Asset: {asset}, Project ID: {project_id} on Date: {date}.\n\nRegards,\nTeam BPCL",
    ),

    "PROJECT_UPDATE_REWORK_RECEIVER": NotificationTemplate(
        key="PROJECT_UPDATE_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_UPDATE_REWORK_RECEIVER"),
        in_app_template="Project details update - sent for rework\nFor Asset: {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Create project rework required for Asset: {asset}, Project ID: {project_id}",
        email_template="Dear {recipient_name},\n\nYour project details update request for Asset: {asset}, Project ID: {project_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "PROJECT_UPDATE_RESUBMITTED_ACTOR": NotificationTemplate(
        key="PROJECT_UPDATE_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_UPDATE_RESUBMITTED_ACTOR"),
        in_app_template="Project details update - rework submitted\nFor Asset: {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Project details update rework submitted for Asset: {asset}, Project ID: {project_id}",
        email_template="You have resubmitted the project details update for Asset: {asset}, Project ID: {project_id} on Date: {date}.\n\nRegards,\nTeam BPCL",
    ),

    "PROJECT_UPDATE_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="PROJECT_UPDATE_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_UPDATE_RESUBMITTED_RECEIVER"),
        in_app_template="Project details update - rework submitted\nFor Asset: {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Project approval pending for Asset: {asset}, Project ID: {project_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending project details approval request for Asset: {asset}, Project ID: {project_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "PROJECT_UPDATE_APPROVED_ACTOR": NotificationTemplate(
        key="PROJECT_UPDATE_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PROJECT_UPDATE_APPROVED_ACTOR"),
        in_app_template="Project details update approved\nFor Asset: {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Project details update approved for Asset: {asset}, Project ID: {project_id}",
        email_template="You have approved the project details update for Asset: {asset}, Project ID: {project_id} on Date: {date}.\n\nRegards,\nTeam BPCL",
    ),

    "PROJECT_UPDATE_APPROVED_RECEIVER": NotificationTemplate(
        key="PROJECT_UPDATE_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PROJECT_UPDATE_APPROVED_RECEIVER"),
        in_app_template="Project details update approved\nFor Asset: {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | Project for Asset: {asset}, Project ID: {project_id} approved by TM",
        email_template="Dear {recipient_name},\n\nYour project details update request for Asset: {asset}, Project ID: {project_id} has been approved by BPCL TM.\n\nRegards,\nTeam BPCL",
    ),
    "PROJECT_PERSONNEL_UNASSIGNED": NotificationTemplate(
        key="PROJECT_PERSONNEL_UNASSIGNED",
        dlt_id=DLT_TEMPLATES.get("PROJECT_PERSONNEL_UNASSIGNED"),
        in_app_template="You have been unassigned from the project\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["asset", "project_id", "date"],
        email_subject="BPCL | You have been unassigned from the project for Asset : {asset}, Project ID: {project_id}",
        email_template="Dear {recipient_name},\n\nYou have been unassigned from the project for Asset : {asset}, Project ID: {project_id}.\n\nRegards,\nTeam BPCL"
    ),
    # ==================== SUPERVISOR ASSIGNMENT

    "SUPERVISOR_ASSIGNED_ACTOR": NotificationTemplate(
        key="SUPERVISOR_ASSIGNED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("SUPERVISOR_ASSIGNED_ACTOR"),
        in_app_template="Supervisor assignment completed\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
        sms_variables=["supervisor_id", "asset", "project_id", "date"],
        email_subject="Supervisor Assigned - {project_id}",
        email_template="You have assigned Supervisor {supervisor_id} to Asset {asset}, Project {project_id} on Date {date}.\n\nTeam BPCL",
    ),

    # Row 8 — Supervisor gets "by Contractor" per spec
    "SUPERVISOR_ASSIGNED_RECEIVER": NotificationTemplate(
    key="SUPERVISOR_ASSIGNED_RECEIVER",
    dlt_id=DLT_TEMPLATES.get("SUPERVISOR_ASSIGNED_RECEIVER"),
    in_app_template="You have been assigned a new project\nFor Asset : {asset}, Project ID: {project_id}, on Date: {date}",
    sms_variables=["asset", "project_id", "date"],
    email_subject="BPCL | Project assigned for Asset : {asset}, Project ID: {project_id}",
    email_template="Dear {recipient_name},\n\nYou have been assigned a new project for Asset : {asset}, Project ID: {project_id} by Contractor.\n\nRegards,\nTeam BPCL"
    ),
    "PESO_EXPIRY_ALERT": {
        "email": {
            "subject": "PESO Document Expiry Alert - {projectid} ({daysleft} days left)",
            "body": (
                "Dear {name},\n\n"
                "This is an automated reminder that the PESO approval document for the following "
                "project is due to expire soon.\n\n"
                "Project ID   : {projectid}\n"
                "Project Name : {projectname}\n"
                "Asset        : {asset}\n"
                "PESO Valid Upto : {pesovalidupto}\n"
                "Status       : {expirylabel}\n\n"
                "Please take necessary action to renew the PESO document before it expires to "
                "avoid compliance issues.\n\n"
                "Regards,\nPNG Asset Management System"
            ),
        },
        "sms": {
            "body": (
                "PESO Alert: Project {projectid} PESO document {expirylabel} "
                "(Valid Upto: {pesovalidupto}). Please renew. -PNG AMS"
            ),
        },
        "system": {
            "title": "PESO Expiry Alert",
            "body": (
                "PESO for project {projectid} ({projectname}) {expirylabel}. "
                "Valid upto {pesovalidupto}."
            ),
        },
    },

    # ==================== CIVIL WORK

    "CIVIL_SUBMITTED_ACTOR": NotificationTemplate(
        key="CIVIL_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("CIVIL_SUBMITTED_ACTOR"),
        in_app_template="Civil work - submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Civil Work Submitted - {site_id}",
        email_template="You have submitted Civil work details for Asset {asset}, Project {project_id}, Site ID {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "CIVIL_SUBMITTED_RECEIVER": NotificationTemplate(
        key="CIVIL_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("CIVIL_SUBMITTED_RECEIVER"),
        in_app_template="Civil work - submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | Civil work details pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Civil work details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # Row 12 — Contractor receiver — "has been approved by TPI"
    "CIVIL_APPROVED_ACTOR": NotificationTemplate(
        key="CIVIL_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("CIVIL_APPROVED_ACTOR"),
        in_app_template="Civil work - completed\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="Civil Work Approved - {site_id}",
        email_template="You have approved Civil work details. Asset {asset}, Project {project_id}, Site {site_id}.\n\nTeam BPCL",
    ),

    "CIVIL_APPROVED_RECEIVER": NotificationTemplate(
        key="CIVIL_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("CIVIL_APPROVED_RECEIVER"),
        in_app_template="Civil work - completed\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Completion of Civil work approved by TPI for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour request for review of completion of Civil work for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} has been approved by TPI.\nPlease proceed with next steps.\n\nRegards,\nTeam BPCL",
    ),

    "CIVIL_REWORK_ACTOR": NotificationTemplate(
        key="CIVIL_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("CIVIL_REWORK_ACTOR"),
        in_app_template="Civil work - sent for rework\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="Civil Work Rework Sent - {site_id}",
        email_template="You have sent Civil Work details for rework. Asset {asset}, Project {project_id}, Site {site_id}.\n\nTeam BPCL",
    ),

    "CIVIL_REWORK_RECEIVER": NotificationTemplate(
        key="CIVIL_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("CIVIL_REWORK_RECEIVER"),
        in_app_template="Civil work - sent for rework\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Civil work details rework required for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour request for review of Civil work for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "CIVIL_RESUBMITTED_ACTOR": NotificationTemplate(
        key="CIVIL_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("CIVIL_RESUBMITTED_ACTOR"),
        in_app_template="Civil work - rework submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Civil Work Resubmitted - {site_id}",
        email_template="You have submitted rework for Civil work for Asset {asset}, Project ID {project_id}, Site ID {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "CIVIL_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="CIVIL_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("CIVIL_RESUBMITTED_RECEIVER"),
        in_app_template="Civil work - rework submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | Civil work details pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Civil work details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and mark as complete at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # ==================== DRS INSTALLATION

    "DRS_SUBMITTED_ACTOR": NotificationTemplate(
        key="DRS_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("DRS_SUBMITTED_ACTOR"),
        in_app_template="DRS installation - submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="DRS Installation Submitted - {site_id}",
        email_template="You have submitted DRS Installation details for Asset {asset}, Project ID {project_id}, Site ID {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "DRS_SUBMITTED_RECEIVER": NotificationTemplate(
        key="DRS_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("DRS_SUBMITTED_RECEIVER"),
        in_app_template="DRS installation - submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | DRS installation pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for DRS installation for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "DRS_APPROVED_ACTOR": NotificationTemplate(
        key="DRS_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("DRS_APPROVED_ACTOR"),
        in_app_template="DRS installation - completed\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="DRS Installation Approved - {site_id}",
        email_template="You have approved DRS Installation details for Asset {asset}, Project {project_id}, Site {site_id}.\n\nTeam BPCL",
    ),

    # Row 13 — Contractor gets "has been approved by TPI"
    "DRS_APPROVED_RECEIVER": NotificationTemplate(
        key="DRS_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("DRS_APPROVED_RECEIVER"),
        in_app_template="DRS installation - completed\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Completion of DRS installation approved by TPI for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour request for review of completion of DRS installation for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} has been approved by TPI.\nPlease proceed with next steps.\n\nRegards,\nTeam BPCL",
    ),

    "DRS_REWORK_ACTOR": NotificationTemplate(
        key="DRS_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("DRS_REWORK_ACTOR"),
        in_app_template="DRS installation - sent for rework\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="DRS Rework Sent - {site_id}",
        email_template="You have sent DRS Installation details for rework. Asset {asset}, Project {project_id}, Site {site_id}.\n\nTeam BPCL",
    ),

    "DRS_REWORK_RECEIVER": NotificationTemplate(
        key="DRS_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("DRS_REWORK_RECEIVER"),
        in_app_template="DRS installation - sent for rework\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | DRS installation details rework required for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour request for review of DRS installation details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "DRS_RESUBMITTED_ACTOR": NotificationTemplate(
        key="DRS_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("DRS_RESUBMITTED_ACTOR"),
        in_app_template="DRS installation - rework submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="DRS Resubmitted - {site_id}",
        email_template="You have submitted rework for DRS Installation for Asset {asset}, Project ID {project_id}, Site ID {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "DRS_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="DRS_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("DRS_RESUBMITTED_RECEIVER"),
        in_app_template="DRS installation - rework submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | DRS installation pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for DRS installation for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and mark as complete at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # ==================== EARTHING

    "EARTHING_SUBMITTED_ACTOR": NotificationTemplate(
        key="EARTHING_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("EARTHING_SUBMITTED_ACTOR"),
        in_app_template="Earthing - submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Earthing Submitted - {site_id}",
        email_template="You have submitted Earthing details for Asset {asset}, Project ID {project_id}, Site ID {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "EARTHING_SUBMITTED_RECEIVER": NotificationTemplate(
        key="EARTHING_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("EARTHING_SUBMITTED_RECEIVER"),
        in_app_template="Earthing - submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | Earthing details pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for earthing details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # Row 14 — Contractor gets "has been approved by TPI"
    "EARTHING_APPROVED_ACTOR": NotificationTemplate(
        key="EARTHING_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("EARTHING_APPROVED_ACTOR"),
        in_app_template="Earthing - completed\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="Earthing Approved - {site_id}",
        email_template="You have approved Earthing details for Asset {asset}, Project {project_id}, Site {site_id}.\n\nTeam BPCL",
    ),

    "EARTHING_APPROVED_RECEIVER": NotificationTemplate(
        key="EARTHING_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("EARTHING_APPROVED_RECEIVER"),
        in_app_template="Earthing - completed\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Completion of Earthing approved by TPI for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour request for review of completion of Earthing for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} has been approved by TPI.\nPlease proceed with next steps.\n\nRegards,\nTeam BPCL",
    ),

    "EARTHING_REWORK_ACTOR": NotificationTemplate(
        key="EARTHING_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("EARTHING_REWORK_ACTOR"),
        in_app_template="Earthing - sent for rework\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="Earthing Rework Sent - {site_id}",
        email_template="You have sent Earthing details for rework. Asset {asset}, Project {project_id}, Site {site_id}.\n\nTeam BPCL",
    ),

    "EARTHING_REWORK_RECEIVER": NotificationTemplate(
        key="EARTHING_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("EARTHING_REWORK_RECEIVER"),
        in_app_template="Earthing - sent for rework\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Earthing details rework required for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour request for review of Earthing details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "EARTHING_RESUBMITTED_ACTOR": NotificationTemplate(
        key="EARTHING_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("EARTHING_RESUBMITTED_ACTOR"),
        in_app_template="Earthing - rework submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Earthing Resubmitted - {site_id}",
        email_template="You have submitted rework for Earthing for Asset {asset}, Project ID {project_id}, Site ID {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "EARTHING_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="EARTHING_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("EARTHING_RESUBMITTED_RECEIVER"),
        in_app_template="Earthing - rework submitted\nFor Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | Earthing details pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for earthing details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and mark as complete at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # ==================== EQUIPMENT

    "EQUIPMENT_SUBMITTED_ACTOR": NotificationTemplate(
        key="EQUIPMENT_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("EQUIPMENT_SUBMITTED_ACTOR"),
        in_app_template="Equipment created and submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\nEquipment number: {equipment_no} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "equipment_no", "date"],
        email_subject="Equipment Submitted - {site_id}",
        email_template="You have submitted Equipment details for Asset {asset}, Project {project_id}, Site {site_id}, Equipment No. {equipment_no} on Date {date}.\n\nTeam BPCL",
    ),

    "EQUIPMENT_SUBMITTED_RECEIVER": NotificationTemplate(
        key="EQUIPMENT_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("EQUIPMENT_SUBMITTED_RECEIVER"),
        in_app_template="Equipment created and submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\nEquipment number: {equipment_no} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Equipment created pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Equipment created for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "EQUIPMENT_APPROVED_ACTOR": NotificationTemplate(
        key="EQUIPMENT_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("EQUIPMENT_APPROVED_ACTOR"),
        in_app_template="Equipment approved\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\nEquipment number: {equipment_no} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "equipment_no"],
        email_subject="Equipment Approved - {site_id}",
        email_template="You have approved Equipment details for Asset {asset}, Project {project_id}, Site {site_id}, Equipment No. {equipment_no}.\n\nTeam BPCL",
    ),

    "EQUIPMENT_APPROVED_RECEIVER": NotificationTemplate(
        key="EQUIPMENT_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("EQUIPMENT_APPROVED_RECEIVER"),
        in_app_template="Equipment approved\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\nEquipment number: {equipment_no} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "equipment_no"],
        email_subject="BPCL | Equipment created for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} approved by TPI",
        email_template="Dear {recipient_name},\n\nYour create equipment request for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} has been approved by TPI.\n\nRegards,\nTeam BPCL",
    ),

    "EQUIPMENT_REWORK_ACTOR": NotificationTemplate(
        key="EQUIPMENT_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("EQUIPMENT_REWORK_ACTOR"),
        in_app_template="Sent for rework - Equipment\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\nEquipment number: {equipment_no} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "equipment_no"],
        email_subject="Equipment Rework Sent - {site_id}",
        email_template="You have sent rework for Equipment details. Asset {asset}, Project {project_id}, Site {site_id}, Equipment No. {equipment_no}.\n\nTeam BPCL",
    ),

    "EQUIPMENT_REWORK_RECEIVER": NotificationTemplate(
        key="EQUIPMENT_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("EQUIPMENT_REWORK_RECEIVER"),
        in_app_template="Sent for rework - Equipment\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\nEquipment number: {equipment_no} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "equipment_no"],
        email_subject="BPCL | Rework required equipment created for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour create equipment request for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "EQUIPMENT_RESUBMITTED_ACTOR": NotificationTemplate(
        key="EQUIPMENT_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("EQUIPMENT_RESUBMITTED_ACTOR"),
        in_app_template="Rework submitted - Equipment\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\nEquipment number: {equipment_no} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "equipment_no", "date"],
        email_subject="Equipment Resubmitted - {site_id}",
        email_template="You have submitted rework for Equipment details. Asset {asset}, Project {project_id}, Site {site_id}, Equipment No. {equipment_no} on Date {date}.\n\nTeam BPCL",
    ),

    "EQUIPMENT_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="EQUIPMENT_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("EQUIPMENT_RESUBMITTED_RECEIVER"),
        in_app_template="Rework submitted - Equipment\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\nEquipment number: {equipment_no} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Equipment created pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Equipment created for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # ==================== Pneumatic Testing

    "PNEUMATIC_SUBMITTED_ACTOR": NotificationTemplate(
        key="PNEUMATIC_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PNEUMATIC_SUBMITTED_ACTOR"),
        in_app_template="Pneumatic Testing - submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Pneumatic Testing Submitted - {site_id}",
        email_template="You have submitted Pneumatic Testing details for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "PNEUMATIC_SUBMITTED_RECEIVER": NotificationTemplate(
        key="PNEUMATIC_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PNEUMATIC_SUBMITTED_RECEIVER"),
        in_app_template="Pneumatic Testing - submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | Pneumatic Testing pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Pneumatic Testing for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "PNEUMATIC_APPROVED_ACTOR": NotificationTemplate(
        key="PNEUMATIC_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PNEUMATIC_APPROVED_ACTOR"),
        in_app_template="Pneumatic Testing - approved\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Pneumatic Testing Approved - {site_id}",
        email_template="You have approved Pneumatic Testing details for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    # Row 32 — Contractor gets "has been approved by TPI"
    "PNEUMATIC_APPROVED_RECEIVER": NotificationTemplate(
        key="PNEUMATIC_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PNEUMATIC_APPROVED_RECEIVER"),
        in_app_template="Pneumatic Testing - approved\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Pneumatic Testing for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} approved by TPI",
        email_template="Dear {recipient_name},\n\nYour Pneumatic Testing request for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} has been approved by TPI.\n\nRegards,\nTeam BPCL",
    ),

    "PNEUMATIC_REWORK_ACTOR": NotificationTemplate(
        key="PNEUMATIC_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PNEUMATIC_REWORK_ACTOR"),
        in_app_template="Pneumatic Testing - Sent for rework\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Pneumatic Testing Rework Sent - {site_id}",
        email_template="You have sent Pneumatic Testing details for rework for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "PNEUMATIC_REWORK_RECEIVER": NotificationTemplate(
        key="PNEUMATIC_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PNEUMATIC_REWORK_RECEIVER"),
        in_app_template="Pneumatic Testing - Sent for rework\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Rework required Pneumatic Testing for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour Pneumatic Testing details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "PNEUMATIC_RESUBMITTED_ACTOR": NotificationTemplate(
        key="PNEUMATIC_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PNEUMATIC_RESUBMITTED_ACTOR"),
        in_app_template="Pneumatic Testing - rework submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Pneumatic Testing Resubmitted - {site_id}",
        email_template="You have resubmitted Pneumatic Testing details for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "PNEUMATIC_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="PNEUMATIC_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("PNEUMATIC_RESUBMITTED_RECEIVER"),
        in_app_template="Pneumatic Testing - rework submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Pneumatic Testing pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Pneumatic Testing for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # ==================== NITROGEN PURGING

    "NITROGEN_SUBMITTED_ACTOR": NotificationTemplate(
        key="NITROGEN_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("NITROGEN_SUBMITTED_ACTOR"),
        in_app_template="Nitrogen purging - submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Nitrogen Purging Submitted - {site_id}",
        email_template="You have submitted Nitrogen Purging details for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "NITROGEN_SUBMITTED_RECEIVER": NotificationTemplate(
        key="NITROGEN_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("NITROGEN_SUBMITTED_RECEIVER"),
        in_app_template="Nitrogen purging - submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | Nitrogen purging pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Nitrogen purging for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "NITROGEN_APPROVED_ACTOR": NotificationTemplate(
        key="NITROGEN_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("NITROGEN_APPROVED_ACTOR"),
        in_app_template="Nitrogen Purging - approved\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Nitrogen Purging Approved - {site_id}",
        email_template="You have approved Nitrogen Purging details for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    # Row 36 — Contractor gets "has been approved by TPI"
    "NITROGEN_APPROVED_RECEIVER": NotificationTemplate(
        key="NITROGEN_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("NITROGEN_APPROVED_RECEIVER"),
        in_app_template="Nitrogen Purging - approved\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Nitrogen purging for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} approved by TPI",
        email_template="Dear {recipient_name},\n\nYour Nitrogen purging request for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} has been approved by TPI.\n\nRegards,\nTeam BPCL",
    ),

    "NITROGEN_REWORK_ACTOR": NotificationTemplate(
        key="NITROGEN_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("NITROGEN_REWORK_ACTOR"),
        in_app_template="Nitrogen Purging - Sent for rework\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Nitrogen Purging Rework Sent - {site_id}",
        email_template="You have sent Nitrogen Purging details for rework for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "NITROGEN_REWORK_RECEIVER": NotificationTemplate(
        key="NITROGEN_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("NITROGEN_REWORK_RECEIVER"),
        in_app_template="Nitrogen Purging - Sent for rework\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Rework required Nitrogen purging for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour Nitrogen purging details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "NITROGEN_RESUBMITTED_ACTOR": NotificationTemplate(
        key="NITROGEN_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("NITROGEN_RESUBMITTED_ACTOR"),
        in_app_template="Nitrogen Purging - rework submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Nitrogen Purging Resubmitted - {site_id}",
        email_template="You have resubmitted Nitrogen Purging details for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "NITROGEN_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="NITROGEN_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("NITROGEN_RESUBMITTED_RECEIVER"),
        in_app_template="Nitrogen Purging - rework submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Nitrogen purging pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Nitrogen purging for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # ==================== COMMISSIONING

    "PESO_UPLOAD_PROMPT": NotificationTemplate(
        key="PESO_UPLOAD_PROMPT",
        dlt_id=DLT_TEMPLATES.get("PESO_UPLOAD_PROMPT"),
        in_app_template="Upload PESO document\nFor Project ID: {project_id}, For Asset : {asset},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | PESO Document pending for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have to upload PESO approval document for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "PESO_UPLOADED_ACTOR": NotificationTemplate(
        key="PESO_UPLOADED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("PESO_UPLOADED_ACTOR"),
        in_app_template="PESO document has been submitted\nFor Project ID: {project_id}, For Asset : {asset},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="PESO Document Uploaded - {site_id}",
        email_template="You have uploaded PESO document for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "PESO_UPLOADED_RECEIVER": NotificationTemplate(
    key="PESO_UPLOADED_RECEIVER",
    dlt_id=DLT_TEMPLATES.get("PESO_UPLOADED_RECEIVER"),
    in_app_template="PESO document has been submitted\nFor Asset : {asset},\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
    sms_variables=["asset", "project_id", "site_id"],
    email_subject="BPCL |PESO Document uploaded for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
    email_template=(
        "Dear {recipient_name},\n\n"
        "BPCL Engineering Officer has uploaded PESO approval document for Asset : {asset}, "
        "Project ID: {project_id}, Site ID: {site_id}.\n\n"
        "Regards,\nTeam BPCL"
    ),
    role_email_templates={
        "CONTRACTOR": (
            "Dear {recipient_name},\n\n"
            "BPCL Engineering Officer has uploaded PESO approval document for Asset : {asset}, "
            "Project ID: {project_id}, Site ID: {site_id}.\n"
            "Please proceed with the commissioning activity.\n\n"
            "Regards,\nTeam BPCL"
        )}
    ),


    "COMMISSIONING_SUBMITTED_ACTOR": NotificationTemplate(
        key="COMMISSIONING_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_SUBMITTED_ACTOR"),
        in_app_template="Commissioning - submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Commissioning Submitted - {site_id}",
        email_template="You have submitted Commissioning details for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "COMMISSIONING_SUBMITTED_RECEIVER": NotificationTemplate(
        key="COMMISSIONING_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_SUBMITTED_RECEIVER"),
        in_app_template="Commissioning - submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="BPCL | Commissioning pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "COMMISSIONING_APPROVED_TPI_ACTOR": NotificationTemplate(
        key="COMMISSIONING_APPROVED_TPI_ACTOR",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_APPROVED_TPI_ACTOR"),
        in_app_template="Commissioning - approved\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Commissioning Approved (TPI) - {site_id}",
        email_template="You have approved Commissioning for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "COMMISSIONING_APPROVED_TPI_RECEIVER": NotificationTemplate(
        key="COMMISSIONING_APPROVED_TPI_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_APPROVED_TPI_RECEIVER"),
        in_app_template="Commissioning - approved\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} approved by TPI",
        email_template="Dear {recipient_name},\n\nYour Commissioning request for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} has been approved by TPI.\n\nRegards,\nTeam BPCL",
    ),

    "COMMISSIONING_REWORK_ACTOR": NotificationTemplate(
        key="COMMISSIONING_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_REWORK_ACTOR"),
        in_app_template="Commissioning - Sent for rework\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Commissioning Rework Sent - {site_id}",
        email_template="You have sent Commissioning details for rework for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "COMMISSIONING_REWORK_RECEIVER": NotificationTemplate(
        key="COMMISSIONING_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_REWORK_RECEIVER"),
        in_app_template="Commissioning - Sent for rework\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id}\non Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Rework required Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYour Commissioning details for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} requires rework.\nPlease review the remarks and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "COMMISSIONING_RESUBMITTED_ACTOR": NotificationTemplate(
        key="COMMISSIONING_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_RESUBMITTED_ACTOR"),
        in_app_template="Commissioning - rework submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Commissioning Resubmitted - {site_id}",
        email_template="You have resubmitted Commissioning details for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "COMMISSIONING_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="COMMISSIONING_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_RESUBMITTED_RECEIVER"),
        in_app_template="Commissioning - rework submitted\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Commissioning pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "COMMISSIONING_APPROVED_EO_ACTOR": NotificationTemplate(
        key="COMMISSIONING_APPROVED_EO_ACTOR",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_APPROVED_EO_ACTOR"),
        in_app_template="Commissioning - completed\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id", "date"],
        email_subject="Commissioning Completed (EO) - {site_id}",
        email_template="You have approved Commissioning for Asset {asset}, Project {project_id}, Site {site_id} on Date {date}.\n\nTeam BPCL",
    ),

    "COMMISSIONING_APPROVED_EO_RECEIVER": NotificationTemplate(
        key="COMMISSIONING_APPROVED_EO_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_APPROVED_EO_RECEIVER"),
        in_app_template="Commissioning - approved by TPI\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="BPCL | Commissioning has been approved by TPI and is pending for review for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id}",
        email_template="Dear {recipient_name},\n\nYou have a pending approval request for Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} which TPI has approved.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    # ==================== COMMISSIONING COMPLETED
    # Rows 51-54 — 4 different roles get different email bodies

    "COMMISSIONING_COMPLETED_ACTOR": NotificationTemplate(
        key="COMMISSIONING_COMPLETED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("COMMISSIONING_COMPLETED_ACTOR"),
        in_app_template="Commissioning - completed\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
        sms_variables=["asset", "project_id", "site_id"],
        email_subject="Commissioning Completed - {site_id}",
        email_template="You have marked Commissioning for Asset {asset}, Project {project_id}, Site {site_id} as completed.\n\nTeam BPCL",
    ),

    "COMMISSIONING_COMPLETED_RECEIVER":NotificationTemplate(
    key="COMMISSIONING_COMPLETED_RECEIVER",
    dlt_id=DLT_TEMPLATES.get("COMMISSIONING_COMPLETED_RECEIVER"),
    in_app_template="Commissioning - completed\nFor Asset : {asset}\nProject ID: {project_id},\nSite ID: {site_id} on Date: {date}",
    sms_variables=["asset", "project_id", "site_id"],
    email_subject="BPCL |Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} completed",
    email_template=(
        "Dear {recipient_name},\n\n"
        "Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} "
        "has been completed.\n\n"
        "Regards,\nTeam BPCL"
    ),
    role_email_templates={
        "TPI_ENGINEER": (
            "Dear {recipient_name},\n\n"
            "Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} "
            "has been completed.\n\n"
            "Regards,\nTeam BPCL"
        ),
        "CONTRACTOR": (
            "Dear {recipient_name},\n\n"
            "Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} "
            "has been completed.\n\n"
            "Regards,\nTeam BPCL"
        ),
        "TM": (
            "Dear {recipient_name},\n\n"
            "Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} "
            "has been completed.\n\n"
            "Regards,\nTeam BPCL"
        ),
        "SUPERVISOR": (
            "Dear {recipient_name},\n\n"
            "Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} "
            "has been completed.\n\n"
            "Regards,\nTeam BPCL"
        ),
        "OM_OFFICER": (
            "Dear {recipient_name},\n\n"
            "Commissioning for Asset : {asset}, Project ID: {project_id}, Site ID: {site_id} "
            "has been completed.\n"
            "Please review the details and initiate necessary actions on O&M application.\n\n"
            "Regards,\nTeam BPCL"
        ),
    }
    ),


    # ==================== WEIGHTAGE CONFIGURATION

    "WEIGHTAGE_SUBMITTED_ACTOR": NotificationTemplate(
        key="WEIGHTAGE_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("WEIGHTAGE_SUBMITTED_ACTOR"),
        in_app_template="Weightage configuration - submitted\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="Weightage Configuration Submitted",
        email_template="You have submitted weightage configuration details for Asset : {asset} on Date {date}.\n\nTeam BPCL",
    ),

    "WEIGHTAGE_SUBMITTED_RECEIVER": NotificationTemplate(
        key="WEIGHTAGE_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("WEIGHTAGE_SUBMITTED_RECEIVER"),
        in_app_template="Weightage configuration - submitted\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="BPCL | Weightage configuration pending for review for Asset : {asset}",
        email_template="Dear {recipient_name},\n\nYou have a pending weightage configuration review request for Asset : {asset}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "WEIGHTAGE_REWORK_ACTOR": NotificationTemplate(
        key="WEIGHTAGE_REWORK_ACTOR",
        dlt_id=DLT_TEMPLATES.get("WEIGHTAGE_REWORK_ACTOR"),
        in_app_template="Weightage configuration - sent for rework\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="Weightage Configuration Sent for Rework",
        email_template="You have sent weightage configuration details for rework for Asset : {asset} on Date {date}.\n\nTeam BPCL",
    ),

    "WEIGHTAGE_REWORK_RECEIVER": NotificationTemplate(
        key="WEIGHTAGE_REWORK_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("WEIGHTAGE_REWORK_RECEIVER"),
        in_app_template="Weightage configuration - sent for rework\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="BPCL | Weightage configuration rework required for Asset : {asset}",
        email_template="Dear {recipient_name},\n\nYour weightage configuration request for Asset : {asset} requires rework.\nPlease review and resubmit the updated details.\n\nRegards,\nTeam BPCL",
    ),

    "WEIGHTAGE_RESUBMITTED_ACTOR": NotificationTemplate(
        key="WEIGHTAGE_RESUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("WEIGHTAGE_RESUBMITTED_ACTOR"),
        in_app_template="Weightage configuration - rework submitted\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="Weightage Configuration Rework Submitted",
        email_template="You have resubmitted weightage configuration details for Asset : {asset} on Date {date}.\n\nTeam BPCL",
    ),

    "WEIGHTAGE_RESUBMITTED_RECEIVER": NotificationTemplate(
        key="WEIGHTAGE_RESUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("WEIGHTAGE_RESUBMITTED_RECEIVER"),
        in_app_template="Weightage configuration - rework submitted\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="BPCL | Weightage configuration pending for review for Asset : {asset}",
        email_template="Dear {recipient_name},\n\nYou have a pending weightage configuration review request for Asset : {asset}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "WEIGHTAGE_APPROVED_ACTOR": NotificationTemplate(
        key="WEIGHTAGE_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("WEIGHTAGE_APPROVED_ACTOR"),
        in_app_template="Weightage configuration - approved\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="Weightage Configuration Approved",
        email_template="You have approved weightage configuration details for Asset : {asset} on Date {date}.\n\nTeam BPCL",
    ),

    "WEIGHTAGE_APPROVED_RECEIVER": NotificationTemplate(
        key="WEIGHTAGE_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("WEIGHTAGE_APPROVED_RECEIVER"),
        in_app_template="Weightage configuration - approved\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="BPCL | Weightage configuration for Asset : {asset} approved by TM",
        email_template="Dear {recipient_name},\n\nYour weightage configuration request for Asset : {asset} has been approved by BPCL TM.\n\nRegards,\nTeam BPCL",
    ),

    # ==================== MATERIAL CONSUMPTION

    "MATERIAL_SUBMITTED_ACTOR": NotificationTemplate(
        key="MATERIAL_SUBMITTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("MATERIAL_SUBMITTED_ACTOR"),
        in_app_template="Material consumption - submitted\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="Material Consumption Submitted",
        email_template="You have submitted material consumption details for Asset : {asset} on Date {date}.\n\nTeam BPCL",
    ),

    "MATERIAL_SUBMITTED_RECEIVER": NotificationTemplate(
        key="MATERIAL_SUBMITTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("MATERIAL_SUBMITTED_RECEIVER"),
        in_app_template="Material consumption - submitted\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="BPCL | Material consumption pending for review for Asset : {asset}",
        email_template="Dear {recipient_name},\n\nYou have a pending Material consumption review request for Asset : {asset}.\nPlease review the details and take necessary action at the earliest.\n\nRegards,\nTeam BPCL",
    ),

    "MATERIAL_APPROVED_ACTOR": NotificationTemplate(
        key="MATERIAL_APPROVED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("MATERIAL_APPROVED_ACTOR"),
        in_app_template="Material consumption - approved\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset"],
        email_subject="Material Consumption Approved",
        email_template="You have approved material consumption details for Asset {asset}.\n\nTeam BPCL",
    ),

    "MATERIAL_APPROVED_RECEIVER": NotificationTemplate(
        key="MATERIAL_APPROVED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("MATERIAL_APPROVED_RECEIVER"),
        in_app_template="Material consumption - approved\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="BPCL | Material consumption for Asset : {asset} approved by TPI",
        email_template="Dear {recipient_name},\n\nYour Material consumption request for Asset : {asset} has been approved by BPCL TPI.\n\nRegards,\nTeam BPCL",
    ),

    "MATERIAL_REJECTED_ACTOR": NotificationTemplate(
        key="MATERIAL_REJECTED_ACTOR",
        dlt_id=DLT_TEMPLATES.get("MATERIAL_REJECTED_ACTOR"),
        in_app_template="Material consumption - rejected\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="Material Consumption Rejected",
        email_template="You have rejected material consumption details for Asset {asset} on Date {date}.\n\nTeam BPCL",
    ),

    "MATERIAL_REJECTED_RECEIVER": NotificationTemplate(
        key="MATERIAL_REJECTED_RECEIVER",
        dlt_id=DLT_TEMPLATES.get("MATERIAL_REJECTED_RECEIVER"),
        in_app_template="Material consumption - rejected\nFor Asset : {asset}\non Date: {date}",
        sms_variables=["asset", "date"],
        email_subject="BPCL | Material consumption for Asset : {asset} rejected by TPI",
        email_template="Dear {recipient_name},\n\nYour Material consumption request for Asset : {asset} has been rejected by BPCL TPI.\n\nRegards,\nTeam BPCL",
    ),
}
