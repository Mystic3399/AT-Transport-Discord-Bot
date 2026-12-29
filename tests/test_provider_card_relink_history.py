from datetime import datetime, timezone, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace as S
from unittest.mock import AsyncMock,patch
import ast
import pytest
import provider_cards as cards
import onboarding_flow as flow

BEFORE=datetime(2026,12,28,tzinfo=timezone.utc)
CUTOFF=BEFORE+timedelta(hours=1)
AFTER=CUTOFF+timedelta(hours=1)
USER=42
ID="12345"

def statuses(source,status="Linked — verification pending",account=ID):
    return {source:{"status":status,"id":account,"name":"Test driver"}}

def tb(job,miles,*,user=USER,identity=ID,at=BEFORE,history=None):
    return dict(provider="trucksbook",job_id=job,discord_user_id=user,mileage_type="real",
                miles=Decimal(miles),delivered_at=at,source_payload=None,event_account=identity,source_history=history)

def tr(job,miles,kind="real",at=BEFORE):
    return dict(provider="trucky",job_id=job,mileage_type=kind,miles=Decimal(miles),delivered_at=at,source_payload=None)

class DB:
    def __init__(self,*,allowed=True,cutoff=None,tb_rows=(),tr_rows=(),vault=(),archives=False):
        self.allowed=allowed;self.cutoff=cutoff;self.tb_rows=tb_rows;self.tr_rows=tr_rows;self.vault=vault;self.archives=archives
        self.fetches=[];self.values=[]
    async def fetchval(self,sql,*args):
        self.values.append((sql,args))
        if "MAX(a.created_at)" in sql:return self.cutoff
        if "unified_provider_claims" in sql:return self.allowed
        if "historical_tacho_correction_archive" in sql:return self.archives
        raise AssertionError(sql)
    async def fetch(self,sql,*args):
        self.fetches.append((sql,args))
        if "FROM processed_jobs p" in sql:
            assert args==(USER,)
            return self.tb_rows
        if "pending_provider_job_history_v2 WHERE provider='trucky'" in sql:
            assert args==(ID,)
            return self.vault
        if "FROM unified_v2_production_credit_ledger c" in sql:
            assert args==(USER,ID)
            return self.tr_rows
        if "historical_tacho_correction_archive_v1" in sql:return []
        raise AssertionError(sql)

@pytest.mark.asyncio
async def test_linked_trucksbook_shows_exact_previously_credited_rows_not_other_drivers():
    rows=[tb("1","100"),tb("1","100"),tb("2","300",identity="999"),tb("3","400",identity=None),tb("4","500",user=99)]
    db=DB(tb_rows=rows)
    r=await cards.source_record(db,USER,"trucksbook",statuses("trucksbook"))
    assert r["status"]=="Linked — verification pending" and r["scope"]=="historical_source"
    assert r["mileage"]["real"]==Decimal(100) and r["mileage"]["jobs"]==1
    assert "mileage verification" in r["note"]
    gate,args=db.values[0]
    assert args==(USER,"trucksbook",ID)
    assert "s.verified_at IS NOT NULL" in gate and "p.status<>'suspended'" in gate
    assert "c.discord_user_id<>$1" in gate

@pytest.mark.asyncio
async def test_exact_prior_identity_keeps_untagged_legacy_distance_but_never_false_route_or_other_identity():
    rows=[tb("1","100",identity=None),tb("2","200",identity=None,at=AFTER),
          tb("3","300",identity="999"),tb("4","400",identity=None,history=[{"account_id":"999"}]),
          tb("5","50")]
    db=DB(cutoff=CUTOFF,tb_rows=rows)
    r=await cards.source_record(db,USER,"trucksbook",statuses("trucksbook"))
    assert r["mileage"]["real"]==Decimal(150) and r["mileage"]["jobs"]==2
    assert all(not row.get("origin") for row in r["mileage"]["history"])
    sql,args=db.values[1]
    assert args==(USER,"trucksbook",ID)
    assert "a.before_state->'steam'->>'steam_id64'=s.steam_id64" in sql
    assert "a.before_state->'legacy'->>'trucksbook_user_id'=$3" in sql

@pytest.mark.asyncio
async def test_trucky_exact_prior_ledger_shows_real_race_and_deduplicates_without_raw_unverified_import():
    db=DB(tr_rows=[tr("1","125"),tr("1","125"),tr("2","300","race")])
    r=await cards.source_record(db,USER,"trucky",statuses("trucky"))
    assert r["mileage"]["real"]==125 and r["mileage"]["race"]==300 and r["mileage"]["jobs"]==2
    assert r["scope"]=="historical_source" and r["status"]=="Linked — verification pending"
    assert not any("pending_provider_job_history_v2" in sql for sql,_ in db.fetches)

@pytest.mark.asyncio
async def test_trucky_prior_verified_account_history_cutoff_excludes_new_jobs():
    vault=[{"provider_job_id":"1"},{"provider_job_id":"2"},{"provider_job_id":"3"}]
    db=DB(cutoff=CUTOFF,vault=vault,tr_rows=[tr("1","10")])
    def candidate(v,user):
        assert user==USER
        job=v[0]["provider_job_id"]
        return {"provider_account_id": ID if job!="3" else "999","provider_job_id":job,
                "mileage_type":"real","miles":Decimal(10),"delivered_at":AFTER if job=="2" else BEFORE}
    with patch.object(cards,"vault_candidate",side_effect=candidate):
        r=await cards.source_record(db,USER,"trucky",statuses("trucky"))
    assert r["mileage"]["real"]==10 and r["mileage"]["jobs"]==1

@pytest.mark.asyncio
@pytest.mark.parametrize("status,allowed,account",[("Pending verification",True,ID),("Not linked",True,ID),("Linked — verification pending",False,ID),("Linked — verification pending",True,"bad")])
async def test_bare_claim_unverified_steam_conflicting_owner_or_bad_account_never_shows_history(status,allowed,account):
    db=DB(allowed=allowed,tb_rows=[tb("1","100")])
    r=await cards.source_record(db,USER,"trucksbook",statuses("trucksbook",status,account))
    assert r["mileage"] is None and db.fetches==[]

@pytest.mark.asyncio
async def test_verified_source_preserves_existing_strict_evidence_filter():
    db=DB(tb_rows=[tb("1","100"),tb("2","150",identity="999")])
    r=await cards.source_record(db,USER,"trucksbook",statuses("trucksbook","Verified"))
    assert r["mileage"]["real"]==100 and r["mileage"]["jobs"]==1
    assert not db.values

def test_renderer_only_allows_explicit_historical_scope_for_linked_pending():
    m=ast.parse(Path("legacy_cards.py").read_text())
    f=next(n for n in m.body if isinstance(n,ast.FunctionDef) and n.name=="_source_data")
    ns={}
    exec(compile(ast.Module(body=[f],type_ignores=[]),"legacy","exec"),ns)
    data={"real":10,"jobs":1}
    assert ns["_source_data"]({"mileage":data,"status":"Linked — verification pending","scope":"historical_source"})==data
    assert ns["_source_data"]({"mileage":data,"status":"Pending verification","scope":"historical_source"}) is None
    assert ns["_source_data"]({"mileage":data,"status":"Linked — verification pending"}) is None
    assert ns["_source_data"]({"mileage":data,"status":"Verified"})==data
    assert Path("edition_showcase.py").read_text().count("HISTORICAL A&T SOURCE RECORDS")==2

def test_live_status_has_compact_account_names_and_assigned_number():
    v={"steam_status":"Verified","steam_id64":"76561190000000001",
       "accounts":{"trucksbook":{"status":"Linked","account_id":"12345","display_name":"Road Driver"},
                   "trucky":{"status":"Linked","account_id":"6789","display_name":"Trucky Driver"}},
       "haulmp_requested":True,"haulmp_verified":False,"skipped_sources":(),"assigned_driver_number":5}
    e=flow.account_status_panel(v,haulmp_handle="RoadDriver")
    fields={field.name:field.value for field in e.fields}
    assert "YOUR A&T CONNECTIONS" in e.title
    assert "Road Driver" in fields["✅ TrucksBook — Connected"]
    assert "Trucky Driver" in fields["✅ Trucky — Connected"]
    assert "RoadDriver" in fields["✅ HaulMP — Linked"] and "membership confirmed" in fields["✅ HaulMP — Linked"]
    assert "005" in fields["✅ Driver number — assigned"] and "Given to you" in fields["✅ Driver number — assigned"]
    assert "retained" not in str(fields) and "Pending secure account link" not in str(fields)

def test_status_separates_skipped_and_pending_from_connected():
    v={"steam_status":"Pending","accounts":{"trucksbook":{"status":"Pending"},"trucky":{"status":"Not Linked"}},"skipped_sources":("trucky",),"assigned_driver_number":None}
    fields={field.name:field.value for field in flow.account_status_panel(v).fields}
    assert "⏳ Steam — Awaiting sign-in" in fields and "⏳ TrucksBook — Pending" in fields
    assert "⏭ Trucky — Skipped" in fields and "⚪ HaulMP — Not connected" in fields
    assert "⚪ Driver number — Awaiting assignment" in fields
