"""Exercise and clean up the randomized segment campaign API logic."""
from uuid import UUID

from sqlalchemy import text

from app.db import engine
from app.main import (SegmentCampaignCreate, SegmentCampaignExposure, create_segment_campaign,
                      segment_campaign, segment_campaign_exposure, segment_campaign_recipients)


def main() -> None:
    actor="codex-campaign-check"
    created=create_segment_campaign(SegmentCampaignCreate(
        name="Temporary campaign integration check",segment_key="new_buyer",control_share=.2),{"sub":actor})
    campaign_id=UUID(created["campaign_id"])
    try:
        recipients=segment_campaign_recipients(campaign_id)
        assert created["assigned"]==created["control"]+created["treatment"]
        assert recipients["recipients"]
        exposure=segment_campaign_exposure(campaign_id,SegmentCampaignExposure(
            customer_ids=[UUID(recipients["recipients"][0]["customer_id"])]),{"sub":actor})
        result=segment_campaign(campaign_id)
        assert exposure["exposed_customers"]==1 and result["actually_exposed"]==1
        assert result["signal_status"]=="awaiting_7d_window"
        print("PASS: randomized segment cohorts, treatment recipients, exposure logging and 7-day results")
    finally:
        with engine.begin() as conn:
            conn.execute(text("DELETE FROM analytics.segment_campaigns WHERE campaign_id=:id"),{"id":campaign_id})
            conn.execute(text("DELETE FROM analytics.audit_logs WHERE actor=:actor AND target=:id"),
                         {"actor":actor,"id":str(campaign_id)})


if __name__=="__main__":
    main()
