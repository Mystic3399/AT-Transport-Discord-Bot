from decimal import Decimal
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch
import os
import pytest
import historical_tacho_correction_v1 as correction

def test_exact_projection_preserves_race_and_floors_once():
    before=dict(baseline=166668,trucky_real="98208.9596754950",profile_real=264876,race="21703")
    projection=correction.projection(before)
    assert projection["tb_removed"]=="6509"
    assert projection["trucky_removed"]=="2820.4038415653"
    assert projection["exact_real_after"]=="255547.5558339297"
    assert projection["real_after"]==255547
    assert projection["race_miles"]=="21703"
    assert projection["jobs_removed"]==5
    with pytest.raises(ValueError):
        correction.projection(dict(before,profile_real=264877))

def test_source_match_requires_exact_route_account_time_and_credits():
    now=datetime.now(timezone.utc)
    tr=dict(provider="trucky",provider_job_id="900",discord_user_id=42,mileage_type="real",
            delivered_at=now,miles=Decimal("1958.56"),job_metadata=dict(game="ETS2",origin="Lisboa",destination="Hirtshals",cargo="Polystyrene Boxes"))
    old=dict(provider="trucksbook",provider_job_id="123",provider_account_id="456",source_kind="verified_webhook_source",payload_sha256="a"*64,
             evidence=dict(distance=1955,unit="mi",stats_type="Real",source_message_at=(now-timedelta(seconds=8)).isoformat()))
    full=dict(old,evidence=dict(old["evidence"],**tr["job_metadata"]))
    assert correction.select_proven_tb_source([old,full],"456",Decimal(1955),tr)==[full]
    for invalid in (dict(full,provider_account_id="999"),dict(full,evidence=dict(full["evidence"],destination="Berlin")),
                    dict(full,evidence=dict(full["evidence"],distance=1000)),dict(full,evidence=dict(full["evidence"],source_message_at=(now-timedelta(minutes=5)).isoformat()))):
        with pytest.raises(ValueError): correction.select_proven_tb_source([invalid],"456",Decimal(1955),tr)

@pytest.mark.asyncio
async def test_no_approval_or_saved_batch_never_repeat_correction(monkeypatch):
    pool=MagicMock()
    assert (await correction.apply_exact(pool,None,""))["status"]=="approval_missing"
    pool.acquire.assert_not_called()
    conn=MagicMock(); pool.acquire.return_value.__aenter__.return_value=conn
    conn.fetchrow=AsyncMock(return_value=dict(discord_user_id=42,after_totals={"real_after":255547}))
    conn.execute=AsyncMock()
    owner=SimpleNamespace(id=42,bot=False,display_name="[001] Owner")
    guild=SimpleNamespace(owner_id=42,members=[owner])
    monkeypatch.setenv("AT_V2_OWNER_HISTORICAL_CORRECTION_APPROVED",correction.BATCH)
    monkeypatch.setenv("AT_V2_LINKED_MILEAGE_DATABASE_SHA256","fingerprint")
    with patch("trucky_linked_allocation_v2.activation_allowed",return_value=True),patch("unified_production_mileage_gate_v2.read_only_database_fingerprint",AsyncMock(return_value="fingerprint")),patch.object(correction,"plan_locked",AsyncMock()) as plan:
        result=await correction.apply_exact(pool,guild,correction.BATCH)
        assert result["status"]=="already_applied"
        plan.assert_not_awaited()
        assert len(conn.execute.await_args_list)==2
        assert all("DELETE" not in a.args[0] and "UPDATE" not in a.args[0] for a in conn.execute.await_args_list)


def test_additional_exact_one_pair_projection_uses_existing_canonical_convention():
    from company_verified_pair_correction_v1 import PAIR
    result=correction.projection(dict(baseline=56467,trucky_real="15059.6951304384",profile_real=71526,race="3015.5143959277"),(PAIR,))
    assert result['tb_removed']=='418'
    assert result['trucky_removed']=='0'
    assert result['real_after']==71108
    assert result['exact_real_after']=='71108.6951304384'
    assert result['race_miles']=='3015.5143959277'
    assert result['jobs_removed']==1

@pytest.mark.asyncio
async def test_second_batch_requires_exact_approval():
    from company_verified_pair_correction_v1 import apply
    pool=MagicMock()
    assert (await apply(pool,None,None,None,None,None,None,""))['status']=='approval_missing'
    pool.acquire.assert_not_called()
