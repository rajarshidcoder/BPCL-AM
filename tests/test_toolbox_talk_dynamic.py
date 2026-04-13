import pytest
from unittest.mock import AsyncMock, patch, MagicMock
from app.modules.toolbox_talk.routes import router
from app.core.enums import DRSActivityType

@pytest.mark.asyncio
async def test_get_activity_types_with_site_id(client):
    """
    Test that get_activity_types returns database activities when site_id is provided.
    """
    # Mock data
    mock_activities = ["Trenching", "Welding", "Coating"]
    
    with patch("app.modules.toolbox_talk.routes.service") as mock_service:
        mock_service.get_activity_types_for_site = AsyncMock(return_value=mock_activities)
        
        response = await client.get("/api/toolbox-talk/meta/activity-types?site_id=1")
        
        assert response.status_code == 200
        assert response.json() == mock_activities
        mock_service.get_activity_types_for_site.assert_called_once()

@pytest.mark.asyncio
async def test_get_activity_types_without_site_id(client):
    """
    Test that get_activity_types returns default DRS activities when site_id is missing.
    """
    expected_default = [activity.value for activity in DRSActivityType]
    
    response = await client.get("/api/toolbox-talk/meta/activity-types")
    
    assert response.status_code == 200
    assert response.json() == expected_default

@pytest.mark.asyncio
async def test_get_activity_types_error_fallback(client):
    """
    Test that get_activity_types falls back to DRS activities if service fails.
    """
    expected_default = [activity.value for activity in DRSActivityType]
    
    with patch("app.modules.toolbox_talk.routes.service") as mock_service:
        mock_service.get_activity_types_for_site = AsyncMock(side_effect=Exception("DB Error"))
        
        response = await client.get("/api/toolbox-talk/meta/activity-types?site_id=1")
        
        assert response.status_code == 200
        assert response.json() == expected_default
