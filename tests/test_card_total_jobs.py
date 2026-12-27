import ast
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

@pytest.mark.asyncio
async def test_total_jobs_adds_only_credited_race_jobs(monkeypatch):
 tree=ast.parse(Path('bot.py').read_text())
 fn=next(n for n in tree.body if getattr(n,'name',None)=='fetch_driver_profile_stats')
 ns={'os':os};exec(compile(ast.Module(body=[fn],type_ignores=[]),'bot.py','exec'),ns)
 monkeypatch.setenv('AT_V2_LINKED_TRUCKY_MILEAGE_ENABLED','YES')
 monkeypatch.setenv('AT_V2_PROGRESSION_ENABLED','NO')
 row=dict(has_tb_name=False,trucky_account_id=None,trucksbook_name='Driver',trucksbook_user_id=None,real_miles=100,jobs_completed=2,average_job_distance=50,longest_job_distance=60,permanent_achievements=[],hall_of_fame_tier=None,immortal_number=None,weekly_wins=0,monthly_wins=0)
 conn=SimpleNamespace(fetchrow=AsyncMock(return_value=row),fetchval=AsyncMock(side_effect=[True,200,True,3,None]))
 data=await ns['fetch_driver_profile_stats'](conn,42)
 assert data['jobs_completed']==2
 assert data['total_jobs']==5
 query=conn.fetchval.call_args_list[3]
 assert query.args[1]==42
 assert "mileage_type='race'" in query.args[0] and 'miles>0' in query.args[0]
 assert 'unified_v2_production_credit_ledger' in query.args[0]

@pytest.mark.asyncio
async def test_unverified_trucky_account_never_gets_verified_tick(monkeypatch):
    tree=ast.parse(Path('bot.py').read_text())
    fn=next(n for n in tree.body if getattr(n,'name',None)=='fetch_driver_profile_stats')
    ns={'os':os};exec(compile(ast.Module(body=[fn],type_ignores=[]),'bot.py','exec'),ns)
    monkeypatch.setenv('AT_V2_LINKED_TRUCKY_MILEAGE_ENABLED','NO')
    monkeypatch.setenv('AT_V2_PROGRESSION_ENABLED','NO')
    row=dict(has_tb_name=False,trucky_account_id='100',trucky_display_name='Driver',trucky_verified=False,
             trucksbook_name='Driver',trucksbook_user_id=None,real_miles=100,jobs_completed=2,
             average_job_distance=50,longest_job_distance=60,permanent_achievements=[],hall_of_fame_tier=None,
             immortal_number=None,weekly_wins=0,monthly_wins=0)
    conn=SimpleNamespace(fetchrow=AsyncMock(return_value=row))
    result=await ns['fetch_driver_profile_stats'](conn,42)
    assert result['linked_accounts'][0]['status']=='ID verification required'
    row['trucky_verified']=True
    result=await ns['fetch_driver_profile_stats'](conn,42)
    assert result['linked_accounts'][0]['status']=='Verified'
