from datetime import datetime,timezone,timedelta
from decimal import Decimal
from company_duplicate_dry_run_v1 import proposal

def test_confirmed_duplicate_proposal_never_uses_distance_alone():
    now=datetime.now(timezone.utc)
    base=dict(discord_user_id=42,mileage_type='real',metadata=dict(game='ETS2',origin='Lisboa',destination='Hirtshals',cargo='Polystyrene Boxes'))
    tb=dict(base,provider='trucksbook',provider_job_id='100',miles=Decimal(1955),delivered_at=now)
    tr=dict(base,provider='trucky',provider_job_id='200',miles=Decimal('1958.5619979321'),delivered_at=now-timedelta(seconds=8))
    assert proposal(tb,tr)['deduction']=='1955'
    assert proposal(tb,dict(tr,miles=Decimal(1800))) is None
    assert proposal(tb,dict(tr,metadata=dict(tr['metadata'],destination='Berlin'))) is None
    assert proposal(tb,dict(tr,metadata=dict(tr['metadata'],cargo='Pet Food'))) is None
    assert proposal(tb,dict(tr,delivered_at=now-timedelta(seconds=91))) is None
    assert proposal(tb,dict(tr,discord_user_id=99)) is None
