from datetime import datetime, timezone, timedelta
from decimal import Decimal
from automatic_linked_mileage_v2 import plausible_unverified_trucksbook_overlap

def test_plausible_pair_only_holds_time_distance_and_compatible_route():
    now=datetime.now(timezone.utc)
    candidate=dict(miles=Decimal("1958.56"),delivered_at=now,
        job_metadata=dict(game="ETS2",origin="Lisboa",destination="Hirtshals",cargo="Polystyrene Boxes"))
    row=dict(job_id="123",accepted_distance=1955,processed_at=now+timedelta(seconds=8),
        evidence=dict(game="ETS2",origin=":flag_pt: Lisboa",destination=":flag_dk: Hirtshals",cargo="Polystyrene Boxes"))
    def match(*rows): return plausible_unverified_trucksbook_overlap(candidate,rows)
    assert match(row)
    assert match(dict(row,evidence=None))
    assert not match(dict(row,accepted_distance=1700))
    assert not match(dict(row,processed_at=now+timedelta(minutes=31)))
    assert not match(dict(row,evidence=dict(row["evidence"],destination="Berlin")))
    assert not match(dict(row,evidence=dict(row["evidence"],cargo="Pet Food")))
    assert match(dict(row,evidence=dict(row["evidence"],destination="Berlin")),dict(row,evidence=None))
